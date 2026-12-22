"""Seed the Utility Provider master and each store's utility links (docs/20).

Run inside the backend container:

    ./scripts/run-python.sh scripts/import_utilities.py

or through the wrapper, which stages the CSVs for you:

    SITE_ENV=aws ./scripts/import_utilities.sh

**Idempotent and non-fatal**, in the style of ``import_vendors.py``: re-running
updates in place, creates only what is missing, fills only blanks, and logs rather
than raising. Safe to run on every deploy.

What it creates:

* a **Utility Provider** per row of ``utility_providers.csv`` (name, phone,
  e-mail, notes/website);
* on each store's **Customer**, a row in the ``utility_providers`` child table per
  row of ``store_utility_providers.csv`` - the provider, plus that store's account
  number.
"""

import csv
import os

_sites = os.environ.get("SITES_PATH", "/home/frappe/frappe-bench/sites")
if os.path.isdir(_sites):
	os.chdir(_sites)

import frappe

SITE = os.environ.get("SITE_NAME", "erp.localhost")
PROVIDERS_CSV = os.environ.get(
	"UTILITY_PROVIDERS_CSV", "/tmp/solrise-fixtures/utility_providers.csv"
)
LINKS_CSV = os.environ.get(
	"STORE_UTILITY_PROVIDERS_CSV", "/tmp/solrise-fixtures/store_utility_providers.csv"
)

CUSTOMER_FIELD = "utility_providers"
PROVIDER_FIELDS = (
	"provider_name",
	"provider_category",
	"default_terms",
	"payment_method",
	"contact_person",
	"phone",
	"email",
	"address",
	"account_number",
	"notes",
)


def _report(title):
	try:
		frappe.log_error(title=title, message=frappe.get_traceback())
	except Exception:
		pass


def load_rows(path, required):
	if not os.path.isfile(path):
		raise SystemExit("file not found: %s" % path)
	with open(path, newline="", encoding="utf-8") as handle:
		return [row for row in csv.DictReader(handle) if (row.get(required) or "").strip()]


def ensure_utility_area():
	"""Make sure the Utility Provider DocTypes and Customer field exist."""
	try:
		from solrise_erp import vendors

		return vendors.ensure_all()
	except Exception:
		_report("Solrise utilities: ensure area")
		return {}


def ensure_provider(row):
	"""Upsert one Utility Provider; returns "created", "updated" or "existing"."""
	name = row["provider_name"].strip()
	if frappe.db.exists("Utility Provider", name):
		provider = frappe.get_doc("Utility Provider", name)
		status = "existing"
	else:
		provider = frappe.new_doc("Utility Provider")
		provider.provider_name = name
		status = "created"

	changed = False
	for field in PROVIDER_FIELDS:
		if field == "provider_name":
			continue
		if not frappe.get_meta("Utility Provider").has_field(field):
			continue
		value = (row.get(field) or "").strip()
		# Only ever fill blanks: an operator's edit must survive a re-run.
		if value and not provider.get(field):
			provider.set(field, value)
			changed = True

	if status == "created":
		provider.insert(ignore_permissions=True)
	elif changed:
		provider.save(ignore_permissions=True)
	return status


def link_store(store, rows):
	"""Add this store's utility-provider rows to its Customer; returns (added, topped_up)."""
	if not frappe.db.exists("Customer", store):
		return None, None
	if not frappe.get_meta("Customer").has_field(CUSTOMER_FIELD):
		return None, None

	customer = frappe.get_doc("Customer", store)
	by_provider = {}
	for child in customer.get(CUSTOMER_FIELD) or []:
		by_provider.setdefault(child.utility_provider, []).append(child)

	added = 0
	topped_up = 0
	for row in rows:
		provider = row["utility_provider"].strip()
		if not frappe.db.exists("Utility Provider", provider):
			continue
		existing = by_provider.get(provider)
		if existing:
			for child in existing:
				touched = False
				if not (child.account_number or "").strip() and (row.get("account_number") or "").strip():
					child.account_number = row["account_number"].strip()
					touched = True
				if not (child.terms or "").strip() and (row.get("terms") or "").strip():
					child.terms = row["terms"].strip()
					touched = True
				if touched:
					topped_up += 1
			continue
		customer.append(CUSTOMER_FIELD, {
			"utility_provider": provider,
			"account_number": (row.get("account_number") or "").strip(),
			"terms": (row.get("terms") or "").strip(),
			"active": 1,
		})
		added += 1

	if added or topped_up:
		customer.save(ignore_permissions=True)
	return added, topped_up


def main():
	print("Seeding utility providers on %s\n" % SITE)
	frappe.init(site=SITE, sites_path=_sites)
	frappe.connect()

	ensure_utility_area()

	status = {"created": 0, "updated": 0, "existing": 0}
	skipped = []
	for row in load_rows(PROVIDERS_CSV, "provider_name"):
		try:
			outcome = ensure_provider(row)
			status[outcome] = status.get(outcome, 0) + 1
		except Exception:
			_report("Solrise utilities: provider %s" % row.get("provider_name"))
			skipped.append(row.get("provider_name"))
	frappe.db.commit()

	by_store = {}
	for row in load_rows(LINKS_CSV, "store"):
		by_store.setdefault(row["store"].strip(), []).append(row)

	added = 0
	topped_up = 0
	missing = []
	for store, rows in sorted(by_store.items()):
		try:
			a, t = link_store(store, rows)
			if a is None:
				missing.append(store)
				continue
			added += a
			topped_up += t
		except Exception:
			_report("Solrise utilities: links for %s" % store)
			missing.append(store)
	frappe.db.commit()

	print("  + providers created : %d" % status["created"])
	print("  + providers filled  : %d" % status["updated"])
	print("  + providers unchanged: %d" % status["existing"])
	print("  + store links added : %d" % added)
	print("  + store links topped up: %d" % topped_up)
	if missing:
		print("\n  stores not found or missing the utility field:")
		for store in missing:
			print("    - %s" % store)
	if skipped:
		print("\n  providers skipped:")
		for name in skipped:
			print("    - %s" % name)
	print("\nimport_utilities.py complete. Re-running changes nothing.")
	frappe.destroy()


if __name__ == "__main__":
	main()
