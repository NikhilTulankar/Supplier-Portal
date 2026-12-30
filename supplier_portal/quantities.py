"""How much of each purchase order line can still be shipped or invoiced."""

import frappe
from frappe.query_builder.functions import Sum
from frappe.utils import cint, flt

from supplier_portal.utils import get_settings

OPEN_STATUSES = ("To Receive and Bill", "To Bill", "To Receive")


def order_lines(orders):
	"""Lines of the given orders with `to_ship`, `in_transit` and `to_invoice` quantities."""
	if not orders:
		return []

	poi = frappe.qb.DocType("Purchase Order Item")
	item = frappe.qb.DocType("Item")
	lines = (
		frappe.qb.from_(poi)
		.left_join(item)
		.on(item.name == poi.item_code)
		.select(
			poi.name,
			poi.parent,
			poi.item_code,
			poi.item_name,
			poi.supplier_part_no,
			poi.description,
			poi.qty,
			poi.received_qty,
			poi.uom,
			poi.rate,
			poi.amount,
			poi.schedule_date,
			poi.delivered_by_supplier,
			item.is_stock_item,
			item.is_fixed_asset,
		)
		.where(poi.parent.isin(orders))
		.orderby(poi.parent, poi.idx)
	).run(as_dict=True)

	in_transit = qty_in_transit(orders)
	invoiced = qty_invoiced(orders)
	received_only = cint(get_settings().invoice_received_only)

	for line in lines:
		precision = 6
		ships = (line.is_stock_item or line.is_fixed_asset) and not line.delivered_by_supplier
		line.in_transit = flt(in_transit.get(line.name))
		line.invoiced_qty = flt(invoiced.get(line.name))
		line.to_ship = (
			max(flt(line.qty - line.received_qty - line.in_transit, precision), 0) if ships else 0
		)
		billable = min(flt(line.received_qty), flt(line.qty)) if (ships and received_only) else flt(line.qty)
		line.to_invoice = max(flt(billable - line.invoiced_qty, precision), 0)
	return lines


def qty_in_transit(orders):
	notice = frappe.qb.DocType("Supplier Shipment Notice")
	row = frappe.qb.DocType("Supplier Shipment Notice Item")
	rows = (
		frappe.qb.from_(row)
		.inner_join(notice)
		.on(notice.name == row.parent)
		.select(row.purchase_order_item, Sum(row.qty))
		.where(notice.purchase_order.isin(orders) & (notice.status == "In Transit"))
		.groupby(row.purchase_order_item)
	).run()
	return dict(rows)


def qty_invoiced(orders):
	"""Counts drafts too, so the same goods cannot be invoiced twice while one is under review."""
	pii = frappe.qb.DocType("Purchase Invoice Item")
	rows = (
		frappe.qb.from_(pii)
		.select(pii.po_detail, Sum(pii.qty))
		.where(pii.purchase_order.isin(orders) & (pii.docstatus < 2))
		.groupby(pii.po_detail)
	).run()
	return dict(rows)


def lines_by_order(orders):
	grouped = {}
	for line in order_lines(orders):
		grouped.setdefault(line.parent, []).append(line)
	return grouped
