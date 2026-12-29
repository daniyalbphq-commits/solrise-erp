# 21 - Multi-store operating model: ERPNext, back office and accounting

**Status:** proposed plan - 2026-12-22
**Scope:** US stores, Pakistan back office, Gilbarco POS, vendor portals, accounting,
AP, daily sales and reporting.
**Out of scope:** CCTV / camera surveillance. It is a separate security system and
must not be mixed into ERPNext accounts, roles or data flows.

Read alongside:

- [`docs/18-stores.md`](18-stores.md) - stores are currently `Customer` records
- [`docs/20-vendors.md`](20-vendors.md) - custom `Vendor` / `Vendor Invoice` layer
- [`docs/19-email.md`](19-email.md) - the `accounting@solrisestores.com` mailbox
- [`docs/16-deployment-pipeline-status.md`](16-deployment-pipeline-status.md) - live stack

---

## 0. Executive summary

The problem today is not that Google Sheets is being used - it is that **Sheets is
the ledger**. A store closes, the back office in Pakistan collects the report,
retypes it into a spreadsheet and keeps the accounts there. That has three
fatal properties:

- **No transaction integrity.** One damaged, renamed or overwritten sheet can
  break the ledger. There is no double-entry control, no audit trail and no
  period lock.
- **Manual re-keying.** Every number is typed at least twice: Gilbarco POS ->
  sheet -> accounts -> report. Every copy is a chance for an error.
- **No single source of truth.** Stores, vendors, daily sales, vendor invoices
  and bank settlements live in different files owned by different people.

The target is straightforward:

> **ERPNext is the single accounting and control book. Gilbarco remains the store
> POS/fuel source. Vendor portals remain the vendors' own transaction source.
> The Pakistan back office operates ERPNext as the shared-services team that
> ingests, verifies and reconciles data. CCTV stays in its own separate system.**

Sheets may remain only as a temporary import/export format or a read-only
archive - never as a ledger.

### Principles

1. **One number, one source.** A sale is recorded once from Gilbarco; an invoice
   is recorded once from the vendor/portal; everything else reconciles to those.
2. **Maker-checker.** The Pakistan team prepares and verifies; US finance/management
   approves, posts and closes. No one person creates a supplier, approves an
   invoice and releases a payment.
3. **Standard ERPNext first.** Use standard Supplier, Purchase Invoice,
   Payment Entry, Journal Entry, Cost Center, Warehouse, Bank Reconciliation and
   Workflow. Extend the custom app only for store-day intake and portal metadata.
4. **Summaries, not keystrokes.** Import daily POS summaries from Gilbarco; do
   not re-key individual pump transactions. Start with financial summary +
   periodic inventory valuation, add item-level detail only where it pays.
5. **No shared credentials.** Named ERPNext users, MFA, least privilege, and a
   password manager for vendor portal logins - never portal passwords in ERP
   records or chat.
6. **Sheets are not backups.** ERPNext database backups + S3 media versioning +
   tested restores are the continuity plan.

---

## 1. Current state (as found)

| Area | Current state | Risk / gap |
|---|---|---|
| Stores | Website lists **57 locations** (21 Texas, 13 Utah, 17 North Dakota, 1 Arizona, 5 Montana). Current ERP fixtures hold 36 stores (17 ND, 13 UT, 1 AZ, 5 MT); Texas stores are not in the fixture set | Store master incomplete; one store has several identities (website, sheet, ERP Customer) |
| Store records | A store is a `Customer` (needed by the support portal Contact -> Customer identity) | Customer is not the right accounting object for a store; accounting needs Cost Center + Warehouse |
| Daily sales | Gilbarco POS at each store; reports collected by Pakistan back office and keyed into Google Sheets | Manual transcription, no posting control, sheet loss breaks the ledger |
| Vendor invoices | Vendor portals (Sunoco and others) + `accounting@solrisestores.com` mailbox + custom `Vendor Invoice` | No GL/AP ledger; portal invoices and attachments are not in one controlled AP workflow |
| Email | `accounting@` IMAP is enabled and has already pulled emails/attachments into Communications and private Files | Pulling the whole shared INBOX is noisy; it should feed an AP intake folder, not auto-post |
| Accounting | No ERPNext `Company`, no Chart of Accounts, no ledger; custom `Vendor` is deliberately not ERPNext `Supplier` | No double entry, no P&L by store, no AP aging, no bank reconciliation, no tax liability tracking |
| HR / payroll | ERPNext HRMS is installed | Store staff and Pakistan back-office roles are not yet tied to the operating model |
| CCTV | Separate team in Pakistan; cameras/NVR separate | Explicitly out of scope for ERPNext; keep separate access and retention |
| Backups | RDS automated backups + PITR, S3 media versioning, nightly backup job | Sheets are outside this protection; ERPNext restore should be re-tested before cutover |

