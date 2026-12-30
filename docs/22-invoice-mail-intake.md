# 22 - Invoice intake from the accounting mailbox

Vendor and utility bills arrive as email attachments to
`accounting@solrisestores.com`. This document describes the pipeline that pulls
those attachments, remembers what it has already stored, reads each invoice
(including scanned images) and creates the matching `Vendor Invoice` against the
right vendor / utility provider and store.

Read alongside [`docs/20-vendors.md`](20-vendors.md) (the `Vendor`,
`Utility Provider` and `Vendor Invoice` DocTypes) and
[`docs/18-stores.md`](18-stores.md) (stores are `Customer` records with linked
`Address` records).

| | |
|---|---|
| Jobs | `pull_invoice_mail` (twice daily, `0 8,20 * * *`), `process_invoice_intake` (twice daily, `0 9,21 * * *`, also enqueued after a pull), `check_invoice_deadlines` (daily, `0 7 * * *`) |
| New DocTypes | `Email Attachment Intake`, `Email Intake Source`, `Mail Intake Cursor` |
| Settings | **Invoice Intake** section on `Solrise Settings` |
| Code | `solrise_erp/invoice_intake/` (`matcher.py`, `extract.py`, `imap_client.py`, `processor.py`) |
| OCR runtime | Tesseract + `poppler-utils` in the image; Python packages in `pyproject.toml` |

---

## 1. The shape of the pipeline

```mermaid
flowchart TD
    A[pull_invoice_mail<br/>08:00 and 20:00] --> B[IMAP readonly: accounting@<br/>UID cursor + lookback]
    B --> C{PDF or image<br/>attachment?}
    C -->|no| X[Skip]
    C -->|yes| D[SHA-256 of attachment bytes]
    D --> E{SHA-256 already in<br/>Email Attachment Intake?}
    E -->|yes| F[Record another source email<br/>store NOTHING new]
    E -->|no| G[Create private File (S3)<br/>+ Intake row: Pending]
    G --> H[process_invoice_intake]
    H --> I[PDF text layer, else Tesseract OCR,<br/>else optional Vision LLM]
    I --> J[Extract amount and invoice date]
    J --> K[Resolve store and<br/>vendor / utility provider]
    K --> L{Confident, and party<br/>linked to store?}
    L -->|yes| M[Create Vendor Invoice<br/>receipt = stored File, due_date]
    L -->|no| N[Status Needs Review<br/>reason + extracted text kept]
    M --> P[check_invoice_deadlines<br/>daily 07:00]
    P --> Q{Due within window<br/>and not flagged yet?}
    Q -->|yes| R[Flag invoice<br/>+ create Issue assigned to<br/>hr@solrisestores.com]
```

Two properties matter most:

* **A file is stored once.** The SHA-256 of the attachment is the dedupe key.
  A second email carrying the same bytes only adds a row to the intake row's
  `sources` child table; no second `File`, no second `Vendor Invoice`.
* **Nothing is guessed into an invoice.** When the store or the party cannot be
  resolved, or the party is not linked to that store, the row stays
  `Needs Review` with the reason and the extracted text so an accountant can
  finish it.

## 2. DocTypes

### 2.1 `Email Attachment Intake` — the ledger and dedupe authority

One row per **unique attachment content** (`sha256` is unique).

```
sha256            Data (unique, required)
status            Select: Pending / Processed / Needs Review / Ignored / Error
confidence        Float
attachment_name   Data
file              Link -> File          (private, stored on S3 by cloud_storage)
email_account     Link -> Email Account
message_id        Data
sender            Data
subject           Data
received_on       Datetime
sources           Table -> Email Intake Source
vendor_type       Select: Vendor / Utility Provider
vendor            Dynamic Link -> vendor_type
store             Link -> Customer
invoice_date      Date
due_date          Date
amount            Currency
invoice           Link -> Vendor Invoice
processed_on      Datetime
review_reason     Small Text
extracted         Code (JSON: method, error, fields, targets, confidence)
extracted_text    Long Text             (capped at 50,000 chars)
```

### 2.2 `Email Intake Source` — additional emails for the same file

Child table of `Email Attachment Intake`: `message_id`, `sender`, `subject`,
`received_on`. When the same attachment arrives in a second mail, its email
details land here instead of duplicating the stored File.

### 2.3 `Mail Intake Cursor` — where the IMAP scan left off

`email_account`, `folder`, `uidvalidity`, `last_uid`, `last_run`, `last_error`.
A change in `UIDVALIDITY` resets `last_uid` so a recreated folder is rescanned.
The cursor is advanced only after a message has been fully stored; a failure
leaves the cursor at the failed message and the next run retries it. Attachment
dedupe makes that retry safe.

