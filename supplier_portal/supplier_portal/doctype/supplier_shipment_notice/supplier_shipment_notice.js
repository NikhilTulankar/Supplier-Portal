frappe.ui.form.on("Supplier Shipment Notice", {
	refresh(frm) {
		if (frm.doc.status !== "In Transit") return;
		const call = (method) =>
			frappe.call({ method: `supplier_portal.buyer.${method}`, args: { notice: frm.doc.name }, freeze: true });

		if (!frm.doc.purchase_receipt && frappe.model.can_create("Purchase Receipt")) {
			frm.add_custom_button(__("Create Purchase Receipt"), () => {
				call("make_purchase_receipt").then(({ message }) =>
					frappe.set_route("Form", "Purchase Receipt", message)
				);
			}).addClass("btn-primary");
		}
		if (frm.perm[0].write) {
			frm.add_custom_button(__("Mark as Received"), () =>
				frappe.confirm(
					__("Use this only if the receipt was entered separately. Continue?"),
					() => call("close_notice").then(() => frm.reload_doc())
				)
			);
		}
	},
});
