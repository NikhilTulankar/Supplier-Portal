frappe.ui.form.on("Purchase Invoice", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.docstatus === 2) return;
		if (frm.doc.docstatus === 1 && !frm.doc.is_return && frm.doc.outstanding_amount > 0 && frm.perm[0].write) {
			frm.add_custom_button(
				__("Plan Payment"),
				() => supplier_portal.plan_payment([frm.docname], frm.doc.portal_payment_date).then(() => frm.reload_doc()),
				__("Supplier Portal")
			);
		}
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
