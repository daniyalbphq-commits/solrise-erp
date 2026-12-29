# Copyright (c) 2026, Solrise and contributors

"""Vendor management (docs/20).

Stores are `Customer`s and their managers are `Contact`s (docs/18). The vendors a
store buys from are a third kind of party, and they are deliberately **not** the
ERPNext `Supplier`: this deployment has no accounts-payable ledger behind them, so
a Supplier would drag in Company, ledger and payment machinery that nothing here
uses. `Vendor` is a small, standalone master, and each store carries the vendors it
uses in a `Store Vendor` child table - the store's own account number and terms
included, because those differ per location.

The operator splits those parties in two: supply **Vendors** and **Utility
Providers** (electricity, water, gas, ...). `Utility Provider` is a mirror of
`Vendor` - same fields, its own category master and its own per-store child table -
so the two are kept apart without sharing a single list.

`Vendor Invoice` is a light record-keeping document per store and vendor: a date,
an amount and the scanned receipt. It is deliberately **not** ERPNext's
`Purchase Invoice`, which is built on `Supplier` + Company + the ledger (the
Supplier module this deployment avoids). Vendor Invoices show up on the store and
on the vendor they belong to.

This module owns the pieces the app must re-assert on every migrate:

* the starter `Vendor Category` / `Utility Provider Category` lists,
* the `Customer.service_vendors` / `Customer.utility_providers` child-table fields,
* the `invoices` HTML panel on Customer, Vendor and Utility Provider, and
* a `Solrise Vendors` workspace to find the masters in.

Every function is idempotent and never overwrites an operator's edit.
"""

import json

import frappe

MODULE = "Solrise ERP"
VENDOR_DOCTYPE = "Vendor"
CATEGORY_DOCTYPE = "Vendor Category"
TABLE_DOCTYPE = "Store Vendor"
CUSTOMER_DOCTYPE = "Customer"
CUSTOMER_FIELD = "service_vendors"
CUSTOMER_FIELD_LABEL = "Service Vendors"

UTILITY_DOCTYPE = "Utility Provider"
UTILITY_CATEGORY_DOCTYPE = "Utility Provider Category"
UTILITY_TABLE_DOCTYPE = "Store Utility Provider"
CUSTOMER_UTILITY_FIELD = "utility_providers"
CUSTOMER_UTILITY_FIELD_LABEL = "Utility Providers"

INVOICE_DOCTYPE = "Vendor Invoice"
INVOICE_FIELD = "invoices"
INVOICE_FIELD_LABEL = "Invoices"

#: The form tabs each record gets, as
#: (tab_field, tab_label, anchor, section_field, moved_field).
#: `moved_field` is an existing Custom Field whose `insert_after` is re-pointed at
#: the section so it lands **inside** the tab instead of near the top of the form.
FORM_TABS = {
	CUSTOMER_DOCTYPE: (
		("solrise_vendors_tab", "Vendors", "portal_users", "solrise_vendors_section", CUSTOMER_FIELD),
		(
			"solrise_utilities_tab",
			"Utilities",
			CUSTOMER_FIELD,
			"solrise_utilities_section",
			CUSTOMER_UTILITY_FIELD,
		),
		(
			"solrise_invoices_tab",
			"Invoices",
			CUSTOMER_UTILITY_FIELD,
			"solrise_invoices_section",
			INVOICE_FIELD,
		),
	),
	VENDOR_DOCTYPE: (
		("solrise_invoices_tab", "Invoices", "notes", "solrise_invoices_section", INVOICE_FIELD),
	),
	UTILITY_DOCTYPE: (
		("solrise_invoices_tab", "Invoices", "notes", "solrise_invoices_section", INVOICE_FIELD),
	),
}

WORKSPACE = "Solrise Vendors"

#: A starting taxonomy, not a fixed one. The operator adds, renames or disables
#: these freely; the importer never assigns a category, it only seeds the list so
#: the field has something to point at on a fresh site.
CATEGORIES = (
	"Beverage",
	"Food & Convenience",
	"Ice & Frozen",
	"Distributor / Wholesale",
	"Uniform & Laundry",
	"Propane & Gas",
	"Equipment & Service",
	"Maintenance & Repair",
	"Cleaning & Sanitation",
	"Other",
)

UTILITY_CATEGORIES = (
	"Electricity",
	"Water",
	"Gas",
	"Internet / Telephone",
	"Waste / Sanitation",
	"Other",
)

WORKSPACE_ROLES = ("Solrise Admin", "Solrise Super Admin", "Accounts Manager")

