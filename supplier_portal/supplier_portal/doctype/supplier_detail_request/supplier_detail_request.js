frappe.ui.form.on("Supplier Detail Request", {
	refresh(frm) {
		if (frm.doc.status !== "Pending Review" || !frm.perm[0].write) return;
		const decide = (decision, label, required) =>
			frappe.prompt(
				[{ fieldname: "note", fieldtype: "Small Text", label: __("Note to supplier"), reqd: required }],
				({ note }) =>
					frappe
						.call({
							method: "supplier_portal.buyer.review_submission",
							args: { doctype: frm.doctype, name: frm.doc.name, decision, note },
							freeze: true,
						})
						.then(() => frm.reload_doc()),
				label,
				label
			);
		frm.set_intro(
			frm.doc.request_type === "Bank Details"
				? __("Call the supplier on a number you already have before you approve. Then update the Bank Account yourself: approving does not change it.")
				: __("Approving does not change the supplier record. Update it yourself.")
		);
		frm.add_custom_button(__("Approve"), () => decide("Approved", __("Approve"), 0)).addClass("btn-primary");
		frm.add_custom_button(__("Reject"), () => decide("Rejected", __("Reject"), 1));
	},
});
