frappe.ui.form.on("Request for Quotation", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		frm.add_custom_button(__("Supplier Messages"), () => {
			const suppliers = frm.doc.suppliers.map((row) => row.supplier);
			if (suppliers.length === 1) return supplier_portal.chat(frm, suppliers[0]);
			// each supplier has a separate thread, so nobody sees who else was invited
			frappe.prompt(
				{ fieldname: "supplier", fieldtype: "Select", label: __("Supplier"), options: suppliers, reqd: 1 },
				({ supplier }) => supplier_portal.chat(frm, supplier),
				__("Choose Supplier"),
				__("Open Messages")
			);
		});
	},
});
