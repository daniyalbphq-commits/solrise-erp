// Copyright (c) 2026, Solrise and contributors
// Render this record's Vendor Invoices on a store / vendor form (docs/20).
//
// The form carries an `invoices` HTML field (created on migrate by
// solrise_erp.vendors.ensure_all). This fetches the invoices that belong to the
// record and draws a compact table - date descending - with a "New Invoice"
// button that opens a pre-filled form. Read-only: `frappe.client.get_list`
// respects the calling user's permissions.

(function () {
	const INVOICE_DOCTYPE = "Vendor Invoice";

	function money(value) {
		return frappe.format(value || 0, { fieldtype: "Currency" });
	}

	function escape(text) {
		return frappe.utils.escape_html(text || "");
	}

	function render_table(frm, rows, defaults) {
		const field = frm.fields_dict.invoices;
		if (!field) return;

		let html = '<div class="solrise-invoice-panel" style="margin-top:8px;">';
		html +=
			'<button class="btn btn-xs btn-primary" data-new-invoice="1">' +
			'<i class="fa fa-plus"></i> New Invoice</button>';
		html += '<div style="margin-top:10px;">';

		if (!rows.length) {
			html += '<p class="text-muted">No invoices yet.</p>';
		} else {
			html +=
				'<table class="table table-bordered table-sm">' +
				"<thead><tr>" +
				"<th>Date</th><th>Vendor</th><th>Store</th>" +
				'<th class="text-right">Amount</th><th>Receipt</th>' +
				"</tr></thead><tbody>";
			rows.forEach(function (row) {
				const url = "/app/vendor-invoice/" + encodeURIComponent(row.name);
				const receipt = row.receipt
					? '<a href="' +
					  escape(row.receipt) +
					  '" target="_blank" rel="noopener">View</a>'
					: "";
				html +=
					"<tr>" +
					'<td><a href="' +
					url +
					'">' +
					escape(frappe.datetime.str_to_user(row.invoice_date || "")) +
					"</a></td>" +
					"<td>" +
					escape(row.vendor) +
					"</td>" +
					"<td>" +
					escape(row.store) +
					"</td>" +
					'<td class="text-right">' +
					money(row.amount) +
					"</td>" +
					"<td>" +
					receipt +
					"</td>" +
					"</tr>";
			});
			html += "</tbody></table>";
		}
		html += "</div></div>";

		field.$wrapper.html(html);
		field.$wrapper.find("[data-new-invoice]").on("click", function () {
			frappe.route_options = defaults;
			frappe.new_doc(INVOICE_DOCTYPE);
		});
	}

	function load_invoices(frm, filters, defaults) {
		if (frm.is_new() || !frm.fields_dict.invoices) return;
		frappe.call({
			method: "frappe.client.get_list",
			args: {
				doctype: INVOICE_DOCTYPE,
				fields: ["name", "invoice_date", "amount", "vendor", "store", "receipt"],
				filters: filters,
				order_by: "invoice_date desc",
				limit_page_length: 100,
			},
			callback: function (r) {
				render_table(frm, r.message || [], defaults);
			},
		});
	}

	frappe.ui.form.on("Customer", {
		refresh: function (frm) {
			load_invoices(frm, { store: frm.doc.name }, { store: frm.doc.name });
		},
	});

	frappe.ui.form.on("Vendor", {
		refresh: function (frm) {
			load_invoices(
				frm,
				{ vendor: frm.doc.name, vendor_type: "Vendor" },
				{ vendor_type: "Vendor", vendor: frm.doc.name }
			);
		},
	});

	frappe.ui.form.on("Utility Provider", {
		refresh: function (frm) {
			load_invoices(
				frm,
				{ vendor: frm.doc.name, vendor_type: "Utility Provider" },
				{ vendor_type: "Utility Provider", vendor: frm.doc.name }
			);
		},
	});
})();
