frappe.listview_settings["Supplier Service Report"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const colors = { "Pending Review": "orange", Approved: "green", Rejected: "red" };
		return [__(doc.status), colors[doc.status] || "gray", `status,=,${doc.status}`];
	},
};
