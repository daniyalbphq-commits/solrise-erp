"""
Solrise ERP - company roles, Role Profiles and DocType-level RBAC.

The role catalogue is the company's, not the stock ERPNext/HRMS catalogue:

    Solrise Super Admin    full system (System Manager + Solrise Super Admin)
    Solrise Admin          full business view, no system/permission administration
    HR Manager             HR operations (additional modules come by assigning a
                           second role - never by widening this one)
    Support Manager        Support operations only: Issues, SLA, assignment
    Accounts Manager       Accounts operations: the vendor/utility/invoice
                           masters and the finance approvals
    Shift Manager          store shift supervisor (Issue + store read; starting
                           point until the operator defines it further)
    Customer               store managers: portal login only (role_home_page
                           -> /start), report an Issue to their desk

Permissions for the app's own DocTypes (`Vendor`, `Vendor Invoice`, ...) ship in
each DocType JSON; grants here cover the stock DocTypes the roles need, copying
each DocType's shipped DocPerm rows first (rule 3, docs/11-rbac.md).

Custom DocPerms are used (not the standard DocPerm) so the grants never conflict
with the platform's own permission matrix.

Run inside the backend container:
    ./scripts/run-python.sh scripts/roles_rbac.py

Retire the roles that are not in the catalogue (stock Agriculture Manager, ... and
the old Solrise Support Agent / CRM User / Finance Approver / Department Head):

    CLEAN_ROLES=1 ./scripts/run-python.sh scripts/roles_rbac.py
    CLEAN_ROLES=1 DELETE_ROLES=1 ./scripts/run-python.sh scripts/roles_rbac.py

`CLEAN_ROLES=1` disables the role (Frappe removes it from every user and hides it
from the role picker) and drops its Custom DocPerm rows. `DELETE_ROLES=1` also
deletes the Role records themselves. `DRY_RUN=1` only prints what would change.
"""
import os

import frappe

SITE = os.environ.get("SITE_NAME", "erp.localhost")

# DocPerm boolean fields we normalise on every grant.
PERM_FIELDS = (
    "read", "write", "create", "delete", "submit", "cancel", "amend",
    "report", "export", "import", "share", "print", "email", "if_owner",
)

DRY_RUN = os.environ.get("DRY_RUN", "0") == "1"
CLEAN_ROLES = os.environ.get("CLEAN_ROLES", "0") == "1"
DELETE_ROLES = os.environ.get("DELETE_ROLES", "0") == "1"

# ================================ EDIT HERE ==================================
# (role_name, desk_access). The stock roles (HR Manager, Accounts Manager,
# Customer, System Manager) are created by their apps; ensure_role() only creates
# one if it is missing.
ROLES = [
    ("Solrise Super Admin", 1),
    ("Solrise Admin", 1),
    ("HR Manager", 1),
    ("Support Manager", 1),
    ("Accounts Manager", 1),
    ("Shift Manager", 1),
    ("Customer", 0),
]

# Roles that must always stay enabled: Frappe's standard/automatic roles plus the
# company roles above. `desk_access` on these is set by Frappe/ERPNext.
SYSTEM_ROLES = (
    "Administrator",
    "System Manager",
    "Script Manager",
    "All",
    "Guest",
    "Desk User",
)

KEEP_ROLES = tuple(SYSTEM_ROLES) + tuple(role for role, _ in ROLES)

# Role Profiles are the single point of truth: assign the profile, never tick
# roles by hand (docs/11-rbac.md section 1).
ROLE_PROFILES = {
    "Solrise Super Admin": ("Solrise Super Admin", "System Manager"),
    "Solrise Admin": ("Solrise Admin",),
    "Solrise HR Manager": ("HR Manager",),
    "Solrise Support Manager": ("Support Manager",),
    "Solrise Accounts Manager": ("Accounts Manager",),
    "Solrise Shift Manager": ("Shift Manager",),
    "Solrise Store Manager": ("Customer",),
}

_MANAGE = {"read": 1, "write": 1, "create": 1, "delete": 1, "report": 1, "export": 1}
_APPROVE = {"read": 1, "write": 1, "submit": 1}