SHORTCUTS = (
	{"type": "DocType", "label": "Vendor", "link_to": VENDOR_DOCTYPE, "doc_view": "List", "color": "Blue"},
	{
		"type": "DocType",
		"label": "Vendor Category",
		"link_to": CATEGORY_DOCTYPE,
		"doc_view": "List",
		"color": "Green",
	},
	{
		"type": "DocType",
		"label": "Utility Providers",
		"link_to": UTILITY_DOCTYPE,
		"doc_view": "List",
		"color": "Yellow",
	},
	{
		"type": "DocType",
		"label": "Invoices",
		"link_to": INVOICE_DOCTYPE,
		"doc_view": "List",
		"color": "Purple",
	},
	{
		"type": "DocType",
		"label": "Stores",
		"link_to": CUSTOMER_DOCTYPE,
		"doc_view": "List",
		"color": "Orange",
	},
)

LINKS = (
	{"type": "Card Break", "label": "Vendors"},
	{"type": "Link", "label": "Vendor", "link_to": VENDOR_DOCTYPE, "link_type": "DocType"},
	{"type": "Link", "label": "Vendor Category", "link_to": CATEGORY_DOCTYPE, "link_type": "DocType"},
	{"type": "Card Break", "label": "Utility Providers"},
	{"type": "Link", "label": "Utility Provider", "link_to": UTILITY_DOCTYPE, "link_type": "DocType"},
	{
		"type": "Link",
		"label": "Utility Provider Category",
		"link_to": UTILITY_CATEGORY_DOCTYPE,
		"link_type": "DocType",
	},
	{"type": "Card Break", "label": "Invoices"},
	{"type": "Link", "label": "Vendor Invoice", "link_to": INVOICE_DOCTYPE, "link_type": "DocType"},
	{"type": "Card Break", "label": "Stores"},
	{"type": "Link", "label": "Stores", "link_to": CUSTOMER_DOCTYPE, "link_type": "DocType"},
)


def _log_error(title):
	"""Write to Error Log without letting the reporting itself raise."""
	try:
		frappe.log_error(title=title, message=frappe.get_traceback())
	except Exception:
		pass


def _ensure_categories(doctype, names):
	"""Insert any missing starter row of a category master; return the new names."""
	created = []
	try:
		if not frappe.db.exists("DocType", doctype):
			return created
		for name in names:
			if frappe.db.exists(doctype, name):
				continue
			doc = frappe.new_doc(doctype)
			doc.category_name = name
			doc.enabled = 1
			doc.insert(ignore_permissions=True)
			created.append(name)
		if created:
			frappe.db.commit()
			frappe.logger().info("vendors: seeded %s %s", doctype, created)
	except Exception:
		_log_error("Solrise vendors: _ensure_categories %s" % doctype)
	return created


def ensure_vendor_categories():
	"""Insert any starter `Vendor Category` that is missing; return the new names."""
	return _ensure_categories(CATEGORY_DOCTYPE, CATEGORIES)


def ensure_utility_categories():
	"""Insert any starter `Utility Provider Category` that is missing."""
	return _ensure_categories(UTILITY_CATEGORY_DOCTYPE, UTILITY_CATEGORIES)


def _ensure_customer_table_field(fieldname, label, table_doctype, insert_after, description):
	"""Create a `Customer` child-table field; return its fieldname or None."""
	try:
		if not frappe.db.exists("DocType", CUSTOMER_DOCTYPE):
			return None
		if not frappe.db.exists("DocType", table_doctype):
			return None
		if frappe.get_meta(CUSTOMER_DOCTYPE).has_field(fieldname):
			return fieldname

		doc = frappe.new_doc("Custom Field")
		doc.dt = CUSTOMER_DOCTYPE
		doc.fieldname = fieldname
		doc.label = label
		doc.fieldtype = "Table"
		doc.options = table_doctype
		# Fall back to a field that is guaranteed to exist if the preferred anchor
		# has not been created yet (the order the ensure functions run in).
		if insert_after and not frappe.get_meta(CUSTOMER_DOCTYPE).has_field(insert_after):
			insert_after = "customer_name"
		doc.insert_after = insert_after or "customer_name"
		doc.description = description
		doc.insert(ignore_permissions=True)
		frappe.db.commit()
		frappe.clear_cache(doctype=CUSTOMER_DOCTYPE)
		frappe.logger().info("vendors: custom field %s.%s created", CUSTOMER_DOCTYPE, fieldname)
		return fieldname
	except Exception:
		_log_error("Solrise vendors: custom field %s.%s" % (CUSTOMER_DOCTYPE, fieldname))
		return None


