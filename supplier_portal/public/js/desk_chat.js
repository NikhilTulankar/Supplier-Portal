frappe.provide("supplier_portal");

/** Open the message thread that this supplier sees on the portal. */
supplier_portal.chat = (frm, supplier) => {
	const args = { doctype: frm.doctype, name: frm.docname, supplier };
	const text = frappe.utils.escape_html;
	const dialog = new frappe.ui.Dialog({
		title: __("Messages with {0}", [text(supplier)]),
		fields: [
			{ fieldname: "thread", fieldtype: "HTML" },
			{ fieldname: "message", fieldtype: "Small Text", label: __("Reply"), reqd: 1 },
		],
		primary_action_label: __("Send to Supplier"),
		primary_action({ message }) {
			dialog.disable_primary_action();
			frappe
				.call("supplier_portal.buyer.send_message", { ...args, message })
				.then((r) => {
					dialog.set_value("message", "");
					show(r.message);
				})
				.always(() => dialog.enable_primary_action());
		},
	});
	const show = (rows) => {
		const thread = rows.length
			? rows
					.map(
						(row) => `<div style="margin-bottom:12px">
							<div class="text-muted small">${text(row.sender_name || "")} (${text(__(row.sent_by))}), ${frappe.datetime.str_to_user(row.creation)}</div>
							<div style="white-space:pre-line">${text(row.message)}</div></div>`
					)
					.join("")
			: `<p class="text-muted">${__("No messages yet.")}</p>`;
		dialog.fields_dict.thread.$wrapper.html(`<div style="max-height:320px;overflow:auto">${thread}</div>`);
	};
	frappe.call("supplier_portal.buyer.get_messages", args).then((r) => {
		show(r.message);
		dialog.show();
	});
};
