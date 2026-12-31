"""WhatsApp alerts, as each supplier login sets them for itself."""

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from supplier_portal.utils import current_supplier
from supplier_portal.whatsapp import clean_number, is_available


@frappe.whitelist()
def get_whatsapp(supplier=None):
	current_supplier(supplier)
	row = frappe.db.get_value(
		"Supplier WhatsApp Contact", frappe.session.user, ["mobile_no", "enabled"], as_dict=True
	)
	return {
		"available": is_available(),
		"mobile_no": f"+{row.mobile_no}" if row and row.mobile_no else "",
		"enabled": bool(row and cint(row.enabled)),
	}


@frappe.whitelist(methods=["POST"])
def save_whatsapp(enabled, mobile_no=None, supplier=None):
	current_supplier(supplier)
	user, enabled = frappe.session.user, cint(enabled)
	exists = frappe.db.exists("Supplier WhatsApp Contact", user)
	if enabled and not is_available():
		frappe.throw(_("WhatsApp alerts are not available right now."))
	if not enabled and not exists:
		return
	doc = (
		frappe.get_doc("Supplier WhatsApp Contact", user)
		if exists
		else frappe.new_doc("Supplier WhatsApp Contact", user=user)
	)
	doc.enabled = enabled
	if enabled:
		doc.mobile_no = clean_number(mobile_no)
		doc.agreed_on = now_datetime()
	doc.save(ignore_permissions=True)