---

## 2. Target architecture

```mermaid
flowchart LR
    subgraph US["US stores"]
        POS[Gilbarco POS / fuel controller]
        STORE[Store manager / back-office upload]
    end

    subgraph VEND["Vendor portals"]
        PORTAL[Sunoco / utility / local portals]
        MAIL[accounting@ email intake]
    end

    subgraph PK["Pakistan back office"]
        DS[Daily Sales processor]
        AP[AP / Portal clerk]
        SUP[Back-office supervisor]
        REC[Reconciliation analyst]
    end

    subgraph ERP["ERPNext (single ledger)"]
        SD[Store Day intake]
        GL[General Ledger / CoA]
        APM[Supplier AP + payments]
        INV[Store warehouses / fuel readings]
        BANK[Bank + tender reconciliation]
        RPT[Store / state P&L + close]
    end

    subgraph EXT["Separate systems"]
        CCTV[CCTV / surveillance]
    end

    POS -->|daily Z report / export| STORE
    STORE -->|upload| DS
    DS --> SD
    PORTAL -->|invoice / statement download| AP
    MAIL --> AP
    AP --> APM
    DS --> SUP
    SUP --> SD
    SD --> GL
    SD --> INV
    APM --> GL
    APM --> BANK
    GL --> RPT
    CCTV -.->|no ERP connection| ERP
```

### Systems of record

| Concern | System of record | ERPNext receives |
|---|---|---|
| Pump, fuel and merchandise sales | Gilbarco POS | One daily summary per store, with attachments |
| Fuel/merch inventory counts and readings | Gilbarco + physical counts/dips | Periodic stock reconciliation / readings |
| Vendor invoices, statements, portal payments | Vendor portal / email / PDF | Approved Purchase Invoice + Payment Entry / bank match |
| Accounting ledger, AP/AR, tax, close | **ERPNext** | Everything posted here |
| Store identity for support portal | Existing `Customer`/Contact (keep) | Mapping to Cost Center + Warehouse + store code |
| CCTV | Separate NVR/cloud | Nothing - no accounts, roles or data in ERP |

---

## 3. Organisation, legal entity and store master

### 3.1 Company = legal entity, not store

- If all trading stores are one legal entity/EIN, create **one ERPNext Company**
  (e.g. `Solrise Stores`).
- If some stores are separate LLCs/partnerships/EINs, create **one Company per
  legal entity**. Each store is mapped to its owning Company.
- A store is **never** a Company. It is a **Cost Center** (and a Warehouse for
  stock), optionally under a state/region parent Cost Center.

### 3.2 Reconcile the store master first

Before anything else, produce one signed-off store list containing:

| Field | Rule |
|---|---|
| `store_code` | One standard for all stores, e.g. `TX-01`, `TX-02`, ... `UT-01`, `ND-01`; not only the old ND codes |
| `store_name` | Display name, e.g. `Store 55 - Billings` |
| Legal owner / Company | The entity that books this store |
| Address / city / state / ZIP | Match the website/location master |
| Opening date | Date the store starts in the new ERPNext ledger |
| Cost Center | `Stores - <State> / <store_code> - <city>` |
| Warehouse | `Store <code> - <city>` (fuel and merchandise can be separate if required) |
| Store manager / Contact | Operational contact; the existing portal link remains |
| Status | Active / closed / coming soon |

The website says 57 locations while the current import has 36; **confirm which
stores actually trade and which are future/closed**, then load the missing
stores before the accounting cutover.

### 3.3 Keep the portal's Customer identity, add a Store mapping

