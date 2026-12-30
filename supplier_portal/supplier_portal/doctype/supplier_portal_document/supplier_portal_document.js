frappe.ui.form.on("Supplier Portal Document", {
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
		frm.set_intro(__("Approving also adds the file to the attachments of the Supplier."));
		frm.add_custom_button(__("Approve"), () => decide("Approved", __("Approve"), 0)).addClass("btn-primary");
		frm.add_custom_button(__("Reject"), () => decide("Rejected", __("Reject"), 1));
	},
});
