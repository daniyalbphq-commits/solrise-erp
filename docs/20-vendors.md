# 20 - Vendors, and which store uses which

The operator's combined vendor list, and the vendors each store actually buys from -
the second part being the point: a store deals with **many** vendors, its account
number with each differs from the next store's, and today that lives only in a
spreadsheet.

| | |
|---|---|
| Source | `docs/Invoices-Acct-AP-for-Excel-Sep-21-26 (2).xlsx` |
| Committed copies | `fixtures/solrise_erp/vendors.csv` (master), `fixtures/solrise_erp/store_vendors.csv` (links) |
| Parser | `scripts/parse_vendors.py` (workbook -> the two CSVs) |
| Importer | `scripts/import_vendors.py`, wrapped by `scripts/import_vendors.sh` |
| DocTypes | `Vendor`, `Vendor Category`, `Utility Provider`, `Utility Provider Category`, `Vendor Invoice`; `Store Vendor` / `Store Utility Provider` (child tables on `Customer`) |
| Vendors | 72 |
| Store links | 432, across 36 stores |

Read alongside [`docs/18-stores.md`](18-stores.md): a store **is** a `Customer`, so
"the vendors connected to this customer" hangs off that same `Customer`.

---

## 1. Why a custom `Vendor`, not `Supplier`

This deployment has no accounts-payable ledger: no `Company`, no fiscal year, no
purchase invoices against these parties. ERPNext's `Supplier` exists to feed that
machinery, and adopting it would drag in a Company, ledgers, payment terms and
permissions that nothing here uses. The operator asked for a small standalone
master instead, and got one: `Vendor` is a two-screen DocType in the `Solrise ERP`
module, and `Supplier` is left untouched.

If purchasing is ever added, a `Vendor` can be linked to (or promoted into) a
`Supplier` without changing what the stores already record.

## 2. What a row becomes

```
Vendor Name          -> Vendor.vendor_name      (the DocType name)
Default Terms        -> Vendor.default_terms
Payment Method       -> Vendor.payment_method
Contact Info/Phone   -> Vendor.phone
Email                -> Vendor.email
Address              -> Vendor.address
Account Number       -> Vendor.account_number   (the master list's default)
```

`Vendor.category` links to **`Vendor Category`**, an ordinary master the operator
owns. The importer seeds a starting set - `Beverage`, `Ice & Frozen`,
`Uniform & Laundry`, `Propane & Gas`, `Maintenance & Repair`, `Equipment & Service`
and so on - but **never assigns a category to a vendor**: the sheet has no category
column, and guessing "AC vs maintenance" from a vendor's name would put wrong data
in front of an accountant. Assign them in the Desk; the field is there for it.

## 3. The store ↔ vendor table

Every store tab repeats the vendor list with **that store's** account number and
terms - `Sol 51` carries 18 vendors, `Sol 53` carries 3. Those per-store values are
the relationship worth keeping, so they are stored on the store:

```
Customer.service_vendors  (child table of Store Vendor)
    vendor           -> Link to Vendor
    vendor_category  -> fetched from the Vendor
    account_number   -> this store's number with that vendor
    terms            -> this store's terms
    active           -> Check
    service_notes    -> free text ("AC", "grease trap", ...)
```

Open a **Customer** and the list of vendors connected to it is on the form - the
operator's "when I go to a customer, show me which vendors are connected". (The
operator's shorthand for this was "CTE"; it is implemented as a standard Frappe
child table, which is the mechanism that carries per-row detail like the account
number.)

`Customer.service_vendors` is a **Custom Field created in code** by
`solrise_erp.vendors.ensure_customer_vendor_field()` on every migrate - the same
reason `Customer.store_code` is created by its importer (docs/18 section 1): the
app's fixture directory carries no `custom_field.json`.

## 4. How to run it

```bash
# regenerate the CSVs from the workbook (dev machine, no site needed)
python3 scripts/parse_vendors.py

# load them (idempotent; safe after every deploy)
SITE_ENV=aws ./scripts/import_vendors.sh
SITE_ENV=local ./scripts/import_vendors.sh
```

The importer **creates only what is missing and fills only blanks**, so a category,
account number or note typed in the Desk survives a re-run.

## 5. Data notes, as found

* **72 vendors** in the committed master list: the 71 on `Setup - Vendors`, plus
  `Tour Ice`, which three store tabs buy from but the master list omits.
* **One alias folded.** `Sol 18` spells the master's `Grundy Gal's Honey Taffy` as
  `Grandy Gal's Honey Taffy`; the parser maps it (`VENDOR_ALIASES`) rather than
  creating a second vendor. Kept explicit, not fuzzy-matched, so a genuinely new
  vendor is never silently merged.
* **`Carls Junior` is not a store.** It is store 21's second tab (the same pairing
  the payroll register uses for `SOLRISE 21 (Carl Jr.)`), so its vendors land on
  `Solrise 21`.
