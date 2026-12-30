"""Unit tests for the pure license-text parser (docs/24)."""
import unittest

from solrise_erp import licensing_parse as lp

SALES_TAX_TEXT = """
STATE OF UTAH
DEPARTMENT OF THE TREASURY
SALES TAX LICENSE
License Number: 12345678-001-STC
Effective Date: 01/01/2026
Expiration Date: 12/31/2026
Solrise 25
108 E State St, Lehi, UT 84043
"""

PAYROLL_TEXT = """
State of North Dakota
Office of State Tax Commissioner
Withholding and Payroll Tax Permit
Permit No. WH-998877
Issued: March 5, 2025
Valid Through: March 31, 2027
"""

LIQUOR_TEXT = """
City of Billings
Liquor License
License #: BL-2026-44
Issue Date: 2026-01-15
Expires on: 2027-01-14
"""


class TestLicenseParser(unittest.TestCase):
	def test_sales_tax_license(self):
		parsed = lp.parse_license(SALES_TAX_TEXT)
		self.assertEqual(parsed["license_type"], "Sales Tax")
		self.assertEqual(parsed["license_number"], "12345678-001-STC")
		self.assertEqual(parsed["issue_date"], "2026-01-01")
		self.assertEqual(parsed["expiry_date"], "2026-12-31")
		self.assertEqual(parsed["state"], "UT")
		self.assertIn("TREASURY", parsed["issuing_authority"])

	def test_payroll_permit(self):
		parsed = lp.parse_license(PAYROLL_TEXT)
		self.assertEqual(parsed["license_type"], "Payroll Tax")
		self.assertEqual(parsed["license_number"], "WH-998877")
		self.assertEqual(parsed["issue_date"], "2025-03-05")
		self.assertEqual(parsed["expiry_date"], "2027-03-31")
		self.assertEqual(parsed["state"], "ND")

	def test_liquor_permit(self):
		parsed = lp.parse_license(LIQUOR_TEXT)
		self.assertEqual(parsed["license_type"], "Liquor License")
		self.assertEqual(parsed["license_number"], "BL-2026-44")
		self.assertEqual(parsed["issue_date"], "2026-01-15")
		self.assertEqual(parsed["expiry_date"], "2027-01-14")

	def test_unknown_type_is_other(self):
		self.assertEqual(lp.parse_license_type("Certificate of occupancy"), "Other")

	def test_no_number_returns_none(self):
		self.assertIsNone(lp.parse_license_number("License Type: Sales Tax"))


if __name__ == "__main__":
	unittest.main()