The support portal resolves a reporting manager as Contact -> Customer. Do not
break that. For accounting, add a mapping (or a dedicated `Store` master) that
links the existing Customer name to:

- `store_code`
- Cost Center
- Warehouse
- Company
- optional POS identifier (Gilbarco store/terminal code)

Do not use the Customer's AR ledger as the store's accounting identity.

---

## 4. Chart of Accounts and dimensions

### 4.1 One shared Chart of Accounts

Use the US CoA template as the base, then adjust with the company's accountant.
Keep it lean; do not create per-store accounts.

| Group | Example accounts |
|---|---|
| **Assets** | Bank - Operating, Bank - Payroll, Bank - Merchant, Undeposited Funds / Cash Clearing, Card Settlement Clearing, Fleet Card Clearing, Inventory - Fuel, Inventory - Merchandise, Inventory - Food/Deli, Accounts Receivable, Prepaid Expenses, Fixed Assets, Accumulated Depreciation |
| **Liabilities** | Accounts Payable, Sales Tax Payable - TX / UT / ND / AZ, Accrued Payroll, Payroll Taxes Payable, Credit Card Payable, Vendor ACH Clearing, Accrued Expenses, Loans |
| **Equity** | Owner's Equity, Retained Earnings, Drawings/Distributions |
| **Income** | Sales - Fuel, Sales - Convenience, Sales - Deli/Food, Sales - Other, Sales Discounts/Returns, Other Income |
| **COGS** | COGS - Fuel, COGS - Merchandise, COGS - Food, Fuel Variance/Shrinkage, Inventory Adjustments/Shrinkage, Freight |
| **Expenses** | Rent/Occupancy, Utilities (Electricity, Water, Gas, Waste), Repairs & Maintenance, Payroll & Payroll Taxes, Contract Labor, Supplies, Cleaning, Credit Card Fees, Bank Fees, Insurance, Licenses & Permits, Property Tax, Marketing, Professional Fees, Depreciation, Vehicle |

**Rules**

- Do **not** create an account per vendor or per vendor portal. Use Supplier
  Groups and the Supplier subledger.
- Do **not** create an account per store. Use Cost Centers.
- Add clearing accounts for the reality of fuel retail: card settlements, fleet
  cards, cash in transit, vendor portal ACH drafts.
- Sales tax liability accounts should be separated by **state filing
  jurisdiction**, because returns are filed per state. Montana has no state
  sales tax; Arizona uses TPT; Texas has state + local rates. Confirm every tax
  account and rate with the company's US accountant/tax preparer.

### 4.2 Cost Center hierarchy

```text
All Stores
├── Stores - Texas
│   ├── TX-01 - Store 55 - City
│   ├── TX-02 - Store 56 - City
│   └── ...
├── Stores - Utah
├── Stores - North Dakota
├── Stores - Arizona
├── Stores - Montana
└── Corporate / Admin
```

- Every P&L transaction must carry a store or Corporate Cost Center.
- Shared corporate expenses go to `Corporate / Admin`; allocate to stores only if
  store-level profitability needs them.
- Cost Center gives store **P&L**; Warehouse gives store **inventory quantity and
  valuation**. Do not promise a full per-store balance sheet from Cost Center
  alone — true store-level balance sheets need separate legal Companies or a
  deliberate allocation design.

### 4.3 Warehouse / POS / store operations

- One Warehouse per store (or one for fuel + one for merchandise if stock
  valuation needs separating).
- **Do not replace Gilbarco.** Gilbarco is the POS and fuel controller. ERPNext
  records daily summaries and inventory readings.
- If ERPNext POS is ever used for a small auxiliary sales stream, one POS Profile
  per store. Otherwise the store mapping is Cost Center + Warehouse + Store
  master.

---

## 5. Master data standards

### 5.1 Suppliers (replaces the custom Vendor layer over time)

The current `Vendor` / `Utility Provider` DocTypes were built because this
deployment had no AP ledger. With a Company and AP, move to standard
**Supplier** (or mirror custom Vendor -> Supplier) so Purchase Invoices,
payments, AP aging, statements and 1099 reporting work normally.

