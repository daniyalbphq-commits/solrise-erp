# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Minimal IMAP client for invoice intake (docs/22).

Deliberately independent of Frappe's own incoming-mail sync: that marks fetched
mail as read on the server (docs/19 section 4). Here the folder is selected
**read-only** and bodies are fetched with ``BODY.PEEK[]``, so no message is
marked ``\\Seen``, moved or deleted.

Only stdlib imports, so ``parse_message`` can be unit-tested without Frappe.
"""

import datetime
import email
import hashlib
import imaplib
import os
from email import policy
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime, parseaddr

#: Attachment types worth keeping.
ATTACHMENT_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}

#: Signature logos and tracking pixels are smaller than this.
MIN_ATTACHMENT_BYTES = 1024

DEFAULT_TIMEOUT = 60


def connect(host, port, username, password, use_ssl=True, timeout=DEFAULT_TIMEOUT):
    """Open and authenticate an IMAP connection."""
    if not host:
        raise ValueError("IMAP host is not configured")
    if not username or not password:
        raise ValueError("IMAP username/password is not configured")
    if use_ssl:
        conn = imaplib.IMAP4_SSL(host, int(port or 993), timeout=timeout)
    else:
        conn = imaplib.IMAP4(host, int(port or 143), timeout=timeout)
    conn.login(username, password)
    return conn


def select_folder(conn, folder="INBOX"):
    """Select ``folder`` read-only; return its UIDVALIDITY (string, may be empty)."""
    typ, data = conn.select(folder, readonly=True)
    if typ != "OK":
        raise RuntimeError("Could not select folder {0}: {1}".format(folder, data))
    uidvalidity = ""
    try:
        _typ, values = conn.response("UIDVALIDITY")
        if values and values[0]:
            value = values[0]
            uidvalidity = value.decode() if isinstance(value, bytes) else str(value)
    except Exception:
        uidvalidity = ""
    return uidvalidity


def search_uids(conn, last_uid=0, since_date=None):
    """UIDs to inspect: after ``last_uid``, or since ``since_date`` on a first run."""
    if last_uid:
        typ, data = conn.uid("SEARCH", None, "UID", "{0}:*".format(int(last_uid) + 1))
    elif since_date:
        typ, data = conn.uid("SEARCH", None, "SINCE", since_date.strftime("%d-%b-%Y"))
    else:
        typ, data = conn.uid("SEARCH", None, "ALL")
    if typ != "OK":
        raise RuntimeError("IMAP search failed: {0}".format(data))
    payload = data[0] if data else b""
    if isinstance(payload, bytes):
        payload = payload.decode("ascii", "ignore")
    uids = [int(token) for token in str(payload or "").split() if token.isdigit()]
    if last_uid:
        uids = [uid for uid in uids if uid > int(last_uid)]
    return sorted(set(uids))


def fetch_message(conn, uid):
    """Raw message bytes for ``uid``, fetched with ``BODY.PEEK[]``."""
    typ, data = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
    if typ != "OK":
        raise RuntimeError("IMAP fetch of UID {0} failed: {1}".format(uid, data))
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2 and item[1]:
            return item[1]
    return None


def iter_new_messages(conn, last_uid=0, since_date=None, limit=50):
    """Yield ``(uid, parsed_message)`` for the next batch of messages."""
    uids = search_uids(conn, last_uid=last_uid, since_date=since_date)
    try:
        batch = int(limit)
    except (TypeError, ValueError):
        batch = 50
    if batch > 0:
        uids = uids[:batch]
    for uid in uids:
        raw = fetch_message(conn, uid)
        if raw is None:
            continue
        yield uid, parse_message(raw, uid)


def normalize_message_id(value):
    """Message-ID without angle brackets (Frappe escapes ``<``/``>`` in Data fields)."""
    return str(value or "").strip().strip("<>").strip()


def _clean_header(value):
    if value is None:
        return ""
    text = str(value)
    if "=?" in text:
        try:
            text = str(make_header(decode_header(text)))
        except Exception:
            pass
    return text.strip().strip('"')


def _sender_address(value):
    if not value:
        return ""
    _name, address = parseaddr(str(value))
    return (address or str(value)).strip().lower()


def _parse_date(value):
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(str(value))
    except Exception:
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return parsed


def parse_message(raw, uid=0):
    """Turn raw RFC 822 bytes into the dict the intake job stores.

    Returns ``{"uid", "message_id", "sender", "subject", "received_on",
    "attachments": [{"filename", "content_type", "content", "size"}]}``.
    """
    msg = email.message_from_bytes(raw, policy=policy.default)
    message_id = normalize_message_id(
        _clean_header(msg.get("Message-ID")) or "uid:{0}".format(uid)
    )
    sender = _sender_address(msg.get("From"))
    subject = _clean_header(msg.get("Subject"))
    received_on = _parse_date(msg.get("Date"))

    attachments = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        filename = _clean_header(part.get_filename())
        if not filename:
            continue
        extension = os.path.splitext(filename)[1].lower()
        if extension not in ATTACHMENT_EXTENSIONS:
            continue
        try:
            content = part.get_payload(decode=True) or b""
        except Exception:
            continue
        if not content or len(content) < MIN_ATTACHMENT_BYTES:
            continue
        attachments.append(
            {
                "filename": os.path.basename(filename),
                "content_type": part.get_content_type(),
                "content": content,
                "size": len(content),
            }
        )

    return {
        "uid": int(uid or 0),
        "message_id": message_id,
        "sender": sender,
        "subject": subject,
        "received_on": received_on,
        "attachments": attachments,
    }


def sha256_hex(content):
    """The dedupe key for attachment bytes."""
    return hashlib.sha256(content or b"").hexdigest()
