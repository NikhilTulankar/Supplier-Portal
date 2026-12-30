import frappe

NEW_SETTINGS = (
	"allow_price_requests",
	"alert_new_order",
	"alert_new_rfq",
	"alert_rejection",
	"alert_invoice",
	"alert_payment",
)


def execute():
	"""Turn on the features added in 1.1, and do not show old messages as unread."""
	for field in NEW_SETTINGS:
		frappe.db.set_single_value("Supplier Portal Settings", field, 1)
	message = frappe.qb.DocType("Supplier Portal Message")
	frappe.qb.update(message).set(message.seen_by_supplier, 1).run()
