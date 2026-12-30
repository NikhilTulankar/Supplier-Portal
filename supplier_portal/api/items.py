"""Items the supplier sells to us, and requests to change their price."""

import frappe
from frappe import _
from frappe.utils import add_months, flt, getdate, today

from supplier_portal.utils import (
	attach_upload,
	clean,
	clean_date,
	current_supplier,
	notify_buyer,
	parse,
	require_feature,
)


@frappe.whitelist()
def list_items(supplier=None):
	supplier = current_supplier(supplier)
	requests = frappe.get_all(
		"Supplier Price Request",
		filters={"supplier": supplier},
		fields=[
			"name",
			"item_code",
			"item_name",
			"uom",
			"currency",
			"current_rate",
			"proposed_rate",
			"effective_from",
			"status",
			"reviewer_note",
			"creation",
		],
		order_by="creation desc",
		limit=50,
	)
	pending = {row.item_code for row in requests if row.status == "Pending Review"}
	items = supplied_items(supplier)
	for row in items:
		row.pending = row.item_code in pending
	return {"items": items, "requests": requests, "price_currency": price_list_of(supplier)[1]}


def supplied_items(supplier):
	"""Everything bought from this supplier in two years, plus items assigned or priced for them."""
	po = frappe.qb.DocType("Purchase Order")
	poi = frappe.qb.DocType("Purchase Order Item")
	rows = (
		frappe.qb.from_(poi)
		.inner_join(po)
		.on(po.name == poi.parent)
		.select(poi.item_code, poi.uom, poi.rate, poi.stock_qty, poi.stock_uom, po.currency, po.transaction_date)
		.where(
			(po.supplier == supplier)
			& (po.docstatus == 1)
			& (po.transaction_date >= add_months(today(), -24))
			& poi.item_code.isnotnull()
		)
		.orderby(po.transaction_date, order=frappe.qb.desc)
		.orderby(po.creation, order=frappe.qb.desc)
		.limit(5000)
	).run(as_dict=True)

	items, year_ago = {}, getdate(add_months(today(), -12))
	for row in rows:
		item = items.setdefault(
			row.item_code,
			frappe._dict(
				last_rate=row.rate, last_uom=row.uom, currency=row.currency, last_date=row.transaction_date, year_qty=0
			),
		)
		if getdate(row.transaction_date) >= year_ago:
			item.year_qty += flt(row.stock_qty)

	part_numbers = {}
	for row in frappe.get_all(
		"Item Supplier", filters={"supplier": supplier}, fields=["parent", "supplier_part_no"]
	):
		part_numbers[row.parent] = row.supplier_part_no
		items.setdefault(row.parent, frappe._dict(year_qty=0))
	for row in agreed_prices(supplier):
		item = items.setdefault(row.item_code, frappe._dict(year_qty=0))
		item.agreed_rate, item.agreed_currency, item.agreed_uom = row.price_list_rate, row.currency, row.uom

	if not items:
		return []
	result = []
	for master in frappe.get_all(
		"Item",
		filters={"name": ["in", list(items)], "disabled": 0, "has_variants": 0},
		fields=["name as item_code", "item_name", "stock_uom"],
		order_by="item_name",
	):
		result.append(
			frappe._dict({**master, **items[master.item_code], "part_no": part_numbers.get(master.item_code)})
		)
	return result


def agreed_prices(supplier, item_code=None):
	"""Prices in force today that are specific to this supplier, oldest first."""
	price = frappe.qb.DocType("Item Price")
	query = (
		frappe.qb.from_(price)
		.select(price.item_code, price.uom, price.price_list_rate, price.currency)
		.where(
			(price.supplier == supplier)
			& (price.buying == 1)
			& (price.valid_from.isnull() | (price.valid_from <= today()))
			& (price.valid_upto.isnull() | (price.valid_upto >= today()))
		)
		.orderby(price.valid_from)
	)
	if item_code:
		query = query.where(price.item_code == item_code)
	return query.run(as_dict=True)


def price_list_of(supplier):
	name = frappe.db.get_value("Supplier", supplier, "default_price_list") or frappe.db.get_single_value(
		"Buying Settings", "buying_price_list"
	)
	currency = frappe.db.get_value("Price List", {"name": name, "enabled": 1, "buying": 1}, "currency")
	return (name, currency) if name and currency else (None, None)


@frappe.whitelist(methods=["POST"])
def request_price(data, supplier=None):
	supplier = current_supplier(supplier)
	require_feature("allow_price_requests")
	data = parse(data)
	item = next((row for row in supplied_items(supplier) if row.item_code == data.item_code), None)
	if not item:
		frappe.throw(_("This item is not in your list."))
	price_list, currency = price_list_of(supplier)
	if not price_list:
		frappe.throw(_("Your buyer has not set up a price list yet. Please send them a message."))
	if frappe.db.exists(
		"Supplier Price Request",
		{"supplier": supplier, "item_code": item.item_code, "status": "Pending Review"},
	):
		frappe.throw(_("A price request for {0} is already waiting for the buyer.").format(item.item_name))
	rate = flt(data.rate)
	if not 0 < rate < 1e12:
		frappe.throw(_("Enter the new price."))

	uom = item.agreed_uom or item.last_uom or item.stock_uom
	known = ((item.agreed_rate, item.agreed_currency), (item.last_rate, item.currency))
	doc = frappe.new_doc("Supplier Price Request")
	doc.update(
		{
			"supplier": supplier,
			"item_code": item.item_code,
			"item_name": item.item_name,
			"uom": uom,
			"price_list": price_list,
			"currency": currency,
			"current_rate": next((value for value, unit in known if value and unit == currency), 0),
			"proposed_rate": rate,
			"effective_from": clean_date(
				data.effective_from, _("Effective from"), required=True, not_before=today()
			),
			"reason": clean(data.reason, _("Reason"), required=True, limit=1000),
			"status": "Pending Review",
		}
	)
	doc.insert(ignore_permissions=True)
	file = attach_upload(doc.doctype, doc.name)
	if file:
		doc.db_set("attachment", file.file_url)
	notify_buyer(
		doc,
		_("{0} asked for a new price for {1}").format(
			frappe.db.get_value("Supplier", supplier, "supplier_name"), item.item_name
		),
	)
