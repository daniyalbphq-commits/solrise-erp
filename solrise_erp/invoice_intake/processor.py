# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Scheduled jobs and database work for invoice intake (docs/22).

Two idempotent jobs:

* ``pull_invoice_mail`` - reads the accounting mailbox over IMAP (read-only,
  ``BODY.PEEK``), stores each attachment once keyed by SHA-256, and records
  any additional email that carried the same bytes.
* ``process_invoice_intake`` - reads pending attachments, extracts text (PDF
  text layer, Tesseract OCR, or the optional vision fallback), resolves the
  store and vendor / utility provider, and creates the ``Vendor Invoice`` when
  confident and the party is linked to the store.

Everything runs as Administrator from the scheduler, so ``frappe.get_all`` is
used deliberately. A failure is logged and left on the row as ``Needs Review``
rather than killing the queue.
"""

import datetime
import json
from email.utils import parseaddr

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime, nowdate

from solrise_erp.invoice_intake import extract, imap_client, matcher

INTAKE_DOCTYPE = "Email Attachment Intake"
SOURCE_DOCTYPE = "Email Intake Source"
CURSOR_DOCTYPE = "Mail Intake Cursor"
SETTINGS = "Solrise Settings"
INVOICE_DOCTYPE = "Vendor Invoice"
DEFAULT_EMAIL_ACCOUNT = "Solrise Accounting"
DEFAULT_FOLDER = "INBOX"
MAX_EXTRACTED_TEXT = 50000

#: How a store keeps its linked parties: child DocType, party field, parentfield.
VENDOR_TYPES = {
    "Vendor": {
        "child": "Store Vendor",
        "field": "vendor",
        "parentfield": "service_vendors",
        "label": "Vendors",
    },
    "Utility Provider": {
        "child": "Store Utility Provider",
        "field": "utility_provider",
        "parentfield": "utility_providers",
        "label": "Utilities",
    },
}

#: Internal floors before the configurable `intake_min_confidence`.
PARTY_THRESHOLD = 0.55
ADDRESS_THRESHOLD = 0.65
ADDRESS_TIE_MARGIN = 0.08
PARTY_TIE_MARGIN = 0.05


def _log_error(title):
	try:
		frappe.log_error(title=title, message=frappe.get_traceback())
	except Exception:
		pass


def _clip(value, length):
	text = "" if value is None else str(value)
	return text[:length]


def _cache():
	try:
		cache = getattr(frappe, "cache", None)
		if cache is None:
			return None
		return cache() if callable(cache) else cache
	except Exception:
		return None


def _acquire_lock(key, seconds=3000):
	cache = _cache()
	if cache is None:
		return True
	try:
		if cache.get_value(key):
			return False
		cache.set_value(key, 1, expires_in_sec=int(seconds))
		return True
	except Exception:
		_log_error("Solrise intake: lock {0}".format(key))
		return True


def _release_lock(key):
	cache = _cache()
	if cache is None:
		return
	try:
		cache.delete_value(key)
	except Exception:
		pass


def _setting(fieldname, default=None):
	try:
		if not frappe.db.exists("DocType", SETTINGS):
			return default
		value = frappe.db.get_single_value(SETTINGS, fieldname)
	except Exception:
		return default
	if value in (None, ""):
		return default
	return value


def _enabled():
	try:
		if not frappe.db.exists("DocType", SETTINGS):
			return False
		return bool(cint(_setting("enable_invoice_intake", 0)))
	except Exception:
		return False


# --------------------------------------------------------------------------- #
# Job 1: pull mail
# --------------------------------------------------------------------------- #


def _get_cursor(email_account, folder):
	name = frappe.db.get_value(
		CURSOR_DOCTYPE, {"email_account": email_account, "folder": folder}, "name"
	)
	if name:
		return frappe.get_doc(CURSOR_DOCTYPE, name)
	doc = frappe.get_doc(
		{"doctype": CURSOR_DOCTYPE, "email_account": email_account, "folder": folder}
	)
	doc.insert(ignore_permissions=True)
	frappe.db.commit()
	return doc


def _source_payload(message):
	return {
		"message_id": _clip(
			imap_client.normalize_message_id(message.get("message_id")), 140
		),
		"sender": _clip(message.get("sender"), 140),
		"subject": _clip(message.get("subject"), 140),
		"received_on": message.get("received_on"),
	}


def _existing_intake(sha):
	try:
		return frappe.db.get_value(INTAKE_DOCTYPE, {"sha256": sha}, "name")
	except Exception:
		return None


def _find_attached_intake_file(intake_name):
	"""The File attached to an intake row, including cloud_storage associations."""
	try:
		name = frappe.db.get_value(
			"File",
			{"attached_to_doctype": INTAKE_DOCTYPE, "attached_to_name": intake_name},
			"name",
		)
		if name and frappe.db.exists("File", name):
			return name
	except Exception:
		pass
	try:
		parent = frappe.db.get_value(
			"File Association",
			{
				"link_doctype": INTAKE_DOCTYPE,
				"link_name": intake_name,
				"parenttype": "File",
			},
			"parent",
		)
		if parent and frappe.db.exists("File", parent):
			return parent
	except Exception:
		pass
	return None


def _surviving_file(intake_doc, file_doc=None):
	name = _find_attached_intake_file(intake_doc.name)
	if name:
		return frappe.get_doc("File", name)
	if file_doc is not None and frappe.db.exists("File", file_doc.name):
		return frappe.get_doc("File", file_doc.name)
	return None


def _insert_intake_file(intake_doc, file_name, content):
	"""Create the intake's private File without tripping cloud_storage dedupe.

	cloud_storage deduplicates by content hash: it associates an existing File
	with the new document and deletes the File doc we just inserted, so a stored
	``file_doc.name`` can vanish immediately. When the bytes already exist, we
	copy the existing File record (same file_url, no new S3 object) attached to
	the intake row and leave the original attachment untouched. New bytes get a
	content-hash-prefixed name so same-named, different-content invoices are not
	merged as versions.
	"""
	from frappe.core.doctype.file.utils import get_content_hash

	content_hash = get_content_hash(content)
	existing_rows = frappe.get_all(
		"File",
		filters={"content_hash": content_hash, "is_private": 1, "is_folder": 0},
		fields=["name"],
		order_by="creation asc",
		limit_page_length=1,
	)
	if existing_rows:
		try:
			existing = frappe.get_doc("File", existing_rows[0]["name"])
			if existing.file_url:
				copy = frappe.copy_doc(existing)
				copy.update(
					{
						"file_name": file_name,
						"file_url": existing.file_url,
						"attached_to_doctype": INTAKE_DOCTYPE,
						"attached_to_name": intake_doc.name,
						"attached_to_field": None,
						"is_private": 1,
						"folder": None,
						"content_hash": content_hash,
					}
				)
				for child_field in ("file_association", "versions"):
					if copy.meta.has_field(child_field):
						copy.set(child_field, [])
				# cloud_storage's after_insert merges a new File into an existing one with
				# the same content hash unless it already carries an association. Keep the
				# intake association on the copy so the copy survives and the original
				# (e.g. a Communication attachment) is not re-pointed.
				if copy.meta.has_field("file_association"):
					copy.append(
						"file_association",
						{"link_doctype": INTAKE_DOCTYPE, "link_name": intake_doc.name},
					)
				copy.flags.copy_from_existing_file = True
				copy.flags.associating_files = True
				copy.flags.cloud_storage = True
				copy.insert(ignore_permissions=True)
				if frappe.db.exists("File", copy.name):
					return copy
		except Exception:
			_log_error("Solrise intake: copy existing file")

	file_doc = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": file_name,
			"attached_to_doctype": INTAKE_DOCTYPE,
			"attached_to_name": intake_doc.name,
			"is_private": 1,
			"content": content,
		}
	)
	file_doc.insert(ignore_permissions=True)
	if frappe.db.exists("File", file_doc.name):
		return file_doc
	surviving = _surviving_file(intake_doc, file_doc)
	if surviving and frappe.db.exists("File", surviving.name):
		return surviving
	raise RuntimeError(
		"Stored file disappeared after upload for intake {0}".format(intake_doc.name)
	)


def _file_doc_for_intake(doc):
	if doc.file and frappe.db.exists("File", doc.file):
		return frappe.get_doc("File", doc.file)
	name = _find_attached_intake_file(doc.name)
	if name:
		frappe.db.set_value(INTAKE_DOCTYPE, doc.name, "file", name, update_modified=False)
		doc.file = name
		return frappe.get_doc("File", name)
	return None


def _create_intake(message, attachment, sha, email_account):
	source = _source_payload(message)
	doc = frappe.get_doc(
		{
			"doctype": INTAKE_DOCTYPE,
			"sha256": sha,
			"status": "Pending",
			"email_account": email_account,
			"message_id": source["message_id"],
			"sender": source["sender"],
			"subject": source["subject"],
			"received_on": source["received_on"],
			"attachment_name": _clip(attachment.get("filename"), 140),
		}
	)
	doc.append("sources", source)
	doc.insert(ignore_permissions=True)

	content = attachment.get("content") or b""
	file_name = extract.content_file_name(attachment.get("filename"), sha)
	file_doc = _insert_intake_file(doc, file_name, content)
	doc.db_set("file", file_doc.name, update_modified=False)
	return doc


def _record_duplicate_source(intake_name, message):
	"""Record another email for an attachment we already stored. No new File."""
	try:
		doc = frappe.get_doc(INTAKE_DOCTYPE, intake_name)
		payload = _source_payload(message)
		message_id = payload["message_id"]
		if not message_id or message_id == imap_client.normalize_message_id(doc.message_id):
			return False
		known = {
			imap_client.normalize_message_id(row.message_id)
			for row in (doc.get("sources") or [])
		}
		if message_id in known:
			return False
		doc.append("sources", payload)
		doc.save(ignore_permissions=True)
		return True
	except Exception:
		_log_error("Solrise intake: duplicate source")
		return False


def _update_cursor(cursor, last_uid=None, uidvalidity=None, error=""):
	if last_uid is not None:
		cursor.last_uid = int(last_uid)
	if uidvalidity:
		cursor.uidvalidity = str(uidvalidity)
	cursor.last_run = now_datetime()
	cursor.last_error = _clip(error, 500)
	cursor.save(ignore_permissions=True)
	frappe.db.commit()


def _set_cursor_error(cursor_name, error):
	try:
		frappe.db.set_value(CURSOR_DOCTYPE, cursor_name, "last_error", _clip(error, 500))
		frappe.db.set_value(CURSOR_DOCTYPE, cursor_name, "last_run", now_datetime())
		frappe.db.commit()
	except Exception:
		pass


def _first_run_since(lookback_days):
	try:
		dated = frappe.utils.add_days(nowdate(), -int(lookback_days))
		return datetime.date.fromisoformat(str(dated)[:10])
	except Exception:
		return None


def pull_invoice_mail():
	"""Twice-daily job: store new invoice attachments from the accounting mailbox."""
	summary = {"messages": 0, "attachments": 0, "stored": 0, "duplicates": 0, "errors": 0}
	if not _enabled():
		frappe.logger().info("invoice_intake.pull_invoice_mail: disabled")
		return summary

	lock_key = "solrise_invoice_intake_pull_lock"
	if not _acquire_lock(lock_key):
		frappe.logger().info("invoice_intake.pull_invoice_mail: already running")
		return summary

	try:
		for doctype in (INTAKE_DOCTYPE, SOURCE_DOCTYPE, CURSOR_DOCTYPE):
			if not frappe.db.exists("DocType", doctype):
				frappe.logger().warning("invoice_intake.pull: %s is missing", doctype)
				return summary

		account_name = _setting("intake_email_account") or DEFAULT_EMAIL_ACCOUNT
		if not frappe.db.exists("Email Account", account_name):
			frappe.logger().warning(
				"invoice_intake.pull: Email Account %s not found", account_name
			)
			return summary

		account = frappe.get_doc("Email Account", account_name)
		password = account.get_password("password", raise_exception=False)
		host = account.email_server or account.smtp_server
		port = cint(account.incoming_port) or 993
		username = account.email_id or account.login_id
		if not host or not username or not password:
			frappe.logger().warning(
				"invoice_intake.pull: Email Account %s has no IMAP credentials", account_name
			)
			return summary

		folder = _setting("intake_folder", DEFAULT_FOLDER) or DEFAULT_FOLDER
		lookback_days = cint(_setting("intake_lookback_days", 7)) or 7
		limit = cint(_setting("intake_max_messages_per_run", 50)) or 50

		cursor = _get_cursor(account.name, folder)
		last_uid = cint(cursor.last_uid)
		since_date = None if last_uid else _first_run_since(lookback_days)

		use_ssl = bool(cint(getattr(account, "use_ssl", 0))) or port == 993
		conn = imap_client.connect(host, port, username, password, use_ssl=use_ssl)
		try:
			uidvalidity = imap_client.select_folder(conn, folder)
			if (
				cursor.uidvalidity
				and uidvalidity
				and str(cursor.uidvalidity) != str(uidvalidity)
			):
				# The folder was recreated; UIDs are not comparable.
				last_uid = 0
				since_date = _first_run_since(lookback_days)

			completed = True
			for uid, message in imap_client.iter_new_messages(
				conn, last_uid=last_uid, since_date=since_date, limit=limit
			):
				try:
					summary["messages"] += 1
					for attachment in message.get("attachments") or []:
						summary["attachments"] += 1
						sha = imap_client.sha256_hex(attachment.get("content") or b"")
						existing = _existing_intake(sha)
						if existing:
							_record_duplicate_source(existing, message)
							summary["duplicates"] += 1
							continue
						_create_intake(message, attachment, sha, account.name)
						summary["stored"] += 1
					last_uid = int(uid)
					_update_cursor(cursor, last_uid=last_uid, uidvalidity=uidvalidity)
				except Exception as exc:  # noqa: BLE001 - retry this message next run
					completed = False
					summary["errors"] += 1
					frappe.db.rollback()
					_set_cursor_error(
						cursor.name, "{0}: {1}".format(type(exc).__name__, exc)
					)
					frappe.logger().error(
						"invoice_intake.pull: UID %s failed: %s", uid, exc
					)
					break

			if completed:
				_update_cursor(cursor, uidvalidity=uidvalidity)
		finally:
			try:
				conn.close()
			except Exception:
				pass
			try:
				conn.logout()
			except Exception:
				pass

		if summary["stored"] and cint(_setting("intake_process_immediately", 1)):
			try:
				frappe.enqueue(
					"solrise_erp.invoice_intake.processor.process_invoice_intake",
					queue="long",
					timeout=3600,
				)
			except Exception:
				_log_error("Solrise intake: enqueue process")

		frappe.logger().info("invoice_intake.pull_invoice_mail: %s", summary)
		return summary
	except Exception:
		frappe.db.rollback()
		_log_error("Solrise intake: pull_invoice_mail")
		return summary
	finally:
		_release_lock(lock_key)


# --------------------------------------------------------------------------- #
# Store / party resolution
# --------------------------------------------------------------------------- #


def _sender_email(value):
	if not value:
		return ""
	_name, address = parseaddr(str(value))
	return (address or str(value)).strip().lower()


def _load_parties():
	parties = []
	for doctype, party_type in (("Vendor", "Vendor"), ("Utility Provider", "Utility Provider")):
		if not frappe.db.exists("DocType", doctype):
			continue
		try:
			rows = frappe.get_all(
				doctype, fields=["name", "email", "status"], limit_page_length=0
			)
		except Exception:
			try:
				rows = frappe.get_all(doctype, fields=["name"], limit_page_length=0)
			except Exception:
				rows = []
		for row in rows:
			parties.append(
				{
					"type": party_type,
					"name": row.get("name"),
					"email": row.get("email") or "",
					"status": row.get("status") or "",
				}
			)
	return parties


def _store_linked_names(store):
	linked = {"Vendor": set(), "Utility Provider": set()}
	if not store:
		return linked
	for party_type, spec in VENDOR_TYPES.items():
		try:
			names = frappe.get_all(
				spec["child"],
				filters={
					"parenttype": "Customer",
					"parent": store,
					"parentfield": spec["parentfield"],
				},
				pluck=spec["field"],
				limit_page_length=0,
			)
		except Exception:
			names = []
		linked[party_type] = {name for name in names if name}
	return linked


def _party_linked(store, vendor_type, party):
	spec = VENDOR_TYPES.get(vendor_type)
	if not spec or not (store and party):
		return False
	try:
		return bool(
			frappe.db.exists(
				spec["child"],
				{
					"parenttype": "Customer",
					"parent": store,
					"parentfield": spec["parentfield"],
					spec["field"]: party,
				},
			)
		)
	except Exception:
		return False


def _party_candidates(doc, text, store=None):
	haystack = "\n".join(
		[
			doc.attachment_name or "",
			doc.subject or "",
			doc.sender or "",
			text or "",
		]
	)
	folded = matcher.fold(haystack)
	sender_email = _sender_email(doc.sender)
	sender_domain = sender_email.split("@", 1)[1] if "@" in sender_email else ""
	linked = _store_linked_names(store)
	parties = _load_parties()

	# The same address (or domain) can be shared by several masters (e.g. two
	# distributors using noreply@vtinfo.com). It is a strong pin only when one
	# party owns it; otherwise it is a small hint and the document text decides.
	email_counts = {}
	domain_counts = {}
	for party in parties:
		email = (party.get("email") or "").strip().lower()
		if not email:
			continue
		email_counts[email] = email_counts.get(email, 0) + 1
		if "@" in email:
			domain = email.split("@", 1)[1]
			domain_counts[domain] = domain_counts.get(domain, 0) + 1

	candidates = []
	for party in parties:
		score = matcher.party_score(folded, party["name"])
		email = (party.get("email") or "").strip().lower()
		if email and sender_email and email == sender_email:
			if email_counts.get(email, 0) <= 1:
				score = max(score, 1.0)
			else:
				score = min(1.0, score + 0.2)
		elif email and sender_domain and sender_domain in email:
			boost = 0.35 if domain_counts.get(sender_domain, 0) <= 2 else 0.15
			score = min(1.0, score + boost)
		if linked.get(party["type"]) and party["name"] in linked[party["type"]]:
			score = min(1.0, score + 0.1)
		if (party.get("status") or "") == "Inactive":
			score = max(0.0, score - 0.1)
		if score >= 0.4:
			candidates.append(
				{
					"type": party["type"],
					"name": party["name"],
					"score": round(score, 3),
				}
			)
	candidates.sort(key=lambda row: (-row["score"], row["name"]))
	return candidates


def _pick_party(candidates):
	if not candidates:
		return None, "No vendor or utility provider matched the document"
	top = candidates[0]
	if top["score"] < PARTY_THRESHOLD:
		return None, "Vendor/utility match too weak: {0} ({1:.2f})".format(
			top["name"], top["score"]
		)
	for other in candidates[1:]:
		if (
			other["score"] >= top["score"] - PARTY_TIE_MARGIN
			and (other["type"], other["name"]) != (top["type"], top["name"])
		):
			return None, "Ambiguous vendor/utility match: {0} vs {1}".format(
				top["name"], other["name"]
			)
	return top, None


def _store_for_number(number):
	name = "Solrise {0}".format(number)
	try:
		if frappe.db.exists("Customer", name):
			return name
		for candidate in frappe.get_all(
			"Customer",
			filters={"name": ["like", "Solrise %"]},
			pluck="name",
			limit_page_length=0,
		):
			if number in matcher.store_numbers_in(candidate):
				return candidate
	except Exception:
		pass
	return None


def _resolve_store_by_name(doc, text):
	for source, value in (
		("filename", doc.attachment_name),
		("subject", doc.subject),
		("body", text),
	):
		numbers = matcher.store_numbers_in(value or "")
		unique = sorted(set(numbers))
		if not unique:
			continue
		if len(unique) > 1:
			return (
				None,
				None,
				0.0,
				"Ambiguous store numbers in {0}: {1}".format(
					source, ", ".join(str(n) for n in unique)
				),
			)
		store = _store_for_number(unique[0])
		if store:
			return store, "store-name", 1.0, None
		return None, None, 0.0, "Store number {0} not found in Customers".format(
			unique[0]
		)
	return None, None, 0.0, None


def _resolve_store_by_account(party_type, party, text):
	spec = VENDOR_TYPES.get(party_type)
	if not spec:
		return None, None, 0.0, None
	try:
		rows = frappe.get_all(
			spec["child"],
			filters={"parenttype": "Customer", spec["field"]: party},
			fields=["parent", "account_number"],
			limit_page_length=0,
		)
	except Exception:
		return None, None, 0.0, None

	haystack = matcher.normalize_account(text or "")
	matches = []
	for row in rows:
		account = matcher.normalize_account(row.get("account_number"))
		if len(account) < 4:
			continue
		if account in haystack and row.get("parent") and row["parent"] not in matches:
			matches.append(row["parent"])
	if len(matches) == 1:
		return matches[0], "account-number", 0.95, None
	if len(matches) > 1:
		return (
			None,
			None,
			0.0,
			"Account number matches multiple stores: {0}".format(", ".join(matches)),
		)
	return None, None, 0.0, None


def _resolve_store_by_address(text):
	try:
		links = frappe.get_all(
			"Dynamic Link",
			filters={"link_doctype": "Customer", "parenttype": "Address"},
			fields=["parent", "link_name"],
			limit_page_length=0,
		)
	except Exception:
		return None, None, 0.0, None
	if not links:
		return None, None, 0.0, None

	by_address = {}
	for link in links:
		if link.get("parent") and link.get("link_name"):
			by_address.setdefault(link["parent"], set()).add(link["link_name"])
	try:
		addresses = frappe.get_all(
			"Address",
			filters={"name": ["in", list(by_address.keys())]},
			fields=["name", "address_line1", "city", "state", "pincode"],
			limit_page_length=0,
		)
	except Exception:
		return None, None, 0.0, None

	scored = []
	for address in addresses:
		score = matcher.address_match_score(
			text or "",
			street=address.get("address_line1") or "",
			city=address.get("city") or "",
			state=address.get("state") or "",
			pincode=address.get("pincode") or "",
		)
		if score <= 0:
			continue
		for customer in by_address.get(address["name"], set()):
			scored.append((score, customer))
	if not scored:
		return None, None, 0.0, None
	scored.sort(key=lambda pair: (-pair[0], pair[1]))
	top_score, top_customer = scored[0]
	if top_score < ADDRESS_THRESHOLD:
		return None, None, 0.0, None
	rivals = sorted(
		{
			customer
			for score, customer in scored
			if customer != top_customer and score >= top_score - ADDRESS_TIE_MARGIN
		}
	)
	if rivals:
		return (
			None,
			None,
			0.0,
			"Address matches multiple stores: {0}, {1}".format(
				top_customer, ", ".join(rivals)
			),
		)
	return top_customer, "address", min(0.9, top_score), None


def _resolve_targets(doc, text):
	haystack = "\n".join(
		[
			doc.attachment_name or "",
			doc.subject or "",
			doc.sender or "",
			text or "",
		]
	)
	result = {
		"store": None,
		"store_method": None,
		"store_score": 0.0,
		"store_reason": None,
		"vendor_type": None,
		"vendor": None,
		"party_score": 0.0,
		"party_reason": None,
	}

	store, method, score, reason = _resolve_store_by_name(doc, text)
	if store:
		result.update(store=store, store_method=method, store_score=score)
	elif reason:
		result["store_reason"] = reason

	candidates = _party_candidates(doc, text, store=result["store"])

	if not result["store"] and candidates:
		for candidate in candidates[:5]:
			found, how, confidence, _why = _resolve_store_by_account(
				candidate["type"], candidate["name"], haystack
			)
			if found:
				result.update(store=found, store_method=how, store_score=confidence)
				candidates = _party_candidates(doc, text, store=found)
				break

	if not result["store"]:
		found, how, confidence, why = _resolve_store_by_address(text)
		if found:
			result.update(store=found, store_method=how, store_score=confidence)
			candidates = _party_candidates(doc, text, store=found)
		elif why and not result["store_reason"]:
			result["store_reason"] = why

	party, party_reason = _pick_party(candidates)
	if party:
		result.update(
			vendor_type=party["type"],
			vendor=party["name"],
			party_score=party["score"],
		)
	else:
		result["party_reason"] = party_reason

	if not result["store"] and not result["store_reason"]:
		result["store_reason"] = (
			"Store could not be resolved from document name, account number or address"
		)
	if not result["vendor_type"] and not result["party_reason"]:
		result["party_reason"] = "No vendor or utility provider matched the document"
	return result


# --------------------------------------------------------------------------- #
# Job 2: extract, decide, create invoice
# --------------------------------------------------------------------------- #


def _vision_text(image_bytes, mime="image/png"):
	"""Optional vision fallback: transcribe one image through the assistant provider."""
	import base64

	from solrise_erp.assistant import engine

	encoded = base64.b64encode(image_bytes).decode("ascii")
	messages = [
		{
			"role": "system",
			"content": "You transcribe invoices faithfully. Return only the text you can read.",
		},
		{
			"role": "user",
			"content": [
				{
					"type": "text",
					"text": "Transcribe every word and number from this invoice image. Plain text only.",
				},
				{"type": "image_url", "image_url": {"url": "data:{0};base64,{1}".format(mime, encoded)}},
			],
		},
	]
	message, _usage = engine.complete(messages)
	return (message.get("content") or "").strip()


def _finish_review(doc, reason, payload=None):
	doc.status = "Needs Review"
	doc.review_reason = _clip(reason, 500)
	doc.processed_on = now_datetime()
	if payload is not None:
		doc.extracted = json.dumps(payload, default=str, indent=1)
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	return {"status": doc.status, "reason": doc.review_reason}


def _invoice_notes(doc, fields, targets, method):
	lines = [
		"Auto-imported by Solrise invoice intake.",
		"Source: {0} / {1} / {2}".format(
			doc.email_account or "manual", doc.sender or "", doc.subject or ""
		),
		"Message-ID: {0}".format(doc.message_id or ""),
		"Store resolved by: {0}; extraction: {1}".format(
			targets.get("store_method") or "unknown", method or "unknown"
		),
	]
	if fields.get("amount") is None:
		lines.append("Amount not extracted - please verify.")
	if not fields.get("invoice_date"):
		lines.append("Invoice date not extracted - defaulted to today.")
	return _clip("\n".join(line for line in lines if line), 500)


def _due_date_from_terms(targets, invoice_date):
	"""Derive a due date from the store's terms for that party, else the party default."""
	if not invoice_date:
		return None
	party_type = targets.get("vendor_type")
	party = targets.get("vendor")
	store = targets.get("store")
	terms = ""
	spec = VENDOR_TYPES.get(party_type)
	if spec and store and party:
		try:
			terms = frappe.db.get_value(
				spec["child"],
				{
					"parenttype": "Customer",
					"parent": store,
					"parentfield": spec["parentfield"],
					spec["field"]: party,
				},
				"terms",
			) or ""
		except Exception:
			terms = ""
	if not terms and party:
		master = "Utility Provider" if party_type == "Utility Provider" else "Vendor"
		try:
			terms = frappe.db.get_value(master, party, "default_terms") or ""
		except Exception:
			terms = ""
	if not terms:
		return None
	try:
		return extract.due_date_from_terms(invoice_date, terms)
	except Exception:
		return None


