# 11 - Role-Based Access Control (RBAC)

**Scope:** the company role catalogue, DocType permission matrix, row-level
restrictions and the migration-safe patterns that keep it in code.

**Applies to:** `apps/solrise_erp/` on top of `frappe` + `erpnext` + `hrms`.

**Related files**

| File | Role in RBAC |
|------|--------------|
| `scripts/roles_rbac.py` | Company roles, Role Profiles, `Custom DocPerm` grants, role cleanup |
| `apps/solrise_erp/solrise_erp/hooks.py` | Fixtures (`Role`, `Workflow`, `Notification`, `Report`, ...), `after_migrate` |
| `apps/solrise_erp/solrise_erp/install.py` | Portal (`Customer`) permissions, idempotent install/migrate |
| `apps/solrise_erp/solrise_erp/fixtures/` | Workflows, notifications, reports, roles |
| `scripts/verify_app_layer.py` | Gates the roles and the app layer |

---

## 0. The two-layer model (read this first)

Frappe decides access in **two independent layers**.

**Layer 1 - Role permissions.** `DocPerm` (shipped in a DocType's JSON) or
`Custom DocPerm` (created by the Role Permission Manager or by code). They answer
*"may this role read/write/… this DocType at all?"*

**Layer 2 - Row filters.** `if_owner`, `permission_query_conditions`,
`has_permission`, User Permission, DocShare. They answer *"which rows?"*

### Three rules that prevent 90% of RBAC defects

1. **`has_permission` hooks can only deny.** They can never grant access the role
   matrix did not already allow.
2. **`if_owner` matches the `owner` field only.** A store manager's portal report
   uses `if_owner`; nobody else needs to read it.
3. **Any `Custom DocPerm` row for a DocType replaces that DocType's shipped
   permissions.** `roles_rbac.py` copies the shipped `DocPerm` rows into
   `Custom DocPerm` before its first grant (`_prepare_doctype`) and always keeps
   `System Manager` full. The app's own DocTypes (`Vendor`, `Vendor Invoice`,
   ...) carry their permissions in the DocType JSON and are **not** granted here.

---

## 1. Company role catalogue

The company roles, and only these, are enabled on the site. Everything else in
the Frappe/ERPNext/HRMS catalogue (Agriculture Manager, Quality Manager, Sales
User, ...) is retired - see section 6.

| # | Business role | ERP role to assign | Desk access | Scope |
|---|---------------|--------------------|:-----------:|-------|
| 1 | Super Admin / Administrator | `Solrise Super Admin` + `System Manager` | yes | Full system: users, roles, permissions, settings, every module |
| 2 | Admin | `Solrise Admin` | yes | Full business view - masters, support, HR, accounts, reporting, approvals - but **no** user/role/permission/system administration |
| 3 | HR Manager | `HR Manager` (stock HRMS) | yes | HR operations only; other modules come by assigning a second role |
| 4 | Support Manager | `Support Manager` | yes | Support operations only: Issues, SLA, assignment rule, Support workspace, support alerts |
| 5 | Accounts Manager | `Accounts Manager` (stock ERPNext) | yes | Accounts operations: vendor / utility / invoice masters, store vendor tables, finance approvals, Accounts workspace |
| 6 | Shift Manager | `Shift Manager` | yes | Store shift supervisor - a starting set: raise/work Issues, read the store master (extend as the role is defined) |
| 7 | Store manager | `Customer` (stock ERPNext) | **no** | Website login only (`/start`): select the store, report an Issue to its desk (Maintenance / HR / IT) |

`Administrator` is the built-in break-glass user (not a role you assign).
`All`, `Guest`, `Desk User`, `Script Manager` and `System Manager` are Frappe's
system roles and are never disabled.

### Role Profiles (the only thing to assign)

Assign **one Role Profile** per user instead of ticking roles. A profile is
created/refreshed by `roles_rbac.py` on every run.

| Role Profile | Roles in profile |
|--------------|------------------|
| `Solrise Super Admin` | `Solrise Super Admin`, `System Manager` |
| `Solrise Admin` | `Solrise Admin` |
| `Solrise HR Manager` | `HR Manager` |
| `Solrise Support Manager` | `Support Manager` |
| `Solrise Accounts Manager` | `Accounts Manager` |
| `Solrise Shift Manager` | `Shift Manager` |
| `Solrise Store Manager` | `Customer` |

