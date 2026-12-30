frappe.listview_settings["Supplier Shipment Notice"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const colors = { "In Transit": "orange", Received: "green" };
		return [__(doc.status), colors[doc.status] || "gray", `status,=,${doc.status}`];
	},
};
