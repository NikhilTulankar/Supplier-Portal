frappe.ui.form.on("Supplier Order Response", {
	refresh(frm) {
		if (frm.doc.status !== "Pending Review" || !frm.perm[0].write) return;
		const decide = (decision, label, required) =>
			frappe.prompt(
				[{ fieldname: "note", fieldtype: "Small Text", label: __("Note to supplier"), reqd: required }],
				({ note }) =>
					frappe
						.call({
							method: "supplier_portal.buyer.review_order_response",
							args: { name: frm.doc.name, decision, note },
							freeze: true,
						})
						.then(() => frm.reload_doc()),
				label,
				label
			);
		frm.set_intro(__("Approving moves the delivery dates on the purchase order. Price or quantity changes must be made on the order itself."));
		frm.add_custom_button(__("Approve"), () => decide("Approved", __("Approve"), 0)).addClass("btn-primary");
		frm.add_custom_button(__("Decline"), () => decide("Declined", __("Decline"), 1));
	},
});
