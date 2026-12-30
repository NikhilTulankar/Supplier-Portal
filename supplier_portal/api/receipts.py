"""What the buyer actually received, rejected and sent back."""

import frappe
from frappe.utils import cint, flt

from supplier_portal.utils import current_supplier, get_own_doc

PAGE = 20


@frappe.whitelist()
def list_receipts(supplier=None, view="all", start=0):
	supplier = current_supplier(supplier)
	pr = frappe.qb.DocType("Purchase Receipt")
	pri = frappe.qb.DocType("Purchase Receipt Item")
	query = (
		frappe.qb.from_(pr)
		.select(pr.name, pr.posting_date, pr.is_return, pr.supplier_delivery_note)
		.where((pr.supplier == supplier) & (pr.docstatus == 1))
		.orderby(pr.posting_date, order=frappe.qb.desc)
		.orderby(pr.creation, order=frappe.qb.desc)
		.limit(PAGE + 1)
		.offset(max(cint(start), 0))
	)
	if view == "problems":
		rejected = frappe.qb.from_(pri).select(pri.parent).where((pri.rejected_qty > 0) & (pri.docstatus == 1))
		query = query.where((pr.is_return == 1) | pr.name.isin(rejected))
	rows = query.run(as_dict=True)
	more, rows = len(rows) > PAGE, rows[:PAGE]

	items = {}
	if rows:
		for item in frappe.get_all(
			"Purchase Receipt Item",
			filters={"parent": ["in", [row.name for row in rows]]},
			fields=["parent", "item_name", "qty", "rejected_qty", "uom", "purchase_order"],
			order_by="idx",
		):
			items.setdefault(item.pop("parent"), []).append(item)
	for row in rows:
		row["items"] = items.get(row.name, [])
		row.state = receipt_state(row, row["items"])
	return {"rows": rows, "more": more}


def receipt_state(receipt, items):
	if cint(receipt.is_return):
		return "Returned"
	return "Partly rejected" if any(flt(item.rejected_qty) for item in items) else "Accepted in full"


@frappe.whitelist()
def get_receipt(name, supplier=None):
	supplier = current_supplier(supplier)
	doc = get_own_doc("Purchase Receipt", name, supplier)
	return {
		"name": doc.name,
		"company": doc.company,
		"date": doc.posting_date,
		"state": receipt_state(doc, doc.items),
		"return_against": doc.return_against,
		"supplier_delivery_note": doc.supplier_delivery_note,
		"tracking_no": doc.lr_no,
		"items": [
			{
				"item_name": row.item_name,
				"item_code": row.item_code,
				"uom": row.uom,
				"accepted": row.qty,
				"rejected": row.rejected_qty,
				"purchase_order": row.purchase_order,
				"failed_checks": failed_checks(row.quality_inspection),
			}
			for row in doc.items
		],
	}


def failed_checks(inspection):
	"""Measured values that failed inspection, so the supplier knows what to correct."""
	if not inspection or frappe.db.get_value("Quality Inspection", inspection, "docstatus") != 1:
		return []
	return [
		{
			"check": row.specification,
			"measured": row.reading_1 if cint(row.numeric) else row.reading_value,
			"expected": f"{flt(row.min_value):g} to {flt(row.max_value):g}" if cint(row.numeric) else row.value,
		}
		for row in frappe.get_all(
			"Quality Inspection Reading",
			filters={"parent": inspection, "status": "Rejected"},
			fields=["specification", "numeric", "reading_1", "reading_value", "min_value", "max_value", "value"],
			order_by="idx",
		)
	]
