"""How much of each purchase order line can still be shipped, reported as finished or invoiced."""

import frappe
from frappe.query_builder.functions import Sum
from frappe.utils import cint, flt

from supplier_portal.utils import get_settings

OPEN_STATUSES = ("To Receive and Bill", "To Bill", "To Receive")


def order_lines(orders):
	"""Lines of the given orders with `to_ship`, `in_transit`, `to_report` and `to_invoice` quantities."""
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
	reported = qty_reported(orders)
	settings = get_settings()
	received_only = cint(settings.invoice_received_only)
	reports_on = cint(settings.allow_service_reports)
	approved_only = reports_on and cint(settings.service_approval_required)

	for line in lines:
		precision = 6
		ships = (line.is_stock_item or line.is_fixed_asset) and not line.delivered_by_supplier
		line.in_transit = flt(in_transit.get(line.name))
		line.invoiced_qty = flt(invoiced.get(line.name))
		line.to_ship = (
			max(flt(line.qty - line.received_qty - line.in_transit, precision), 0) if ships else 0
		)
		line.is_service = not (line.is_stock_item or line.is_fixed_asset or line.delivered_by_supplier)
		work = reported.get(line.name) or {}
		# a receipt or an invoice entered by the buyer also shows that the work was done
		line.approved_qty = min(max(flt(work.get("Approved")), flt(line.received_qty)), flt(line.qty))
		line.reported_qty = min(
			max(flt(work.get("Approved")) + flt(work.get("Pending Review")), flt(line.received_qty), line.invoiced_qty),
			flt(line.qty),
		)
		line.to_report = (
			flt(line.qty - line.reported_qty, precision) if line.is_service and reports_on else 0
		)
		if ships and received_only:
			billable = min(flt(line.received_qty), flt(line.qty))
		elif line.is_service and approved_only:
			billable = line.approved_qty
		else:
			billable = flt(line.qty)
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


def qty_reported(orders):
	"""Finished work per order line, as {line: {status: qty}}. Work sent back does not count."""
	report = frappe.qb.DocType("Supplier Service Report")
	row = frappe.qb.DocType("Supplier Service Report Item")
	result = {}
	for line, status, qty in (
		frappe.qb.from_(row)
		.inner_join(report)
		.on(report.name == row.parent)
		.select(row.purchase_order_item, report.status, Sum(row.qty))
		.where(report.purchase_order.isin(orders) & report.status.isin(["Pending Review", "Approved"]))
		.groupby(row.purchase_order_item, report.status)
	).run():
		result.setdefault(line, {})[status] = flt(qty)
	return result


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
