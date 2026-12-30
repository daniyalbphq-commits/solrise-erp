# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Store licensing: scanned-copy import, dedupe and the Licensing workspace.

A  records one license/permit (sales tax, payroll tax, business,
liquor, health, ...) for one store, with the scanned copy attached. Uploading a
scanned PDF from the list page extracts what it can from the text (PDF text
layer or Tesseract OCR), resolves the store by number/address and creates the
record. A license whose details (or file bytes) already exist is never inserted
twice - the existing record is returned instead. See docs/24-store-licensing.md.
"""

import hashlib
import json
import re

import frappe
from frappe import _
from frappe.utils import add_days, getdate, nowdate

from solrise_erp import licensing_parse
from solrise_erp.invoice_intake import extract, matcher

LICENSE_DOCTYPE = "Store License"
WORKSPACE = "Licensing"
MODULE = "Solrise ERP"
EXPIRING_DAYS = 30
LICENSE_FIELD = "scanned_copy"
WORKSPACE_ROLES = (
	"System Manager",
	"Solrise Admin",
	"Solrise Super Admin",
	"Accounts Manager",
	"HR Manager",
)


def _log_error(title):
	try:
		frappe.log_error(title=title, message=frappe.get_traceback())
	except Exception:
		pass


def license_status(expiry_date, today=None):
	"""Active / Expiring Soon / Expired / No Expiry for an expiry date."""
	if not expiry_date:
		return "No Expiry"
	today = getdate(today or nowdate())
	expiry = getdate(expiry_date)
	if expiry < today:
		return "Expired"
	if expiry <= getdate(add_days(today, EXPIRING_DAYS)):
		return "Expiring Soon"
	return "Active"


def _norm(value):
	return re.sub(r"[^a-z0-9]+", "", matcher.fold(value or ""))


def _norm_date(value):
	return str(value)[:10] if value else ""


def find_duplicate(
	store,
	license_type,
	license_number=None,
	state=None,
	expiry_date=None,
	issue_date=None,
	exclude=None,
):
	"""Existing  with the same identity, or None.

	Same license number (when present) is conclusive. Without a number, the
	same store + type + state + date is treated as the same license. A record
	carrying a license number is never matched by the number-less rule.
	"""
	if not (store and license_type):
		return None
	try:
		rows = frappe.get_all(
			LICENSE_DOCTYPE,
			filters={"store": store, "license_type": license_type},
			fields=["name", "license_number", "state", "expiry_date", "issue_date"],
			limit_page_length=0,
		)
	except Exception:
		return None
	number = _norm(license_number)
	want_state = (state or "").strip().upper()
	want_expiry = _norm_date(expiry_date)
	want_issue = _norm_date(issue_date)
	for row in rows:
		if exclude and row["name"] == exclude:
			continue
		existing_number = _norm(row.get("license_number"))
		if number:
			if existing_number and existing_number == number:
				return row["name"]
			continue
		if existing_number:
			continue
		if (row.get("state") or "").strip().upper() != want_state:
			continue
		if want_expiry or want_issue:
			if want_expiry and _norm_date(row.get("expiry_date")) == want_expiry:
				return row["name"]
			if want_issue and _norm_date(row.get("issue_date")) == want_issue:
				return row["name"]
		else:
			return row["name"]
	return None


# --------------------------------------------------------------------------- #
# Import a scanned license
# --------------------------------------------------------------------------- #


def _file_doc(file_name=None, file_url=None):
	if file_name and frappe.db.exists("File", file_name):
		return frappe.get_doc("File", file_name)
	if file_url:
		name = frappe.db.get_value(
			"File", {"file_url": file_url}, "name", order_by="creation desc"
		)
		if name:
			return frappe.get_doc("File", name)
	return None


def _extract_text(file_doc):
	from solrise_erp.invoice_intake import processor

	content = file_doc.get_content()
	if isinstance(content, str):
		content = content.encode("utf-8", "ignore")
	engine = processor._setting("intake_ocr_engine", "Auto") or "Auto"
	vision_fn = processor._vision_text if engine in ("Auto", "Vision LLM") else None
	result = extract.extract_text(
		file_doc.file_name or file_doc.name,
		content,
		engine=engine,
		vision_fn=vision_fn,
	)
	return result, content


def _resolve_store(text, filename=""):
	from solrise_erp.invoice_intake import processor

	together = "\n".join([filename or "", text or ""])
	numbers = sorted(set(matcher.store_numbers_in(together)))
	if len(numbers) == 1:
		store = processor._store_for_number(numbers[0])
		if store:
			return store, "store-number", None
		reason = "Store number {0} not found in Customers".format(numbers[0])
	elif len(numbers) > 1:
		reason = "Ambiguous store numbers in document: {0}".format(
			", ".join(str(n) for n in numbers)
		)
	else:
		reason = None

	found, how, _score, why = processor._resolve_store_by_address(text or "")
	if found:
		return found, how, None
	return None, None, reason or why or "Store could not be resolved from number or address"


def _store_state(store):
	try:
		from solrise_erp import stores

		address = stores._address_for(store) or {}
		return (address.get("state") or "").strip().upper() or None
	except Exception:
		return None


def _license_title(license_type, state):
	return "{0} {1}".format(state, license_type).strip() if state else (license_type or "License")


def _delete_orphan(file_doc, existing_url=None):
	if not file_doc or not frappe.db.exists("File", file_doc.name):
		return
	if existing_url and existing_url == file_doc.file_url:
		return
	try:
		frappe.delete_doc("File", file_doc.name, ignore_permissions=True)
	except Exception:
		_log_error("Solrise licensing: delete orphan file {0}".format(file_doc.name))


def _link_file(file_doc, license_doc):
	if not file_doc or not license_doc:
		return
	try:
		doc = frappe.get_doc("File", file_doc.name)
		doc.attached_to_doctype = LICENSE_DOCTYPE
		doc.attached_to_name = license_doc.name
		doc.attached_to_field = LICENSE_FIELD
		doc.save(ignore_permissions=True)
	except Exception:
		_log_error("Solrise licensing: link file {0}".format(file_doc.name))
		try:
			frappe.db.set_value(
				"File",
				file_doc.name,
				{
					"attached_to_doctype": LICENSE_DOCTYPE,
					"attached_to_name": license_doc.name,
					"attached_to_field": LICENSE_FIELD,
				},
				update_modified=False,
			)
		except Exception:
			pass


def _analyze(file_doc):
	extracted, content = _extract_text(file_doc)
	text = extracted.get("text") or ""
	parsed = licensing_parse.parse_license(text, filename=file_doc.file_name or "")
	store, store_method, store_reason = _resolve_store(text, file_doc.file_name or "")
	if store and not parsed.get("state"):
		parsed["state"] = _store_state(store)
	parsed["store"] = store
	parsed["store_method"] = store_method
	parsed["store_reason"] = store_reason
	parsed["method"] = extracted.get("method")
	parsed["error"] = extracted.get("error")
	sha = hashlib.sha256(content or b"").hexdigest()
	return parsed, sha, text


@frappe.whitelist()
def preview_scanned_license(file_name=None, file_url=None):
	"""Read a scanned license and return the fields it yields, without saving."""
	if not frappe.has_permission(LICENSE_DOCTYPE, "create"):
		frappe.throw(_("Not permitted to create Store License"), frappe.PermissionError)
	file_doc = _file_doc(file_name=file_name, file_url=file_url)
	if not file_doc:
		return {"ok": False, "reason": "Uploaded file not found"}
	try:
		parsed, _sha, _text = _analyze(file_doc)
	except Exception as exc:  # noqa: BLE001
		_log_error("Solrise licensing: preview")
		return {"ok": False, "reason": "{0}: {1}".format(type(exc).__name__, exc)}
	if parsed.get("error") and not (parsed.get("store") or parsed.get("license_number")):
		return {"ok": False, "reason": "Extraction failed: {0}".format(parsed["error"])}
	return {"ok": True, "extracted": parsed}


@frappe.whitelist()
def import_scanned_license(file_name=None, file_url=None):
	"""Extract a scanned license, create the record once and report the outcome.

	Returns {"status": "created" | "duplicate" | "needs_review" | "error", ...}.
	The uploaded File is linked to the new record on success; on a duplicate or
	failure the unattached upload is removed so no orphan file is left behind.
	"""
	if not frappe.has_permission(LICENSE_DOCTYPE, "create"):
		frappe.throw(_("Not permitted to create Store License"), frappe.PermissionError)

	from solrise_erp.invoice_intake.processor import _acquire_lock, _release_lock

	lock_key = "solrise_license_import_lock"
	if not _acquire_lock(lock_key):
		return {"status": "error", "reason": "Another license import is running. Try again."}

	file_doc = None
	created = None
	try:
		file_doc = _file_doc(file_name=file_name, file_url=file_url)
		if not file_doc:
			return {"status": "error", "reason": "Uploaded file not found"}

		try:
			parsed, sha, _text = _analyze(file_doc)
		except Exception as exc:  # noqa: BLE001
			_log_error("Solrise licensing: read file {0}".format(file_doc.name))
			return {"status": "error", "reason": "Could not read file: {0}: {1}".format(type(exc).__name__, exc)}

		if not (parsed.get("store") or parsed.get("license_number")):
			return {
				"status": "needs_review",
				"reason": "Extraction failed: {0}".format(parsed.get("error") or "no readable text"),
				"extracted": parsed,
			}

		by_file = frappe.db.get_value(
			LICENSE_DOCTYPE, {"file_sha256": sha}, ["name", LICENSE_FIELD], as_dict=True
		)
		if by_file:
			_delete_orphan(file_doc, existing_url=by_file.get(LICENSE_FIELD))
			return {"status": "duplicate", "license": by_file["name"], "reason": "Same file already stored"}

		store = parsed.get("store")
		if not store:
			return {
				"status": "needs_review",
				"reason": parsed.get("store_reason") or "Store could not be resolved",
				"extracted": parsed,
			}

		existing = find_duplicate(
			store,
			parsed.get("license_type"),
			license_number=parsed.get("license_number"),
			state=parsed.get("state"),
			expiry_date=parsed.get("expiry_date"),
			issue_date=parsed.get("issue_date"),
		)
		if existing:
			existing_doc = frappe.db.get_value(
				LICENSE_DOCTYPE, existing, [LICENSE_FIELD], as_dict=True
			) or {}
			_delete_orphan(file_doc, existing_url=existing_doc.get(LICENSE_FIELD))
			return {"status": "duplicate", "license": existing, "reason": "License details already exist"}

		license_doc = frappe.get_doc(
			{
				"doctype": LICENSE_DOCTYPE,
				"store": store,
				"license_type": parsed.get("license_type") or "Other",
				"license_title": _license_title(parsed.get("license_type"), parsed.get("state")),
				"state": parsed.get("state"),
				"issuing_authority": parsed.get("issuing_authority"),
				"license_number": parsed.get("license_number"),
				"issue_date": parsed.get("issue_date"),
				"expiry_date": parsed.get("expiry_date"),
				LICENSE_FIELD: file_doc.file_url,
				"file_sha256": sha,
				"notes": "Auto-imported from scanned license ({0}; store by {1}).".format(
					parsed.get("method") or "unknown", parsed.get("store_method") or "unknown"
				),
			}
		)
		license_doc.insert(ignore_permissions=True)
		created = license_doc
		_link_file(file_doc, license_doc)
		frappe.db.commit()
		return {"status": "created", "license": license_doc.name, "extracted": parsed}
	except Exception as exc:  # noqa: BLE001
		frappe.db.rollback()
		_log_error("Solrise licensing: import scanned license")
		if not created:
			_delete_orphan(file_doc)
		return {"status": "error", "reason": "{0}: {1}".format(type(exc).__name__, exc)}
	finally:
		_release_lock(lock_key)


# --------------------------------------------------------------------------- #
# Workspace and status refresh
# --------------------------------------------------------------------------- #


def _workspace_content():
	blocks = []

	def add(kind, data):
		blocks.append({"id": frappe.generate_hash(length=10), "type": kind, "data": data})

	add("header", {"text": '<span class="h4"><b>Licensing</b></span>', "col": 12})
	add("shortcut", {"shortcut_name": "Store Licenses", "col": 4})
	add("shortcut", {"shortcut_name": "Stores", "col": 4})
	add("spacer", {"col": 12})
	add("header", {"text": '<span class="h4"><b>Documents</b></span>', "col": 12})
	add("card", {"card_name": "Licensing", "col": 4})
	add("card", {"card_name": "Stores", "col": 4})
	return json.dumps(blocks)


def ensure_licensing_workspace():
	try:
		if not frappe.db.exists("DocType", "Workspace"):
			return None
		if not frappe.db.exists("DocType", LICENSE_DOCTYPE):
			return None
		if not frappe.db.exists("Module Def", MODULE):
			return None

		if frappe.db.exists("Workspace", WORKSPACE):
			doc = frappe.get_doc("Workspace", WORKSPACE)
		else:
			doc = frappe.new_doc("Workspace")
			doc.label = WORKSPACE

		doc.title = WORKSPACE
		doc.public = 1
		doc.is_hidden = 0
		doc.for_user = ""
		doc.module = MODULE
		doc.icon = "file-text"
		doc.indicator_color = "blue"
		doc.sequence_id = 4.0

		doc.set("shortcuts", [])
		doc.append("shortcuts", {
			"type": "DocType", "label": "Store Licenses", "link_to": LICENSE_DOCTYPE,
			"doc_view": "List", "color": "Blue",
		})
		doc.append("shortcuts", {
			"type": "DocType", "label": "Stores", "link_to": "Customer",
			"doc_view": "List", "color": "Orange",
		})

		doc.set("links", [])
		doc.append("links", {"type": "Card Break", "label": "Licensing"})
		doc.append("links", {
			"type": "Link", "label": "Store License", "link_to": LICENSE_DOCTYPE, "link_type": "DocType",
		})
		doc.append("links", {"type": "Card Break", "label": "Stores"})
		doc.append("links", {
			"type": "Link", "label": "Stores", "link_to": "Customer", "link_type": "DocType",
		})

		doc.set("roles", [])
		for role in WORKSPACE_ROLES:
			if frappe.db.exists("Role", role):
				doc.append("roles", {"role": role})

		doc.content = _workspace_content()
		if doc.get("__islocal"):
			doc.insert(ignore_permissions=True)
		else:
			doc.save(ignore_permissions=True)
		frappe.db.commit()
		return doc.name
	except Exception:
		_log_error("Solrise licensing: ensure_licensing_workspace")
		return None


def refresh_statuses():
	"""Daily job: keep  in step with expiry dates."""
	try:
		if not frappe.db.exists("DocType", LICENSE_DOCTYPE):
			return 0
		changed = 0
		for row in frappe.get_all(
			LICENSE_DOCTYPE,
			fields=["name", "expiry_date", "status"],
			limit_page_length=0,
		):
			status = license_status(row.get("expiry_date"))
			if row.get("status") != status:
				frappe.db.set_value(
					LICENSE_DOCTYPE, row["name"], "status", status, update_modified=False
				)
				changed += 1
		if changed:
			frappe.db.commit()
		return changed
	except Exception:
		frappe.db.rollback()
		_log_error("Solrise licensing: refresh_statuses")
		return 0


def ensure_all():
	summary = {"workspace": None, "statuses": 0}
	try:
		summary["workspace"] = ensure_licensing_workspace()
	except Exception:
		_log_error("Solrise licensing: ensure_all workspace")
	try:
		summary["statuses"] = refresh_statuses()
	except Exception:
		_log_error("Solrise licensing: ensure_all statuses")
	return summary
