# 19 - Email: mail server configuration

The site sends as **`support@solrisestores.com`** over **`mail.solrisestores.com:465`
(implicit TLS)**. This is the account Frappe uses for every notification, the
per-desk report mail, and password resets. It is meant to have replaced `info@`
on 2026-10-08 - the reports belong to the support desk, and a reply to a ticket
should land there - but the `support@` credentials supplied were **rejected**
(`535 authentication failed`), so the working `info@` account is still in place.
`SL_EMAIL_ID` already defaults to `support@`; re-run the script with the right
password (docs/19 section 6).

Last updated: 2026-12-22. The `accounting@` mailbox was added with IMAP and SMTP
enabled (section 2.1).

---

## 1. The trap this doc exists to prevent

In this Frappe version the outgoing SSL flag is **`use_ssl_for_outgoing`**;
the bare **`use_ssl`** field drives the *incoming* (IMAP/POP3) side only.

`EmailAccount.sendmail_config()` reads:

```python
"use_ssl": cint(self.use_ssl_for_outgoing),
"use_tls": cint(self.use_tls),
```

So setting `use_ssl = 1` for SMTP looks correct on the form and does nothing.
Frappe then dials port **465 in plaintext**, the server drops the connection, and
`validate_smtp_conn()` reports:

```
Invalid Outgoing Mail Server or Port: Connection unexpectedly closed: timed out
```

That message blames the network or the port. It is a one-field mistake.

| Direction | Field | Value for this server |
|---|---|---|
| Outgoing (SMTP 465) | `use_ssl_for_outgoing` | `1` |
| Outgoing | `use_tls` | `0` (do not start TLS on an already-TLS port) |
| Incoming (IMAP 993) | `use_ssl` | `1` |
| Incoming | `use_imap` | `1` |

## 2. Configuring it

The mailbox password is **never** committed and never written to `.env`. Pass it
in the environment:

```bash
# on the workstation, then the host - or straight on the host
SL_EMAIL_PASSWORD='...' SITE_ENV=aws ./scripts/configure_email.sh

# local stack
SL_EMAIL_PASSWORD='...' SITE_ENV=local ./scripts/configure_email.sh
```

`make mail` is the same thing. Overridable inputs:

| Variable | Default | Meaning |
|---|---|---|
| `SL_EMAIL_ACCOUNT_NAME` | `Solrise Support` | Email Account document name |
| `SL_EMAIL_ID` | `support@solrisestores.com` | mailbox the ERP sends as and logs in as |
| `SL_EMAIL_PASSWORD` | *(required)* | that mailbox's password |
| `SL_SMTP_HOST` / `SL_SMTP_PORT` | `mail.solrisestores.com` / `465` | outgoing server, implicit TLS |
| `SL_ENABLE_INCOMING` | `0` | `1` also points the IMAP side at the same server |
| `SL_DEFAULT_OUTGOING` | `1` | `0` adds the account without taking over the default outgoing sender |
| `SL_TEST_TO` | *(unset)* | send a real test message to this address |
| `SL_IMAP_HOST` / `SL_IMAP_PORT` | host / `993` | incoming server, implicit TLS |

It is **idempotent**: the named Email Account is updated in place, so re-running
after a password rotation is the supported path. When `SL_DEFAULT_OUTGOING=1`
the other accounts lose `default_outgoing`, so the site keeps one default sender.

### 2.1 Additional mailboxes

A second mailbox is added by naming it, and leaving the default outgoing sender
alone with `SL_DEFAULT_OUTGOING=0`:

```bash
SL_EMAIL_ACCOUNT_NAME='Solrise Accounting' \
SL_EMAIL_ID='accounting@solrisestores.com' \
SL_EMAIL_PASSWORD='...' \
SL_ENABLE_INCOMING=1 \
SL_DEFAULT_OUTGOING=0 \
SITE_ENV=aws ./scripts/configure_email.sh
```

`accounting@solrisestores.com` is configured this way as **Solrise Accounting**
with IMAP 993 + SMTP 465. Its incoming side runs with the scheduler; remember
that Frappe marks fetched mail as read on the server. Outgoing mail from that
account works once it is selected; to make it the site-wide sender use
`SL_DEFAULT_OUTGOING=1` instead.

The script saves with `frappe.local.flags.in_install` set, which skips Frappe's
connection probe on save, then opens the SMTP session itself. That way a failure
reports the real server error instead of rolling back a save.

## 3. Verifying it

`SL_TEST_TO` makes the script send a real message, so a run that says `ok` has
proved the whole path:

```
account saved: Solrise Support (info@solrisestores.com)

--- outgoing SMTP probe ---
  server=mail.solrisestores.com port=465 use_ssl=1 use_tls=0 login=info@solrisestores.com
  ok: authenticated SMTP session over implicit TLS
  ok: test email sent to info@solrisestores.com
```

