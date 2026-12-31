frappe.ui.form.on("Supplier WhatsApp Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Supplier Numbers"), () => frappe.set_route("List", "Supplier WhatsApp Contact"));
		frm.add_custom_button(__("Sent Messages"), () => frappe.set_route("List", "Supplier WhatsApp Message"));
		frm.add_custom_button(__("Send Test Message"), () => {
			if (frm.is_dirty()) return frappe.msgprint(__("Save the settings first."));
			frappe.prompt(
				[{ fieldname: "mobile_no", fieldtype: "Data", label: __("Send to WhatsApp number"), reqd: 1 }],
				({ mobile_no }) =>
					frappe
						.call({ method: "supplier_portal.whatsapp.send_test", args: { mobile_no }, freeze: true })
						.then(({ message }) =>
							message.status === "Sent"
								? frappe.msgprint({ title: __("Accepted by WhatsApp"), indicator: "green", message: __("Check the phone. If nothing arrives, look at the message in WhatsApp Manager.") })
								: frappe.msgprint({ title: __("Not sent"), indicator: "red", message: frappe.utils.escape_html(message.error || "") })
						),
				__("Send Test Message"),
				__("Send")
			);
		});
	},
});