# role -> [(doctype, permlevel, {perm flags})]
GRANTS = {
    # Support operations and nothing else (docs/17, docs/19). Vendor / invoice
    # masters belong to Accounts Manager, not Support.
    "Support Manager": [
        ("Issue", 0, {"read": 1, "write": 1, "create": 1, "delete": 1,
                      "email": 1, "report": 1, "export": 1, "share": 1}),
        ("Service Level Agreement", 0, {"read": 1, "write": 1, "create": 1}),
        ("Assignment Rule", 0, {"read": 1, "write": 1, "create": 1}),
    ],
    # Full business view (masters, support, HR, accounts, reporting) but no
    # system/permission administration: Role/Custom DocPerm/System Settings stay
    # read-only or Super Admin's.
    "Solrise Admin": [
        ("Issue", 0, dict(_MANAGE, email=1, share=1)),
        ("Service Level Agreement", 0, _MANAGE),
        ("Assignment Rule", 0, _MANAGE),
        ("Workflow", 0, {"read": 1, "write": 1, "create": 1}),
        ("Workflow State", 0, {"read": 1, "write": 1, "create": 1}),
        ("Workflow Action Master", 0, {"read": 1, "write": 1, "create": 1}),
        ("Notification", 0, {"read": 1, "write": 1, "create": 1}),
        ("Customer", 0, _MANAGE),
        ("Contact", 0, _MANAGE),
        ("Address", 0, _MANAGE),
        ("Lead", 0, _MANAGE),
        ("Opportunity", 0, _MANAGE),
        ("Quotation", 0, _MANAGE),
        ("Sales Order", 0, _MANAGE),
        ("Sales Invoice", 0, dict(_MANAGE, submit=1)),
        ("Purchase Order", 0, dict(_MANAGE, submit=1)),
        ("Purchase Invoice", 0, dict(_MANAGE, submit=1)),
        ("Payment Entry", 0, dict(_MANAGE, submit=1)),
        ("Journal Entry", 0, dict(_MANAGE, submit=1)),
        ("Expense Claim", 0, dict(_MANAGE, submit=1)),
        ("Employee", 0, {"read": 1, "write": 1, "create": 1, "report": 1, "export": 1}),
        ("Leave Application", 0, _MANAGE),
        ("Leave Allocation", 0, {"read": 1, "write": 1, "create": 1, "report": 1}),
        ("Attendance Request", 0, {"read": 1, "write": 1, "create": 1, "report": 1}),
        ("Department", 0, {"read": 1, "write": 1, "create": 1}),
        ("Holiday List", 0, {"read": 1, "write": 1, "create": 1}),
        ("Designation", 0, {"read": 1, "write": 1, "create": 1}),
        ("Shift Type", 0, {"read": 1, "write": 1, "create": 1}),
        ("Shift Assignment", 0, {"read": 1, "write": 1, "create": 1}),
        ("User", 0, {"read": 1, "write": 1}),
        ("Role", 0, {"read": 1}),
        ("Role Profile", 0, {"read": 1}),
        ("System Settings", 0, {"read": 1}),
    ],
    # Accounts operations: the custom vendor/utility/invoice masters ship their
    # Accounts Manager row in the DocType JSON; the rest is the store link
    # (editing a store's vendor table saves through Customer) and the two
    # approvals the stock Accounts Manager row does not already carry.
    "Accounts Manager": [
        # Stock has read/report only; writing the store's vendor tables needs it.
        ("Customer", 0, {"read": 1, "write": 1, "report": 1}),
        # Stock Accounts Manager has full permissions on Payment Entry, Sales
        # Invoice, Purchase Invoice and Journal Entry - those are left alone.
        ("Expense Claim", 0, _APPROVE),
        ("Purchase Order", 0, _APPROVE),
    ],
    # Store shift supervisor: a starting set until the operator defines the role
    # further. Desk login, raise/work Issues, read the store master.
    "Shift Manager": [
        ("Issue", 0, {"read": 1, "write": 1, "create": 1, "email": 1, "report": 1}),
        ("Customer", 0, {"read": 1}),
        ("Contact", 0, {"read": 1}),
        ("Address", 0, {"read": 1}),
    ],
    # HR operations: stock HRMS permissions plus the HR desk's customer portal
    # reports. The permissions.py row rule narrows Issue to solrise_department
    # = 'HR' (docs/17); other modules come by assigning a second role.
    "HR Manager": [
        ("Issue", 0, {"read": 1, "write": 1, "create": 1, "email": 1, "report": 1}),
    ],
    # Break-glass: System Manager comes from the Role Profile.
    "Solrise Super Admin": [],
}
# =============================================================================