def _create_invoice(doc, file_doc, fields, targets, method):
	try:
		invoice = frappe.get_doc(
			{
				"doctype": INVOICE_DOCTYPE,
				"vendor_type": targets["vendor_type"],
				"vendor": targets["vendor"],
				"store": targets["store"],
				"invoice_date": fields.get("invoice_date") or nowdate(),
				"due_date": fields.get("due_date") or None,
				"amount": flt(fields.get("amount") or 0),
				"receipt": file_doc.file_url,
				"notes": _invoice_notes(doc, fields, targets, method),
			}
		)
		invoice.insert(ignore_permissions=True)
		return invoice
	except Exception as exc:  # noqa: BLE001 - hold the row for a human
		frappe.db.rollback()
		doc.status = "Needs Review"
		doc.review_reason = _clip(
			"Could not create Vendor Invoice: {0}: {1}".format(type(exc).__name__, exc), 500
		)
		doc.processed_on = now_datetime()
		try:
			doc.save(ignore_permissions=True)
			frappe.db.commit()
		except Exception:
			_log_error("Solrise intake: save review after invoice failure")
		return None


def process_intake_row(name):
	"""Read one intake row and either create its invoice or hold it for review."""
	if not frappe.db.exists(INTAKE_DOCTYPE, name):
		return {"status": "Missing"}

	doc = frappe.get_doc(INTAKE_DOCTYPE, name)
	if doc.invoice and frappe.db.exists(INVOICE_DOCTYPE, doc.invoice):
		return {"status": doc.status or "Processed", "invoice": doc.invoice}

	file_doc = _file_doc_for_intake(doc)
	if not file_doc:
		return _finish_review(doc, "Attachment file is missing", {"error": "missing file"})

	try:
		content = file_doc.get_content()
		if isinstance(content, str):
			content = content.encode("utf-8", "ignore")
	except Exception as exc:  # noqa: BLE001
		return _finish_review(
			doc,
			"Could not read the stored file: {0}: {1}".format(type(exc).__name__, exc),
			{"error": str(exc)},
		)

	engine = _setting("intake_ocr_engine", "Auto") or "Auto"
	vision_fn = _vision_text if engine in ("Auto", "Vision LLM") else None
	extracted = extract.extract_text(
		doc.attachment_name or file_doc.file_name,
		content,
		engine=engine,
		vision_fn=vision_fn,
	)
	text = extracted.get("text") or ""
	fields = extract.parse_fields(text)
	targets = _resolve_targets(doc, text)

	invoice_date = fields.get("invoice_date") or doc.invoice_date or nowdate()
	due_date = fields.get("due_date") or _due_date_from_terms(targets, invoice_date)
	fields["invoice_date"] = invoice_date
	fields["due_date"] = due_date

	confidence = 0.0
	if targets.get("store") and targets.get("vendor"):
		confidence = round(
			min(float(targets.get("store_score") or 0.0), float(targets.get("party_score") or 0.0)),
			3,
		)

	payload = {
		"method": extracted.get("method"),
		"error": extracted.get("error"),
		"fields": fields,
		"targets": targets,
		"confidence": confidence,
	}
	doc.extracted = json.dumps(payload, default=str, indent=1)
	doc.extracted_text = _clip(text, MAX_EXTRACTED_TEXT)
	doc.invoice_date = invoice_date
	doc.due_date = due_date
	if fields.get("amount") is not None:
		doc.amount = flt(fields.get("amount"))
	doc.store = targets.get("store")
	doc.vendor_type = targets.get("vendor_type")
	doc.vendor = targets.get("vendor")
	doc.confidence = confidence

	min_confidence = flt(_setting("intake_min_confidence", 0.75)) or 0.75
	reason = None
	if extracted.get("error") and not text:
		reason = "Extraction failed: {0}".format(extracted.get("error"))
	elif not targets.get("store"):
		reason = targets.get("store_reason") or "Store could not be resolved"
	elif not targets.get("vendor"):
		reason = targets.get("party_reason") or "Vendor or utility provider could not be resolved"
	elif confidence < min_confidence:
		reason = "Low confidence {0:.2f} (below {1:.2f})".format(
			confidence, min_confidence
		)
	elif not _party_linked(targets["store"], targets["vendor_type"], targets["vendor"]):
		spec = VENDOR_TYPES.get(targets["vendor_type"]) or {}
		reason = "{0} {1} is not linked to Store {2}. Add it to the store's {3} table first.".format(
			targets["vendor_type"],
			targets["vendor"],
			targets["store"],
			spec.get("label") or "Vendors",
		)

	if reason:
		doc.status = "Needs Review"
		doc.review_reason = _clip(reason, 500)
		doc.processed_on = now_datetime()
		doc.save(ignore_permissions=True)
		frappe.db.commit()
		return {
			"status": doc.status,
			"reason": doc.review_reason,
			"confidence": confidence,
		}

	invoice = _create_invoice(doc, file_doc, fields, targets, extracted.get("method"))
	if not invoice:
		return {"status": doc.status, "reason": doc.review_reason}

	doc.invoice = invoice.name
	doc.status = "Processed"
	doc.review_reason = ""
	doc.processed_on = now_datetime()
	doc.save(ignore_permissions=True)
	frappe.db.commit()
	return {"status": "Processed", "invoice": invoice.name, "confidence": confidence}


