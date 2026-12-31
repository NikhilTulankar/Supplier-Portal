import frappe


def execute():
	"""Turn on the new alert for sites that already use the portal."""
	frappe.db.set_single_value("Supplier Portal Settings", "alert_payment_date", 1)
