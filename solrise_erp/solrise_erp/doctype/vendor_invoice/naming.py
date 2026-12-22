# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Pure helpers for the Vendor Invoice document name (docs/20 section 8).

The name is built when the invoice is first saved:

    store-55-tour-ice-2026-12-22-1766411600123

    store-<store>          "Solrise 55" -> "55", prefixed with "store-"
    <vendor>               Vendor / Utility Provider name, slugified
    <YYYY-MM-DD>           invoice_date
    <epoch ms>             unique suffix, bumped if the same millisecond is taken

No Frappe imports here so the format can be unit-tested without a site.
"""

import datetime
import re
import unicodedata

MAX_STORE_CHARS = 30
MAX_VENDOR_CHARS = 60

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_SOLRISE_STORE = re.compile(r"^solrise[\s\-]+(.+)$", re.IGNORECASE)


def slugify(value, max_length=None):
    """Lower-case ASCII slug with hyphens; never empty."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode("ascii")
    text = _NON_ALNUM.sub("-", text.lower()).strip("-")
    if max_length:
        text = text[:max_length].strip("-")
    return text or "unknown"


def store_part(store):
    """`Solrise 55` -> `store-55`; any other Customer name is slugified."""
    name = str(store or "").strip()
    match = _SOLRISE_STORE.match(name)
    token = match.group(1) if match else name
    return "store-" + slugify(token, MAX_STORE_CHARS)


def vendor_part(vendor):
    """Vendor / Utility Provider name as a slug, e.g. `Tour Ice` -> `tour-ice`."""
    return slugify(vendor, MAX_VENDOR_CHARS)


def date_part(invoice_date, today=None):
    """`invoice_date` as YYYY-MM-DD, falling back to today."""
    if invoice_date:
        if isinstance(invoice_date, (datetime.date, datetime.datetime)):
            return invoice_date.strftime("%Y-%m-%d")
        text = str(invoice_date).strip()
        if text:
            return text[:10]
    return today or datetime.date.today().isoformat()


def invoice_base(store, vendor, invoice_date, today=None):
    return "-".join(
        (store_part(store), vendor_part(vendor), date_part(invoice_date, today))
    )


def build_name(base, stamp_ms):
    return "%s-%d" % (base, int(stamp_ms))
