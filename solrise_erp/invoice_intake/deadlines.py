# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Invoice deadline check (docs/22 section 4.8).

Daily job: for every `Vendor Invoice` whose `due_date` is within the configured
window (or already past) and which has not been flagged yet, create an `Issue`,
assign it to the deadline assignee (default `hr@solrisestores.com`), and mark the
invoice `deadline_flagged` with a link to the Issue.

The `deadline_flagged` flag is what stops a second Issue on the next run. The
Issue carries `solrise_department = HR`, which keeps the maintenance support
rotation from re-assigning it (the `Solrise Support Routing` rule skips any
Issue with that field set).
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, escape_html, fmt_money, get_url_to_form, nowdate

from solrise_erp.invoice_intake.processor import (
	_acquire_lock,
	_log_error,
	_release_lock,
	_setting,
)

INVOICE_DOCTYPE = "Vendor Invoice"
ISSUE = "Issue"
DEFAULT_DAYS = 5
DEFAULT_ASSIGNEE = "hr@solrisestores.com"
HR_DEPARTMENT = "HR"
MAX_INVOICES_PER_RUN = 200
#: Marks an Issue as an invoice payment-deadline alert. ERPNext applies the
#: default Issue SLA to every Issue, which turned these alerts into
#: "Service Level Agreement Failed"; the flag lets us strip the SLA again.
DEADLINE_FIELD = "solrise_invoice_deadline"
SLA_FIELDS = (
	"service_level_agreement",
	"service_level_agreement_creation",
	"agreement_status",
	"response_by",
	"resolution_by",
	"sla_resolution_by",
	"sla_resolution_date",
	"first_response_time",
	"first_responded_on",
	"resolution_time",
	"user_resolution_time",
	"total_hold_time",
)


def _exists(doctype, name):
	try:
		return bool(frappe.db.exists(doctype, name))
	except Exception:
		return False


def ensure_issue_deadline_field():
	"""Create the `Issue.solrise_invoice_deadline` Custom Field; return its name."""
	try:
		if not frappe.db.exists("DocType", ISSUE):
			return None
		name = "{0}-{1}".format(ISSUE, DEADLINE_FIELD)
		if frappe.db.exists("Custom Field", name):
			return name
		doc = frappe.new_doc("Custom Field")
		doc.dt = ISSUE
		doc.fieldname = DEADLINE_FIELD
		doc.label = "Invoice Deadline Alert"
		doc.fieldtype = "Check"
		doc.insert_after = "solrise_department"
		doc.read_only = 1
		doc.description = "Raised by the daily vendor-invoice deadline check; not an SLA-tracked support ticket."
		doc.insert(ignore_permissions=True)
		frappe.db.commit()
		return name
	except Exception:
		_log_error("Solrise deadlines: ensure_issue_deadline_field")
		return None


def strip_deadline_sla(doc, method=None):
	"""Remove the support SLA from an invoice-deadline Issue (doc_event).

	ERPNext's `apply` runs on every Issue validate and has already stamped the
	SLA fields by the time `after_insert` / `on_update` run. Clear them so the
	alert never shows "Service Level Agreement Failed" or trips SLA crons.
	"""
	try:
		if not doc.get(DEADLINE_FIELD):
			return
		meta = frappe.get_meta(ISSUE)
		values = {field: None for field in SLA_FIELDS if meta.has_field(field)}
		if not any(doc.get(field) for field in values):
			return
		frappe.db.set_value(ISSUE, doc.name, values, update_modified=False)
		for field in values:
			doc.set(field, None)
	except Exception:
		_log_error("Solrise deadlines: strip_deadline_sla {0}".format(doc.get("name")))


