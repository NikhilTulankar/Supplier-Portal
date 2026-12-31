app_name = "supplier_portal"
app_title = "Supplier Portal"
app_publisher = "Nikhil Tulankar"
app_description = "Self-service portal for suppliers on ERPNext"
app_email = "tulankarnikhil9@gmail.com"
app_license = "mit"
required_apps = ["erpnext"]

after_install = "supplier_portal.install.after_install"
after_migrate = "supplier_portal.install.after_migrate"
before_uninstall = "supplier_portal.install.before_uninstall"

# Suppliers land on the portal after signing in
role_home_page = {"Supplier": "supplier-portal"}

# Buyer-side buttons on standard forms
app_include_js = "/assets/supplier_portal/js/desk_chat.js"
doctype_js = {
	"Purchase Order": "public/js/desk_purchase_order.js",
	"Purchase Invoice": "public/js/desk_purchase_invoice.js",
	"Purchase Receipt": "public/js/desk_purchase_receipt.js",
	"Request for Quotation": "public/js/desk_request_for_quotation.js",
	"Supplier": "public/js/desk_supplier.js",
}

doctype_list_js = {"Purchase Invoice": "public/js/desk_purchase_invoice_list.js"}

doc_events = {
	"Request for Quotation": {"on_submit": "supplier_portal.events.alert_new_rfq"},
	"Purchase Order": {"on_submit": "supplier_portal.events.alert_new_order"},
	"Purchase Invoice": {"on_submit": "supplier_portal.events.alert_invoice_approved"},
	"Payment Entry": {"on_submit": "supplier_portal.events.alert_payment"},
	"Purchase Receipt": {
		"on_submit": [
			"supplier_portal.events.receipt_submitted",
			"supplier_portal.events.alert_rejection",
		],
		"on_cancel": "supplier_portal.events.receipt_cancelled",
		"on_trash": "supplier_portal.events.receipt_deleted",
	},
}

default_log_clearing_doctypes = {"Supplier WhatsApp Message": 90}

scheduler_events = {"daily": ["supplier_portal.events.remind_expiring_documents"]}
