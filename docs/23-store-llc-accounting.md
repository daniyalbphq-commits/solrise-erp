# 23 - Per-store LLC accounting: Company, cost centers and the store mapping

Every Solrise store trades as its **own dedicated LLC**. That makes the
accounting model much simpler in one sense and stricter in another:

* **One store = one legal entity = one ERPNext `Company`.**
* The store is still the operational unit for the portal, the store close
  reports, vendor links and the invoice intake - it stays a `Customer`
  (`docs/18`) - but its accounting books live in **its own Company**.
* A `Cost Center` is still needed inside each Company (ERPNext requires one
  on every P&L posting), but it is **not** how stores are separated for
  reporting. Stores are separated by Company.

Read alongside [`docs/21-operations-accounting-plan.md`](21-operations-accounting-plan.md)
(the overall accounting roadmap), [`docs/18-stores.md`](18-stores.md) (stores
are `Customer` records) and [`docs/20-vendors.md`](20-vendors.md) (Vendor /
Utility Provider and Vendor Invoice).

| | |
|---|---|
| Status | Plan - waiting for the LLC ↔ store master |
| Scope | 36 stores in the fixtures today (plus the missing Texas stores) |
| Prerequisite | `docs/21` §3.2 store master reconciliation |
| Owner of the data | The operator (LLC legal names, EINs, tax registrations) |

---

## 1. The model

```text
Customer "Solrise 25"  (portal identity, store)
        │  1:1 store accounting mapping
        ▼
Company: <legal LLC name for store 25>       ← legal books, EIN, bank, tax
    ├── Chart of Accounts (a copy of the common template)
    ├── Fiscal Year, default accounts, bank/clearing accounts
    ├── Cost Center: Store Operations - S25   ← required for P&L postings
    ├── Cost Center: Corporate / Admin - S25  ← shared/admin bucket (optional)
    └── Warehouse: Store 25 - American Fork
```

### 1.1 Why a Company, not just a cost center

| Requirement | Cost Center | Company (LLC) |
|---|---|---|
| Store P&L inside one legal entity | yes | yes |
| Separate LLC balance sheet / retained earnings | no | yes |
| Separate EIN / tax return / sales-tax filing | no | yes |
| Separate bank accounts, clearing accounts, AP | no | yes |
| Per-LLC trial balance and audit trail | no | yes |

A cost center cannot produce a statutory balance sheet or a separate tax
filing. With one LLC per store, **the `Company` is the LLC**.

### 1.2 What does not change

* A store is **still a `Customer`** named `Solrise NN`: the customer portal
  resolves a reporting manager through Contact → Customer (`docs/17`,
  `docs/18`), and Vendor Invoice links the store to its `service_vendors` /
  `utility_providers` tables (`docs/20`). Do not rename or delete those.
* `Customer` is **not** the accounting identity. Its AR ledger is not used
  for store accounting (`docs/21` §3.3). The new mapping is the bridge from
  the `Customer` name to the LLC `Company`.
* `Vendor` / `Utility Provider` and `Vendor Invoice` remain the intake/AP
  record-keeping layer until they are posted to the ledger (section 6).

### 1.3 What ERPNext requires per Company

* a `Chart of Accounts` (copied from one common template so account names
  and numbers align across all LLCs),
* a `Fiscal Year` and default accounts (receivable, payable, income, expense,
  bank, cash, stock, etc.),
* at least one non-group `Cost Center` (`Store Operations`; add
  `Corporate / Admin` if the LLC bears any shared cost),
* a `Warehouse` for the store (fuel/merchandise can be split later),
* state tax templates and sales-tax accounts as applicable
  (ND, UT, AZ, MT - no state sales tax, TX state + local; AZ TPT),
* bank and clearing accounts (card settlements, fleet cards, undeposited
  funds, vendor ACH clearing; `docs/21` §4.1).

> A `Cost Center` is **company-scoped** in ERPNext. Each LLC gets its own
> cost center; nothing is shared across Companies. Consolidated views across
> the stores are a group reporting exercise over the Companies (section 8).

---

## 2. The data we need first (LLC ↔ store master)

Before creating 36+ Companies, the operator supplies one row per store:

| Column | Rule |
|---|---|
| `store` | The existing `Customer` name, e.g. `Solrise 25` |
| `store_code` | One standard across all states; `docs/21` §3.2 suggests completing the missing UT/AZ/MT/TX codes |
| `legal_company_name` | The LLC's legal name, exactly as filed |
| `ein` | Employer identification number (store it permission-restricted, not in logs) |
| `formation_state` | State of formation of the LLC |
| `sales_tax_states` | States where it is registered (comma separated; e.g. `ND` or `TX`) |
| `abbr` | Optional short abbreviation for ERPNext; default derived from the store number, e.g. `S25` |
| `address` / `city` / `state` / `zip` | Registered / operating address |
| `opening_date` | Date the LLC starts in the new ERPNext ledger |
| `fiscal_year_start` | Usually Jan 1 for US LLCs; confirm |
| `bank_accounts` | Which bank accounts belong to this LLC (names/last4 only in the CSV) |
| `status` | Active / closed / coming soon |
| `pos_id` | Gilbarco store/terminal identifier where different from the store number |

