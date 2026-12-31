frappe.ui.form.on("Supplier WhatsApp Message", {
	refresh(frm) {
		if (frm.doc.status !== "Failed" || !frappe.user.has_role("System Manager")) return;
		frm.add_custom_button(__("Send Again"), () =>
			frappe
				.call({ method: "supplier_portal.whatsapp.send_again", args: { name: frm.doc.name }, freeze: true })
				.then(() => frm.reload_doc())
		);
	},
});