| Supplier field | Standard |
|---|---|
| Supplier name | Legal/portal name |
| Supplier group | Fuel Suppliers, Utility Providers, Local Vendors, Service Providers |
| Portal name / URL | Custom field; no passwords |
| Portal account number(s) | Per store, using the existing Store Vendor / Utility Provider table |
| `autopay_via_portal` | Checkbox: portal drafts payment (exclude from ERP payment-run suggestions) |
| Tax ID / W-9 | Where applicable; permission-restricted |
| Default payment terms | Net 30, due on receipt, etc. |
| Bank details | Only in ERP after verification; never changeable by AP clerk |

The existing store-vendor links (`Store Vendor`, `Store Utility Provider`) are
valuable data; keep the per-store account number with the store/vendor
relationship rather than flattening it.

### 5.2 Items, categories and POS mapping

- Create a small, stable hierarchy: `Fuel` (grades), `Convenience`, `Deli/Food`,
  `Other`, plus tender/payment types as clearing accounts (not items).
- Agree the Gilbarco department/PLU category mapping once; document it in this
  repo or a controlled ERP note.
- Do not attempt to map every SKU on day one. Start with category totals for
  daily sales; item-level sales/stock only where the stock valuation or margin
  analysis needs it.

### 5.3 Users and identities

- Named accounts for every Pakistan and US user; no shared logins.
- MFA/SSO where possible; IP allow-list/VPN for the Pakistan back office if
  practical.
- Role = job function; store scope = User Permissions on Cost Center/Warehouse
  (and Company). Never create a role named after a store.
- Portal logins live in a team password manager with audit/rotation, not in ERP
  fields or spreadsheets.

---

## 6. Daily sales pipeline: Gilbarco -> ERPNext

### 6.1 What the store sends

One **Store Day** record per store per business date, containing:

| Section | Fields |
|---|---|
| Identity | Store code, business date, POS terminal/Z number, shift/day |
| Sales | Gross sales by category: fuel grades, convenience, deli/food, other, discounts/returns |
| Tax | Sales tax collected by jurisdiction/rate (TX state/local, etc.) |
| Tenders | Cash, credit/debit card, fleet cards, other/third-party, totals |
| Cash/deposit | Cash counted, deposit slip/bank reference, over/short |
| Fuel | Gallons by grade, tank/meter readings, deliveries received if any |
| Attachments | Gilbarco Z-report / daily sales summary PDF or CSV, deposit slip |
| Sign-off | Store manager confirmation, Pakistan processor, supervisor, exception notes |

### 6.2 Intake and validation

