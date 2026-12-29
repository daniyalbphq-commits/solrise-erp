# Copyright (c) 2026, Solrise and contributors

"""The `Stores` workspace: the store list as its own sidebar entry (docs/18).

A store **is** a `Customer` (docs/18), relabelled `Stores` by
`branding.ensure_doctype_labels()`. The `Solrise Vendors` workspace already carries
a Stores shortcut and link, but the operator wants to reach the store list from the
sidebar directly - beside `Solrise Vendors`, not inside it.

This module owns that workspace and nothing else. Every function is idempotent.
"""

import json

import frappe

WORKSPACE = "Stores"
MODULE = "Solrise ERP"
CUSTOMER_DOCTYPE = "Customer"

#: Same audience as the `Solrise Vendors` workspace, so the two sit together in
#: the sidebar for the people who work the vendor and store masters.
WORKSPACE_ROLES = ("Solrise Admin", "Solrise Super Admin", "Accounts Manager")

SHORTCUTS = (
	{"type": "DocType", "label": "Stores", "link_to": CUSTOMER_DOCTYPE, "doc_view": "List", "color": "Orange"},
	{"type": "DocType", "label": "Contacts", "link_to": "Contact", "doc_view": "List", "color": "Blue"},
	{"type": "DocType", "label": "Addresses", "link_to": "Address", "doc_view": "List", "color": "Green"},
)

LINKS = (
	{"type": "Card Break", "label": "Stores"},
	{"type": "Link", "label": "Stores", "link_to": CUSTOMER_DOCTYPE, "link_type": "DocType"},
	{"type": "Card Break", "label": "People"},
	{"type": "Link", "label": "Contact", "link_to": "Contact", "link_type": "DocType"},
	{"type": "Card Break", "label": "Locations"},
	{"type": "Link", "label": "Address", "link_to": "Address", "link_type": "DocType"},
)


def _log_error(title):
	"""Write to Error Log without letting the reporting itself raise."""
	try:
		frappe.log_error(title=title, message=frappe.get_traceback())
	except Exception:
		pass


def _content():
	"""The workspace layout, in the block format the Desk renders."""
	blocks = []

	def add(kind, data):
		blocks.append({"id": frappe.generate_hash(length=10), "type": kind, "data": data})

	add("header", {"text": '<span class="h4"><b>Stores</b></span>', "col": 12})
	for shortcut in SHORTCUTS:
		add("shortcut", {"shortcut_name": shortcut["label"], "col": 4})
	add("spacer", {"col": 12})
	add("header", {"text": '<span class="h4"><b>Documents</b></span>', "col": 12})
	for link in LINKS:
		if link["type"] == "Card Break":
			add("card", {"card_name": link["label"], "col": 4})
	return json.dumps(blocks)


def ensure_stores_workspace():
	"""Create or refresh the `Stores` workspace; return its name."""
	try:
		if not frappe.db.exists("DocType", "Workspace"):
			return None
		if not frappe.db.exists("Module Def", MODULE):
			return None
		if not frappe.db.exists("DocType", CUSTOMER_DOCTYPE):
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
		doc.icon = "retail"
		doc.indicator_color = "orange"
		# Right after `Solrise Vendors` (sequence_id 2.0) in the sidebar.
		doc.sequence_id = 3.0

		doc.set("shortcuts", [])
		for shortcut in SHORTCUTS:
			# A shortcut to a DocType that does not exist yet would break the
			# workspace; skip it until it is available.
			if shortcut.get("link_to") and shortcut.get("type") == "DocType" \
					and not frappe.db.exists("DocType", shortcut["link_to"]):
				continue
			doc.append("shortcuts", dict(shortcut))

		doc.set("links", [])
		for link in LINKS:
			doc.append("links", dict(link))

		doc.set("roles", [])
		for role in WORKSPACE_ROLES:
			if frappe.db.exists("Role", role):
				doc.append("roles", {"role": role})

		doc.content = _content()

		if doc.get("__islocal"):
			doc.insert(ignore_permissions=True)
		else:
			doc.save(ignore_permissions=True)
		frappe.db.commit()
		frappe.logger().info("stores: workspace %s ready", WORKSPACE)
		return doc.name
	except Exception:
		_log_error("Solrise stores: ensure_stores_workspace")
		return None


def ensure_all():
	"""Apply everything this module owns; return a summary dict. Never raises."""
	summary = {"workspace": None}
	try:
		summary["workspace"] = ensure_stores_workspace()
	except Exception:
		_log_error("Solrise stores: ensure_all workspace")
	return summary
