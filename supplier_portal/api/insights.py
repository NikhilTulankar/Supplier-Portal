"""Calendar and performance figures."""

import re

import frappe
from frappe import _
from frappe.utils import add_months, cint, flt, get_first_day, get_last_day, getdate, today

from supplier_portal.quantities import OPEN_STATUSES, order_lines
from supplier_portal.utils import current_supplier, get_settings


@frappe.whitelist()
def get_calendar(supplier=None, month=None):
	supplier = current_supplier(supplier)
	if month and not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", str(month)):
		frappe.throw(_("Invalid month"))
	first = get_first_day(f"{month}-01" if month else today())
	last = get_last_day(first)
	events = []

	def add(kind, date, title, detail="", target=None):
		events.append({"kind": kind, "date": getdate(date), "title": title, "detail": detail, "target": target})

	orders = frappe.get_all(
		"Purchase Order",
		filters={"supplier": supplier, "docstatus": 1, "status": ["in", OPEN_STATUSES]},
		pluck="name",
		limit=500,
	)
	deliveries = {}
	for line in order_lines(orders):
		if line.to_ship and line.schedule_date and first <= getdate(line.schedule_date) <= last:
			deliveries.setdefault((getdate(line.schedule_date), line.parent), []).append(line.item_name)
	for (date, order), names in deliveries.items():
		add("delivery", date, order, ", ".join(names[:3]), f"orders/{order}")

	for row in frappe.get_all(
		"Supplier Shipment Notice",
		filters={
			"supplier": supplier,
			"status": "In Transit",
			"expected_arrival": ["between", [first, last]],
		},
		fields=["name", "purchase_order", "expected_arrival"],
	):
		add("arrival", row.expected_arrival, row.name, row.purchase_order, f"orders/{row.purchase_order}")

	if cint(get_settings().allow_statement):
		for row in frappe.get_all(
			"Purchase Invoice",
			filters={
				"supplier": supplier,
				"docstatus": 1,
				"outstanding_amount": [">", 0],
			},
			fields=[
				"name",
				"bill_no",
				"due_date",
				"portal_payment_date",
				"outstanding_amount",
				"party_account_currency",
			],
		):
			# the date accounts planned, if there is one
			row.due_date = row.portal_payment_date or row.due_date
			if not row.due_date or not first <= getdate(row.due_date) <= last:
				continue
			events.append(
				{
					"kind": "payment",
					"date": row.due_date,
					"title": row.bill_no or row.name,
					"amount": row.outstanding_amount,
					"currency": row.party_account_currency,
					"target": f"invoices/{row.name}",
				}
			)
	events.sort(key=lambda event: getdate(event["date"]))
	return {"month": str(first)[:7], "events": events}


@frappe.whitelist()
def get_performance(supplier=None):
	supplier = current_supplier(supplier)
	start = get_first_day(add_months(today(), -11))
	months = [str(add_months(start, i))[:7] for i in range(12)]
	return {
		"months": months,
		"orders": order_value(supplier, start),
		"delivery": delivery_record(supplier, start),
		"quality": quality_record(supplier, start),
		"quotes": quote_record(supplier, start),
	}


def order_value(supplier, start):
	"""Net order value per month, separately for each currency."""
	result = {}
	for row in frappe.get_all(
		"Purchase Order",
		filters={"supplier": supplier, "docstatus": 1, "transaction_date": [">=", start]},
		fields=["transaction_date", "net_total", "currency"],
	):
		month = str(row.transaction_date)[:7]
		bucket = result.setdefault(row.currency, {})
		bucket[month] = flt(bucket.get(month)) + flt(row.net_total)
	return result


def receipt_lines(supplier, start):
	pr = frappe.qb.DocType("Purchase Receipt")
	pri = frappe.qb.DocType("Purchase Receipt Item")
	poi = frappe.qb.DocType("Purchase Order Item")
	return (
		frappe.qb.from_(pri)
		.inner_join(pr)
		.on(pr.name == pri.parent)
		.left_join(poi)
		.on(poi.name == pri.purchase_order_item)
		.select(pr.name, pr.posting_date, pri.item_name, pri.rejected_qty, pri.returned_qty, pri.uom, poi.schedule_date)
		.where(
			(pr.supplier == supplier) & (pr.docstatus == 1) & (pr.is_return == 0) & (pr.posting_date >= start)
		)
		.orderby(pr.posting_date, order=frappe.qb.desc)
	).run(as_dict=True)


def delivery_record(supplier, start):
	months, late = {}, []
	for row in receipt_lines(supplier, start):
		if not row.schedule_date:
			continue
		days = (getdate(row.posting_date) - getdate(row.schedule_date)).days
		bucket = months.setdefault(str(row.posting_date)[:7], {"total": 0, "good": 0})
		bucket["total"] += 1
		bucket["good"] += days <= 0
		if days > 0 and len(late) < 10:
			late.append({"receipt": row.name, "item_name": row.item_name, "date": row.posting_date, "days": days})
	return summary(months) | {"late": late}


def quality_record(supplier, start):
	months, rejected = {}, []
	for row in receipt_lines(supplier, start):
		bad = flt(row.rejected_qty) + flt(row.returned_qty)
		bucket = months.setdefault(str(row.posting_date)[:7], {"total": 0, "good": 0})
		bucket["total"] += 1
		bucket["good"] += not bad
		if bad and len(rejected) < 10:
			rejected.append(
				{
					"receipt": row.name,
					"item_name": row.item_name,
					"date": row.posting_date,
					"qty": bad,
					"uom": row.uom,
				}
			)
	return summary(months) | {"rejected": rejected}


def summary(months):
	total = sum(row["total"] for row in months.values())
	good = sum(row["good"] for row in months.values())
	return {"months": months, "total": total, "percent": round(100 * good / total) if total else None}


def quote_record(supplier, start):
	"""Quotations sent in the last 12 months and how many led to an order."""
	quotes = frappe.get_all(
		"Supplier Quotation",
		filters={"supplier": supplier, "docstatus": 1, "transaction_date": [">=", start]},
		pluck="name",
	)
	won = 0
	if quotes:
		poi = frappe.qb.DocType("Purchase Order Item")
		won = len(
			(
				frappe.qb.from_(poi)
				.select(poi.supplier_quotation)
				.distinct()
				.where(poi.supplier_quotation.isin(quotes) & (poi.docstatus == 1))
			).run()
		)
	return {"sent": len(quotes), "won": won}
