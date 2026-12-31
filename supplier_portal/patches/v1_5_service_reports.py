import frappe


def execute():
	"""Turn on service reports for sites that already use the portal."""
	for field in ("allow_service_reports", "service_approval_required"):
		frappe.db.set_single_value("Supplier Portal Settings", field, 1)