### 2.4 `Solrise Settings` — **Invoice Intake** section

| Field | Default | Meaning |
|---|---|---|
| `enable_invoice_intake` | `0` | Master switch for both jobs |
| `intake_email_account` | *(blank -> `Solrise Accounting`)* | `Email Account` used for IMAP |
| `intake_folder` | `INBOX` | Mailbox folder scanned |
| `intake_lookback_days` | `7` | First run only: how far back to look |
| `intake_max_messages_per_run` | `50` | Batch cap per pull |
| `intake_max_process_per_run` | `50` | Batch cap per processing run |
| `intake_ocr_engine` | `Auto` | `Auto`, `Tesseract`, `Vision LLM` or `Off` |
| `intake_min_confidence` | `0.75` | Below this, the row goes to Needs Review |
| `intake_process_immediately` | `1` | Enqueue processing right after a pull |
| `disable_invoice_deadlines` | `0` | Check to turn the daily deadline check off |
| `invoice_deadline_days` | `5` | Flag invoices due within this many days (overdue included) |
| `invoice_deadline_assignee` | `hr@solrisestores.com` | User the deadline Issue is assigned to |

The account's password is read from the `Email Account` record
(`doc.get_password("password")`); it is never copied into settings or logs.

## 3. Job 1 — `pull_invoice_mail` (twice daily)

1. Returns quietly unless `enable_invoice_intake` is on.
2. Resolves the `Email Account` (default `Solrise Accounting`) and connects to
   its IMAP server with `imaplib.IMAP4_SSL` (port 993 by default). Only the
   server host, port, mailbox and stored password are used.
3. Opens the folder **read-only** (`SELECT ... readonly=True`) and fetches
   bodies with `BODY.PEEK[]`. This never sets `\Seen`: the shared mailbox is
   not consumed (docs/19 section 4).
4. Searches `UID <last_uid+1>:*`. On a first run (`last_uid == 0`) it uses
   `SINCE <today - intake_lookback_days>` instead, so a 620-message backlog is
   not ingested in one go.
5. Parses each message (stdlib `email`) and keeps PDF / JPG / PNG / TIFF / WebP
   attachments above 1 KiB; small inline signature images are ignored.
