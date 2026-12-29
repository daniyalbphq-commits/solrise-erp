# Copyright (c) 2026, Solrise and contributors

"""Row-level permission rule for the HR desk (docs/11-rbac.md, docs/17).

`HR Manager` holds a broad `Issue` role permission so it can work the HR desk's
customer portal reports, and this hook narrows that to HR-department tickets
(plus anything the manager owns or is assigned). `Support Manager`, `Solrise
Admin`, `Solrise Super Admin` and `System Manager` are unrestricted.

`has_permission` can only deny: the role matrix is what grants access at all,
and returning `None` means "no opinion".
"""

import json

import frappe

ISSUE = "Issue"
DEPARTMENT_FIELD = "solrise_department"
HR_DEPARTMENT = "HR"
HR_MANAGER = "HR Manager"

# Roles that see every Issue row; never narrowed by the HR row rule.
ISSUE_UNRESTRICTED_ROLES = (
	"System Manager",
	"Support Manager",
	"Solrise Admin",
	"Solrise Super Admin",
)

PERMISSION_TYPES = (
	"read", "write", "create", "delete", "submit", "cancel", "amend",
	"report", "export", "import", "share", "print", "email",
)


def _log_error(title):
	"""Write to Error Log without letting the reporting itself raise."""
	try:
		frappe.log_error(title=title, message=frappe.get_traceback())
	except Exception:
		pass


def _roles(user):
	try:
		return set(frappe.get_roles(user))
	except Exception:
		_log_error("Solrise permissions: get_roles")
		return set()


def _is_admin(user):
	return (user or "").lower() == "administrator"


def _doc_value(doc, fieldname):
	try:
		if hasattr(doc, "get"):
			return doc.get(fieldname)
		return getattr(doc, fieldname, None)
	except Exception:
		return None


def _assignees(doc):
	raw = _doc_value(doc, "_assign")
	values = []
	if isinstance(raw, (list, tuple, set)):
		values = [str(value) for value in raw]
	elif isinstance(raw, str) and raw.strip():
		text = raw.strip()
		try:
			parsed = json.loads(text)
			if isinstance(parsed, list):
				values = [str(value) for value in parsed]
		except Exception:
			values = text.replace("[", " ").replace("]", " ").replace('"', " ").replace("'", " ").split(",")
	return {str(value).strip().lower() for value in values if str(value).strip()}


def issue_query_conditions(user=None, doctype=None):
	"""Hook: an HR Manager lists only HR-desk tickets (plus their own/assigned)."""
	try:
		user = user or frappe.session.user
		roles = _roles(user)
		if _is_admin(user) or roles.intersection(ISSUE_UNRESTRICTED_ROLES):
			return None
		if HR_MANAGER not in roles:
			return None
		if not frappe.db.exists("DocType", ISSUE) or not frappe.get_meta(ISSUE).has_field(DEPARTMENT_FIELD):
			return None

		escaped_user = frappe.db.escape(user)
		escaped_pattern = frappe.db.escape("%{0}%".format(user))
		escaped_dept = frappe.db.escape(HR_DEPARTMENT)
		return (
			"(`tab{0}`.`{1}` = {2} or `tab{0}`.`owner` = {3} or `tab{0}`.`_assign` like {4})".format(
				ISSUE, DEPARTMENT_FIELD, escaped_dept, escaped_user, escaped_pattern
			)
		)
	except Exception:
		_log_error("Solrise permissions: issue_query_conditions")
		return None


def issue_has_permission(doc, ptype=None, user=None, debug=False, permission_type=None):
	"""Hook: HR Manager may open HR-desk tickets only; managers see everything."""
	try:
		if user is None and ptype and ptype not in PERMISSION_TYPES:
			user, ptype = ptype, None
		permission_type = permission_type or ptype or "read"
		user = user or frappe.session.user

		if permission_type == "create":
			return True

		roles = _roles(user)
		if _is_admin(user) or roles.intersection(ISSUE_UNRESTRICTED_ROLES):
			return True
		if doc is None:
			return None

		owner = (_doc_value(doc, "owner") or "").lower()
		if owner and owner == user.lower():
			return True
		if user.lower() in _assignees(doc):
			return True

		if HR_MANAGER in roles:
			return (_doc_value(doc, DEPARTMENT_FIELD) or "") == HR_DEPARTMENT

		return None
	except Exception:
		_log_error("Solrise permissions: issue_has_permission")
		return None


permission_query_conditions = {
	"Issue": "solrise_erp.permissions.issue_query_conditions",
}

has_permission = {
	"Issue": "solrise_erp.permissions.issue_has_permission",
}
