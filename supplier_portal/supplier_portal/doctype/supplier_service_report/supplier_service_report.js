frappe.ui.form.on("Supplier Service Report", {
	refresh(frm) {
		if (frm.doc.status !== "Pending Review" || !frm.perm[0].write) return;
		const decide = (decision, label, required) =>
			frappe.prompt(
				[{ fieldname: "note", fieldtype: "Small Text", label: __("Note to supplier"), reqd: required }],
				({ note }) =>
					frappe
						.call({
							method: "supplier_portal.buyer.review_service_report",
							args: { name: frm.doc.name, decision, note },
							freeze: true,
						})
						.then(() => frm.reload_doc()),
				label,
				label
			);
		frm.set_intro(__("Check the work and the attached photos or signed report. Approved work can be invoiced by the supplier."));
		frm.add_custom_button(__("Approve Work"), () => decide("Approved", __("Approve Work"), 0)).addClass("btn-primary");
		frm.add_custom_button(__("Send Back"), () => decide("Rejected", __("Send Back"), 1));
	},
});
