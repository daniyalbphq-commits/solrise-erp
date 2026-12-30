# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Hooks for the Solrise application layer.

Every entry is a dotted path, so a problem inside one feature can never stop the
app from loading: `bench migrate` and the Desk survive it, and the failure shows
up in the Error Log instead.

`docs/16-deployment-pipeline-status.md` section 5 in the deployment repository is
the per-feature acceptance list this file serves.
"""

app_name = "solrise_erp"
app_title = "Solrise ERP"
app_publisher = "Solrise"
app_description = (
    "White labeling, RBAC, approval workflows, notifications, reporting, the LLM "
    "assistant and the universal chat entry flow."
)
app_email = "daniyalbphq@gmail.com"
app_license = "mit"
# The lockup from solrisestores.com, resized to a 512px-wide PNG.
app_logo_url = "/assets/solrise_erp/images/solrise-logo.png"
source_link = "https://github.com/daniyalbphq-commits/solrise-erp"

# --- lifecycle -------------------------------------------------------------------
after_install = "solrise_erp.install.after_install"
after_migrate = "solrise_erp.install.after_migrate"

# --- assets ----------------------------------------------------------------------
# Every asset URL carries a `?v=<mtime>` stamp. Without it the browser keeps the
# copy it cached, because `/assets/*` is served with an ETag and no `Cache-Control`
# and the filename never changes. That is not cosmetic: the customer picker (the
# `reporter` field) reached the server before the browser's old solrise_portal.js
# did, so a stale no longer matched the form and every submit failed validation.
# The stamp is the file's mtime as baked into the image, so a rebuild invalidates
# it; nginx ignores the query string.
def _asset_url(relative):
	import os

	try:
		stamp = int(os.path.getmtime(os.path.join(os.path.dirname(__file__), "public", relative)))
	except OSError:
		stamp = 0
	return "/assets/solrise_erp/{0}?v={1}".format(relative, stamp)


# solrise_chat.js is the shared Desk + Portal widget; solrise_erp.js is the small
# boot patch that keeps the upstream product name out of the Desk. Portal needs
# web_include_js - app_include_js does not load there (docs/12 section 0, item 3).
app_include_js = [
	_asset_url("js/solrise_erp.js"),
	_asset_url("js/solrise_chat.js"),
]
# The portal CSS and JS ride along on every website page. Every rule and handler
# is namespaced (`.sl-`, `#sl-report`), so they are inert everywhere else, and
# the script returns immediately when the page has no report form (docs/17).
web_include_js = [
	_asset_url("js/solrise_chat.js"),
	_asset_url("js/solrise_portal.js"),
]
web_include_css = [_asset_url("css/solrise_portal.css")]

# --- invoice panel ----------------------------------------------------------------
# A store (Customer) and the two vendor masters show the Vendor Invoices that belong
# to them. One script serves all three forms; it only acts when the DocType is one of
# these and the `invoices` HTML field exists (docs/20).
doctype_js = {
    "Customer": "public/js/invoices.js",
    "Vendor": "public/js/invoices.js",
    "Utility Provider": "public/js/invoices.js",
    "Store License": "public/js/licenses.js",
}

# --- boot ------------------------------------------------------------------------
# Rewrites the app title/logo the platform attaches after boot_session (docs/10).
boot_session = "solrise_erp.boot.boot_session"

# --- customer portal -------------------------------------------------------------
# The landing page for the standard `Customer` role: a page of buttons instead of
# ERPNext's stock portal. `frappe.get_home_page()` -> `get_home_page_via_hooks()`
# consults this map *after* `Role.home_page` and `Portal Settings`, so it wins for
# exactly these users and leaves Desk users on `/app`.
#
# The value must be a list. Frappe's hook loader hands dict values through and
# `get_home_page_via_hooks()` indexes the result with `[-1]`, so a bare string
# `"start"` would resolve to the route `t` (frappe/website/utils.py).
role_home_page = {"Customer": ["start"]}

# --- row-level permissions -------------------------------------------------------
# The HR desk's portal reports are HR Manager's to work; the hook narrows Issue
# lists/docs to the HR department (docs/11-rbac.md, docs/17).
permission_query_conditions = {
    "Issue": "solrise_erp.permissions.issue_query_conditions",
}
has_permission = {
    "Issue": "solrise_erp.permissions.issue_has_permission",
}

# Invoice-deadline alerts are internal AP notifications, not support tickets:
# ERPNext's default Issue SLA would mark them "Service Level Agreement Failed".
doc_events = {
    "Issue": {
        "after_insert": "solrise_erp.invoice_intake.deadlines.strip_deadline_sla",
        "on_update": "solrise_erp.invoice_intake.deadlines.strip_deadline_sla",
    },
}


# --- assistant -------------------------------------------------------------------
# Two-key gate: a tool must exist in solrise_erp.assistant.tools.TOOL_REGISTRY *and*
# its method must be listed here, or dispatch() refuses to run it (docs/06 section
# 4.4). Forgetting an entry is a deliberate failure mode.
assistant_allowed_methods = [
    "solrise_erp.api.v1.ask",
    "solrise_erp.api.v1.lookup",
    "solrise_erp.api.v1.ticket_status",
    "solrise_erp.api.v1.create_ticket",
    "solrise_erp.api.v1.search_faq",
    "solrise_erp.api.v1.navigation_hint",
]

# --- scheduled work --------------------------------------------------------------
# Run by the `scheduler` container. Every job is idempotent and cooldown-guarded.
scheduler_events = {
	"cron": {
		"*/15 * * * *": ["solrise_erp.tasks.check_sla_breaches"],
		"0 * * * *": ["solrise_erp.tasks.escalate_stale_tickets"],
		# Invoice intake (docs/22): two pulls and two processing runs a day, then a
		# daily deadline check that flags due invoices and raises an Issue.
		"0 8,20 * * *": ["solrise_erp.invoice_intake.processor.pull_invoice_mail"],
		"0 9,21 * * *": ["solrise_erp.invoice_intake.processor.process_invoice_intake"],
		"0 7 * * *": ["solrise_erp.invoice_intake.deadlines.check_invoice_deadlines"],
		# Store license expiry status refresh (docs/24).
		"0 1 * * *": ["solrise_erp.licensing.refresh_statuses"],
	},
	"daily": [
		"solrise_erp.tasks.send_support_digest",
		"solrise_erp.tasks.purge_old_logs",
	],
}

# --- fixtures --------------------------------------------------------------------
# Used by `make fixtures` in the deployment repository; the exported files live
# there under fixtures/solrise_erp/ and are imported on a fresh site by migrate.
# The filters are deliberately tight - an unfiltered "Role" would export every
# role the platform ships.
SOLRISE_ROLES = [
    "Solrise Super Admin",
    "Solrise Admin",
    "Support Manager",
    "Shift Manager",
]

fixtures = [
    {"dt": "Role", "filters": [["name", "in", SOLRISE_ROLES]]},
    {"dt": "Custom DocPerm", "filters": [["role", "in", SOLRISE_ROLES]]},
    {"dt": "Workflow", "filters": [["name", "like", "Solrise %"]]},
    {"dt": "Notification", "filters": [["name", "like", "Solrise %"]]},
    {"dt": "Report", "filters": [["report_name", "like", "Solrise %"]]},
    {"dt": "Dashboard", "filters": [["name", "like", "Solrise %"]]},
    {"dt": "Dashboard Chart", "filters": [["name", "like", "Solrise %"]]},
    {"dt": "Assignment Rule", "filters": [["name", "like", "Solrise %"]]},
    {"dt": "Service Level Agreement", "filters": [["document_type", "=", "Issue"]]},
    "Solrise FAQ",
]
