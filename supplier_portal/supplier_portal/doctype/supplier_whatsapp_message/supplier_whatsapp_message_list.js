frappe.listview_settings["Supplier WhatsApp Message"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const colors = { Queued: "orange", Sent: "green", Failed: "red" };
		return [__(doc.status), colors[doc.status] || "gray", `status,=,${doc.status}`];
	},
};
