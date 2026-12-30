# 24 - Store licensing: scanned copies, extraction, dedupe and status

Store licenses and permits (sales tax, payroll tax, business, liquor, health,
fire, tobacco, ...) are kept as a dedicated `Store License` record, one row per
license, with the scanned copy attached so it can be found, previewed and
printed when needed.

Read alongside [`docs/18-stores.md`](18-stores.md) (stores are `Customer`
records with linked `Address` records) and [`docs/20-vendors.md`](20-vendors.md)
(the vendor/utility masters).

| | |
|---|---|
| DocType | `Store License` (`store`, `license_type`, `license_number`, `issue_date`, `expiry_date`, `status`, `scanned_copy`, ...) |
| Page | `Licensing` workspace + `Store License` list; "Upload Scanned License" button on the list |
| Software | `solrise_erp/licensing.py` (import, dedupe, workspace, status job), `solrise_erp/licensing_parse.py` (pure text parsing), `solrise_erp/public/js/licenses.js` (preview/print/upload) |
| OCR | Reuses `solrise_erp.invoice_intake.extract` (PDF text layer, Tesseract OCR, optional vision fallback) |
| Status | Deployed |

---

## 1. What a Store License holds

| Field | Purpose |
|---|---|
| `store` | Link to `Customer` (`Solrise NN`); the store address is copied into `store_address` |
| `license_type` | `Sales Tax`, `Payroll Tax`, `Business License`, `Liquor License`, `Health Permit`, `Fire Permit`, `Sign Permit`, `Tobacco License`, `Weights & Measures`, `Other` |
| `license_title` | Short title, e.g. `UT Sales Tax` |
| `state` | State / jurisdiction (two-letter code when extracted) |
| `issuing_authority` | Department / commission / city printed on the document |
| `license_number` | License / permit / registration number |
| `issue_date`, `expiry_date` | Effective / expiry dates |
| `status` | `Active`, `Expiring Soon` (within 30 days), `Expired`, `No Expiry` - computed on save and refreshed daily |
| `scanned_copy` | Attach: the scanned PDF or image, previewed on the form with Print / Open controls |
| `file_sha256` | Hidden hash of the scanned file, used to reject the same file twice |

Names are `LIC-<year>-<#####>` (`By script`). List view shows store, type,
state, license number, expiry date and status; the list supports standard
filters for store, type, state, expiry and status.

## 2. Uploading a scanned PDF (extract + create)

On the `Store License` list page, **Upload Scanned License** opens the standard
multi-file uploader:

1. The uploaded PDF/image is uploaded as a private `File`.
2. `solrise_erp.licensing.import_scanned_license` reads the bytes and extracts
   text with the same engine as invoice intake: PDF text layer first, then
   Tesseract OCR (and the configured vision fallback when available).
3. `licensing_parse.parse_license` pulls out the license type (keyword rules),
   license number, issue/expiry dates (several US date formats), issuing
   authority and state.
4. The store is resolved from the document: `Solrise NN` (or `Solrise NN LLC`)
   store number, otherwise the linked store `Address` (street number must
   match). If the document has no state, the store's address state is used.
5. If the details do not match an existing license, a `Store License` is
   created, the uploaded `File` is linked to it (`attached_to_doctype/name/field`)
   and the response reports the new record.

If the store or fields cannot be read, the response reports the reason and the
extracted values so the file can be entered manually (or re-uploaded).

On the form itself, attaching a scan and pressing **Extract Details** fills any
blank fields from the selected file without saving.

## 3. No duplicates

An existing record is returned instead of inserting a second one:

* **Same file bytes** - `file_sha256` matches an existing `Store License`.
* **Same license details** - same store + license type + normalized license
  number; when no number was read, same store + license type + state + matching
  expiry (or issue) date; with no number and no dates, same store + type + state.
* `StoreLicense.validate()` runs the same check on manual save and refuses a
  duplicate with a link to the existing record.

The orphan upload is deleted when an import resolves to an existing license or
fails, so rejected uploads leave no stray `File` records.

## 4. Preview and print

`public/js/licenses.js` renders the attached scan in the form's Preview field:

* images are shown inline with **Print** (opens a print window containing the
  image) and **Open** links;
* PDFs are embedded with **Open / Print** and **Open in new tab**;
* other file types show an open link.

## 5. Workspace and permissions

* `solrise_erp.licensing.ensure_licensing_workspace()` creates/refreshes the
  **Licensing** workspace (shortcuts: Store Licenses, Stores; links to both) on
  every migrate, and the **Stores** workspace also links to Store License.
* `store_license` DocType permissions: Accounts Manager, HR Manager,
  Solrise Admin and System Manager (print enabled).
* The daily `0 1 * * *` scheduler job `solrise_erp.licensing.refresh_statuses`
  keeps `status` current as expiry dates pass.

## 6. Phase status

| Phase | Deliverable | Status |
|---|---|---|
| 1 | `Store License` DocType, `Licensing` workspace, list/form UI, preview/print | done |
| 2 | Scanned-PDF upload with text/OCR extraction, store resolution, dedupe | done |
| 3 | Daily expiry status refresh and verify checks | done |
| 4 | (optional) expiry reminder alerts to accounts / store managers | not started |