* **The sheet also carries `Setup - Locations`** (38 stores with bank account,
  DBA e-mail and corporation - including four TX stores, 32-35, that the payroll
  register does not cover) and `Setup - Terms`. Not imported here; they are the
  next obvious enrichment of the store records.
* Vendor account numbers are **not unique** and are **not** the identity of a
  vendor - the same vendor has a different number at every store, and some numbers
  repeat across vendors. Identity is the name.

## 6. What was verified

| Check | Result |
|---|---|
| `parse_vendors.py` | 72 vendors, 432 links, 36 stores; one alias folded; `Tour Ice` flagged |
| `import_vendors.py`, first run | vendors created, links added |
| `import_vendors.py`, re-run | complete no-op |
| `verify_app_layer.py` | `DocType 'Vendor'`, `'Vendor Category'`, `'Store Vendor'`, `Customer.service_vendors field`, vendor count and link count all OK |

## 7. Utility Providers

The operator splits these parties in two: supply **Vendors** and **Utility Providers**
(electricity, water, gas, ...). `Utility Provider` is a mirror of `Vendor`:

* `Utility Provider` carries the same fields as `Vendor` (`provider_name`,
  `provider_category`, terms, contact, account number, notes), with its own
  `Utility Provider Category` master;
* `Customer.utility_providers` is a `Store Utility Provider` child table with the
  same shape as `service_vendors` (provider, category, account number, terms,
  active, notes).

Both masters are importable (`allow_import`) and the importer seeds no rows beyond
the starter category lists; the operator uploads the utility data separately.

## 8. Vendor Invoices

A `Vendor Invoice` is a light record-keeping document. It is **not** ERPNext's
`Purchase Invoice`, which is built on `Supplier` + Company + the ledger this
deployment avoids (section 1).

```
Vendor Invoice
    vendor_type       -> "Vendor" or "Utility Provider"
    vendor            -> Dynamic Link to that DocType
    store             -> Link to Customer
    invoice_date      -> Date
    due_date          -> Date (printed or derived from terms; used by docs/22)
    amount            -> Currency
    receipt           -> Attach (image or PDF)
    deadline_flagged  -> Check (set by the deadline job)
    deadline_issue    -> Link to Issue
    notes             -> Small Text
```

* The list is sorted by **date descending**; the standard New button creates one.
* The document name is a readable, unique standard generated on first save by
  `VendorInvoice.autoname()` (`doctype/vendor_invoice/naming.py`):

  ```
  store-55-tour-ice-2026-12-22-1766411600123
  │        │         │          └ epoch milliseconds
  │        │         └ invoice_date (YYYY-MM-DD)
  │        └ vendor / utility provider name, slugified
  └ store: "Solrise 55" -> "store-55"
  ```

  The trailing epoch-millisecond stamp keeps two invoices for the same store,
  vendor and date distinct; if that millisecond is already taken it is bumped
  by one until the name is free. The readable parts are lower-case ASCII with
  hyphens and capped so the full name stays inside Frappe's 140-character name
  limit. Existing invoices keep the names they already had.
* Saving is **refused** when the chosen vendor / utility provider is not linked to
  the chosen store: it must be in the store's `service_vendors` (Vendor) or
  `utility_providers` (Utility Provider) table. `VendorInvoice.validate()` checks
  it server-side.
* The **store form** and the **Vendor / Utility Provider forms** each carry an
  `invoices` HTML panel (a Custom Field created by `ensure_invoice_fields()`).
  `public/js/invoices.js`, loaded through the `doctype_js` hook, fills it with that
  record's invoices and a **New Invoice** button pre-filled with the record.
* Those fields sit on their own form tabs, created by `ensure_form_tabs()`:
  Customer has **Vendors**, **Utilities** and **Invoices** tabs; Vendor and
  Utility Provider each have an **Invoices** tab. The tabs are Tab Break /
  Section Break Custom Fields, and each existing field is re-pointed into its tab
  (`insert_after`).

## 9. Loading the utility providers

| | |
|---|---|
| Source | `Utilities.xlsx` (the operator's utility payment log) |
| Committed copies | `fixtures/solrise_erp/utility_providers.csv`, `fixtures/solrise_erp/store_utility_providers.csv` |
| Parser | `scripts/parse_utilities.py` |
| Importer | `scripts/import_utilities.py`, wrapped by `scripts/import_utilities.sh` |

The workbook is a payment log, not a clean list. The parser extracts:

* **36 Utility Providers** from the `Vendor / Payee` column, folding the case and
  spelling variants (`montana Dakota Utilities`, `City Of bismarck`,
  `Verendrye Electr`, ...);
* **47 store x provider links** with the per-store account number, only where the
  store resolves to a `Solrise NN` (or a known street/nickname phrase). Rows whose
  store is ambiguous (`Minot`, `Montana`, `Rebel`, `North Broadway`, ...) are left
  out and reported by the parser, not guessed.
