# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Email invoice intake (docs/22).

Pure helpers live in ``matcher.py`` and ``extract.py`` and import no Frappe, so
they can be unit-tested anywhere. The scheduled jobs and database work live in
``processor.py``; the IMAP client lives in ``imap_client.py``.

Keep this ``__init__`` import-free: importing ``solrise_erp.invoice_intake.matcher``
in a test must not pull in Frappe.
"""
