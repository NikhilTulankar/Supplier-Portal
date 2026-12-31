frappe.ui.form.on("Purchase Order", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		const group = __("Supplier Portal");
		frm.add_custom_button(__("Messages"), () => supplier_portal.chat(frm, frm.doc.supplier), group);
		for (const [label, doctype] of [
			[__("Confirmations and Changes"), "Supplier Order Response"],
			[__("Shipment Notices"), "Supplier Shipment Notice"],
			[__("Finished Work"), "Supplier Service Report"],
		]) {
			frm.add_custom_button(
				label,
				() => frappe.set_route("List", doctype, { purchase_order: frm.doc.name }),
				group
			);
		}
		if (frm.doc.supplier_response === "Change Requested") {
			frm.dashboard.add_comment(
				__("The supplier asked to change this order. Review it under Supplier Portal > Confirmations and Changes."),
				"orange",
				true
			);
		}
	},
});
