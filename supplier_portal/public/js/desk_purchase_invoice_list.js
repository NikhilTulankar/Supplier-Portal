/** Plan the payment of several invoices at once. Keeps ERPNext's own list settings. */
{
	const settings = (frappe.listview_settings["Purchase Invoice"] = frappe.listview_settings["Purchase Invoice"] || {});
	const { onload } = settings;
	settings.onload = function (listview) {
		if (onload) onload.call(this, listview);
		listview.page.add_action_item(__("Plan Payment for Suppliers"), () =>
			supplier_portal.plan_payment(listview.get_checked_items(true)).then(() => listview.refresh())
		);
	};
}
