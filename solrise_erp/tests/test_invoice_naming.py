# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Unit tests for the Vendor Invoice naming standard (docs/20 section 8).

Pure helpers - no Frappe import, so they run anywhere:

    cd apps/solrise_erp && python3 -m unittest solrise_erp.tests.test_invoice_naming
"""

import unittest

from solrise_erp.solrise_erp.doctype.vendor_invoice.naming import (
	build_name,
	date_part,
	invoice_base,
	slugify,
	store_part,
	vendor_part,
)


class TestInvoiceNaming(unittest.TestCase):
	def test_store_part_extracts_solrise_number(self):
		self.assertEqual(store_part("Solrise 55"), "store-55")
		self.assertEqual(store_part("Solrise 39"), "store-39")

	def test_store_part_falls_back_to_slug(self):
		self.assertEqual(store_part("Saqib"), "store-saqib")
		self.assertEqual(store_part("Solrise"), "store-solrise")
		self.assertEqual(store_part(None), "store-unknown")

	def test_vendor_part_slugifies(self):
		self.assertEqual(vendor_part("Tour Ice"), "tour-ice")
		self.assertEqual(
			vendor_part("American Welding & Gas, Inc."),
			"american-welding-gas-inc",
		)
		self.assertEqual(vendor_part("City Of Bismarck"), "city-of-bismarck")

	def test_date_part(self):
		self.assertEqual(date_part("2026-12-22"), "2026-12-22")
		self.assertEqual(date_part(None, today="2026-12-22"), "2026-12-22")

	def test_full_name_has_readable_parts_and_ms_suffix(self):
		base = invoice_base("Solrise 55", "Tour Ice", "2026-12-22")
		self.assertEqual(base, "store-55-tour-ice-2026-12-22")
		self.assertEqual(
			build_name(base, 1766411600123),
			"store-55-tour-ice-2026-12-22-1766411600123",
		)

	def test_long_names_stay_within_document_name_limit(self):
		store = "Solrise " + "a" * 200
		vendor = "Vendor " + "b" * 200
		name = build_name(invoice_base(store, vendor, "2026-12-22"), 9999999999999)
		self.assertLessEqual(len(name), 140)

	def test_slugs_never_empty(self):
		self.assertEqual(slugify("***"), "unknown")
		self.assertEqual(slugify(None), "unknown")


if __name__ == "__main__":
	unittest.main()