def _safe_priority(value):
	"""`value` when the Issue DocType accepts it, else Medium, else nothing.

	Same trap as `api.portal._safe_priority`: `Issue.priority` is a Select on
	older ERPNext and a Link to `Issue Priority` on newer ones.
	"""
	try:
		field = frappe.get_meta(ISSUE).get_field("priority")
	except Exception:
		field = None
	if not field:
		return None

	fallback = "Medium"
	if (field.fieldtype or "") == "Link":
		target = field.options
		if value and target and _exists(target, value):
			return value
		if target and _exists(target, fallback):
			return fallback
		return None

	options = [option.strip() for option in (field.options or "").split("\n") if option.strip()]
	if value and value in options:
		return value
	if not options or fallback in options:
		return fallback
	return options[0]


def _issue_description(row):
	link = get_url_to_form(INVOICE_DOCTYPE, row.get("name"))
	lines = [
		("Invoice", row.get("name")),
		("Vendor", row.get("vendor")),
		("Type", row.get("vendor_type")),
		("Store", row.get("store")),
		("Invoice date", row.get("invoice_date")),
		("Due date", row.get("due_date")),
		("Amount", fmt_money(row.get("amount") or 0)),
	]
	items = "".join(
		"<li><b>{0}:</b> {1}</li>".format(
			escape_html(str(label)), escape_html("" if value is None else str(value))
		)
		for label, value in lines
		if value
	)
	body = (
		"<p>This vendor invoice is approaching its payment deadline.</p>"
		"<ul>{0}</ul>".format(items)
	)
	if link:
		body += '<p><a href="{0}">Open the invoice</a></p>'.format(escape_html(link))
	return body


def _issue_subject(row):
	due = str(row.get("due_date") or "")[:10]
	state = "overdue" if due and due < nowdate() else "due"
	amount = row.get("amount") or 0
	amount_text = " ({0})".format(fmt_money(amount)) if float(amount) else ""
	subject = "Invoice {0} {1}: {2} - {3}{4}".format(
		state, due, row.get("vendor") or "", row.get("store") or "", amount_text
	)
	return subject[:140]


def _first_issue(filters):
	try:
		rows = frappe.get_all(
			ISSUE,
			filters=filters,
			fields=["name"],
			order_by="creation asc",
			limit_page_length=1,
		)
	except Exception:
		return None
	return rows[0]["name"] if rows else None


def _existing_issue_for(row, subject):
	"""An Issue that already alerts on this invoice / business document.

	A second Issue must never be raised: the invoice's linked issue is reused,
	or a matching subject (vendor, store, due date, amount) or an Issue whose
	description already names this invoice record.
	"""
	linked = row.get("deadline_issue")
	if linked and frappe.db.exists(ISSUE, linked):
		return linked
	existing = _first_issue({"subject": subject})
	if existing:
		return existing
	invoice_name = row.get("name")
	if invoice_name:
		existing = _first_issue(
			{"description": ["like", "%<b>Invoice:</b> {0}<%".format(invoice_name)]}
		)
		if existing:
			return existing
	return None


def _assign_issue(issue, assignee):
	if not assignee:
		return
	if not _exists("User", assignee):
		frappe.logger().warning(
			"invoice_intake.deadlines: assignee %s does not exist", assignee
		)
		return
	try:
		if not frappe.db.get_value("User", assignee, "enabled"):
			frappe.logger().warning(
				"invoice_intake.deadlines: assignee %s is disabled", assignee
			)
			return
	except Exception:
		pass
	savepoint = "sl_invoice_deadline_assign"
	saved = False
	try:
		frappe.db.savepoint(savepoint)
		saved = True
	except Exception:
		saved = False
	try:
		from frappe.desk.form import assign_to

		assign_to.add(
			{
				"assign_to": [assignee],
				"doctype": ISSUE,
				"name": issue.name,
				"description": _("Vendor invoice payment deadline"),
				"notify": 1,
			}
		)
	except Exception:
		if saved:
			try:
				frappe.db.rollback(save_point=savepoint)
			except Exception:
				pass
		_log_error("Solrise deadlines: assign {0} to {1}".format(issue.name, assignee))