> Adding a module to a person's access is done by assigning **another role** to
> them, never by widening a module's own role.

---

## 2. Per-role breakdown

### 2.1 `Solrise Super Admin` + `System Manager` - full system

- Full platform governance: `User`, `Role`, `Role Profile`, `Custom DocPerm`,
  `Workflow`, `Notification`, `System Settings`, every business DocType.
- Keep this to one or two people, on 2FA, with `Administrator` kept in a vault.

### 2.2 `Solrise Admin` - full business view

- **Support:** `Issue`, `Service Level Agreement`, `Assignment Rule` (manage).
- **CRM/sales:** `Lead`, `Opportunity`, `Quotation`, `Customer`, `Contact`,
  `Address`, `Sales Order`, `Sales Invoice` (manage; submit on documents).
- **Accounts/purchasing:** `Purchase Order`, `Purchase Invoice`,
  `Payment Entry`, `Journal Entry`, `Expense Claim` (manage; submit).
- **HR:** `Employee` (read/write/create), `Leave Application`,
  `Leave Allocation`, `Attendance Request`, `Department`, `Holiday List`,
  `Designation`, `Shift Type`, `Shift Assignment`.
- **Vendor layer:** `Vendor`, `Vendor Category`, `Utility Provider`,
  `Utility Provider Category`, `Vendor Invoice`, `Store Vendor`,
  `Store Utility Provider` (from the DocType JSONs).
- **Governance (business only):** `Workflow`, `Workflow State`,
  `Workflow Action Master`, `Notification` (read/write/create),
  `User` (read/write, no delete), `Role` / `Role Profile` / `System Settings`
  (**read only**).
- **Not granted:** `Custom DocPerm` / `DocPerm`, system security settings,
  role administration.

### 2.3 `HR Manager` (stock HRMS)

- HR operations only: employee lifecycle, leave, attendance, payroll documents
  (the stock HRMS matrix), plus the **HR desk** portal reports - `Issue`
  read/write/create/email/report, narrowed by `solrise_erp.permissions` to
  `solrise_department = 'HR'` (plus their own/assigned rows).
- **No cross-module grants.** If HR also needs stores or issues, assign the
  second role to that user.
- Leave approval workflow: `Solrise Leave Approval` (`HR Manager`, escalate to
  `Solrise Admin`).

### 2.4 `Support Manager` - support operations only

- **DocTypes:** `Issue` (read/write/create/delete/email/report/export/share),
  `Service Level Agreement` (read/write/create), `Assignment Rule`
  (read/write/create).
- **Notifications:** `Solrise New Ticket` and `Solrise SLA Breach Alert` address
  this role; `desk.SUPPORT_ROLES` puts its holders in the
  `Solrise Support Routing` rotation.
- **Workspaces:** `Solrise Maintenance`, `Services`.
- **No vendor / invoice / store-master access** - those moved to
  `Accounts Manager`.

### 2.5 `Accounts Manager` (stock ERPNext)

- **Vendor layer (DocType JSON):** `Vendor`, `Vendor Category`,
  `Utility Provider`, `Utility Provider Category`, `Vendor Invoice`,
  `Store Vendor`, `Store Utility Provider` - read/write/create/delete/report/
  export.
- **Store link:** `Customer` (read/write/report, to edit a store's vendor and
  utility tables).
- **Accounts operations / approvals:** stock `Accounts Manager` permissions on
  `Payment Entry`, `Purchase Invoice`, `Sales Invoice`, `Journal Entry`;
  `Expense Claim` and `Purchase Order` are granted read/write/submit for the
  approval workflows (stock grants no Accounts Manager row there).
- **Workflows:** `Solrise Expense Approval`, `Solrise Purchase Order Approval`
  and `Solrise Payment Approval` approve as `Accounts Manager`; escalate to
  `Solrise Admin`.
- **Workspaces:** `Stores`, `Solrise Vendors`, `Accounting`.

### 2.6 `Shift Manager` (starting set)

- Desk access, `Issue` (read/write/create/email/report), `Customer` / `Contact`
  / `Address` (read), `Solrise Maintenance` workspace.
- A placeholder scope until the operator defines the role further; extend in
  `scripts/roles_rbac.py` (`GRANTS["Shift Manager"]`).

### 2.7 `Customer` - store managers (portal only)

- **Website User**, no Desk access. `hooks.role_home_page` sends them to
  `/start`, where they pick their store and a desk (Maintenance / HR / IT) and
  file the report (docs/17).