def _bootstrap():
    if not getattr(frappe.local, "site", None):
        frappe.init(site=SITE, sites_path="/home/frappe/frappe-bench/sites")
        frappe.connect()
    frappe.set_user("Administrator")


def ensure_role(role_name, desk_access=1):
    if frappe.db.exists("Role", role_name):
        disabled = frappe.db.get_value("Role", role_name, "disabled")
        if disabled:
            print("  ! Role %s is disabled - re-enable it" % role_name)
        else:
            print("  = Role exists: %s" % role_name)
        return
    if DRY_RUN:
        print("  + would create role: %s (desk_access=%s)" % (role_name, desk_access))
        return
    frappe.get_doc({
        "doctype": "Role",
        "role_name": role_name,
        "desk_access": desk_access,
        "disabled": 0,
    }).insert(ignore_permissions=True)
    frappe.db.commit()
    print("  + Role created: %s" % role_name)


# Roles that must never lose access when a DocType is customised.
_ADMIN_ROLE = "System Manager"
_PREPARED_DOCTYPES = set()


def _prepare_doctype(doctype):
    """Mirror the Role Permission Manager before the first Custom DocPerm.

    Once *any* Custom DocPerm exists for a DocType, Frappe ignores that
    DocType's shipped DocPerm rows entirely (frappe.permissions.get_valid_perms).
    Inserting a Custom DocPerm from code without copying first therefore
    silently revokes every shipped role - e.g. System Manager / Sales User on
    Lead.
    """
    if doctype in _PREPARED_DOCTYPES:
        return
    _PREPARED_DOCTYPES.add(doctype)

    existing = {
        (row.role, row.permlevel, row.if_owner)
        for row in frappe.get_all(
            "Custom DocPerm",
            filters={"parent": doctype},
            fields=["role", "permlevel", "if_owner"],
        )
    }

    copied = 0
    for row in frappe.get_all("DocPerm", filters={"parent": doctype}, fields="*"):
        # Only the catalogue roles are preserved: a retired role's shipped row
        # would otherwise come back into Custom DocPerm on every re-run.
        if row.role not in KEEP_ROLES:
            continue
        key = (row.role, row.permlevel, row.if_owner)
        if key in existing:
            continue
        if DRY_RUN:
            continue
        payload = {
            "doctype": "Custom DocPerm",
            "parent": doctype,
            "parenttype": "DocType",
            "parentfield": "permissions",
            "role": row.role,
            "permlevel": row.permlevel,
            "if_owner": row.if_owner or 0,
        }
        for field in PERM_FIELDS:
            payload[field] = row.get(field) or 0
        frappe.get_doc(payload).insert(ignore_permissions=True)
        existing.add(key)
        copied += 1

    if copied:
        print("  + %s: preserved %d shipped role rule(s)" % (doctype, copied))

    if not DRY_RUN:
        _ensure_admin_access(doctype)
        frappe.db.commit()
        frappe.clear_cache(doctype=doctype)


def _ensure_admin_access(doctype):
    """System Manager always keeps full access to an app-managed DocType."""
    flags = {field: 1 for field in PERM_FIELDS if field != "if_owner"}
    flags["if_owner"] = 0
    name = frappe.db.get_value(
        "Custom DocPerm",
        {"parent": doctype, "role": _ADMIN_ROLE, "permlevel": 0, "if_owner": 0},
        "name",
    )
    if name:
        doc = frappe.get_doc("Custom DocPerm", name)
        doc.update(flags)
        doc.save(ignore_permissions=True)
    else:
        payload = {
            "doctype": "Custom DocPerm",
            "parent": doctype,
            "parenttype": "DocType",
            "parentfield": "permissions",
            "role": _ADMIN_ROLE,
            "permlevel": 0,
            "if_owner": 0,
        }
        payload.update(flags)
        frappe.get_doc(payload).insert(ignore_permissions=True)


