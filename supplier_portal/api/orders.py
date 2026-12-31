import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import cint, flt, getdate, today

from supplier_portal.quantities import OPEN_STATUSES, lines_by_order, order_lines
from supplier_portal.utils import (
	attach_upload,
	clean,
	clean_date,
	clean_qty,
	current_supplier,
	get_own_doc,
	get_settings,
	list_files,
	notify_buyer,
	parse,
	parse_rows,
	require_feature,
	to_text,
)

PAGE = 20


@frappe.whitelist()
def list_orders(supplier=None, view="open", search=None, start=0):
	supplier = current_supplier(supplier)
	filters = {"supplier": supplier, "docstatus": 1}
	if view == "open":
		filters["status"] = ["in", [*OPEN_STATUSES, "On Hold"]]
	elif view == "done":
		filters["status"] = ["in", ["Completed", "Closed", "Delivered"]]
	if search:
		filters["name"] = ["like", f"%{clean(search)}%"]

	rows = frappe.get_all(
		"Purchase Order",
		filters=filters,
		fields=ORDER_FIELDS,
		order_by="transaction_date desc, creation desc",
		start=max(cint(start), 0),
		limit=PAGE + 1,
	)
	return {"rows": add_progress(rows[:PAGE]), "more": len(rows) > PAGE}


ORDER_FIELDS = [
	"name",
	"company",
	"transaction_date",
	"schedule_date",
	"status",
	"grand_total",
	"currency",
	"per_received",
	"per_billed",
	"supplier_response",
]


def add_progress(orders):
	"""Add what the order tracker shows: confirmed, shipped, received, invoiced, paid."""
	names = [row.name for row in orders]
	lines = lines_by_order(names)
	paid = paid_share(names)
	for row in orders:
		own = lines.get(row.name, [])
		row.item_count = len(own)
		row.first_item = own[0].item_name if own else ""
		set_progress(row, own, paid.get(row.name, 0))
	return orders


def set_progress(row, lines, paid):
	is_open = row.status in OPEN_STATUSES
	row.needs_confirmation = needs_confirmation(row)
	row.can_ship = is_open and any(line.to_ship for line in lines)
	row.can_invoice = is_open and any(line.to_invoice for line in lines)
	row.can_report = is_open and any(line.to_report for line in lines)
	ship_dates = [line.schedule_date for line in lines if (line.to_ship or line.to_report) and line.schedule_date]
	row.next_delivery = min(ship_dates) if ship_dates and is_open else None

	shipping = [line for line in lines if (line.is_stock_item or line.is_fixed_asset)]
	ordered = sum(flt(line.qty) for line in shipping)
	received = sum(min(flt(line.received_qty), flt(line.qty)) for line in shipping)
	shipped = min(received + sum(line.in_transit for line in shipping), ordered)
	row.progress = {
		# goods that are on their way or delivered need no separate confirmation
		"confirmed": 100 if row.supplier_response == "Accepted" or shipped else 0,
		# services have nothing to ship or receive
		"shipped": round(100 * shipped / ordered) if ordered else None,
		"received": round(100 * received / ordered) if ordered else None,
		"invoiced": round(min(flt(row.per_billed), 100)),
		"paid": round(paid),
	}
	work = [line for line in lines if line.is_service]
	if work and not shipping and cint(get_settings().allow_service_reports):
		# a service order follows the same road: finished instead of shipped, approved instead of received
		total = sum(flt(line.qty) for line in work) or 1
		done = sum(line.reported_qty for line in work)
		row.progress.update(
			{
				"service": True,
				"confirmed": 100 if row.supplier_response == "Accepted" or done else 0,
				"shipped": round(100 * done / total),
				"received": round(100 * sum(line.approved_qty for line in work) / total),
			}
		)


def needs_confirmation(row):
	settings = get_settings()
	return bool(
		cint(settings.allow_order_response)
		and row.status in OPEN_STATUSES
		and row.supplier_response not in ("Accepted", "Change Requested")
		and not flt(row.per_received)
		and settings.confirm_orders_from
		and getdate(row.transaction_date) >= getdate(settings.confirm_orders_from)
	)


