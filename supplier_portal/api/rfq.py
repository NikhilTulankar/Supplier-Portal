import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, today

from supplier_portal.utils import (
	MAX_TEXT,
	attach_upload,
	clean,
	clean_date,
	clean_qty,
	current_supplier,
	get_own_doc,
	list_files,
	notify_buyer,
	parse,
	parse_rows,
	require_feature,
	save_as_supplier,
	system_rights,
	to_text,
)


@frappe.whitelist()
def list_rfqs(supplier=None):
	return get_rfqs(current_supplier(supplier))


def get_rfqs(supplier):
	rfq = frappe.qb.DocType("Request for Quotation")
	invited = frappe.qb.DocType("Request for Quotation Supplier")
	rows = (
		frappe.qb.from_(rfq)
		.inner_join(invited)
		.on(invited.parent == rfq.name)
		.select(
			rfq.name, rfq.company, rfq.transaction_date, rfq.schedule_date, rfq.owner, invited.portal_declined
		)
		.where((rfq.docstatus == 1) & (invited.supplier == supplier))
		.orderby(rfq.transaction_date, order=frappe.qb.desc)
		.orderby(rfq.creation, order=frappe.qb.desc)
		.limit(200)
	).run(as_dict=True)
	if not rows:
		return []

	names = [row.name for row in rows]
	items = {}
	for item in frappe.get_all(
		"Request for Quotation Item",
		filters={"parent": ["in", names]},
		fields=["parent", "item_name", "schedule_date"],
		order_by="parent, idx",
	):
		items.setdefault(item.parent, []).append(item)
	quotes = quotes_for(supplier, names)

	for row in rows:
		lines = items.get(row.name, [])
		dates = [line.schedule_date for line in lines if line.schedule_date]
		row.required_by = row.schedule_date or (min(dates) if dates else None)
		row.item_count = len(lines)
		row.first_item = lines[0].item_name if lines else ""
		row.quotation = quotes.get(row.name)
		row.status = rfq_status(row, row.quotation)
		del row["owner"], row["schedule_date"]
	return rows


def rfq_status(row, quotation):
	if quotation:
		return "Quoted"
	if cint(row.portal_declined):
		return "Declined"
	if row.required_by and getdate(row.required_by) < getdate(today()):
		return "Closed"
	return "Open"


def quotes_for(supplier, rfqs):
	sq = frappe.qb.DocType("Supplier Quotation")
	sqi = frappe.qb.DocType("Supplier Quotation Item")
	rows = (
		frappe.qb.from_(sq)
		.inner_join(sqi)
		.on(sqi.parent == sq.name)
		.select(sqi.request_for_quotation, sq.name, sq.docstatus, sq.grand_total, sq.currency)
		.distinct()
		.where((sq.supplier == supplier) & (sq.docstatus < 2) & sqi.request_for_quotation.isin(rfqs))
		.orderby(sq.creation)
	).run(as_dict=True)
	return {row.request_for_quotation: row for row in rows}


@frappe.whitelist()
def get_rfq(name, supplier=None):
	supplier = current_supplier(supplier)
	doc = get_own_doc("Request for Quotation", name, supplier)
	invited = next(row for row in doc.suppliers if row.supplier == supplier)
	quote = quotes_for(supplier, [doc.name]).get(doc.name)

	quoted_rows, quotation = {}, None
	if quote:
		sq = frappe.get_doc("Supplier Quotation", quote.name)
		quoted_rows = {row.request_for_quotation_item: row for row in sq.items}
		quotation = {
			"name": sq.name,
			"editable": sq.docstatus == 0,
			"valid_till": sq.valid_till,
			"quotation_number": sq.quotation_number,
			"terms": to_text(sq.terms),
			"net_total": sq.net_total,
			"grand_total": sq.grand_total,
			"currency": sq.currency,
			"files": list_files("Supplier Quotation", sq.name),
		}

	items = []
	for row in doc.items:
		quoted = quoted_rows.get(row.name)
		items.append(
			{
				"name": row.name,
				"item_code": row.item_code,
				"item_name": row.item_name,
				"description": to_text(row.description),
				"supplier_part_no": frappe.db.get_value(
					"Item Supplier", {"parent": row.item_code, "supplier": supplier}, "supplier_part_no"
				),
				"qty": row.qty,
				"uom": row.uom,
				"schedule_date": row.schedule_date,
				"quoted_qty": quoted.qty if quoted else None,
				"rate": quoted.rate if quoted else None,
				"lead_time_days": quoted.lead_time_days if quoted else None,
			}
		)

	dates = [row.schedule_date for row in doc.items if row.schedule_date]
	required_by = doc.schedule_date or (min(dates) if dates else None)
	return {
		"name": doc.name,
		"company": doc.company,
		"date": doc.transaction_date,
		"required_by": required_by,
		"message": to_text(doc.message_for_supplier),
		"terms": to_text(doc.terms),
		"currency": quotation_currency(supplier, doc.company),
		"items": items,
		"quotation": quotation,
		"declined": cint(invited.portal_declined),
		"decline_reason": invited.portal_decline_reason,
		"status": rfq_status(
			frappe._dict(portal_declined=invited.portal_declined, required_by=required_by), quote
		),
		# drawings and specifications are shared only when the buyer chose to send them
		"files": list_files(doc.doctype, doc.name) if cint(doc.get("send_attached_files")) else [],
	}