def _create_issue(row, assignee, subject=None):
	meta = frappe.get_meta(ISSUE)
	issue = frappe.new_doc(ISSUE)
	issue.subject = subject or _issue_subject(row)
	issue.description = _issue_description(row)
	if meta.has_field("priority"):
		priority = _safe_priority("High")
		if priority:
			issue.priority = priority
	if meta.has_field("solrise_department"):
		issue.set("solrise_department", HR_DEPARTMENT)
	if meta.has_field(DEADLINE_FIELD):
		issue.set(DEADLINE_FIELD, 1)
	if meta.has_field("customer") and row.get("store"):
		issue.customer = row.get("store")
	issue.insert(ignore_permissions=True)
	strip_deadline_sla(issue)
	_assign_issue(issue, assignee)
	return issue


def check_invoice_deadlines():
	"""Daily job: flag Vendor Invoices due soon and raise an Issue for each."""
	summary = {"checked": 0, "issues": 0, "skipped": 0, "errors": 0}
	try:
		if cint(_setting("disable_invoice_deadlines", 0)):
			frappe.logger().info("invoice_intake.check_invoice_deadlines: disabled")
			return summary
		lock_key = "solrise_invoice_deadline_lock"
		if not _acquire_lock(lock_key):
			frappe.logger().info("invoice_intake.check_invoice_deadlines: already running")
			return summary
		try:
			return _run_deadline_check(summary)
		finally:
			_release_lock(lock_key)
	except Exception:
		frappe.db.rollback()
		_log_error("Solrise intake: check_invoice_deadlines")
		return summary


def _run_deadline_check(summary):
	"""Body of the deadline job, run under the Redis lock."""
	for doctype in (INVOICE_DOCTYPE, ISSUE):
		if not frappe.db.exists("DocType", doctype):
			frappe.logger().warning("invoice_intake.deadlines: %s is missing", doctype)
			return summary

	meta = frappe.get_meta(INVOICE_DOCTYPE)
	for fieldname in ("due_date", "deadline_flagged", "deadline_issue"):
		if not meta.has_field(fieldname):
			frappe.logger().warning(
				"invoice_intake.deadlines: Vendor Invoice has no %s field", fieldname
			)
			return summary

	days = cint(_setting("invoice_deadline_days", DEFAULT_DAYS))
	if days <= 0:
		days = DEFAULT_DAYS
	threshold = add_days(nowdate(), days)
	assignee = (
		_setting("invoice_deadline_assignee", DEFAULT_ASSIGNEE) or DEFAULT_ASSIGNEE
	).strip()

	rows = frappe.get_all(
		INVOICE_DOCTYPE,
		filters={"due_date": ["<=", threshold], "deadline_flagged": 0},
		fields=[
			"name",
			"vendor_type",
			"vendor",
			"store",
			"invoice_date",
			"due_date",
			"amount",
			"deadline_issue",
		],
		order_by="due_date asc",
		limit_page_length=MAX_INVOICES_PER_RUN,
	)

	for row in rows:
		if not row.get("due_date"):
			continue
		summary["checked"] += 1
		try:
			subject = _issue_subject(row)
			existing = _existing_issue_for(row, subject)
			if existing:
				frappe.db.set_value(
					INVOICE_DOCTYPE,
					row["name"],
					{"deadline_flagged": 1, "deadline_issue": existing},
					update_modified=False,
				)
				frappe.db.commit()
				summary["skipped"] += 1
				continue
			issue = _create_issue(row, assignee, subject)
			frappe.db.set_value(
				INVOICE_DOCTYPE,
				row["name"],
				{"deadline_flagged": 1, "deadline_issue": issue.name},
				update_modified=False,
			)
			frappe.db.commit()
			summary["issues"] += 1
		except Exception:
			summary["errors"] += 1
			frappe.db.rollback()
			_log_error(
				"Solrise deadlines: invoice {0}".format(row.get("name"))
			)
	frappe.logger().info("invoice_intake.check_invoice_deadlines: %s", summary)
	return summary
