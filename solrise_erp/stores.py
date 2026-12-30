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

#: One-line address mirror of the store's linked Address. It exists so a store
#: picker can search and display the address: Frappe link search only searches
#: the linked DocType's `search_fields` (and shows them as the option's
#: description), and the Address is a separate record keyed by name.
ADDRESS_FIELD = "store_address"
SEARCH_FIELDS = "store_code,store_address"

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
	{"type": "Link", "label": "Store License", "link_to": "Store License", "link_type": "DocType"},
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


def format_address(address):
	"""One-line address from an Address doc/dict: street, city, STATE ZIP."""
	if not address:
		return ""
	parts = []
	for line in (address.get("address_line1"), address.get("address_line2")):
		line = (line or "").strip()
		if line:
			parts.append(line)
	city = (address.get("city") or "").strip()
	state = (address.get("state") or "").strip()
	pincode = (address.get("pincode") or "").strip()
	tail = " ".join(part for part in (state, pincode) if part)
	if city and tail:
		parts.append("{0}, {1}".format(city, tail))
	elif city:
		parts.append(city)
	elif tail:
		parts.append(tail)
	return ", ".join(parts)


def ensure_store_address_field():
	"""Create the `Customer.store_address` Custom Field; return its name."""
	try:
		if not frappe.db.exists("DocType", CUSTOMER_DOCTYPE):
			return None
		name = "{0}-{1}".format(CUSTOMER_DOCTYPE, ADDRESS_FIELD)
		if frappe.db.exists("Custom Field", name):
			return name
		doc = frappe.new_doc("Custom Field")
		doc.dt = CUSTOMER_DOCTYPE
		doc.fieldname = ADDRESS_FIELD
		doc.label = "Store Address"
		doc.fieldtype = "Data"
		doc.insert_after = "store_code"
		doc.read_only = 1
		doc.description = (
			"One-line address from the store's linked Address, kept in sync on "
			"migrate so store pickers can search by address."
		)
		doc.insert(ignore_permissions=True)
		frappe.db.commit()
		frappe.clear_cache(doctype=CUSTOMER_DOCTYPE)
		return name
	except Exception:
		_log_error("Solrise stores: ensure_store_address_field")
		return None


def _address_for(customer):
	"""The Address record for a store: primary_address first, else a linked one."""
	try:
		primary = frappe.db.get_value(
			CUSTOMER_DOCTYPE, customer, "primary_address"
		) if frappe.get_meta(CUSTOMER_DOCTYPE).has_field("primary_address") else None
	except Exception:
		primary = None
	fields = ["name", "address_line1", "address_line2", "city", "state", "pincode"]
	if primary and frappe.db.exists("Address", primary):
		return frappe.db.get_value("Address", primary, fields, as_dict=True)
	try:
		links = frappe.get_all(
			"Dynamic Link",
			filters={
				"parenttype": "Address",
				"link_doctype": CUSTOMER_DOCTYPE,
				"link_name": customer,
			},
			fields=["parent"],
			limit_page_length=1,
		)
		if not links:
			return None
		return frappe.db.get_value("Address", links[0].parent, fields, as_dict=True)
	except Exception:
		_log_error("Solrise stores: _address_for {0}".format(customer))
		return None


def sync_store_addresses():
	"""Refresh `Customer.store_address` from each store's linked Address."""
	try:
		if not frappe.get_meta(CUSTOMER_DOCTYPE).has_field(ADDRESS_FIELD):
			return 0
	except Exception:
		return 0
	updated = 0
	try:
		for row in frappe.get_all(
			CUSTOMER_DOCTYPE,
			fields=["name", ADDRESS_FIELD],
			limit_page_length=0,
		):
			line = format_address(_address_for(row["name"]))
			if line and row.get(ADDRESS_FIELD) != line:
				frappe.db.set_value(
					CUSTOMER_DOCTYPE, row["name"], ADDRESS_FIELD, line,
					update_modified=False,
				)
				updated += 1
		if updated:
			frappe.db.commit()
		return updated
	except Exception:
		_log_error("Solrise stores: sync_store_addresses")
		return updated


def ensure_customer_search_fields():
	"""Make Customer link pickers search by store code and address.

	`search_fields` is a DocType property, so it is overridden through a
	DocType-level Property Setter (upgrade-safe) rather than edited in place.
	"""
	try:
		if not frappe.db.exists("DocType", CUSTOMER_DOCTYPE):
			return None
		if not frappe.get_meta(CUSTOMER_DOCTYPE).has_field(ADDRESS_FIELD):
			return None
		existing = frappe.db.get_value(
			"Property Setter",
			{
				"doc_type": CUSTOMER_DOCTYPE,
				"doctype_or_field": "DocType",
				"property": "search_fields",
			},
			"name",
		)
		if existing:
			doc = frappe.get_doc("Property Setter", existing)
			if doc.value == SEARCH_FIELDS:
				return SEARCH_FIELDS
			doc.value = SEARCH_FIELDS
			doc.save(ignore_permissions=True)
		else:
			doc = frappe.new_doc("Property Setter")
			doc.doctype_or_field = "DocType"
			doc.doc_type = CUSTOMER_DOCTYPE
			doc.property = "search_fields"
			doc.property_type = "Data"
			doc.value = SEARCH_FIELDS
			doc.insert(ignore_permissions=True)
		frappe.db.commit()
		frappe.clear_cache(doctype=CUSTOMER_DOCTYPE)
		return SEARCH_FIELDS
	except Exception:
		_log_error("Solrise stores: ensure_customer_search_fields")
		return None


def ensure_all():
	"""Apply everything this module owns; return a summary dict. Never raises."""
	summary = {"workspace": None, "address_field": None, "addresses": 0, "search_fields": None}
	try:
		summary["workspace"] = ensure_stores_workspace()
	except Exception:
		_log_error("Solrise stores: ensure_all workspace")
	try:
		summary["address_field"] = ensure_store_address_field()
		summary["addresses"] = sync_store_addresses()
		summary["search_fields"] = ensure_customer_search_fields()
	except Exception:
		_log_error("Solrise stores: ensure_all address search")
	return summary
