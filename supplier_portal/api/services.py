"""Finished work on service orders: the supplier reports it, the buyer approves it."""

import frappe
from frappe import _
from frappe.utils import today

from supplier_portal.api.orders import get_open_order
from supplier_portal.quantities import order_lines
from supplier_portal.utils import (
	attach_uploads,
	clean,
	clean_date,
	clean_qty,
	current_supplier,
	get_own_doc,
	notify_buyer,
	parse,
	parse_rows,
	require_feature,
)


@frappe.whitelist(methods=["POST"])
def create_report(data, supplier=None):
	supplier = current_supplier(supplier)
	require_feature("allow_service_reports")
	data = parse(data)
	order = get_open_order(data.order, supplier)
	entered = parse_rows(data.get("items"))

	started = clean_date(data.started_on, _("Work started"), not_after=today())
	doc = frappe.new_doc("Supplier Service Report")
	doc.update(
		{
			"supplier": supplier,
			"purchase_order": order.name,
			"company": order.company,
			"status": "Pending Review",
			"started_on": started,
			"finished_on": clean_date(
				data.finished_on, _("Work finished"), required=True, not_before=started, not_after=today()
			),
			"location": clean(data.location, _("Place of work")),
			"remarks": clean(data.remarks, _("What was done"), required=True, limit=1000),
		}
	)
	for line in order_lines([order.name]):
		qty = clean_qty((entered.get(line.name) or {}).get("qty"), line.item_name)
		if not qty:
			continue
		if qty > line.to_report:
			frappe.throw(
				_("Only {0} {1} of {2} is left to report.").format(line.to_report, line.uom, line.item_name)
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
		frappe.throw(_("Enter the finished quantity for at least one service."))

	doc.insert(ignore_permissions=True)
	attach_uploads(doc.doctype, doc.name)
	notify_buyer(
		doc, _("{0} finished work on {1}").format(order.supplier_name, order.name), order.owner
	)
	return doc.name


@frappe.whitelist(methods=["POST"])
def cancel_report(name, supplier=None):
	supplier = current_supplier(supplier)
	require_feature("allow_service_reports")
	doc = get_own_doc("Supplier Service Report", name, supplier, for_update=True)
	if doc.status != "Pending Review":
		frappe.throw(_("{0} has already been reviewed.").format(doc.name))
	doc.db_set("status", "Cancelled")
	notify_buyer(
		doc,
		_("Work report {0} for {1} was withdrawn by the supplier").format(doc.name, doc.purchase_order),
		frappe.db.get_value("Purchase Order", doc.purchase_order, "owner"),
	)