def paid_share(orders):
	"""Paid part of each order's value, based on its submitted invoices."""
	if not orders:
		return {}
	pi = frappe.qb.DocType("Purchase Invoice")
	pii = frappe.qb.DocType("Purchase Invoice Item")
	po = frappe.qb.DocType("Purchase Order")
	rows = (
		frappe.qb.from_(pii)
		.inner_join(pi)
		.on(pi.name == pii.parent)
		.inner_join(po)
		.on(po.name == pii.purchase_order)
		.select(
			pii.purchase_order,
			po.net_total.as_("ordered"),
			pi.name,
			pi.grand_total,
			pi.outstanding_amount,
			pi.conversion_rate,
			pi.currency,
			pi.party_account_currency,
			Sum(pii.net_amount).as_("amount"),
		)
		.where(pii.purchase_order.isin(orders) & (pi.docstatus == 1))
		.groupby(pii.purchase_order, pi.name)
	).run(as_dict=True)

	share = {}
	for row in rows:
		total = flt(row.grand_total)
		if row.party_account_currency != row.currency:
			total *= flt(row.conversion_rate)
		if not total or not flt(row.ordered):
			continue
		settled = max(min(1 - flt(row.outstanding_amount) / total, 1), 0)
		share[row.purchase_order] = share.get(row.purchase_order, 0) + settled * flt(row.amount) / flt(
			row.ordered
		)
	return {order: min(max(value, 0), 1) * 100 for order, value in share.items()}


@frappe.whitelist()
def get_order(name, supplier=None):
	supplier = current_supplier(supplier)
	doc = get_own_doc("Purchase Order", name, supplier)
	row = frappe._dict({field: doc.get(field) for field in ORDER_FIELDS})
	lines = order_lines([doc.name])
	set_progress(row, lines, paid_share([doc.name]).get(doc.name, 0))
	for line in lines:
		line.description = to_text(line.description)
		for field in ("parent", "is_stock_item", "is_fixed_asset", "delivered_by_supplier"):
			del line[field]

	response = frappe.get_all(
		"Supplier Order Response",
		filters={"purchase_order": doc.name, "supplier": supplier},
		fields=["name", "status", "reason", "supplier_reference", "reviewer_note", "creation"],
		order_by="creation desc",
		limit=1,
	)
	if response:
		response[0]["items"] = frappe.get_all(
			"Supplier Order Response Item",
			filters={"parent": response[0].name},
			fields=["item_name", "current_date", "proposed_date"],
			order_by="idx",
		)

	row.update(
		{
			"net_total": doc.net_total,
			"items": lines,
			"taxes": [
				{"description": to_text(tax.description), "amount": tax.tax_amount} for tax in doc.taxes
			],
			"terms": to_text(doc.terms),
			"ship_to": to_text(doc.get("shipping_address_display")),
			"bill_to": to_text(doc.get("billing_address_display")),
			"payment_schedule": [
				{"due_date": term.due_date, "amount": term.payment_amount, "term": term.payment_term}
				for term in doc.get("payment_schedule") or []
			],
			"response": response[0] if response else None,
			"can_respond": can_respond(doc),
			"shipments": get_shipments(supplier, order=doc.name),
			"reports": get_reports(supplier, doc.name),
		}
	)
	return row


def get_reports(supplier, order):
	"""Finished work the supplier reported on this order, newest first."""
	rows = frappe.get_all(
		"Supplier Service Report",
		filters={"supplier": supplier, "purchase_order": order},
		fields=[
			"name",
			"status",
			"started_on",
			"finished_on",
			"location",
			"remarks",
			"reviewer_note",
			"creation",
		],
		order_by="creation desc",
	)
	for row in rows:
		row["items"] = frappe.get_all(
			"Supplier Service Report Item",
			filters={"parent": row.name},
			fields=["item_name", "qty", "uom"],
			order_by="idx",
		)
		row.files = list_files("Supplier Service Report", row.name)
	return rows


