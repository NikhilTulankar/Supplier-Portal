from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import add_days, cint, fmt_money, formatdate, getdate, today

from supplier_portal.utils import get_settings, notify_supplier, portal_users


def receipt_submitted(doc, method=None):
	for name in notices_of(doc):
		frappe.db.set_value("Supplier Shipment Notice", name, "status", "Received")


def receipt_cancelled(doc, method=None):
	for name in notices_of(doc):
		frappe.db.set_value(
			"Supplier Shipment Notice", name, {"status": "In Transit", "purchase_receipt": None}
		)


def receipt_deleted(doc, method=None):
	for name in notices_of(doc):
		frappe.db.set_value("Supplier Shipment Notice", name, "purchase_receipt", None)


def notices_of(receipt):
	return frappe.get_all("Supplier Shipment Notice", {"purchase_receipt": receipt.name}, pluck="name")


def remind_expiring_documents():
	"""Daily: remind suppliers once at the configured number of days, and again a week before."""
	first = cint(get_settings().document_reminder_days)
	for days in {first, 7}:
		if not days:
			continue
		for row in frappe.get_all(
			"Supplier Portal Document",
			filters={"status": "Approved", "expiry_date": add_days(today(), days)},
			fields=["supplier", "document_type", "expiry_date"],
			distinct=True,
		):
			renewed = {
				"supplier": row.supplier,
				"document_type": row.document_type,
				"status": ["!=", "Rejected"],
				"expiry_date": [">", row.expiry_date],
			}
			if frappe.db.exists("Supplier Portal Document", renewed):
				continue
			notify_supplier(
				row.supplier,
				_("{0} expires on {1}").format(row.document_type, formatdate(row.expiry_date)),
				_("Please upload a renewed copy before it expires."),
				"documents",
			)


# ---------- alerts ----------


def alerts_on(fieldname):
	# never during imports, installs or migrations, which would email suppliers about old records
	flags = frappe.flags
	if flags.in_import or flags.in_migrate or flags.in_install or flags.in_patch:
		return False
	return cint(get_settings().get(fieldname))


def link(section, name):
	return f"{section}/{quote(name, safe='')}"


def is_backdated(date):
	"""Orders keyed in from before the portal went live should not trigger an email."""
	start = get_settings().confirm_orders_from
	return bool(start) and getdate(date) < getdate(start)


def alert_new_rfq(doc, method=None):
	if not alerts_on("alert_new_rfq"):
		return
	for row in doc.suppliers:
		notify_supplier(
			row.supplier,
			_("{0} asks for your quotation ({1})").format(doc.company, doc.name),
			_("Open the request to see the items and send your prices."),
			link("rfqs", doc.name),
			email=not cint(row.send_email),  # ERPNext emails the others itself
		)


def alert_new_order(doc, method=None):
	if alerts_on("alert_new_order") and not is_backdated(doc.transaction_date):
		notify_supplier(
			doc.supplier,
			_("New order {0} from {1}").format(doc.name, doc.company),
			_("Order value: {0}. Delivery by {1}.").format(
				fmt_money(doc.grand_total, currency=doc.currency), formatdate(doc.schedule_date)
			),
			link("orders", doc.name),
		)


def alert_rejection(doc, method=None):
	if not alerts_on("alert_rejection"):
		return
	rejected = [row for row in doc.items if row.rejected_qty]
	if doc.is_return:
		subject = _("Goods returned to you: {0}").format(doc.name)
		lines = [f"{row.item_name}: {abs(row.qty):g} {row.uom}" for row in doc.items]
	elif rejected:
		subject = _("Some goods were rejected: {0}").format(doc.name)
		lines = [f"{row.item_name}: {row.rejected_qty:g} {row.uom}" for row in rejected]
	else:
		return
	notify_supplier(doc.supplier, subject, "\n".join(lines), link("receipts", doc.name))


def alert_invoice_approved(doc, method=None):
	if alerts_on("alert_invoice") and doc.owner in portal_users(doc.supplier):
		notify_supplier(
			doc.supplier,
			_("Invoice {0} was approved").format(doc.bill_no or doc.name),
			_("Payment of {0} is due on {1}.").format(
				fmt_money(doc.outstanding_amount, currency=doc.party_account_currency), formatdate(doc.due_date)
			),
			link("invoices", doc.name),
		)


def alert_payment(doc, method=None):
	if (
		alerts_on("alert_payment")
		and doc.payment_type == "Pay"
		and doc.party_type == "Supplier"
		and not is_backdated(doc.posting_date)
	):
		message = _("{0} paid you {1} on {2}.").format(
			doc.company,
			fmt_money(doc.received_amount, currency=doc.paid_to_account_currency),
			formatdate(doc.posting_date),
		)
		if doc.reference_no:
			message += "\n" + _("Reference: {0}").format(doc.reference_no)
		notify_supplier(doc.party, _("Payment from {0}").format(doc.company), message, "payments")