def grant(role, doctype, permlevel=0, **perms):
    if not frappe.db.exists("DocType", doctype):
        print("  ! %s not installed; skipping grant for %s" % (doctype, role))
        return
    if DRY_RUN:
        print("  + would grant %s on %s (permlevel %s)" % (role, doctype, permlevel))
        return
    _prepare_doctype(doctype)
    flags = {field: 0 for field in PERM_FIELDS}
    flags.update(perms)

    existing = frappe.db.get_value(
        "Custom DocPerm",
        {"parent": doctype, "role": role, "permlevel": permlevel},
        "name",
    )
    if existing:
        doc = frappe.get_doc("Custom DocPerm", existing)
        doc.update(flags)
        doc.save(ignore_permissions=True)
        action = "updated"
    else:
        payload = {
            "doctype": "Custom DocPerm",
            "parent": doctype,
            "parenttype": "DocType",
            "parentfield": "permissions",
            "role": role,
            "permlevel": permlevel,
        }
        payload.update(flags)
        doc = frappe.get_doc(payload)
        doc.insert(ignore_permissions=True)
        action = "granted"

    # Custom DocPerm changes only take effect after the doctype cache is cleared.
    frappe.clear_cache(doctype=doctype)
    print("  + %s %s on %s (permlevel %s)" % (action, role, doctype, permlevel))


def ensure_role_profile(profile_name, roles):
    """Create or refresh a Role Profile; return its name or None."""
    missing = [role for role in roles if not frappe.db.exists("Role", role)]
    if missing:
        print("  ! profile %s skipped - missing role(s) %s" % (profile_name, ", ".join(missing)))
        return None
    if DRY_RUN:
        print("  + would ensure Role Profile %s = %s" % (profile_name, list(roles)))
        return None
    if frappe.db.exists("Role Profile", profile_name):
        doc = frappe.get_doc("Role Profile", profile_name)
    else:
        doc = frappe.new_doc("Role Profile")
        doc.role_profile = profile_name
    current = [row.role for row in (doc.get("roles") or [])]
    if current == list(roles):
        print("  = Role Profile exists: %s" % profile_name)
        return profile_name
    doc.set("roles", [])
    for role in roles:
        doc.append("roles", {"role": role})
    doc.save(ignore_permissions=True)
    frappe.db.commit()
    print("  + Role Profile %s = %s" % (profile_name, list(roles)))
    return profile_name


def prune_role_profiles():
    """Drop retired roles from every Role Profile.

    A Role Profile re-applies its roles on every User save, so a profile that
    still lists a retired role would put the role name back in `Has Role` - and
    the stock DocPerm rows for that name still exist. Pruning first is what
    makes disabling/deleting a role stick.
    """
    changed = []
    for row in frappe.get_all("Role Profile", fields=["name"], limit_page_length=0):
        name = row.get("name")
        try:
            doc = frappe.get_doc("Role Profile", name)
        except Exception:  # noqa: BLE001
            continue
        roles = [r.role for r in (doc.get("roles") or [])]
        keep = [role for role in roles if role in KEEP_ROLES]
        if keep == roles:
            continue
        dropped = [role for role in roles if role not in KEEP_ROLES]
        print("  ~ Role Profile %s: drops %s" % (name, dropped))
        if DRY_RUN:
            continue
        doc.set("roles", [])
        for role in keep:
            doc.append("roles", {"role": role})
        doc.save(ignore_permissions=True)
        changed.append(name)
    if changed and not DRY_RUN:
        frappe.db.commit()
    return changed


def _users_holding(role):
    try:
        return sorted(
            frappe.get_all(
                "Has Role",
                filters={"role": role, "parenttype": "User"},
                pluck="parent",
                limit_page_length=0,
            )
        )
    except Exception:  # noqa: BLE001 - reporting only
        return []