Also reconcile the store list in the same pass (`docs/21` §3.2):

* the fixtures currently hold **36 stores** (17 ND, 13 UT, 1 AZ, 5 MT);
* the website lists **57 locations** and **Texas is missing entirely**;
* confirm which stores actually trade, which are future, and which are
  closed before creating Companies for them.

If legal names are not ready yet, the importer can create provisional
Companies named `Solrise NN LLC` (with `abbr` `S25`, etc.) and rename them
once the filed names arrive. Renaming a Company after transactions exist is
possible but touches ledgers, so it is better to wait for the legal names.

---

## 3. The mapping record

Add one mapping per store. Two equivalent shapes; the dedicated DocType is
preferred because it carries the accounting fields without overloading the
portal-facing `Customer`:

```text
Store Accounting Mapping
    store            Link -> Customer   (unique; e.g. Solrise 25)
    store_code       Data
    company          Link -> Company    (unique; the LLC)
    cost_center      Link -> Cost Center (filtered to that company)
    warehouse        Link -> Warehouse   (filtered to that company)
    opening_date     Date
    pos_id           Data
    sales_tax_states Data / Small Text
    status           Select: Active / Closed / Coming Soon
    notes            Small Text
```

Validation:

* `company` must not already be linked to another store (1:1 until an LLC
  truly owns a second store; then relax to 1-to-many only deliberately);
* `cost_center` and `warehouse` must belong to `company`;
* the store's `store_code` is copied from/checked against `Customer.store_code`.

Custom fields (created in code on migrate, the pattern used by
`vendors.ensure_customer_vendor_field()` and `stores.py`) can also mirror the
mapping on the Customer form: `Customer.accounting_company`,
`Customer.accounting_cost_center`, `Customer.accounting_warehouse` - read
only, fetched from the mapping.

### 3.1 Everything accounting-related reads the mapping

* **Vendor Invoice** gets `company` and `cost_center`, auto-filled from the
  store's mapping, and validated so a cost center from another Company is
  refused.
* **Email Attachment Intake** (`docs/22`) continues to store the store; the
  Company is derived from the mapping when the invoice is created/posted.
* **Deadline Issues** (`docs/22` §4.7) already carry the store; once mapping
  exists include the Company name in the subject/description so the right
  LLC's AP is alerted.
* Daily sales, payroll, utilities and rent postings all resolve the same
  mapping.

---

## 4. Build phases

| Phase | Deliverable | Status |
|---|---|---|
| 0 | LLC ↔ store CSV (operator) + store list reconciliation | waiting on operator |
| 1 | `fixtures/solrise_erp/store_llcs.csv` (reviewable normalised copy) + parser | pending |
| 2 | `Store Accounting Mapping` DocType + importer (`scripts/import_store_llcs.py/sh`, idempotent) | pending |
| 3 | Company creation script: one Company per LLC, common CoA template, fiscal year, default accounts, tax templates, cost centers, warehouses | pending |
| 4 | `Vendor Invoice.company` / `cost_center` + store-link validation; intake populates them | pending |
| 5 | Posting path: Vendor/Utility → Supplier, Vendor Invoice → Purchase Invoice/Journal Entry per Company + cost center (or adopt standard Purchase Invoice) | pending |
| 6 | Daily sales store-day and other postings carry Company + store cost center (`docs/21` §6) | pending |
| 7 | Permissions: back-office users scoped by Company; store managers excluded from accounting | pending |
| 8 | Verification: one LLC end-to-end, then batch all; per-Company reports + consolidated view | pending |

### 4.1 Phase 3 in practice (avoid the traps)

Creating a Company programmatically is more than `frappe.get_doc({"doctype":
"Company"}).insert()`. Each company needs:

1. the `Company` record with country `United States`, currency `USD`, the
   `abbr`, and its fiscal year;
2. a Chart of Accounts - either created from the ERPNext US template or copied
   from a "template" Company so **every LLC has the same account names and
   numbers**; per-company accounts cannot be shared;
3. defaults set on the Company (default receivable/payable, income, expense,
   bank, cash, stock accounts, default cost center, default warehouse);
4. tax templates for the state(s) the LLC is registered in;
5. cost centers: `Store Operations - <ABBR>` and `Corporate / Admin - <ABBR>`;
6. a warehouse: `Store <NN> - <City>`.

