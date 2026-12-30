frappe.ui.form.on("Supplier", {
	refresh(frm) {
		if (frm.is_new() || !frm.perm[0].write) return;
		if (frm.doc.portal_users?.length) {
			frm.add_custom_button(__("Portal Messages"), () => supplier_portal.chat(frm, frm.doc.name));
		}
		frm.add_custom_button(__("Invite to Supplier Portal"), () =>
			frappe.prompt(
				[
					{ fieldname: "full_name", fieldtype: "Data", label: __("Name"), reqd: 1 },
					{
						fieldname: "email",
						fieldtype: "Data",
						options: "Email",
						label: __("Email"),
						reqd: 1,
						default: frm.doc.email_id,
					},
				],
				(values) =>
					frappe
						.call({
							method: "supplier_portal.buyer.invite_user",
							args: { supplier: frm.doc.name, ...values },
							freeze: true,
						})
						.then(({ message }) => {
							frm.reload_doc();
							frappe.msgprint(
								!message.created
									? __("Access added to the existing login.")
									: message.emailed
										? __("Login created. A welcome email with a link to set the password is on its way.")
										: __("Login created, but the welcome email could not be sent. Check your outgoing email account, then use Reset Password on the User.")
							);
						}),
				__("Invite to Supplier Portal"),
				__("Give Access")
			)
		);
	},
});
