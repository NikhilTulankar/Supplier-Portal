import frappe
from frappe import _
from frappe.query_builder.functions import Coalesce, Sum
from frappe.utils import add_months, cint, flt, getdate, today

from supplier_portal.api.orders import get_open_order
from supplier_portal.quantities import order_lines
from supplier_portal.utils import (
	attach_upload,
	clean,
	clean_date,
	clean_qty,
	current_supplier,
	get_own_doc,
	get_settings,
	is_overdue,
	notify_buyer,
	parse,
	parse_rows,
	portal_users,
	require_feature,
	save_as_supplier,
	system_rights,
)

PAGE = 20


# ---------- invoices ----------


@frappe.whitelist()
def list_invoices(supplier=None, view="all", start=0):
	supplier = current_supplier(supplier)
	pi = frappe.qb.DocType("Purchase Invoice")
	query = (
		frappe.qb.from_(pi)
		.select(
			pi.name,
			pi.bill_no,
			pi.bill_date,
			pi.posting_date,
			pi.due_date,
			pi.portal_payment_date,
			pi.on_hold,
			pi.release_date,
			pi.docstatus,
			pi.status,
			pi.is_return,
			pi.grand_total,
			pi.currency,
			pi.outstanding_amount,
			pi.party_account_currency,
		)
		.where(pi.supplier == supplier)
		.orderby(pi.posting_date, order=frappe.qb.desc)
		.orderby(pi.creation, order=frappe.qb.desc)
		.limit(PAGE + 1)
		.offset(max(cint(start), 0))
	)
	submitted = pi.docstatus == 1
	own_draft = (pi.docstatus == 0) & pi.owner.isin(portal_users(supplier))
	if view == "review":
		query = query.where(own_draft)
	elif view == "unpaid":
		query = query.where(submitted & (pi.outstanding_amount > 0))
	elif view == "paid":
		query = query.where(submitted & (pi.outstanding_amount <= 0))
	else:
		query = query.where(submitted | own_draft)

	rows = query.run(as_dict=True)
	return {"rows": [describe_invoice(row) for row in rows[:PAGE]], "more": len(rows) > PAGE}


def describe_invoice(row):
	if row.docstatus == 0:
		row.state = "Under review"
	elif cint(row.is_return):
		row.state = "Debit note"
	elif flt(row.outstanding_amount) <= 0:
		row.state = "Paid"
	elif is_overdue(row.due_date):
		row.state = "Overdue"
	elif flt(row.outstanding_amount) < flt(row.grand_total) and row.currency == row.party_account_currency:
		row.state = "Partly paid"
	else:
		row.state = "Unpaid"
	row.payment = expected_payment(row)
	for field in ("docstatus", "status", "is_return", "on_hold", "release_date", "portal_payment_date"):
		row.pop(field, None)
	return row


def expected_payment(row):
	"""When the supplier can expect the money: the date accounts planned, otherwise the due date."""
	if row.state in ("Under review", "Debit note", "Paid"):
		return None
	held = cint(row.on_hold) and (not row.release_date or getdate(row.release_date) > getdate(today()))
	planned = row.portal_payment_date
	return {
		"date": None if held else planned or row.due_date,
		"planned": bool(planned) and not held,
		"held": bool(held),  # the reason is an internal comment, so it is not sent
		"late": not held and is_overdue(planned or row.due_date),
	}


@frappe.whitelist()
def get_upcoming(supplier=None):
	"""Unpaid invoices by the date the money is expected, plus what is still being checked."""
	supplier = current_supplier(supplier)
	require_feature("allow_statement")
	rows = frappe.get_all(
		"Purchase Invoice",
		filters={"supplier": supplier, "docstatus": 1, "outstanding_amount": [">", 0], "is_return": 0},
		fields=[
			"name",
			"bill_no",
			"due_date",
			"portal_payment_date",
			"on_hold",
			"release_date",
			"docstatus",
			"status",
			"is_return",
			"grand_total",
			"currency",
			"outstanding_amount",
			"party_account_currency",
		],
		limit=500,
	)
	rows = [describe_invoice(row) for row in rows]
	rows.sort(key=lambda row: (row.payment["date"] is None, str(row.payment["date"] or "")))
	review = frappe.get_all(
		"Purchase Invoice",
		filters={"supplier": supplier, "docstatus": 0, "owner": ["in", portal_users(supplier)]},
		fields=["name", "bill_no", "grand_total", "currency", "creation"],
		order_by="creation asc",
		limit=100,
	)
	return {"rows": rows, "review": review}


