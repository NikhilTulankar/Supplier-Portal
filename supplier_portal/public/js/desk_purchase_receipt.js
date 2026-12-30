frappe.ui.form.on("Purchase Receipt", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		frm.add_custom_button(__("Supplier Messages"), () => supplier_portal.chat(frm, frm.doc.supplier));
	},
});
