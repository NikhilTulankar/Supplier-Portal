frappe.listview_settings["Supplier Portal Document"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const colors = { "Pending Review": "orange", Approved: "green", Accepted: "green", Rejected: "red", Declined: "red" };
		return [__(doc.status), colors[doc.status] || "gray", `status,=,${doc.status}`];
	},
};