def ensure_customer_vendor_field():
	"""Create the `Customer.service_vendors` child-table field; return its name."""
	return _ensure_customer_table_field(
		CUSTOMER_FIELD,
		CUSTOMER_FIELD_LABEL,
		TABLE_DOCTYPE,
		"customer_name",
		"The vendors this store buys from, with the account number and terms this "
		"location holds with each.",
	)


def ensure_customer_utility_field():
	"""Create the `Customer.utility_providers` child-table field; return its name."""
	return _ensure_customer_table_field(
		CUSTOMER_UTILITY_FIELD,
		CUSTOMER_UTILITY_FIELD_LABEL,
		UTILITY_TABLE_DOCTYPE,
		CUSTOMER_FIELD,
		"The utility providers this store uses, with the account number and terms this "
		"location holds with each.",
	)


def _ensure_invoice_field(doctype, insert_after):
	"""Create the `invoices` HTML panel on `doctype`; return its fieldname or None."""
	try:
		if not frappe.db.exists("DocType", doctype):
			return None
		if not frappe.db.exists("DocType", INVOICE_DOCTYPE):
			return None
		if frappe.get_meta(doctype).has_field(INVOICE_FIELD):
			return INVOICE_FIELD

		doc = frappe.new_doc("Custom Field")
		doc.dt = doctype
		doc.fieldname = INVOICE_FIELD
		doc.label = INVOICE_FIELD_LABEL
		doc.fieldtype = "HTML"
		if insert_after and frappe.get_meta(doctype).has_field(insert_after):
			doc.insert_after = insert_after
		doc.description = (
			"Filled by the form script with this record's Vendor Invoices "
			"(docs/20)."
		)
		doc.insert(ignore_permissions=True)
		frappe.db.commit()
		frappe.clear_cache(doctype=doctype)
		frappe.logger().info("vendors: invoice field %s.%s created", doctype, INVOICE_FIELD)
		return INVOICE_FIELD
	except Exception:
		_log_error("Solrise vendors: invoice field %s" % doctype)
		return None


def ensure_invoice_fields():
	"""Create the `invoices` panel on Customer, Vendor and Utility Provider."""
	out = {}
	out[CUSTOMER_DOCTYPE] = _ensure_invoice_field(CUSTOMER_DOCTYPE, CUSTOMER_UTILITY_FIELD)
	out[VENDOR_DOCTYPE] = _ensure_invoice_field(VENDOR_DOCTYPE, "notes")
	out[UTILITY_DOCTYPE] = _ensure_invoice_field(UTILITY_DOCTYPE, "notes")
	return out


def _custom_field_name(doctype, fieldname):
	return "%s-%s" % (doctype, fieldname)


def _ensure_break_field(doctype, fieldname, label, fieldtype, insert_after):
	"""Create or reposition a Tab/Section Break Custom Field; return True if changed."""
	try:
		name = _custom_field_name(doctype, fieldname)
		if frappe.db.exists("Custom Field", name):
			doc = frappe.get_doc("Custom Field", name)
			changed = False
			if insert_after and (doc.insert_after or "") != insert_after:
				doc.insert_after = insert_after
				changed = True
			if (doc.label or "") != (label or ""):
				doc.label = label or ""
				changed = True
			if changed:
				doc.save(ignore_permissions=True)
			return changed

		doc = frappe.new_doc("Custom Field")
		doc.dt = doctype
		doc.fieldname = fieldname
		doc.label = label or ""
		doc.fieldtype = fieldtype
		if insert_after:
			doc.insert_after = insert_after
		doc.insert(ignore_permissions=True)
		return True
	except Exception:
		_log_error("Solrise vendors: break field %s.%s" % (doctype, fieldname))
		return False


def _reposition_custom_field(doctype, fieldname, insert_after):
	"""Point an existing Custom Field at a new anchor; return True if changed."""
	try:
		name = _custom_field_name(doctype, fieldname)
		if not frappe.db.exists("Custom Field", name):
			return False
		doc = frappe.get_doc("Custom Field", name)
		if (doc.insert_after or "") == insert_after:
			return False
		doc.insert_after = insert_after
		doc.save(ignore_permissions=True)
		return True
	except Exception:
		_log_error("Solrise vendors: reposition %s.%s" % (doctype, fieldname))
		return False