def quotation_currency(supplier, company):
	return frappe.db.get_value("Supplier", supplier, "default_currency") or frappe.get_cached_value(
		"Company", company, "default_currency"
	)


@frappe.whitelist(methods=["POST"])
def save_quotation(data, supplier=None):
	"""Create the supplier's quotation, or update it while the buyer has not submitted it yet."""
	supplier = current_supplier(supplier)
	require_feature("allow_quotations")
	data = parse(data)
	rfq = get_own_doc("Request for Quotation", data.rfq, supplier, for_update=True)
	entered = parse_rows(data.get("items"))

	quote = quotes_for(supplier, [rfq.name]).get(rfq.name)
	if quote and quote.docstatus == 1:
		frappe.throw(_("{0} is already being evaluated and can no longer be changed.").format(quote.name))

	if quote:
		sq = frappe.get_doc("Supplier Quotation", quote.name)
		sq.set("items", [])
	else:
		sq = frappe.new_doc("Supplier Quotation")
		sq.update(
			{
				"supplier": supplier,
				"company": rfq.company,
				"currency": quotation_currency(supplier, rfq.company),
				"buying_price_list": frappe.db.get_single_value("Buying Settings", "buying_price_list"),
			}
		)

	sq.transaction_date = today()
	sq.valid_till = clean_date(data.valid_till, _("Valid until"), required=True, not_before=today())
	sq.quotation_number = clean(data.quotation_number, _("Your quotation number"))
	sq.terms = frappe.utils.escape_html(clean(data.terms, _("Notes"), limit=MAX_TEXT)).replace("\n", "<br>")
	# the quoted rate is final; buying pricing rules must not change it
	sq.ignore_pricing_rule = 1

	rates = {}
	for row in rfq.items:
		line = entered.get(row.name)
		if not line or not flt(line.rate):
			continue
		if flt(line.rate) < 0:
			frappe.throw(_("Rate for {0} must be more than zero.").format(row.item_name))
		qty = clean_qty(line.qty, row.item_name)
		if not qty:
			frappe.throw(_("Enter the quantity you can supply for {0}.").format(row.item_name))
		rates[row.name] = flt(line.rate)
		sq.append(
			"items",
			{
				"item_code": row.item_code,
				"item_name": row.item_name,
				"description": row.description,
				"qty": qty,
				"uom": row.uom,
				"conversion_factor": row.conversion_factor,
				"warehouse": row.warehouse,
				"rate": flt(line.rate),
				"lead_time_days": max(cint(line.lead_time_days), 0),
				"material_request": row.material_request,
				"material_request_item": row.material_request_item,
				"request_for_quotation": rfq.name,
				"request_for_quotation_item": row.name,
				"supplier_part_no": frappe.db.get_value(
					"Item Supplier", {"parent": row.item_code, "supplier": supplier}, "supplier_part_no"
				),
			},
		)
	if not sq.items:
		frappe.throw(_("Enter a rate for at least one item."))

	with system_rights():
		sq.run_method("set_missing_values")
	for row in sq.items:
		row.rate = rates[row.request_for_quotation_item]
		row.price_list_rate = row.discount_percentage = row.discount_amount = row.margin_rate_or_amount = 0
	save_as_supplier(sq)
	attach_upload(sq.doctype, sq.name)

	set_declined(rfq, supplier, 0, "")
	notify_buyer(
		sq,
		(_("{0} updated a quotation for {1}") if quote else _("{0} quoted on {1}")).format(
			sq.supplier_name, rfq.name
		),
		rfq.owner,
	)
	return {"name": sq.name, "grand_total": sq.grand_total, "currency": sq.currency}


@frappe.whitelist(methods=["POST"])
def decline_rfq(name, reason, supplier=None):
	supplier = current_supplier(supplier)
	require_feature("allow_quotations")
	rfq = get_own_doc("Request for Quotation", name, supplier, for_update=True)
	reason = clean(reason, _("Reason"), required=True, limit=500)
	if quotes_for(supplier, [rfq.name]):
		frappe.throw(_("You have already sent a quotation for {0}.").format(rfq.name))
	set_declined(rfq, supplier, 1, reason)
	notify_buyer(
		rfq,
		_("{0} declined to quote on {1}").format(
			frappe.db.get_value("Supplier", supplier, "supplier_name"), rfq.name
		),
		rfq.owner,
	)


def set_declined(rfq, supplier, declined, reason):
	for row in rfq.suppliers:
		if row.supplier == supplier and cint(row.portal_declined) != declined:
			frappe.db.set_value(
				row.doctype, row.name, {"portal_declined": declined, "portal_decline_reason": reason}
			)
