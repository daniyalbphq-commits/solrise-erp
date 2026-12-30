# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import add_days, getdate, nowdate

EXPIRING_DAYS = 30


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


class StoreLicense(Document):
	def autoname(self):
		self.name = make_autoname("LIC-.YYYY.-.#####")

	def validate(self):
		self.set_store_address()
		self.status = license_status(self.expiry_date)
		self.validate_unique()

	def set_store_address(self):
		if not self.store:
			return
		try:
			if frappe.get_meta("Customer").has_field("store_address"):
				self.store_address = frappe.db.get_value("Customer", self.store, "store_address")
		except Exception:
			pass

	def validate_unique(self):
		"""Refuse a second license for the same store/type/number or dates."""
		from solrise_erp.licensing import find_duplicate

		existing = find_duplicate(
			self.store,
			self.license_type,
			license_number=self.license_number,
			state=self.state,
			expiry_date=self.expiry_date,
			issue_date=self.issue_date,
			exclude=self.name if not self.is_new() else None,
		)
		if existing:
			frappe.throw(
				_("A license with these details already exists for {0}: {1}").format(
					frappe.bold(self.store), frappe.bold(existing)
				),
				title=_("Duplicate license"),
			)