def can_respond(doc):
	return bool(
		cint(get_settings().allow_order_response)
		and doc.status in OPEN_STATUSES
		and doc.supplier_response != "Change Requested"
		and flt(doc.per_received) < 100
	)


def get_open_order(name, supplier):
	doc = get_own_doc("Purchase Order", name, supplier, for_update=True)
	if doc.status not in OPEN_STATUSES:
		frappe.throw(_("{0} is {1}, so this action is not available.").format(doc.name, _(doc.status).lower()))
	return doc


@frappe.whitelist(methods=["POST"])
def accept_order(name, reference=None, supplier=None):
	supplier = current_supplier(supplier)
	require_feature("allow_order_response")
	order = get_open_order(name, supplier)
	if order.supplier_response == "Accepted":
		frappe.throw(_("{0} is already confirmed.").format(order.name))
	if flt(order.per_received) >= 100:
		frappe.throw(_("{0} is already delivered.").format(order.name))
	if not can_respond(order):
		frappe.throw(_("A change request for {0} is waiting for the buyer.").format(order.name))

	reference = clean(reference, _("Your order reference"))
	doc = new_response(order, "Accepted", "Accepted")
	doc.supplier_reference = reference
	doc.insert(ignore_permissions=True)

	# standard ERPNext confirmation fields, so existing reports pick this up
	order.db_set(
		{
			"supplier_response": "Accepted",
			"order_confirmation_no": reference or doc.name,
			"order_confirmation_date": today(),
		}
	)
	order.add_comment("Info", _("confirmed this order on the supplier portal"))
	notify_buyer(order, _("{0} confirmed {1}").format(order.supplier_name, order.name), order.owner)


@frappe.whitelist(methods=["POST"])
def request_change(data, supplier=None):
	supplier = current_supplier(supplier)
	require_feature("allow_order_response")
	data = parse(data)
	order = get_open_order(data.name, supplier)
	if not can_respond(order):
		frappe.throw(_("A change cannot be requested for {0} right now.").format(order.name))

	doc = new_response(order, "Change Requested", "Pending Review")
	doc.reason = clean(data.reason, _("Reason"), required=True, limit=1000)
	entered = parse_rows(data.get("items") or [])
	for line in order.items:
		date = clean_date(
			(entered.get(line.name) or {}).get("date"), _("New date for {0}").format(line.item_name)
		)
		if not date or date == getdate(line.schedule_date):
			continue
		if date < getdate(today()):
			frappe.throw(_("New date for {0} cannot be in the past.").format(line.item_name))
		doc.append(
			"items",
			{
				"item_code": line.item_code,
				"item_name": line.item_name,
				"purchase_order_item": line.name,
				"current_date": line.schedule_date,
				"proposed_date": date,
			},
		)
	doc.insert(ignore_permissions=True)
	order.db_set("supplier_response", "Change Requested")
	notify_buyer(
		doc, _("{0} asked to change {1}").format(order.supplier_name, order.name), order.owner
	)


def new_response(order, response, status):
	doc = frappe.new_doc("Supplier Order Response")
	doc.update(
		{
			"purchase_order": order.name,
			"supplier": order.supplier,
			"company": order.company,
			"response": response,
			"status": status,
		}
	)
	return doc


# ---------- shipments ----------


@frappe.whitelist()
def list_shipments(supplier=None):
	return get_shipments(current_supplier(supplier))


@frappe.whitelist()
def get_packing_slip(name, supplier=None):
	supplier = current_supplier(supplier)
	doc = get_own_doc("Supplier Shipment Notice", name, supplier)
	order = frappe.get_doc("Purchase Order", doc.purchase_order)
	sender = frappe.db.get_value("Supplier", supplier, ["supplier_name", "primary_address"], as_dict=True)
	return get_shipments(supplier, name=doc.name)[0] | {
		"from_name": sender.supplier_name,
		"from_address": to_text(sender.primary_address),
		"to_name": order.company,
		"to_address": to_text(order.get("shipping_address_display")),
	}