def process_invoice_intake(limit=None):
	"""Twice-daily job: turn pending attachments into Vendor Invoices or review rows."""
	summary = {"processed": 0, "invoices": 0, "review": 0, "errors": 0}
	if not _enabled():
		frappe.logger().info("invoice_intake.process_invoice_intake: disabled")
		return summary

	lock_key = "solrise_invoice_intake_process_lock"
	if not _acquire_lock(lock_key):
		frappe.logger().info("invoice_intake.process_invoice_intake: already running")
		return summary

	try:
		for doctype in (INTAKE_DOCTYPE, INVOICE_DOCTYPE):
			if not frappe.db.exists("DocType", doctype):
				frappe.logger().warning("invoice_intake.process: %s is missing", doctype)
				return summary

		batch = cint(limit) or cint(_setting("intake_max_process_per_run", 50)) or 50
		rows = frappe.get_all(
			INTAKE_DOCTYPE,
			filters={"status": ["in", ("Pending", "Error")]},
			fields=["name"],
			order_by="creation asc",
			limit_page_length=batch,
		)
		for row in rows:
			try:
				result = process_intake_row(row["name"])
				summary["processed"] += 1
				if result.get("invoice"):
					summary["invoices"] += 1
				elif result.get("status") == "Needs Review":
					summary["review"] += 1
			except Exception:
				summary["errors"] += 1
				frappe.db.rollback()
				_log_error(
					"Solrise intake: process row {0}".format(row.get("name"))
				)
		frappe.logger().info("invoice_intake.process_invoice_intake: %s", summary)
		return summary
	except Exception:
		frappe.db.rollback()
		_log_error("Solrise intake: process_invoice_intake")
		return summary
	finally:
		_release_lock(lock_key)


