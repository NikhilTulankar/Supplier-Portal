frappe.ui.form.on("Purchase Invoice", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.docstatus === 2) return;
		frappe.db
			.count("Supplier Portal Message", {
				filters: { reference_doctype: frm.doctype, reference_name: frm.docname },
			})
			.then((count) => {
				if (count || frm.doc.docstatus === 1) {
					frm.add_custom_button(__("Supplier Messages"), () =>
						supplier_portal.chat(frm, frm.doc.supplier)
					);
				}
			});
	},
});
