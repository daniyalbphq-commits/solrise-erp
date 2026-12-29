# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Unit tests for the invoice-intake helpers (docs/22).

Pure helpers - no Frappe import, so they run anywhere:

    cd apps/solrise_erp && python3 -m unittest solrise_erp.tests.test_invoice_intake
"""

import email
import hashlib
import unittest
from email.message import EmailMessage

from solrise_erp.invoice_intake import extract, imap_client, matcher


class TestMatcher(unittest.TestCase):
	def test_fold(self):
		self.assertEqual(matcher.fold("SOLRISE 25"), "solrise 25")
		self.assertEqual(matcher.fold("A&I Distributors"), "a and i distributors")

	def test_store_numbers_in(self):
		self.assertEqual(matcher.store_numbers_in("SOLRISE 25"), [25])
		self.assertEqual(matcher.store_numbers_in("Invoice SOLRISE-25.pdf"), [25])
		self.assertEqual(matcher.store_numbers_in("Solrise Store 25"), [25])
		self.assertEqual(matcher.store_numbers_in("Solrise 7 and Solrise 25"), [7, 25])
		self.assertEqual(matcher.store_numbers_in("no store here"), [])

	def test_party_score_exact_and_alias(self):
		self.assertEqual(
			matcher.party_score(
				matcher.fold("Invoice from American Welding & Gas Inc for work"),
				"AMERICAN WELDING & GAS, INC.",
			),
			1.0,
		)
		self.assertEqual(
			matcher.party_score(
				matcher.fold("Bill from Altitude Ice"),
				"Cedar Ice Inc. dba Altitude Ice",
			),
			1.0,
		)
		self.assertEqual(
			matcher.party_score(
				matcher.fold("H&R Septic Services"),
				"H&R Septic Services, LLC",
			),
			1.0,
		)
		self.assertEqual(
			matcher.party_score(
				matcher.fold("City of Bismarck utility bill"),
				"City of Bismarck",
			),
			1.0,
		)

	def test_party_score_rejects_unrelated(self):
		self.assertEqual(
			matcher.party_score(matcher.fold("completely unrelated text"), "Tour Ice"),
			0.0,
		)
		# `ice` alone (from `The Ice Company`) must not match ordinary invoice prose.
		self.assertEqual(
			matcher.party_score(
				matcher.fold("Store close report: ice sales and other items"),
				"The Ice Company",
			),
			0.0,
		)
		self.assertEqual(
			matcher.party_score(matcher.fold("Sunrise Delivery invoice"), "Sunrise"),
			1.0,
		)

	def test_normalize_account(self):
		self.assertEqual(matcher.normalize_account("330 1263975"), "3301263975")
		self.assertEqual(matcher.normalize_account("JW-3646"), "jw3646")

	def test_address_match_score(self):
		address = dict(
			street="585 E State St",
			city="American Fork",
			state="UT",
			pincode="84003",
		)
		self.assertEqual(
			matcher.address_match_score(
				"Remit to: 585 E State St, American Fork, UT 84003", **address
			),
			0.9,
		)
		# A different street number is never this store.
		self.assertEqual(
			matcher.address_match_score(
				"586 E State St, American Fork, UT 84003", **address
			),
			0.0,
		)
		# Same number, different street.
		self.assertEqual(
			matcher.address_match_score(
				"585 W Main St, American Fork, UT 84003", **address
			),
			0.0,
		)


class TestExtract(unittest.TestCase):
	def test_parse_amount(self):
		self.assertEqual(extract.parse_amount("Invoice Total: $1,234.56"), 1234.56)
		self.assertEqual(extract.parse_amount("Amount Due USD 90.00"), 90.0)
		self.assertEqual(
			extract.parse_amount("Subtotal $10.00\nTotal $12.34"), 12.34
		)
		self.assertIsNone(
			extract.parse_amount("Account 1234567890, phone (701) 751-5868")
		)

	def test_parse_invoice_date(self):
		self.assertEqual(
			extract.parse_invoice_date("Invoice Date: 12/22/2026"), "2026-12-22"
		)
		self.assertEqual(
			extract.parse_invoice_date("December 22, 2026"), "2026-12-22"
		)
		self.assertEqual(extract.parse_invoice_date("2026-12-22"), "2026-12-22")
		self.assertIsNone(extract.parse_invoice_date("no date here"))

	def test_parse_due_date(self):
		self.assertEqual(
			extract.parse_due_date("Invoice Date: 12/22/2026\nDue Date: 01/15/2027"),
			"2027-01-15",
		)
		self.assertEqual(
			extract.parse_due_date("Payment Due: January 15, 2027"), "2027-01-15"
		)
		self.assertIsNone(extract.parse_due_date("no due date here"))

	def test_parse_terms_days(self):
		self.assertEqual(extract.parse_terms_days("30 Day EFT"), 30)
		self.assertEqual(extract.parse_terms_days("7 Day EFT"), 7)
		self.assertEqual(extract.parse_terms_days("NET 15"), 15)
		self.assertEqual(extract.parse_terms_days("COD (Cash on Delivery)"), 0)
		self.assertIsNone(extract.parse_terms_days("10th of Next Month EFT"))
		self.assertIsNone(extract.parse_terms_days(""))

	def test_due_date_from_terms(self):
		self.assertEqual(
			extract.due_date_from_terms("2026-12-22", "30 Day EFT"), "2027-01-21"
		)
		self.assertEqual(
			extract.due_date_from_terms("2026-12-22", "Net 15"), "2027-01-06"
		)
		self.assertEqual(
			extract.due_date_from_terms("2026-12-22", "COD"), "2026-12-22"
		)
		self.assertEqual(
			extract.due_date_from_terms("2026-12-22", "10th of Next Month EFT"),
			"2027-01-10",
		)
		self.assertIsNone(extract.due_date_from_terms("2026-12-22", ""))

	def test_parse_fields_includes_due_date(self):
		fields = extract.parse_fields(
			"Invoice Date: 12/22/2026\nDue Date: 01/15/2027\nTotal Due: $50.00"
		)
		self.assertEqual(fields["invoice_date"], "2026-12-22")
		self.assertEqual(fields["due_date"], "2027-01-15")
		self.assertEqual(fields["amount"], 50.0)

	def test_content_file_name_prefixes_hash(self):
		self.assertEqual(
			extract.content_file_name("BLOP25A1.pdf", "abcdef0123456789"),
			"abcdef012345-BLOP25A1.pdf",
		)
		self.assertEqual(
			extract.content_file_name("", "abcdef0123456789"),
			"abcdef012345-attachment",
		)
		self.assertEqual(
			extract.content_file_name("invoice", "abcdef0123456789"),
			"abcdef012345-invoice",
		)

	def test_is_pdf_and_image(self):
		self.assertTrue(extract.is_pdf(b"%PDF-1.4 ...", "scan.pdf"))
		self.assertFalse(extract.is_pdf(b"hello", "notes.txt"))
		self.assertTrue(extract.is_image(b"\x89PNG\r\n\x1a\n...", "photo.png"))
		self.assertFalse(extract.is_image(b"hello", "notes.txt"))

	def test_extract_text_handles_unsupported_and_off(self):
		unsupported = extract.extract_text("notes.txt", b"hello")
		self.assertEqual(unsupported["text"], "")
		self.assertIn("unsupported", unsupported["error"])
		off = extract.extract_text("scan.png", b"\x89PNG\r\n\x1a\n" + b"0" * 20, engine="Off")
		self.assertEqual(off["text"], "")
		self.assertEqual(off["error"], "OCR is disabled")
		empty = extract.extract_text("scan.pdf", b"")
		self.assertEqual(empty["error"], "empty attachment")


class TestImapClient(unittest.TestCase):
	def _message(self):
		msg = EmailMessage()
		msg["From"] = "Billing <billing@tourice.com>"
		msg["To"] = "accounting@solrisestores.com"
		msg["Subject"] = "Invoice for SOLRISE 25"
		msg["Message-ID"] = "<abc@tourice.com>"
		msg["Date"] = "Tue, 22 Dec 2026 10:00:00 +0000"
		msg.set_content("See attached invoice.")
		msg.add_attachment(
			b"%PDF-1.4 " + b"0" * 2048,
			maintype="application",
			subtype="pdf",
			filename="invoice SOLRISE 25.pdf",
		)
		msg.add_attachment(
			b"tiny",
			maintype="image",
			subtype="png",
			filename="logo.png",
		)
		return msg.as_bytes()

	def test_parse_message_keeps_pdf_and_skips_tiny_image(self):
		parsed = imap_client.parse_message(self._message(), uid=42)
		self.assertEqual(parsed["uid"], 42)
		self.assertEqual(parsed["message_id"], "abc@tourice.com")
		self.assertEqual(parsed["sender"], "billing@tourice.com")
		self.assertEqual(parsed["subject"], "Invoice for SOLRISE 25")
		self.assertEqual(parsed["received_on"].isoformat(), "2026-12-22T10:00:00")
		self.assertEqual(len(parsed["attachments"]), 1)
		self.assertEqual(parsed["attachments"][0]["filename"], "invoice SOLRISE 25.pdf")
		self.assertEqual(len(parsed["attachments"][0]["content"]), len(b"%PDF-1.4 " + b"0" * 2048))

	def test_sha256_hex(self):
		self.assertEqual(
			imap_client.sha256_hex(b"abc"),
			hashlib.sha256(b"abc").hexdigest(),
		)


if __name__ == "__main__":
	unittest.main()