@frappe.whitelist()
def process_file(file_name):
	"""Run an already-stored File through the intake pipeline (docs/22 section 4.7).

	The same SHA-256 dedupe applies: if the bytes are already in the ledger the
	existing row is used, never a second File.
	"""
	frappe.only_for(("System Manager", "Solrise Admin", "Accounts Manager"))
	if not frappe.db.exists("File", file_name):
		frappe.throw(_("File {0} not found").format(file_name))

	file_doc = frappe.get_doc("File", file_name)
	content = file_doc.get_content()
	if isinstance(content, str):
		content = content.encode("utf-8", "ignore")
	sha = imap_client.sha256_hex(content)
	existing = _existing_intake(sha)
	if existing:
		row_name = existing
	else:
		source = {
			"message_id": "file:{0}".format(file_doc.name),
			"sender": frappe.session.user,
			"subject": _clip("Manual intake: {0}".format(file_doc.file_name or file_doc.name), 140),
			"received_on": now_datetime(),
		}
		doc = frappe.get_doc(
			{
				"doctype": INTAKE_DOCTYPE,
				"sha256": sha,
				"status": "Pending",
				"attachment_name": _clip(file_doc.file_name or file_doc.name, 140),
				"message_id": source["message_id"],
				"sender": source["sender"],
				"subject": source["subject"],
				"received_on": source["received_on"],
				"file": file_doc.name,
			}
		)
		doc.append("sources", source)
		doc.insert(ignore_permissions=True)
		frappe.db.commit()
		row_name = doc.name

	return process_intake_row(row_name)
