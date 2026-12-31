import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

CUSTOM_FIELDS = {
	"Purchase Order": [
		{
			"fieldname": "supplier_response",
			"label": "Supplier Response",
			"fieldtype": "Select",
			"options": "\nAccepted\nChange Requested\nChange Declined",
			"insert_after": "supplier_name",
			"read_only": 1,
			"no_copy": 1,
			"allow_on_submit": 1,
			"in_standard_filter": 1,
			"print_hide": 1,
			"module": "Supplier Portal",
		}
	],
	"Purchase Invoice": [
		{
			"fieldname": "portal_payment_date",
			"label": "Planned Payment Date",
			"fieldtype": "Date",
			"insert_after": "due_date",
			"description": "Shown to the supplier on the portal. Set it with Supplier Portal > Plan Payment",
			"depends_on": "eval:doc.docstatus == 1",
			"read_only": 1,
			"no_copy": 1,
			"allow_on_submit": 1,
			"in_standard_filter": 1,
			"print_hide": 1,
			"module": "Supplier Portal",
		}
	],
	"Request for Quotation Supplier": [
		{
			"fieldname": "portal_declined",
			"label": "Declined to Quote",
			"fieldtype": "Check",
			"insert_after": "quote_status",
			"read_only": 1,
			"no_copy": 1,
			"allow_on_submit": 1,
			"in_list_view": 1,
			"columns": 1,
			"module": "Supplier Portal",
		},
		{
			"fieldname": "portal_decline_reason",
			"label": "Reason for Declining",
			"fieldtype": "Small Text",
			"insert_after": "portal_declined",
			"depends_on": "portal_declined",
			"read_only": 1,
			"no_copy": 1,
			"allow_on_submit": 1,
			"module": "Supplier Portal",
		},
	],
}


def after_install():
	create_custom_fields(CUSTOM_FIELDS, ignore_validate=True)
	set_default_settings()


def after_migrate():
	create_custom_fields(CUSTOM_FIELDS, ignore_validate=True)


def set_default_settings():
	settings = frappe.get_doc("Supplier Portal Settings")
	for field in settings.meta.fields:
		if field.default and settings.get(field.fieldname) in (None, "", 0):
			settings.set(field.fieldname, field.default)
	# orders placed before the portal existed should not be flagged as unconfirmed
	settings.confirm_orders_from = settings.confirm_orders_from or frappe.utils.today()
	settings.save(ignore_permissions=True)


def before_uninstall():
	for doctype, fields in CUSTOM_FIELDS.items():
		for field in fields:
			frappe.delete_doc_if_exists("Custom Field", f"{doctype}-{field['fieldname']}", force=1)
		frappe.clear_cache(doctype=doctype)