1. Store closes the day in Gilbarco and exports/uploads the daily report (or the
   back office downloads it from the store's controlled share).
2. Pakistan processor creates/imports the Store Day record; the file is stored as
   a private attachment on that record (S3-backed via cloud storage).
3. Validation checks:
   - sales + tax = tender total;
   - cash tender - cash counted = cash over/short;
   - card/fleet totals match processor/portal settlement batch;
   - day is complete for every active store (missing-store report);
   - duplicate store/date is rejected;
   - Gilbarco tax totals match the ERPNext tax template for that state.
4. Supervisor verifies and submits; US finance/manager receives an exception
   queue and approves only exceptions. Posting creates the ERPNext journal /
   sales summary with the store Cost Center and clearing accounts.
5. Once posted, the Store Day is locked; corrections are posted as a new
   adjustment/reversal, never by editing history.

### 6.3 Posting model

- **Financial daily summary:** post a Journal Entry (or summary Sales Invoice if
  the accountant prefers) per store/day:
  - Dr Cash / Card Clearing / Fleet Card Clearing / Undeposited Funds
  - Cr Sales - Fuel / Convenience / Deli / Other
  - Cr Sales Tax Payable - State
  - Dr/Cr Cash Over/Short separately.
- **Inventory:** periodic Stock Reconciliation from fuel readings and merchandise
  counts. Move to item-level stock movements only after the category summary
  process is stable and the margin/shrink benefit justifies item setup.
- **Deposits/settlements:** match bank deposits and card-processor payouts against
  the clearing accounts; differences stay in an exception account until
  explained.
- **No auto-post from email or POS files.** The back office validates first; the
  ERPNext workflow enforces maker-checker.

### 6.4 Gilbarco export reality check

Before building the importer, the project must confirm with Gilbarco/Passport
what is available at each store:

- native scheduled export/API or back-office report (CSV/Excel/PDF/SFTP);
- daily sales by category/tender, tax, fuel volumes and tank readings;
- whether a single template can be standardised across all stores;
- fallback: an upload template the store/back office fills from the Z-report.

The plan does not assume an API exists. A standard CSV/Excel template + upload to
the Store Day record is the minimum viable pipeline; automation replaces the
manual upload later.

---

## 7. Vendor portals, AP and payments

### 7.1 Do not integrate all 72 vendors

Tier suppliers by volume and integration value:

| Tier | Examples | Approach |
|---|---|---|
| 1. High-volume fuel/strategic portals | Sunoco and major fuel suppliers | Portal statement/invoice export or EDI/API if offered; reconcile statement monthly; flag autopay |
| 2. Utilities and regular vendors | Utility providers, major suppliers | Email/portal PDF download; AP intake + approval; payment run or portal payment |
| 3. Local/low-volume vendors | Local maintenance, supplies | Email to AP intake or upload; standard AP process |

No separate ERPNext API connector for every portal. A portal is a supplier
attribute and a work instruction, not a ledger account.

### 7.2 AP intake

1. **Email intake:** point `accounting@solrisestores.com` at a dedicated AP
   folder/filter (for example `INBOX/ERP-AP`), or use a dedicated AP mailbox.
   Keep unrelated mail out of the intake folder. Disable full-INBOX pulling if
   it creates noise; the IMAP folder list on the Email Account should contain only
   the AP folder.
2. **Portal download:** AP clerk downloads invoice/statement from the portal and
   attaches it to a draft Supplier Invoice / AP intake record.
3. **Matching:** Supplier, store (Cost Center), account number, invoice number,
   date, amount, tax, payment terms. Flag portal autopay.
4. **Approval:** store/area confirms receipt/charge where needed; Finance
   Approver approves; segregation prevents the same person from creating and
   paying.
5. **Payment:** either portal/ACH (mark as paid when bank debit matches) or
   ERPNext Payment Entry/payment run. Never do both for the same invoice.
6. **Bank reconciliation:** match bank statement lines; portal autopay and card
   settlements are reconciled through clearing accounts.
7. **Monthly supplier statement reconciliation:** compare the portal statement to
   ERPNext AP aging/supplier ledger; investigate differences.

### 7.3 Portal register

Maintain a controlled supplier-portal directory inside ERPNext (Supplier fields
or a small custom table keyed by Supplier + store), with portal name, URL,
account number, statement cadence, autopay flag and last reconciliation date.
Do not keep a separate spreadsheet of portal credentials or logins.

---

## 8. Back-office operating model (Pakistan)

### 8.1 Boundary

- The Pakistan back office is the **shared services centre** for daily sales
  processing, AP intake, data quality and reconciliation.
- The Pakistan **surveillance/CCTV team is a separate function** with separate
  systems, access and retention. It does not get ERPNext accounts and no CCTV
  data or camera credentials are stored in ERPNext. If a store issue needs an
  incident reference, keep only a text reference in the support ticket.

### 8.2 Roles and location

| Function | Location | Main responsibility | ERPNext role baseline |
|---|---|---|---|
| Back-office supervisor | Pakistan | Verify/submit store days, daily exception review, AP quality, shift handover | Accounts User + custom workflow approver; read-only reports |
| Daily sales processor | Pakistan | Import/enter daily Store Day, attach Z-reports and deposit slips | Custom store-day creator/editor (draft only) |
| AP / portal clerk | Pakistan | Download portal invoices/statements, create draft AP intake, attach documents | Purchase User / Accounts User (draft); no payment |
| Reconciliation analyst | Pakistan | Bank/card/fleet clearing, cash over/short, vendor statements, missing-day report | Read + reconciliation docs; no master data |
| Back-office manager | Pakistan | Roster, SLAs, escalation, quality sampling | Read reports; Workflow escalation |
| Store manager | US | Store close confirmation, cash deposit, stock counts, expense approval | Store-scoped reader + limited operational docs |
| Area / Regional manager | US | Reviews stores in their region | Read reports for assigned Cost Centers |
| Finance approver / Controller | US | AP approval, journals, tax review, month-end close | Accounts Manager / Finance Approver |
| Treasury | US | Bank accounts, payment release, bank reconciliation sign-off | Accounts Manager + bank permissions |
| System manager | US/IT | Configuration, upgrades, access, backups | System Manager (max 1-2 people) |
| Surveillance operator | Pakistan | CCTV monitoring | **No ERPNext account** |

Role design rule: **function role + store scope**. Do not create a role per store
or a role per vendor.

### 8.3 Daily rhythm and time zone

US Central/Eastern is behind Pakistan (PKT is UTC+5). A US store day closes in
the US evening and is processed in Pakistan the next morning.

| Time (PKT) | Activity |
|---|---|
| Morning | Download/collect prior US business day reports; check every active store has a report |
| Morning | Enter/import Store Days, attach Z-reports/deposit slips, run validation checks |
| Midday | AP intake: download portal invoices/statements, create draft records, match to stores/suppliers |
| Afternoon | Supervisor verification; exception queue; post/route approvals |
| US morning / PKT evening | US finance/area managers review exceptions and approve; overlap window for calls |
| Weekly | Bank/card/clearing reconciliation, vendor statement follow-up, missing-document chase |
| Monthly | Sales tax preparation pack, AP reconciliation, store P&L review, close checklist |

Define explicit SLAs:

- Store Day entered and validated by **X hours** after US close; supervisor
  verification same day.
- Missing report escalated to store/area manager by **X+2 hours**.
- AP invoices entered within 24 hours of receipt; exception ageing reviewed weekly.
- Month-end close completed by business day **N** (e.g. day 5); period locked
  after Controller sign-off.

### 8.4 Controls

- Maker-checker on Store Day posting, AP invoices, journal entries and master data.
- Store Day and AP documents cannot be edited after posting; use reversal/adjustment.
- Period lock after close; only Controller can reopen with an audited reason.
- No deletion of posted accounting records; use cancellation/reversal workflow.
- Segregation: no one person can (a) create a supplier, (b) approve a payment and
  (c) release the bank payment.
- Named users, MFA, least privilege, access review when staff leave; no shared
  team logins; no direct database/SSH access from Pakistan.
- Portal passwords in a team password manager with audit; never in Slack/chat,
  ERP fields or spreadsheets.
- Sample audit: US Controller reviews a sample of Store Days and AP entries
  weekly/monthly.

### 8.5 Transition from Google Sheets

1. **Inventory every workbook/tab** and map each to an ERPNext object
   (store master, daily sales, deposits, AP, petty cash, payroll, inventory,
   reporting).
2. **Freeze a cutover date.** Before it: open balances and open vendor invoices
   are extracted and loaded with an accountant-approved opening entry. Older
   history is archived read-only, not re-keyed into ERPNext.
3. **Parallel run** for the pilot stores: Sheets and ERPNext run side by side for
   2-4 weeks; reconcile daily differences; fix mapping before scale.
4. **Cut over one function at a time**: store master -> daily sales -> AP ->
   inventory/reporting. No big-bang switch.
5. After sign-off, remove write access to Sheets and keep a read-only archive.
   ERPNext is the only ledger; a lost sheet can no longer lose the books.

---

## 9. Reporting, KPIs and month-end close

### 9.1 Daily and weekly views

- **Store Day completeness** — every active store/date posted; missing list.
- **Store daily scorecard** — sales by category, fuel gallons, tax, cash/card/fleet
  tenders, cash over/short, deposit status, exceptions.
- **Cash & clearing position** — undeposited funds, card clearing, fleet clearing,
  vendor ACH clearing.
- **AP dashboard** — invoices due, exceptions, portal autopay, aging by supplier
  group.
- **Fuel / inventory** — readings vs book, variance/shrinkage, deliveries.
- **Back-office SLA** — entry lag, verification lag, exception ageing.

### 9.2 Monthly close pack

- P&L by store Cost Center and by state/region.
- Balance sheet (Company level), cash and bank reconciliation.
- Sales tax liability by state reconciled to Gilbarco and ERPNext tax lines.
- AP aging reconciled to vendor portal statements; accrued expenses.
- Inventory valuation and fuel variance.
- Store scorecard and exception report.
- Close checklist with preparer/reviewer/sign-off dates; period lock.

### 9.3 Success measures (definition of done)

| Measure | Target |
|---|---|
| Write access to Google Sheets for the ledger | None after cutover |
| Store Days posted within SLA | 100% by target cutoff |
| Store Days posted from Gilbarco source without retyping | ≥ 95% |
| Bank/card/fleet clearing reconciled | Weekly, 100% of accounts |
| AP invoice approval turnaround | Within 48 hours |
| Month-end close | By business day 5 |
| Restore test | Quarterly, RTO/RPO agreed and evidenced |
| Audit exceptions | Reviewed and closed monthly |

---

## 10. Implementation roadmap

Weeks are indicative and depend on how quickly the store list, legal structure,
Gilbarco exports and accountant sign-off are available.

| Phase | Duration | Deliverables | Exit criteria |
|---|---|---|---|
| **0. Discovery and decisions** | 1-2 weeks | Legal entity map; reconciled 57-store list with store codes; CoA/tax sign-off with accountant; list of vendor portals and Gilbarco export capabilities; inventory of existing Sheets | Signed-off store master, CoA and cutover scope; pilot store(s) chosen |
| **1. Foundation** | 2-3 weeks | ERPNext Company; CoA; Cost Centers; warehouses; tax templates; bank accounts; Supplier migration plan; roles/users/MFA; backup restore rehearsal | One Company transacting; pilot store Cost Center/Warehouse ready; roles tested |
| **2. Daily sales pilot** | 3-4 weeks | Store Day intake + validation; Gilbarco report template; pilot stores daily summary posting; deposit/card clearing; parallel run with Sheets | 2-4 pilot stores posted daily; no unexplained differences for 2 consecutive weeks |
| **3. AP and vendor portals** | 3-4 weeks | Supplier register + portal metadata; accounting@ AP folder intake; Purchase Invoice/approval workflow; portal autopay controls; bank reconciliation | Pilot invoices posted and paid once; AP aging matches portal statements; bank rec current |
| **4. Rollout and inventory** | 4-6 weeks | Remaining stores; fuel readings/stock reconciliation; merchandise counts; regional reporting; Pakistan team training and SLAs | All active stores live; inventory variances explained; back office operates from ERPNext only |
| **5. Close, reporting and decommission** | 2-3 weeks | Month-end close checklist; store P&L dashboard; tax pack; internal audit sample; Sheets read-only archive | First ERPNext month-end closed; Sheets write access removed; audit sign-off |

---

## 11. Backup, continuity and security

- **Database:** RDS automated backups + point-in-time recovery (35 days). Keep the
  existing schedule and verify restores quarterly.
- **Files/media:** S3 versioned bucket for receipts, Z-reports, invoices and
  attachments; private files only.
- **Configuration as code:** CoA, roles, workflows, fixtures and scripts in this
  repo; no manual-only setup that cannot be rebuilt.
- **No ledger in Sheets:** a sheet may be an import template, but the posted
  record lives in ERPNext with an audit trail. Archive historical sheets
  read-only in a controlled storage location.
- **Access:** least privilege, named users, MFA, no shared passwords, periodic
  access review; Pakistan back-office access restricted to ERPNext UI/API needed
  for its roles (no SSH/database/admin).
- **Email:** keep `accounting@` secure with MFA; scope IMAP sync to a dedicated
  AP folder; validate attachments before posting.
- **Surveillance:** separate network, NVR/cloud accounts and retention; no
  ERPNext roles; handle any exported clip/incident outside ERPNext.

---

## 12. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Gilbarco cannot export a usable daily report at some stores | Confirm in Phase 0; standard upload template from the Z-report; pilot before store-wide rollout |
| Wrong store/legal entity mapping | Signed-off store master; store code on every record; missing-store daily report |
| Vendor portal autopay paid twice | `autopay_via_portal` flag on Supplier; exclude from ERP payment run; reconcile bank debits to invoices |
| Sales tax mismatch between POS and ERP | Independent tax table per state; daily reconciliation; accountant review before filing |
| Pakistan/US time-zone delays | Fixed cut-off/SLA; overlap window; escalation path; exception queue rather than holding all processing |
| Manual re-keying creeps back in | No ledger in Sheets; Store Day import from Gilbarco; measure source-to-ERP touch rate |
| Shared logins or portal passwords leaked | Named users + MFA; password manager; no secrets in ERP or chat; access review |
| Historical Sheets lost during migration | Freeze cutover date; export/archive all workbooks read-only; opening balances signed off by accountant |
| Scope creep into CCTV/IT | Written boundary in this plan; surveillance separate; any link is only a ticket reference |

---

## 13. Decisions needed before build

1. **Legal structure:** one Company for all stores, or one per LLC/EIN? Which
   stores belong to which entity?
2. **Active store list:** confirm the 57 website locations vs current 36 ERP
   records; which Texas stores are live now and which are future/closed?
3. **Pilot scope:** which 2-4 stores (state/city) and which month start?
4. **Gilbarco model and exports:** what daily report/API/back-office export is
   available at each store? Who owns the POS relationship?
5. **Tax and CoA sign-off:** US accountant/CPA to approve CoA, tax accounts,
   sales tax mapping per state, fuel tax treatment and opening balances.
6. **Vendor portal register:** which portals are used, who owns credentials, which
   vendors are autopay/ACH, and which need statement reconciliation first.
7. **Cutover date and historical scope:** which open invoices/balances move;
   historical sheets archived, not re-keyed.
8. **Pakistan team roster and authority:** who can submit, who can approve, who
   handles exceptions, and who owns the process document.
9. **Approval authority in the US:** store manager vs area manager vs Controller;
   payment release authority.
10. **Payroll/HR scope:** which employees are in HRMS/payroll and which entity
    pays the Pakistan team.

---

## Appendix A - Daily Store Day fields (starter template)

```text
store_code                  TX-01
business_date               2026-12-22
pos_terminal / z_number     Passport-01 / Z-000123
gross_sales_fuel            ...
gross_sales_convenience     ...
gross_sales_deli            ...
gross_sales_other           ...
discounts_returns           ...
sales_tax_collected         (by rate/jurisdiction)
tender_cash                 ...
tender_card                 ...
tender_fleet_card           ...
tender_other                ...
cash_counted / cash_deposit ...
cash_over_short             (calculated)
fuel_gallons_by_grade       ...
tank_readings               ...
deliveries_received         ...
attachment_z_report         File: ...
attachment_deposit_slip     File: ...
store_confirmation          Store manager + timestamp
prepared_by                 Pakistan processor
verified_by                 Pakistan supervisor
posted_entry                ERPNext Journal/Sales reference
status                      Draft -> Prepared -> Verified -> Posted
```

## Appendix B - Google Sheet function -> ERPNext replacement map

| Current sheet / tab | Replace with |
|---|---|
| Store list / contact list | Store master + Cost Center/Warehouse mapping; existing Customer/Contact for portal |
| Daily sales tab | Store Day record -> ERPNext daily summary posting + attachment |
| Cash deposit / card settlement tab | Bank/cash and clearing reconciliation in ERPNext |
| Vendor list / account numbers | Supplier + Store Vendor / Store Utility Provider child tables |
| AP / vendor invoices tab | Purchase Invoice / AP intake -> approved Purchase Invoice + Payment Entry |
| Petty cash / expense tab | Expense Claim / Journal Entry with store Cost Center |
| Inventory / fuel readings tab | Warehouse stock + Stock Reconciliation/readings |
| Monthly P&L tab | ERPNext P&L by Cost Center / state Region |
| Petty cash / misc trackers | Controlled ERPNext DocType or report; archive Sheets read-only |
| CCTV / surveillance | **Keep outside ERPNext**; separate system and team |

## Appendix C - What not to do

- Do not create a Company per store; do not create a CoA per store.
- Do not keep the accounting ledger in Google Sheets "just for now" after cutover.
- Do not give the Pakistan back office System Manager, payment release or master
  data approval rights.
- Do not let ERPNext pull the entire shared mailbox automatically into accounting
  documents; scope IMAP to the AP folder and validate in the intake queue.
- Do not store vendor portal passwords in Supplier records, chat or sheets.
- Do not attempt to replace Gilbarco or build 72 portal integrations before the
  pilot proves the process.
- Do not put CCTV/surveillance access, footage or credentials into ERPNext.