@frappe.whitelist()
def get_invoice(name, supplier=None):
	supplier = current_supplier(supplier)
	doc = get_own_doc("Purchase Invoice", name, supplier)
	row = describe_invoice(
		frappe._dict(
			{
				field: doc.get(field)
				for field in (
					"name bill_no bill_date posting_date due_date docstatus status is_return grand_total "
					"net_total currency outstanding_amount party_account_currency company "
					"portal_payment_date on_hold release_date creation"
				).split()
			}
		)
	)
	row["items"] = [
		{
			"item_name": item.item_name,
			"qty": item.qty,
			"uom": item.uom,
			"rate": item.rate,
			"amount": item.amount,
			"purchase_order": item.purchase_order,
		}
		for item in doc.items
	]
	row.taxes = [{"description": tax.description, "amount": tax.tax_amount} for tax in doc.taxes]

	pe = frappe.qb.DocType("Payment Entry")
	ref = frappe.qb.DocType("Payment Entry Reference")
	row.payments = (
		frappe.qb.from_(ref)
		.inner_join(pe)
		.on(pe.name == ref.parent)
		.select(pe.name, pe.posting_date, pe.reference_no, ref.allocated_amount)
		.where(
			(pe.docstatus == 1)
			& (pe.party == supplier)
			& (ref.reference_doctype == "Purchase Invoice")
			& (ref.reference_name == doc.name)
		)
		.orderby(pe.posting_date)
	).run(as_dict=True)
	# only what the supplier uploaded; files added by the accounts team stay internal
	row.files = frappe.get_all(
		"File",
		filters={
			"attached_to_doctype": doc.doctype,
			"attached_to_name": doc.name,
			"owner": ["in", portal_users(supplier)],
		},
		fields=["name", "file_name"],
	)
	return row


@frappe.whitelist(methods=["POST"])
def submit_invoice(data, supplier=None):
	"""Create a draft Purchase Invoice from an order. Rates always come from the order."""
	supplier = current_supplier(supplier)
	require_feature("allow_invoices")
	data = parse(data)
	order = get_open_order(data.order, supplier)
	bill_no = clean(data.bill_no, _("Invoice number"), required=True)
	bill_date = clean_date(data.bill_date, _("Invoice date"), required=True, not_after=today())
	entered = parse_rows(data.get("items"))

	if frappe.db.exists(
		"Purchase Invoice", {"supplier": supplier, "bill_no": bill_no, "docstatus": ["<", 2]}
	):
		frappe.throw(_("Invoice number {0} has already been submitted.").format(bill_no))

	quantities = {}
	for line in order_lines([order.name]):
		qty = clean_qty((entered.get(line.name) or {}).get("qty"), line.item_name)
		if not qty:
			continue
		if qty > line.to_invoice:
			frappe.throw(
				_("Only {0} {1} of {2} can be invoiced now.").format(line.to_invoice, line.uom, line.item_name)
			)
		quantities[line.name] = qty
	if not quantities:
		frappe.throw(_("Enter the quantity for at least one item."))

	from erpnext.buying.doctype.purchase_order.purchase_order import get_mapped_purchase_invoice

	with system_rights():
		invoice = get_mapped_purchase_invoice(order.name, ignore_permissions=True)
	set_invoice_lines(invoice, quantities)
	invoice.update({"bill_no": bill_no, "bill_date": bill_date, "update_stock": 0})
	save_as_supplier(invoice)
	attach_upload(
		invoice.doctype, invoice.name, required=cint(get_settings().invoice_attachment_required)
	)

	stated = flt(data.invoice_total)
	matches = not stated or abs(stated - flt(invoice.grand_total)) <= 1
	if not matches:
		invoice.add_comment(
			"Comment",
			_("Check the total: the supplier's invoice says {0}, this draft comes to {1}.").format(
				frappe.format_value(stated, {"fieldtype": "Currency", "options": invoice.currency}),
				frappe.format_value(
					invoice.grand_total, {"fieldtype": "Currency", "options": invoice.currency}
				),
			),
		)
	notify_buyer(
		invoice,
		_("{0} submitted invoice {1} for {2}").format(invoice.supplier_name, bill_no, order.name),
		order.owner,
	)
	return {
		"name": invoice.name,
		"grand_total": invoice.grand_total,
		"currency": invoice.currency,
		"total_matches": matches,
	}


def set_invoice_lines(invoice, quantities):
	"""Keep only the invoiced lines, linked to the receipts they are billed against."""
	templates = {row.po_detail: row for row in invoice.items if row.po_detail in quantities}
	missing = set(quantities) - set(templates)
	if missing:
		frappe.throw(_("Some of these items are already fully invoiced. Reload the page and try again."))

	rows = []
	for po_detail, qty in quantities.items():
		for receipt_row, share in split_over_receipts(po_detail, qty):
			row = templates[po_detail].as_dict(no_default_fields=True)
			for field in ("name", "parent", "idx"):
				row.pop(field, None)
			row.update({"qty": share, "received_qty": 0, "rejected_qty": 0})
			if receipt_row:
				row.update({"purchase_receipt": receipt_row.parent, "pr_detail": receipt_row.name})
			rows.append(row)
	invoice.set("items", [])
	invoice.extend("items", rows)


