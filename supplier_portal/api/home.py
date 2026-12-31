import frappe
from frappe import _
from frappe.query_builder.functions import Count, Sum
from frappe.utils import add_days, add_months, cint, date_diff, flt, getdate, today

from supplier_portal.api.billing import get_upcoming
from supplier_portal.api.orders import ORDER_FIELDS, add_progress
from supplier_portal.api.rfq import get_rfqs
from supplier_portal.quantities import OPEN_STATUSES
from supplier_portal.utils import current_supplier, get_settings, portal_users


@frappe.whitelist()
def get_home(supplier=None):
	supplier = current_supplier(supplier)
	settings = get_settings()
	orders = add_progress(
		frappe.get_all(
			"Purchase Order",
			filters={"supplier": supplier, "docstatus": 1, "status": ["in", OPEN_STATUSES]},
			fields=ORDER_FIELDS,
			order_by="schedule_date asc",
			limit=300,
		)
	)
	result = {
		"tasks": get_tasks(supplier, settings, orders),
		"deliveries": get_deliveries(orders),
		"on_time": get_on_time(supplier),
		"messages": frappe.get_all(
			"Supplier Portal Message",
			filters={"supplier": supplier, "sent_by": "Buyer"},
			fields=["reference_doctype", "reference_name", "message", "sender_name", "creation"],
			order_by="creation desc",
			limit=4,
		),
	}
	result["unread"] = frappe.db.count(
		"Supplier Portal Message", {"supplier": supplier, "sent_by": "Buyer", "seen_by_supplier": 0}
	)
	if cint(settings.allow_statement):
		result["money"] = get_money(supplier)
	return result


def get_tasks(supplier, settings, orders):
	"""Everything waiting on the supplier, most urgent first."""
	tasks = []

	def add(kind, name, title, detail, due=None):
		tasks.append({"kind": kind, "name": name, "title": title, "detail": detail, "due": due})

	if cint(settings.allow_quotations):
		for rfq in get_rfqs(supplier):
			if rfq.status == "Open":
				add("quote", rfq.name, _("Quote on {0}").format(rfq.name), items_text(rfq), rfq.required_by)
	for order in orders:
		if order.needs_confirmation:
			add("confirm", order.name, _("Confirm {0}").format(order.name), items_text(order), order.schedule_date)
		elif cint(settings.allow_shipments) and order.can_ship and is_due_soon(order.next_delivery):
			add("ship", order.name, _("Ship {0}").format(order.name), items_text(order), order.next_delivery)
		# service work has no fixed moment, so it is asked for once the order's date is near
		elif order.can_report and is_due_soon(order.next_delivery):
			add("service", order.name, _("Report work on {0}").format(order.name), items_text(order), order.next_delivery)
		if cint(settings.allow_invoices) and order.can_invoice:
			add("invoice", order.name, _("Invoice {0}").format(order.name), items_text(order))
	if cint(settings.allow_documents):
		for doc in expiring_documents(supplier, settings):
			add("document", doc.name, _("Renew {0}").format(doc.document_type), "", doc.expiry_date)

	tasks.sort(key=lambda task: (task["due"] is None, str(task["due"] or "")))
	return tasks


def items_text(row):
	if row.item_count > 1:
		return _("{0} and {1} more").format(row.first_item, row.item_count - 1)
	return row.first_item


def is_due_soon(date):
	return bool(date) and date_diff(date, today()) <= 7


def expiring_documents(supplier, settings):
	"""Latest approved copy of each document type, if it is about to expire."""
	days = cint(settings.document_reminder_days) or 30
	latest = {}
	for row in frappe.get_all(
		"Supplier Portal Document",
		filters={"supplier": supplier, "status": ["!=", "Rejected"]},
		fields=["name", "document_type", "expiry_date"],
		order_by="creation asc",
	):
		latest[row.document_type] = row
	limit = getdate(add_days(today(), days))
	return [row for row in latest.values() if row.expiry_date and getdate(row.expiry_date) <= limit]


def get_deliveries(orders):
	rows = [row for row in orders if row.next_delivery]
	rows.sort(key=lambda row: getdate(row.next_delivery))
	return [
		{
			"name": row.name,
			"date": row.next_delivery,
			"items": items_text(row),
			"days": date_diff(row.next_delivery, today()),
			"progress": row.progress,
		}
		for row in rows[:6]
	]


def get_money(supplier):
	"""Unpaid amounts per currency, split by when they fall due, plus invoices under review."""
	pi = frappe.qb.DocType("Purchase Invoice")
	rows = (
		frappe.qb.from_(pi)
		.select(pi.party_account_currency.as_("currency"), pi.due_date, Sum(pi.outstanding_amount).as_("amount"))
		.where((pi.supplier == supplier) & (pi.docstatus == 1) & (pi.outstanding_amount != 0))
		.groupby(pi.party_account_currency, pi.due_date)
	).run(as_dict=True)
	now, soon = getdate(today()), getdate(add_days(today(), 30))
	money = {}
	for row in rows:
		bucket = money.setdefault(row.currency, {"currency": row.currency, "overdue": 0, "soon": 0, "later": 0})
		due = getdate(row.due_date) if row.due_date else soon
		key = "overdue" if due < now else "soon" if due <= soon else "later"
		bucket[key] += flt(row.amount)

	users = portal_users(supplier)
	review = (
		frappe.qb.from_(pi)
		.select(Count(pi.name))
		.where((pi.supplier == supplier) & (pi.docstatus == 0) & pi.owner.isin(users))
	).run()[0][0]
	return {"balances": list(money.values()), "under_review": review, "next": next_payment(supplier)}


def next_payment(supplier):
	"""The nearest expected payment that is not late, with everything expected on the same day."""
	rows = [row for row in get_upcoming(supplier)["rows"] if row.payment["date"] and not row.payment["late"]]
	if not rows:
		return None
	first = rows[0]
	same = [
		row
		for row in rows
		if getdate(row.payment["date"]) == getdate(first.payment["date"])
		and row.party_account_currency == first.party_account_currency
	]
	return {
		"date": first.payment["date"],
		"amount": sum(flt(row.outstanding_amount) for row in same),
		"currency": first.party_account_currency,
		"planned": all(row.payment["planned"] for row in same),
	}


def get_on_time(supplier):
	"""Share of receipt lines in the last 12 months that arrived by the agreed date."""
	pr = frappe.qb.DocType("Purchase Receipt")
	pri = frappe.qb.DocType("Purchase Receipt Item")
	poi = frappe.qb.DocType("Purchase Order Item")
	rows = (
		frappe.qb.from_(pri)
		.inner_join(pr)
		.on(pr.name == pri.parent)
		.inner_join(poi)
		.on(poi.name == pri.purchase_order_item)
		.select(pr.posting_date, poi.schedule_date)
		.where(
			(pr.supplier == supplier)
			& (pr.docstatus == 1)
			& (pr.is_return == 0)
			& (pr.posting_date >= add_months(today(), -12))
		)
	).run(as_dict=True)
	rows = [row for row in rows if row.schedule_date]
	if not rows:
		return None
	on_time = sum(getdate(row.posting_date) <= getdate(row.schedule_date) for row in rows)
	return {"percent": round(100 * on_time / len(rows)), "count": len(rows)}