def retire_unlisted_roles():
    """Disable (and optionally delete) every role outside the catalogue.

    Disabling is Frappe's own retire path (`Role.disable_role()`): it removes the
    role from every user and hides it from the role picker. Its Custom DocPerm
    rows are dropped so the permission matrix only lists live roles. With
    `DELETE_ROLES=1` the Role record itself is deleted as well.

    Runs only when `CLEAN_ROLES=1` is set explicitly: `create-site.sh` calls this
    script on every re-run, and silently deleting a role an operator added later
    would be the opposite of a clean-up.
    """
    roles = frappe.get_all("Role", fields=["name", "disabled"], limit_page_length=0)
    dropped = 0
    for row in sorted(roles, key=lambda r: r.get("name") or ""):
        name = row.get("name")
        if not name or name in KEEP_ROLES:
            continue
        holders = _users_holding(name)
        note = (" (held by %s)" % ", ".join(holders)) if holders else ""
        print("  - role outside catalogue: %s%s" % (name, note))
        if DRY_RUN:
            print("    would disable, drop its Custom DocPerm rows%s"
                  % (" and delete it" if DELETE_ROLES else ""))
            continue

        perms = frappe.get_all(
            "Custom DocPerm", filters={"role": name}, pluck="name", limit_page_length=0
        )
        for perm in perms:
            frappe.delete_doc("Custom DocPerm", perm, ignore_permissions=True, force=1)
            dropped += 1

        if not row.get("disabled"):
            role_doc = frappe.get_doc("Role", name)
            role_doc.disabled = 1
            role_doc.save(ignore_permissions=True)

        if DELETE_ROLES:
            frappe.delete_doc("Role", name, ignore_permissions=True, force=1)

    if dropped:
        print("  + dropped %d Custom DocPerm row(s) for retired roles" % dropped)
    if not DRY_RUN:
        frappe.db.commit()
        frappe.clear_cache()


def report_retired_references():
    """Name the Role Profiles / workflows still pointing at a role outside KEEP."""
    try:
        profiles = frappe.get_all("Role Profile", fields=["name"], limit_page_length=0)
    except Exception:  # noqa: BLE001
        profiles = []
    stale = []
    for row in profiles:
        try:
            doc = frappe.get_doc("Role Profile", row.get("name"))
        except Exception:  # noqa: BLE001
            continue
        outside = [r.role for r in (doc.get("roles") or []) if r.role not in KEEP_ROLES]
        if outside:
            stale.append("%s -> %s" % (row.get("name"), ", ".join(outside)))
    if stale:
        print("  ! Role Profiles still list roles outside the catalogue:")
        for line in stale:
            print("      %s" % line)


def main():
    _bootstrap()
    print("Configuring roles for site: %s\n" % SITE)
    if DRY_RUN:
        print("DRY_RUN=1 - nothing will be written\n")

    print("Roles")
    for role_name, desk_access in ROLES:
        try:
            ensure_role(role_name, desk_access)
        except Exception as exc:
            frappe.db.rollback()
            print("  ! Role %s failed: %s" % (role_name, exc))

    print("\nPermissions")
    for role_name, grants in GRANTS.items():
        for doctype, permlevel, perms in grants:
            try:
                grant(role_name, doctype, permlevel, **perms)
            except Exception as exc:
                frappe.db.rollback()
                print("  ! grant %s/%s failed: %s" % (role_name, doctype, exc))

    print("\nRole Profiles")
    for profile_name, roles in ROLE_PROFILES.items():
        try:
            ensure_role_profile(profile_name, roles)
        except Exception as exc:
            frappe.db.rollback()
            print("  ! profile %s failed: %s" % (profile_name, exc))

    if CLEAN_ROLES:
        print("\nPruning Role Profiles")
        prune_role_profiles()
        print("\nRetiring roles outside the catalogue")
        retire_unlisted_roles()
        report_retired_references()
    else:
        print("\nRole list cleanup skipped (set CLEAN_ROLES=1 to retire roles outside")
        print("the catalogue: disable + drop Custom DocPerm rows; DELETE_ROLES=1 deletes).")

    frappe.db.commit()
    print("\nroles_rbac.py complete.")
    print("Export the result so it survives redeployment:")
    print("  ./scripts/export-fixtures.sh && ./scripts/pull-fixtures.sh")


if __name__ == "__main__":
    main()
    frappe.destroy()