def split_over_receipts(po_detail, qty):
	pri = frappe.qb.DocType("Purchase Receipt Item")
	pr = frappe.qb.DocType("Purchase Receipt")
	pii = frappe.qb.DocType("Purchase Invoice Item")
	receipts = (
		frappe.qb.from_(pri)
		.inner_join(pr)
		.on(pr.name == pri.parent)
		.select(pri.name, pri.parent, pri.qty, pri.returned_qty)
		.where((pri.purchase_order_item == po_detail) & (pr.docstatus == 1) & (pr.is_return == 0))
		.orderby(pr.posting_date, pr.creation)
	).run(as_dict=True)
	billed = {}
	if receipts:
		billed = dict(
			(
				frappe.qb.from_(pii)
				.select(pii.pr_detail, Sum(pii.qty))
				.where(pii.pr_detail.isin([row.name for row in receipts]) & (pii.docstatus < 2))
				.groupby(pii.pr_detail)
			).run()
		)

	left = qty
	for row in receipts:
		share = flt(min(left, flt(row.qty) - flt(row.returned_qty) - flt(billed.get(row.name))), 6)
		if share > 0:
			yield row, share
			left = flt(left - share, 6)
		if left <= 0:
			return
	if left > 0:
		yield None, left


# ---------- payments ----------


@frappe.whitelist()
def list_payments(supplier=None, start=0):
	supplier = current_supplier(supplier)
	require_feature("allow_statement")
	rows = frappe.get_all(
		"Payment Entry",
		filters={"party_type": "Supplier", "party": supplier, "docstatus": 1, "payment_type": "Pay"},
		fields=[
			"name",
			"posting_date",
			"mode_of_payment",
			"reference_no",
			"received_amount",
			"paid_to_account_currency as currency",
			"unallocated_amount",
		],
		order_by="posting_date desc, creation desc",
		start=max(cint(start), 0),
		limit=PAGE + 1,
	)
	more, rows = len(rows) > PAGE, rows[:PAGE]
	refs = {}
	if rows:
		ref = frappe.qb.DocType("Payment Entry Reference")
		pi = frappe.qb.DocType("Purchase Invoice")
		for item in (
			frappe.qb.from_(ref)
			.left_join(pi)
			.on((pi.name == ref.reference_name) & (ref.reference_doctype == "Purchase Invoice"))
			.select(ref.parent, ref.reference_doctype, ref.reference_name, ref.allocated_amount, pi.bill_no)
			.where(ref.parent.isin([row.name for row in rows]))
			.orderby(ref.idx)
		).run(as_dict=True):
			refs.setdefault(item.pop("parent"), []).append(item)
	for row in rows:
		row.references = refs.get(row.name, [])
	return {"rows": rows, "more": more}


def accounts_of(supplier):
	"""Company and currency pairs this supplier has ledger entries in."""
	gl = frappe.qb.DocType("GL Entry")
	return (
		frappe.qb.from_(gl)
		.select(gl.company, gl.account_currency.as_("currency"))
		.distinct()
		.where((gl.party_type == "Supplier") & (gl.party == supplier) & (gl.is_cancelled == 0))
		.orderby(gl.company)
	).run(as_dict=True)


@frappe.whitelist()
def get_statement(supplier=None, company=None, currency=None, from_date=None, to_date=None):
	supplier = current_supplier(supplier)
	require_feature("allow_statement")
	accounts = accounts_of(supplier)
	from_date = clean_date(from_date, _("From")) or frappe.utils.getdate(add_months(today(), -3))
	to_date = clean_date(to_date, _("To"), not_before=from_date) or frappe.utils.getdate(today())
	result = {"accounts": accounts, "from_date": from_date, "to_date": to_date, "rows": []}
	if not accounts:
		return result
	account = next(
		(row for row in accounts if row.company == company and row.currency == currency), accounts[0]
	)

	gl = frappe.qb.DocType("GL Entry")
	pi = frappe.qb.DocType("Purchase Invoice")
	pe = frappe.qb.DocType("Payment Entry")
	# positive balance = what the company owes the supplier
	amount = Sum(gl.credit_in_account_currency - gl.debit_in_account_currency)
	base = (
		(gl.party_type == "Supplier")
		& (gl.party == supplier)
		& (gl.is_cancelled == 0)
		& (gl.company == account.company)
		& (gl.account_currency == account.currency)
	)
	opening = flt(
		frappe.qb.from_(gl).select(amount).where(base & (gl.posting_date < from_date)).run()[0][0]
	)
	rows = (
		frappe.qb.from_(gl)
		.left_join(pi)
		.on((pi.name == gl.voucher_no) & (gl.voucher_type == "Purchase Invoice"))
		.left_join(pe)
		.on((pe.name == gl.voucher_no) & (gl.voucher_type == "Payment Entry"))
		.select(
			gl.posting_date,
			gl.voucher_type,
			gl.voucher_no,
			Coalesce(pi.bill_no, pe.reference_no).as_("reference"),
			amount.as_("amount"),
		)
		.where(base & (gl.posting_date >= from_date) & (gl.posting_date <= to_date))
		.groupby(gl.posting_date, gl.voucher_type, gl.voucher_no, pi.bill_no, pe.reference_no)
		.orderby(gl.posting_date, gl.voucher_no)
	).run(as_dict=True)

	balance = opening
	for row in rows:
		balance = flt(balance + flt(row.amount), 2)
		row.balance = balance
	result.update(
		{
			"company": account.company,
			"currency": account.currency,
			"opening": opening,
			"closing": balance,
			"rows": [row for row in rows if flt(row.amount, 2)],
		}
	)
	return result