- **DocTypes:** `Issue` **owner-only** (read/write/create/share, `if_owner=1`,
  no report/export/delete), granted by `install.ensure_portal_permissions()`.
- Every report is assigned and emailed to its desk: `catalog.DEPARTMENTS` maps
  Maintenance and IT to `umair.nawaz@solrisestores.com` and HR to
  `hr@solrisestores.com`.

---

## 3. DocType permission matrix

Legend: **R** read · **W** write · **C** create · **D** delete · **S** submit ·
**X** cancel · **A** amend · **O** `if_owner`.

Role codes: `SADM`=Solrise Super Admin (+ System Manager) · `ADM`=Solrise Admin ·
`HRM`=HR Manager · `SPM`=Support Manager · `ACC`=Accounts Manager ·
`SHM`=Shift Manager · `CUS`=Customer (store manager).

### 3.1 Support

| DocType | CUS | SHM | SPM | HRM | ADM | SADM |
|---|:--:|:--:|:--:|:--:|:--:|:--:|
| Issue | R/W/C **O** | R/W/C/email/report | R/W/C/D/email/report/export/share | R/W/C/email/report **PQ (HR)** | R/W/C/D/email/report/export/share | all |
| Service Level Agreement | - | - | R/W/C | - | R/W/C/D | all |
| Assignment Rule | - | - | R/W/C | - | R/W/C/D | all |
| Workflow / State / Action Master | - | - | - | - | R/W/C | all |
| Notification | - | - | - | - | R/W/C | all |

### 3.2 Stores, vendors and accounts

| DocType | SHM | SPM | ACC | ADM | SADM |
|---|:--:|:--:|:--:|:--:|:--:|
| Customer | R | - | R/W | R/W/C/D/report/export | all |
| Contact / Address | R | - | - | R/W/C/D/report/export | all |
| Vendor / Utility Provider | - | - | R/W/C/D/report/export | R/W/C/D/report/export | all |
| Vendor Invoice | - | - | R/W/C/D/report/export | R/W/C/D/report/export | all |
| Store Vendor / Store Utility Provider | - | - | R/W/C/D/report/export | R/W/C/D/report/export | all |
| Vendor / Utility Provider Category | - | - | R/W/C/D/report/export | R/W/C/D/report/export | all |
| Expense Claim / Purchase Order | - | - | R/W/S | R/W/C/D/S | all |
| Payment Entry / Sales Invoice / Purchase Invoice / Journal Entry | - | - | stock Accounts Manager | R/W/C/D/S | all |

### 3.3 HR

| DocType | HRM | ADM | SADM |
|---|:--:|:--:|:--:|
| Employee / Leave Application / Leave Allocation / Attendance Request / Department / Holiday List / Designation / Shift Type / Shift Assignment | stock HRMS | R/W/C (manage for Leave Application) | all |

### 3.4 Administration

| DocType | ADM | SADM |
|---|:--:|:--:|
| User | R/W | R/W/C/D |
| Role / Role Profile / System Settings | R | R/W/C/D |
| Custom DocPerm / DocPerm | - | R/W/C/D |
| Solrise Settings / logs | R/W (settings), R (logs) | all |

---

## 4. Row-level restrictions

- **Store managers (`Customer`)** see only their own `Issue` rows through
  `if_owner = 1` on the `Issue` permission row (docs/17).
- **HR Manager** holds a broad `Issue` role permission so HR-desk portal tickets
  can be worked; `solrise_erp.permissions.issue_query_conditions` and
  `issue_has_permission` narrow it to `solrise_department = 'HR'` plus the
  manager's own/assigned rows. `Support Manager`, `Solrise Admin`,
  `Solrise Super Admin` and `System Manager` stay unrestricted.
- **User Permission** (Company / Department) is the mechanism for scoping any
  future role to a set of records - never a new role per store or department.
- **Permission levels** (permlevel 1 + a role rule) protect sensitive fields
  such as salary and bank details.

---

## 5. Implementation

```bash
# apply roles, grants and Role Profiles (idempotent; safe on every deploy)
make roles
# = ./scripts/run-python.sh scripts/roles_rbac.py

# retire every role outside the catalogue (disable + drop Custom DocPerm rows)
CLEAN_ROLES=1 make roles

# ... and delete the Role records as well
CLEAN_ROLES=1 DELETE_ROLES=1 make roles

# preview only
DRY_RUN=1 CLEAN_ROLES=1 make roles
```