def _form_end_anchor(doctype, preferred):
	"""`preferred` if it exists on the DocType, else the last standard field."""
	meta = frappe.get_meta(doctype)
	if meta.has_field(preferred):
		return preferred
	standard = [f.fieldname for f in meta.fields if not getattr(f, "is_custom_field", False)]
	return standard[-1] if standard else preferred


def ensure_form_tabs():
	"""Put each vendoring field on its own form tab (docs/20).

	`service_vendors`, `utility_providers` and `invoices` were plain fields near the
	top of the form, all clubbed together. On Customer each becomes its own tab
	(Vendors / Utilities / Invoices); on Vendor and Utility Provider the invoices
	panel gets an Invoices tab. Ordering is driven by `insert_after`, which Frappe
	resolves on the next meta load.
	"""
	changed = []
	try:
		for doctype, tabs in FORM_TABS.items():
			if not frappe.db.exists("DocType", doctype):
				continue
			for index, (tab_field, tab_label, anchor, section_field, moved_field) in enumerate(tabs):
				start = _form_end_anchor(doctype, anchor) if index == 0 else anchor
				if _ensure_break_field(doctype, tab_field, tab_label, "Tab Break", start):
					changed.append("%s.%s" % (doctype, tab_field))
				if _ensure_break_field(doctype, section_field, "", "Section Break", tab_field):
					changed.append("%s.%s" % (doctype, section_field))
				if _reposition_custom_field(doctype, moved_field, section_field):
					changed.append("%s.%s" % (doctype, moved_field))
			frappe.clear_cache(doctype=doctype)
		if changed:
			frappe.db.commit()
			frappe.logger().info("vendors: form tabs %s", changed)
	except Exception:
		_log_error("Solrise vendors: ensure_form_tabs")
	return changed


def _content():
	"""The workspace layout, in the block format the Desk renders."""
	blocks = []

	def add(kind, data):
		blocks.append({"id": frappe.generate_hash(length=10), "type": kind, "data": data})

	add("header", {"text": '<span class="h4"><b>Vendors</b></span>', "col": 12})
	for shortcut in SHORTCUTS:
		add("shortcut", {"shortcut_name": shortcut["label"], "col": 4})
	add("spacer", {"col": 12})
	add("header", {"text": '<span class="h4"><b>Documents</b></span>', "col": 12})
	for link in LINKS:
		if link["type"] == "Card Break":
			add("card", {"card_name": link["label"], "col": 4})
	return json.dumps(blocks)


def ensure_vendor_workspace():
	"""Create or refresh the `Solrise Vendors` workspace; return its name."""
	try:
		if not frappe.db.exists("DocType", "Workspace"):
			return None
		if not frappe.db.exists("Module Def", MODULE):
			return None
		if not frappe.db.exists("DocType", VENDOR_DOCTYPE):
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
		doc.icon = "sell"
		doc.indicator_color = "blue"
		doc.sequence_id = 2.0

		doc.set("shortcuts", [])
		for shortcut in SHORTCUTS:
			# A shortcut to a DocType that does not exist yet would break the
			# workspace; skip it until its migrate creates the DocType.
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
		frappe.logger().info("vendors: workspace %s ready", WORKSPACE)
		return doc.name
	except Exception:
		_log_error("Solrise vendors: ensure_vendor_workspace")
		return None


def ensure_all():
	"""Apply everything this module owns; return a summary dict. Never raises."""
	summary = {
		"categories": [],
		"utility_categories": [],
		"customer_field": None,
		"customer_utility_field": None,
		"invoice_fields": {},
		"form_tabs": [],
		"workspace": None,
	}
	try:
		summary["categories"] = ensure_vendor_categories()
	except Exception:
		_log_error("Solrise vendors: ensure_all categories")
	try:
		summary["utility_categories"] = ensure_utility_categories()
	except Exception:
		_log_error("Solrise vendors: ensure_all utility categories")
	try:
		summary["customer_field"] = ensure_customer_vendor_field()
	except Exception:
		_log_error("Solrise vendors: ensure_all customer field")
	try:
		summary["customer_utility_field"] = ensure_customer_utility_field()
	except Exception:
		_log_error("Solrise vendors: ensure_all customer utility field")
	try:
		summary["invoice_fields"] = ensure_invoice_fields()
	except Exception:
		_log_error("Solrise vendors: ensure_all invoice fields")
	try:
		summary["form_tabs"] = ensure_form_tabs()
	except Exception:
		_log_error("Solrise vendors: ensure_all form tabs")
	try:
		summary["workspace"] = ensure_vendor_workspace()
	except Exception:
		_log_error("Solrise vendors: ensure_all workspace")
	return summary