The script must be **idempotent** - create only what is missing, fill only
blanks, never touch an existing ledger - the same contract as
`scripts/import_stores.py` and `scripts/import_vendors.py`. A dry run that
prints the plan before creating anything is required.

### 4.2 Phase 5 in practice (why the custom Vendor Invoice is not the ledger)

`Vendor Invoice` is a light record with a receipt; it has no debit/credit
entries. To "enable accounting" one of:

* **Preferred (`docs/21` §5.1):** map `Vendor`/`Utility Provider` to standard
  `Supplier` records, keep `Vendor Invoice` as the intake/approval document,
  and post a `Purchase Invoice` (Supplier + Company + Cost Center) - with the
  receipt attached - or a `Journal Entry` for non-AP items;
* or extend `Vendor Invoice` with `company`/`cost_center` and a posting
  button/background job that creates the Purchase Invoice.

Either way the ledger entry carries the LLC Company and its store cost center;
the vendor's per-store account number stays in `Store Vendor` /
`Store Utility Provider` (`docs/20` §3, §7).

---

## 5. Intercompany and shared costs

Because every store is a separate LLC, decide explicitly how shared costs are
handled before posting anything:

| Situation | Option |
|---|---|
| Each LLC pays its own vendor invoices from its own bank account | Straight AP per Company; no intercompany entries |
| A management company / one LLC pays shared vendors (insurance, software, central AP) | Intercompany recharge: due-to/due-from accounts, monthly management-fee or expense allocation `Journal Entry` per LLC |
| Payroll is centralised | Allocate payroll expense to each LLC and its store cost center via journal/intercompany |
| One bank account collects all store deposits | Undeposited funds / intercompany clearing until transferred to the owning LLC |

Whatever is chosen, **no P&L posting should be left without a Company and
cost center**, and intercompany balances must be reconciled monthly. A
designated consolidation/management Company plus elimination entries is the
usual way to produce group statements; ERPNext's consolidated reports across
Companies can also be used for management reporting.

---

## 6. Reporting

* **Per LLC:** Profit and Loss, Balance Sheet, Trial Balance, General Ledger,
  AP aging and cash flow - all native, filtered by Company.
* **Per store:** with one store per Company, "store P&L" is the Company P&L;
  the store's cost center separates store operations from admin/allocations.
* **Consolidated across stores:** a consolidated financial statement over
  the Company list (or a group reporting layer), after intercompany
  eliminations. Cost centers are not the consolidation key; Companies are.
* Keep the Chart of Accounts template stable across LLCs so line-by-line
  consolidation is meaningful.

---

## 7. Risks and traps

* **Cost center ≠ legal entity.** A cost center cannot produce a separate
  balance sheet, EIN or tax return. Do not use one Company with 36 cost
  centers as a shortcut for LLC books.
* **Company-scoped cost centers.** You cannot share a `Cost Center` across
  Companies; each LLC gets its own `Store Operations`/`Corporate` centers.
* **CoA duplication.** ERPNext accounts belong to a Company; 36 LLCs mean 36
  copies of the account tree. Copy from one template and never rename accounts
  ad hoc - keep names/numbering identical.
* **Company creation order.** Fiscal year, COA, default accounts, cost
  centers and warehouse must exist before any posting; a half-created Company
  fails at the first invoice.
* **Tax registrations differ by LLC and state.** ND, UT, AZ, MT (no state
  sales tax) and TX (state + local); AZ TPT. Confirm every tax template with
  the accountant before enabling postings.
* **Missing stores.** Texas stores are absent from the current fixtures and
  the website says 57 locations; creating LLCs only for the 36 present stores
  would leave stores unaccounted for. Reconcile first.
* **Renaming Companies later.** Provisional names are possible, but rename
  before postings exist; after postings a rename touches ledgers.
* **Vendor Invoice is not GL.** Adding `company`/`cost_center` to the custom
  DocType without a posting path still leaves no double entry.
* **Vendors and portals.** Keep the per-store account number on
  `Store Vendor` / `Store Utility Provider`; the Supplier record is global and
  balances are per Company.

---

## 8. Inputs needed from the operator

1. The **LLC ↔ store CSV** described in section 2 (legal names, EINs,
   formation/tax states, bank accounts, opening dates, store numbers).
2. Confirmation of the **full store list** (active/closed/coming; Texas and
   any other missing stores).
3. Whether to use **provisional Company names** (`Solrise NN LLC`) until the
   filed names are supplied.
4. The **intercompany / shared-cost policy** (section 5) and whether a
   management/consolidation Company is needed.
5. Who may access all Companies (back office) versus one LLC only.

Once item 1 arrives, phases 1-4 can be built and tested on one LLC before
phase 5-8 are rolled out to the rest.