6. For each attachment:

   * computes `sha256` and looks it up in `Email Attachment Intake`;
   * if present: appends the email to that row's `sources` (if not already
     there) and stores nothing;
   * if absent: inserts the intake row, creates a **private** `File` attached
     to it (which goes to the configured S3 media bucket as usual), and links
     the File back onto the row. The stored file name is prefixed with the
     content hash (`<sha12>-<original>`) so two different invoices that share a
     file name (e.g. several `BLOP25A1.pdf`) are not merged as versions by
     `cloud_storage`. When the same bytes already exist as another File (for
     example Frappe's own Communication attachment), a File record is copied
     to point at the same `file_url` - no new S3 object, and the original
     attachment is left untouched;
   * advances the cursor and commits per message.
7. When at least one new file was stored and `intake_process_immediately` is
   on, enqueues `process_invoice_intake` on the `long` queue.

A Redis lock prevents two pulls from overlapping.

## 4. Job 2 — `process_invoice_intake`

Processes `Pending` (and `Error`) intake rows, bounded by
`intake_max_process_per_run`. For each row:

### 4.1 Read the stored file

`File.get_content()` returns the bytes whether the file is on S3 or local.

### 4.2 Text extraction (`extract.py`)

Order of attempts, controlled by `intake_ocr_engine`:

1. **PDF with a text layer** — `pdfplumber` (fallback `pypdf`). Most vendor
   e-bills are digital PDFs; no OCR is needed.
2. **Scanned PDF / image** — PDF pages are rasterised with `pdf2image`
   (`pdftoppm` from `poppler-utils`) and read with **Tesseract**
   (`pytesseract` + `Pillow`). Local and free; nothing leaves the server.
3. **Optional Vision LLM** (`Vision LLM`, or an `Auto` fallback when Tesseract
   is unavailable) — reuses the OpenAI-compatible client in
   `solrise_erp.assistant.engine.complete` with the provider configured in
   `Solrise Settings`. It sends the invoice image to that provider, so it is
   deliberately opt-in.

A missing OCR runtime is not a crash: the row becomes `Needs Review` with the
reason in `extracted.error`, and PDFs with a text layer still flow.

### 4.3 Field extraction

From the extracted text:

* **Amount** — the money value after `total due`, `amount due`, `balance due`,
  `invoice total`, `total amount`, `grand total`, `amount payable`, or `total`
  (last such line wins); falls back to the largest decimal money value.
* **Invoice date** — a date next to `invoice date`, `bill date`,
  `statement date`, or `date`; falls back to the first date on the page.
  Supports `MM/DD/YYYY`, `YYYY-MM-DD`, `December 22, 2026`, `22 December 2026`.
* **Due date** — a date next to `due date`, `payment due`, `due on`, `pay by`
  or `due`. When the invoice does not print one, it is derived from the store's
  terms for that party (falling back to the vendor/provider `default_terms`):
  `30 Day EFT` -> +30 days, `Net 15` -> +15 days, `COD` -> same day, and
  `10th of Next Month EFT` -> the 10th of the following month.

### 4.4 Store resolution (name, account number, or address)

In confidence order:

1. **Store name token** — `SOLRISE 25` / `Solrise 25` / `SOLRISE#25` in the
   filename, then the subject, then the body. Exactly one number must appear in
   that source; more than one is reported ambiguous. The number maps to the
   `Customer` `Solrise NN`.
2. **Per-store account number** — paired with a candidate vendor/utility: the
   document text is scanned for the `Service Vendor.account_number` /
   `Store Utility Provider.account_number` of that party; if exactly one store
   matches, it wins. Account numbers are normalised to alphanumerics and must
   be at least 4 characters.
3. **Store address** — scoring against `Address` records linked to Customers:
   the street number must appear; street tokens are normalised
   (`RD/ROAD`, `ST/STREET`, `AVE/AVENUE`, `N/NORTH`, ...); ZIP or city adds
   weight; state adds a little. A tie or a near-tie between two stores is
   ambiguous.

### 4.5 Vendor / utility provider resolution

Every `Vendor` and `Utility Provider` name is folded (case, punctuation,
`&` -> `and`, legal suffixes such as `Inc`, `LLC`, `Co`, `Company`, `dba`
tails) and matched against the document text plus filename, subject and sender.
Matches are boosted by:

* an exact sender address match to the party's `email`;
* the sender's email domain matching the party's email domain;
* being linked to the already-resolved store.

The best candidate must clear `0.55` internally and not tie with another
candidate. The matched master decides `vendor_type` (`Vendor` or
`Utility Provider`).

### 4.6 Create the `Vendor Invoice` or hold for review

An invoice is created only when:

* extraction produced text;
* store and party are both resolved;
* `confidence >= intake_min_confidence`;
* the party is in the store's `service_vendors` / `utility_providers` table
  (the same rule `VendorInvoice.validate()` enforces).

The invoice is created with `vendor_type`, `vendor`, `store`, `invoice_date`,
`amount`, `receipt = file.file_url`, and provenance in `notes` (account,
sender, subject, message-id, extraction method). The intake row is linked to
the invoice and marked `Processed`. It appears automatically in the existing
invoices panel on the store and vendor forms.

Any failed condition marks the row `Needs Review`, stores `review_reason`,
`extracted` and `extracted_text`, and leaves it for an accountant. A
`Needs Review` row is never re-picked automatically - use the manual method
below after fixing the cause (e.g. linking the vendor to the store).

### 4.7 Deadline check (`check_invoice_deadlines`)

`Vendor Invoice` now carries `due_date`, `deadline_flagged` and
`deadline_issue` (docs/20 section 8). The daily job:

1. Selects `Vendor Invoice` rows whose `due_date` is today plus
   `invoice_deadline_days` or earlier (overdue invoices are included) and whose
   `deadline_flagged` is still 0.
2. Creates an `Issue` (once only) with the invoice details and a link back to
   the invoice, sets `solrise_department = HR` (which keeps the maintenance
   support rotation from re-assigning it), and sets a safe priority (`High`
   when available). The subject carries the due date, vendor, store **and
   amount**, so two different invoices for the same vendor/store/date stay
   distinct. Before creating, the job reuses any Issue already linked to the
   invoice, already carrying the same subject, or whose description names the
   invoice - a second alert is skipped and the invoice is linked to the
   existing one. The Issue is marked `solrise_invoice_deadline = 1` and the
   `after_insert` / `on_update` hooks strip the support SLA
   (`service_level_agreement`, `agreement_status`, `response_by`,
   `resolution_by`, ...), because ERPNext otherwise applies the default Issue
   SLA and the alert reads "Service Level Agreement Failed".
3. Assigns the Issue to `invoice_deadline_assignee` (default
   `hr@solrisestores.com`) via `assign_to.add` with the assignment notification
   on, the same mechanism the customer portal uses. A missing/disabled user is
   logged; the Issue is still created.
4. Marks the invoice `deadline_flagged = 1` and links `deadline_issue`, so the
   next run does not raise a second Issue.

A Redis lock prevents two runs overlapping; each invoice commits on its own, so
one failure cannot stop the rest. Manual invoices entered in the Desk are
covered too once their `due_date` is filled.

### 4.8 Manual action: process an already-uploaded file

An existing `File` (for example the operator's reference file
`/app/file/6a111b190b` containing `SOLRISE 25`) can be run through the same
pipeline without waiting for an email:

```bash
bench --site erp.solrise.online execute \
  solrise_erp.invoice_intake.processor.process_file --args '["6a111b190b"]'
```

or `POST /api/method/solrise_erp.invoice_intake.processor.process_file` with
`file_name`. It is whitelisted for `System Manager`, `Solrise Admin` and
`Accounts Manager`. The same SHA-256 dedupe applies, so if the bytes are
already in the ledger, the existing row is used.

## 5. Scheduling

`hooks.py`:

```python
scheduler_events = {
    "cron": {
        "*/15 * * * *": ["solrise_erp.tasks.check_sla_breaches"],
        "0 * * * *": ["solrise_erp.tasks.escalate_stale_tickets"],
        "0 8,20 * * *": ["solrise_erp.invoice_intake.processor.pull_invoice_mail"],
        "0 9,21 * * *": ["solrise_erp.invoice_intake.processor.process_invoice_intake"],
        "0 7 * * *": ["solrise_erp.invoice_intake.deadlines.check_invoice_deadlines"],
    },
    "daily": [...],
}
```

Two pull runs a day (08:00 and 20:00), two processing runs (09:00 and
21:00), and one deadline check at 07:00. The scheduler runs in server time;
change the hours if the back office should align them to a different zone. All
jobs are idempotent and guarded by a Redis lock.

## 6. Deployment

* `apps/solrise_erp/pyproject.toml`: `pytesseract`, `pdfplumber`, `pypdf`,
  `Pillow`, `pdf2image`.
* `infra/image/Containerfile`: `apt-get install -y tesseract-ocr poppler-utils`
  and an import check for the Python packages.
* Rebuild/push the image, then deploy (docs/15).

Without the image rebuild, the code still deploys: PDFs with a text layer are
processed, scanned attachments wait in `Needs Review`, and
`verify_app_layer.py` warns that the OCR runtime is missing.

## 7. Build phases

| Phase | Deliverable | Status |
|---|---|---|
| 1 | This document, the three DocTypes, `Solrise Settings` fields + defaults | done |
| 2 | `invoice_intake` package: pure `matcher.py` and `extract.py` helpers | done |
| 3 | IMAP pull job with hash dedupe, cursor, read-only mailbox access | done |
| 4 | OCR/extraction + matching + `Vendor Invoice` creation + manual `process_file` | done |
| 5 | Scheduler hooks, OCR image/pyproject changes, tests, verify checks | done |
| 6 | Due-date extraction/derivation, `Vendor Invoice` deadline fields, `check_invoice_deadlines` job creating and assigning an Issue to `hr@solrisestores.com` | done |

## 8. Operational notes and limits

* **Mail is left unread.** The pull selects the folder read-only and uses
  `BODY.PEEK[]`; no message is marked `\Seen`, moved or deleted.
* **First run is bounded.** A blank cursor uses `SINCE today - lookback_days`.
  Increase `intake_lookback_days` deliberately to pull older mail.
* **Review queue.** `Email Attachment Intake` list filtered by
  `status = Needs Review` is the accountant's work list; open a row to read
  `review_reason`, `extracted` and `extracted_text`, fix the master data (for
  example add the vendor to the store's Vendors tab), then reprocess with the
  whitelisted method or create the invoice by hand.
* **Privacy.** Tesseract runs locally. The optional Vision LLM fallback sends
  the invoice image to the provider configured in `Solrise Settings`; leave it
  off unless that is acceptable.
* **Same bytes, one record.** Deleting the intake row and resending the same
  email will store the file again - the ledger row, not the mailbox, is the
  dedupe authority.
* **Deadline issues.** `Vendor Invoice` shows `Deadline Flagged` and
  `Deadline Issue`; clearing `deadline_flagged` (or creating a fresh invoice)
  lets the job flag it again. The Issue is assigned to the configured user and
  filtered to the HR department. Reassign the Issue and clear
  `deadline_flagged` if the ownership changes.
* **No OCR dependencies yet?** The build adds them; until the image is
  rebuilt, use `intake_ocr_engine = Auto` with digital PDFs, or set `Off`.