def get_shipments(supplier, order=None, name=None):
	filters = {"supplier": supplier}
	if name:
		filters["name"] = name
	if order:
		filters["purchase_order"] = order
	rows = frappe.get_all(
		"Supplier Shipment Notice",
		filters=filters,
		fields=[
			"name",
			"purchase_order",
			"status",
			"dispatch_date",
			"expected_arrival",
			"transporter",
			"tracking_no",
			"vehicle_no",
			"eway_bill_no",
			"supplier_delivery_note",
			"packages",
			"remarks",
			"purchase_receipt",
		],
		order_by="creation desc",
		limit=200,
	)
	if not rows:
		return []
	items = {}
	for item in frappe.get_all(
		"Supplier Shipment Notice Item",
		filters={"parent": ["in", [row.name for row in rows]]},
		fields=["parent", "item_code", "item_name", "qty", "uom"],
		order_by="idx",
	):
		items.setdefault(item.pop("parent"), []).append(item)
	for row in rows:
		row["items"] = items.get(row.name, [])
		row.can_cancel = row.status == "In Transit" and not row.pop("purchase_receipt")
		row.files = list_files("Supplier Shipment Notice", row.name) if order else []
	return rows


@frappe.whitelist(methods=["POST"])
def create_shipment(data, supplier=None):
	supplier = current_supplier(supplier)
	require_feature("allow_shipments")
	data = parse(data)
	order = get_open_order(data.order, supplier)
	entered = parse_rows(data.get("items"))

	dispatch = clean_date(data.dispatch_date, _("Dispatch date"), required=True)
	doc = frappe.new_doc("Supplier Shipment Notice")
	doc.update(
		{
			"supplier": supplier,
			"purchase_order": order.name,
			"company": order.company,
			"status": "In Transit",
			"dispatch_date": dispatch,
			"expected_arrival": clean_date(
				data.expected_arrival, _("Expected arrival"), required=True, not_before=dispatch
			),
			"supplier_delivery_note": clean(data.supplier_delivery_note, _("Delivery note number")),
			"packages": max(cint(data.packages), 0),
			"transporter": clean(data.transporter, _("Transporter")),
			"tracking_no": clean(data.tracking_no, _("Tracking number")),
			"vehicle_no": clean(data.vehicle_no, _("Vehicle number")),
			"eway_bill_no": clean(data.eway_bill_no, _("E-way bill number")),
			"remarks": clean(data.remarks, _("Remarks"), limit=1000),
		}
	)
	for line in order_lines([order.name]):
		qty = clean_qty((entered.get(line.name) or {}).get("qty"), line.item_name)
		if not qty:
			continue
		if qty > line.to_ship:
			frappe.throw(
				_("Only {0} {1} of {2} is left to ship.").format(line.to_ship, line.uom, line.item_name)
			)
		doc.append(
			"items",
			{
				"item_code": line.item_code,
				"item_name": line.item_name,
				"qty": qty,
				"uom": line.uom,
				"purchase_order_item": line.name,
			},
		)
	if not doc.items:
		frappe.throw(_("Enter the quantity shipped for at least one item."))

	doc.insert(ignore_permissions=True)
	attach_upload(doc.doctype, doc.name)
	notify_buyer(
		doc, _("{0} shipped goods for {1}").format(order.supplier_name, order.name), order.owner
	)
	return doc.name


@frappe.whitelist(methods=["POST"])
def cancel_shipment(name, supplier=None):
	supplier = current_supplier(supplier)
	require_feature("allow_shipments")
	doc = get_own_doc("Supplier Shipment Notice", name, supplier, for_update=True)
	if doc.status != "In Transit" or doc.purchase_receipt:
		frappe.throw(_("{0} is already being received and cannot be cancelled.").format(doc.name))
	doc.db_set("status", "Cancelled")
	notify_buyer(
		doc,
		_("Shipment {0} for {1} was cancelled by the supplier").format(doc.name, doc.purchase_order),
		frappe.db.get_value("Purchase Order", doc.purchase_order, "owner"),
	)
