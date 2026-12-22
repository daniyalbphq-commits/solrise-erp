# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt

import time

import frappe
from frappe import _
from frappe.model.document import Document

from .naming import build_name, invoice_base

#: Where a store keeps its linked parties, by the invoice's vendor type:
#: the child DocType, the field on that child that holds the party, and the
#: child-table field name on `Customer`.
STORE_LINKS = {
	"Vendor": ("Store Vendor", "vendor", "service_vendors", "Vendors"),
	"Utility Provider": (
		"Store Utility Provider",
		"utility_provider",
		"utility_providers",
		"Utility Providers",
	),
}


class VendorInvoice(Document):
	def autoname(self):
		"""`store-55-tour-ice-2026-12-22-<epoch ms>` (docs/20 section 8).

		The millisecond timestamp makes two invoices for the same store, vendor
		and date distinct; bump it if that exact millisecond is already in use.
		"""
		base = invoice_base(self.store, self.vendor, self.invoice_date)
		stamp = int(time.time() * 1000)
		name = build_name(base, stamp)
		while frappe.db.exists("Vendor Invoice", name):
			stamp += 1
			name = build_name(base, stamp)
		self.name = name

	def validate(self):
		self.validate_vendor_belongs_to_store()

	def validate_vendor_belongs_to_store(self):
		"""The vendor (or utility provider) must be linked to the chosen store.

		Invoices hang off a store's own vendor list (docs/20): a store can only be
		billed by a vendor its Customer record carries in `service_vendors` /
		`utility_providers`. Saving one against a store that has never been linked to
		it would hide the invoice from both sides, so it is refused with a message
		that names what to add.
		"""
		if not (self.vendor_type and self.vendor and self.store):
			return
		spec = STORE_LINKS.get(self.vendor_type)
		if not spec:
			return
		child_doctype, child_field, parentfield, label = spec
		linked = frappe.db.exists(
			child_doctype,
			{
				"parenttype": "Customer",
				"parent": self.store,
				"parentfield": parentfield,
				child_field: self.vendor,
			},
		)
		if not linked:
			frappe.throw(
				_("{0} {1} is not linked to Store {2}. Add it to the store's {3} table first.").format(
					_(self.vendor_type),
					frappe.bold(self.vendor),
					frappe.bold(self.store),
					_(label),
				),
				title=_("Vendor not linked to store"),
			)
