frappe.ui.form.on("Supplier Price Request", {
	refresh(frm) {
		if (frm.doc.status !== "Pending Review" || !frm.perm[0].write) return;
		const decide = (decision, label, required) =>
			frappe.prompt(
				[{ fieldname: "note", fieldtype: "Small Text", label: __("Note to supplier"), reqd: required }],
				({ note }) =>
					frappe
						.call({
							method: "supplier_portal.buyer.review_price_request",
							args: { name: frm.doc.name, decision, note },
							freeze: true,
						})
						.then(() => frm.reload_doc()),
				label,
				label
			);
		frm.set_intro(__("Approving adds an Item Price for this supplier from the effective date and ends the previous one. Existing orders do not change."));
		frm.add_custom_button(__("Approve"), () => decide("Approved", __("Approve"), 0)).addClass("btn-primary");
		frm.add_custom_button(__("Reject"), () => decide("Rejected", __("Reject"), 1));
	},
});