- `scripts/roles_rbac.py` is the single definition of the catalogue (`ROLES`,
  `GRANTS`, `ROLE_PROFILES`). `create-site.sh` runs it without `CLEAN_ROLES`
  so a role added later is never deleted by a routine re-run.
- App DocTypes ship their permission rows in their JSON (`vendor.json`, ...):
  `All` read, `Solrise Admin`/`Accounts Manager` manage, `System Manager` full.
- Fixtures updated with this role set: `role.json` (custom roles only),
  `workflow.json` (`Accounts Manager`, `HR Manager`, `Solrise Admin`),
  `notification.json` (support alerts -> `Support Manager`, leave -> `HR Manager`,
  high-value quotation -> `Solrise Admin`), `report.json` (module-relevant roles).
- `verify_app_layer.py` gates the seven company roles and the two app
  workspaces.

---

## 6. Retired roles

`CLEAN_ROLES=1` retires every role outside the catalogue. The old synthetic
Solrise roles are replaced as follows:

| Retired role | Replacement |
|---|---|
| `Support Agent`, `Support Team` | `Support Manager` (support ops) / `Solrise Admin` (admins who also work tickets) |
| `CRM User`, `CRM Manager` | `Solrise Admin` (assign a future sales role when the module is staffed) |
| `Finance Approver` | `Accounts Manager` (workflows updated) |
| `Department Head`, `HR User`, `Employee` | `HR Manager` (or a new role when defined) |
| `Director` (referenced only in old row rules) | `Solrise Admin` |
| Stock ERPNext/HRMS roles (Agriculture Manager, Quality Manager, Sales User, Stock User, ...) | none - disabled/deleted |

Disabling removes the role from every user (`Role.disable_role()`), hides it
from the role picker and drops its `Custom DocPerm` rows. The script prints
every user that lost a role and every Role Profile still listing a retired role;
re-assign a company Role Profile to those users.

---

## 7. Verification

```bash
SITE_ENV=aws ./scripts/run-python.sh scripts/roles_rbac.py
SITE_ENV=aws ./scripts/run-python.sh scripts/verify_app_layer.py
```

```python
# bench --site erp.localhost console
frappe.get_all("Role", filters={"disabled": 0}, pluck="name")       # company + system roles only

frappe.set_user("store.manager@example.com")
frappe.has_permission("Issue", "read")                               # True
frappe.get_list("Issue", fields=["name"])                            # own rows only
frappe.has_permission("Customer", "write")                           # False

frappe.set_user("support.manager@example.com")
frappe.has_permission("Issue", "write")                              # True
frappe.has_permission("Vendor Invoice", "read")                      # False (Accounts Manager)

frappe.set_user("accounts.manager@example.com")
frappe.has_permission("Vendor Invoice", "create")                    # True
frappe.has_permission("Issue", "read")                               # False

# Confirm custom perms did not wipe standard ones:
from frappe.permissions import get_valid_perms
[(p.role, p.read, p.write) for p in get_valid_perms("Issue")]
```

---

## 8. Best practices

1. **Code is the source of truth.** Change the catalogue and `roles_rbac.py` in
   the same commit.
2. **Never insert `Custom DocPerm` without re-declaring existing roles**
   (section 0, rule 3).
3. **One responsibility per role.** Compose access with Role Profiles / extra
   roles, never by widening a module role.
4. **Least privilege.** No `delete`/`export`/`share` on line roles; store
   managers never get report/export/delete.
5. **Clear the cache** after programmatic permission changes
   (`frappe.clear_cache(doctype=...)`) and run `bench --site <site> migrate`.

---

## 9. Appendix - role -> responsibility -> primary DocTypes

| Role | Responsibility | Primary DocTypes |
|------|----------------|------------------|
| `Solrise Super Admin` (+ `System Manager`) | Full system governance | everything |
| `Solrise Admin` | Full business operations | all business DocTypes (read/write) |
| `HR Manager` | HR operations | Employee, Leave, Attendance, Payroll |
| `Support Manager` | Support operations | Issue, SLA, Assignment Rule |
| `Accounts Manager` | Accounts operations | Vendor layer, Customer, finance approvals |
| `Shift Manager` | Store shift supervision | Issue, Customer, Contact, Address |
| `Customer` | Store manager portal | Issue (own records only) |
