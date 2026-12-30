// Copyright (c) 2026, Solrise and contributors
// Store License: scanned-copy preview / print, list upload with extraction and
// form-side "Extract Details" from the attached scan (docs/24).

(function () {
	const DOCTYPE = "Store License";

	function is_pdf(url) {
		return /\.pdf(\?|$)/i.test(url || "");
	}

	function is_image(url) {
		return /\.(png|jpe?g|gif|webp|bmp|tiff?)(\?|$)/i.test(url || "");
	}

	function print_image(url, name) {
		const w = window.open("", "_blank", "width=900,height=700");
		if (!w) {
			frappe.msgprint(__("Allow pop-ups to print the license."));
			return;
		}
		const safe_url = frappe.utils.escape_html(url);
		const safe_title = frappe.utils.escape_html(name || "License");
		w.document.write(
			'<html><head><title>' + safe_title + '</title></head>' +
			'<body style="margin:0;text-align:center;">' +
			'<img src="' + safe_url + '" style="max-width:100%;" onload="window.focus();window.print();" />' +
			"</body></html>"
		);
		w.document.close();
	}

	function render_preview(frm) {
		const field = frm.fields_dict.license_preview;
		if (!field) return;
		const url = frm.doc.scanned_copy;
		if (!url) {
			field.$wrapper.html(
				'<p class="text-muted">' +
					__("Upload a scanned copy to preview and print it.") +
					"</p>"
			);
			return;
		}
		const escaped = frappe.utils.escape_html(url);
		let html = '<div class="solrise-license-preview">';
		if (is_image(url)) {
			html +=
				'<p><button class="btn btn-xs btn-default" data-print-license="image">' +
				'<i class="fa fa-print"></i> ' + __("Print") + "</button> " +
				'<a class="btn btn-xs btn-default" href="' + escaped +
				'" target="_blank" rel="noopener">' + __("Open") + "</a></p>" +
				'<img src="' + escaped +
				'" style="max-width:100%;max-height:600px;border:1px solid #d1d8dd;" />';
		} else if (is_pdf(url)) {
			html +=
				'<p><button class="btn btn-xs btn-default" data-print-license="pdf">' +
				'<i class="fa fa-print"></i> ' + __("Open / Print") + "</button> " +
				'<a class="btn btn-xs btn-default" href="' + escaped +
				'" target="_blank" rel="noopener">' + __("Open in new tab") + "</a></p>" +
				'<iframe src="' + escaped +
				'" style="width:100%;height:600px;border:1px solid #d1d8dd;"></iframe>';
		} else {
			html +=
				'<p><a class="btn btn-xs btn-default" href="' + escaped +
				'" target="_blank" rel="noopener">' + __("Open scanned copy") + "</a></p>" +
				'<iframe src="' + escaped +
				'" style="width:100%;height:600px;border:1px solid #d1d8dd;"></iframe>';
		}
		html += "</div>";
		field.$wrapper.html(html);
		field.$wrapper.find('[data-print-license="image"]').on("click", function () {
			print_image(url, frm.doc.name);
		});
		field.$wrapper.find('[data-print-license="pdf"]').on("click", function () {
			window.open(url, "_blank");
		});
	}

	function extract_details(frm) {
		if (!frm.doc.scanned_copy) {
			frappe.msgprint(__("Attach the scanned copy first."));
			return;
		}
		frappe.call({
			method: "solrise_erp.licensing.preview_scanned_license",
			args: { file_url: frm.doc.scanned_copy },
			freeze: true,
			freeze_message: __("Reading the scanned license..."),
			callback: function (r) {
				const res = r.message || {};
				if (!res.ok) {
					frappe.msgprint(res.reason || __("Could not read the scanned license."));
					return;
				}
				const ex = res.extracted || {};
				const map = {
					store: ex.store,
					license_type: ex.license_type,
					license_title: ex.state && ex.license_type ? ex.state + " " + ex.license_type : ex.license_type,
					state: ex.state,
					issuing_authority: ex.issuing_authority,
					license_number: ex.license_number,
					issue_date: ex.issue_date,
					expiry_date: ex.expiry_date,
				};
				Object.keys(map).forEach(function (field) {
					if (map[field] && !frm.doc[field]) {
						frm.set_value(field, map[field]);
					}
				});
				frappe.show_alert({ message: __("Details filled from the scan."), indicator: "green" });
			},
		});
	}

	frappe.ui.form.on(DOCTYPE, {
		refresh: function (frm) {
			render_preview(frm);
			if (frm.doc.scanned_copy) {
				frm.add_custom_button(__("Extract Details"), function () {
					extract_details(frm);
				});
			}
		},
		scanned_copy: function (frm) {
			render_preview(frm);
		},
	});

	frappe.listview_settings[DOCTYPE] = {
		onload: function (listview) {
			listview.page.add_inner_button(__("Upload Scanned License"), function () {
				new frappe.ui.FileUploader({
					allow_multiple: true,
					restrictions: { allowed_file_types: [".pdf", "image/*"] },
					on_success: function (file_doc) {
						import_file(file_doc, listview);
					},
				});
			});
		},
	};

	function import_file(file_doc, listview) {
		frappe.call({
			method: "solrise_erp.licensing.import_scanned_license",
			args: { file_name: file_doc.name, file_url: file_doc.file_url },
			callback: function (r) {
				show_result(r.message || {}, listview);
			},
			error: function () {
				frappe.show_alert({
					message: __("License import failed (server error)."),
					indicator: "red",
				});
			},
		});
	}

	function show_result(res, listview) {
		const status = res.status;
		if (status === "created") {
			frappe.show_alert({
				message: __("License {0} created.", ["<a href='/app/store-license/" + res.license + "'>" + res.license + "</a>"]),
				indicator: "green",
			});
			if (listview) listview.refresh();
		} else if (status === "duplicate") {
			frappe.msgprint({
				title: __("Already exists"),
				indicator: "orange",
				message: __("Not inserted again. Existing license: <a href='/app/store-license/{0}'>{0}</a>", [res.license || ""]),
			});
		} else {
			const ex = res.extracted || {};
			let detail = res.reason || __("Could not import the scanned license.");
			if (ex.store || ex.license_number || ex.license_type) {
				detail += "<br><br>" + frappe.utils.escape_html(
					JSON.stringify({
						store: ex.store,
						license_type: ex.license_type,
						license_number: ex.license_number,
						issue_date: ex.issue_date,
						expiry_date: ex.expiry_date,
						state: ex.state,
					}, null, 1)
				).replace(/\n/g, "<br>");
			}
			frappe.msgprint({ title: __("License not created"), indicator: "red", message: detail });
		}
	}
})();