To check the site's own send path (not just the account), queue a message and
read its status:

```bash
podman exec -i solrise_backend_1 /home/frappe/frappe-bench/env/bin/python - <<'PY'
import os
os.chdir("/home/frappe/frappe-bench/sites")
import frappe
frappe.init(site="erp.solrise.online", sites_path="/home/frappe/frappe-bench/sites")
frappe.connect()
frappe.sendmail(recipients=["info@solrisestores.com"], subject="test",
                message="body", now=True)
print(frappe.db.get_all("Email Queue", fields=["name", "status", "error"],
                        order_by="creation desc", limit=1))
frappe.destroy()
PY
```

`status` must be `Sent` with `error` empty. `Error` means the account saved but
the session is still wrong.

## 4. Incoming mail (off by default)

IMAP 993 authenticates and lists folders on this server, but the account ships
with `enable_incoming = 0`, deliberately:

* `info@solrisestores.com` is a **shared business mailbox** - at the time of
  writing its INBOX held **303 unread messages**. Turning incoming on makes the
  scheduler pull them into the ERP and, because Frappe marks fetched mail as
  read, consume them from the mailbox everyone else uses.
* Incoming mail creates `Communication` records against Issues. That is only
  useful if a dedicated address feeds the ERP.

`accounting@solrisestores.com` is configured with `SL_ENABLE_INCOMING=1`
(section 2.1); its INBOX held 620 unseen messages at setup. The shared `info@`
mailbox still keeps incoming off; use a dedicated mailbox rather than pointing
sync at it.

## 5. Operational notes

* **Rotate the password** by re-running the script; there is no second copy to
  update.
* **The mail server's TLS certificate expires 2026-10-02.** It was valid when
  this was written, but it is short-lived - renew it on the mail host, or
  outbound mail will start failing closed.
* The sender is the mailbox itself (`always_use_account_email_id_as_sender`), so
  the address on every ERP mail is the account's address regardless of which user
  triggered it. The site-wide default outgoing account is still `Solrise Support`
  (`info@`); `Solrise Accounting` is a second outgoing account and is not default.
* Store managers' user logins use `@stores.invalid` placeholder addresses
  (`docs/18` section 5), so nothing can be *delivered* to them. Outgoing mail to
  the Support Manager works; per-manager mail needs real addresses in the store
  sheet.

## 6. Who support mail goes to

Every support mail is addressed by **role**, not by person. The two Issue
notifications (`Solrise New Ticket`, `Solrise SLA Breach Alert`) list
`receiver_by_role = Support Manager`, and `tasks.py`'s hourly stale-ticket nudge
and daily digest both resolve `_support_manager_recipients()` to that same role.
The `Solrise Support Routing` Assignment Rule is a fifth sender: it round-robins a
new Issue across a named user list and emails whoever it picks.

So the role was doing two jobs at once - permission *and* notification - and an
administrator who also worked tickets received every support mail. The two can be
separated, because `Solrise Admin` also grants `Issue` permissions
(read/write/create/share - see `scripts/roles_rbac.py`):

```bash
make support          # SUPPORT_* in the environment
```

`scripts/configure_support.py` leaves `Support Manager` to the one person who
answers the mail and points the Assignment Rule at that same person, while the
accounts that only need access keep `Solrise Admin` (or `Solrise Super Admin` /
`System Manager`). Defaults: mail and routing to
`umair.nawaz@solrisestores.com`; `daniyalbphq@gmail.com`
keeps access and loses the `Support Manager` role. Idempotent, and it only ever
touches the users named in `SUPPORT_ROUTING_USERS` / `SUPPORT_ACCESS_ONLY_USERS`.

**A customer portal report is routed by *desk*, not by this role.** The portal
assigns the report to the desk it was sent to and emails that desk, and the two
role-based artefacts above are told to skip it - docs/17 section 15. The rule and
the notification stay in force for a report raised in the Desk.

> **A Role Profile re-applies its roles on every User save**, so a role removed
> from the user alone comes straight back. `hr@solrisestores.com` is on the
> site-local `HR` profile, which listed `Support Manager`; the script removes it
> from the profile too, then re-saves the user. That is the trap here - the first
> run reported the role removed while the user still held it.

### 6.1 The alerts were nameless

`tasks._issue_fields()` built its field list by filtering candidates through
`meta.has_field(...)`, and **`name` is a virtual field**, so `has_field("name")`
is `False` and it was dropped. Every alert therefore read
`[Solrise] Ticket idle for 3 days: None`, the ticket link was empty,
`_stamp_breached` wrote to `None`, and `_collect_breached_issues` deduplicated on
`None` - so **SLA breach alerts never sent at all**. `_issue_fields()` now always
includes `name`, and `verify_app_layer.py` asserts it
(`alert queries carry the ticket name`).
