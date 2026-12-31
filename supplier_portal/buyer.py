"""Actions for the purchase team, used by buttons on the desk forms."""

from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, validate_email_address

from supplier_portal.api.account import MESSAGE_DOCTYPES, add_message, read_messages
from supplier_portal.utils import clean, clean_date, get_own_doc, get_settings, notify_supplier


@frappe.whitelist(methods=["POST"])
def review_order_response(name, decision, note=None):
	"""Approve or decline a change request. Approving moves the delivery dates on the order."""
	doc = frappe.get_doc("Supplier Order Response", name, for_update=True)
	doc.check_permission("write")
	order = frappe.get_doc("Purchase Order", doc.purchase_order)
	order.check_permission("write")
	if doc.status != "Pending Review":
		frappe.throw(_("{0} has already been reviewed.").format(doc.name))
	if decision not in ("Approved", "Declined"):
		frappe.throw(_("Invalid decision"))
	if order.docstatus != 1:
		frappe.throw(_("{0} is not an active order.").format(order.name))
	note = clean(note, _("Note"), required=decision == "Declined", limit=1000)

	if decision == "Approved":
		dates = {row.purchase_order_item: row.proposed_date for row in doc.items}
		for row in order.items:
			if row.name in dates:
				row.db_set("schedule_date", dates[row.name])
		all_dates = [getdate(row.schedule_date) for row in order.items if row.schedule_date]
		values = {"supplier_response": "Accepted", "order_confirmation_date": frappe.utils.today()}
		if all_dates:
			values["schedule_date"] = min(all_dates)
		if not order.order_confirmation_no:
			values["order_confirmation_no"] = doc.name
		order.db_set(values)
		order.add_comment("Info", _("approved the supplier's change request {0}").format(doc.name))
	else:
		order.db_set("supplier_response", "Change Declined")

	doc.db_set({"status": decision, "reviewer_note": note, "reviewed_by": frappe.session.user})
	notify_supplier(
		doc.supplier,
		(
			_("Your change request for {0} was approved")
			if decision == "Approved"
			else _("Your change request for {0} was declined")
		).format(order.name),
		note or _("The new delivery dates are now on the order."),
		f"orders/{quote(order.name, safe='')}",
	)


@frappe.whitelist(methods=["POST"])
def review_submission(doctype, name, decision, note=None):
	"""Approve or reject an uploaded document or a company detail request."""
	if doctype not in ("Supplier Portal Document", "Supplier Detail Request"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if decision not in ("Approved", "Rejected"):
		frappe.throw(_("Invalid decision"))
	doc = frappe.get_doc(doctype, name, for_update=True)
	doc.check_permission("write")
	if doc.status != "Pending Review":
		frappe.throw(_("{0} has already been reviewed.").format(doc.name))
	note = clean(note, _("Note"), required=decision == "Rejected", limit=1000)
	doc.db_set({"status": decision, "reviewer_note": note, "reviewed_by": frappe.session.user})

	is_document = doctype == "Supplier Portal Document"
	if is_document and decision == "Approved":
		attach_to_supplier(doc)
	subject = _("{0}: {1}").format(doc.document_type if is_document else doc.request_type, _(decision).lower())
	notify_supplier(
		doc.supplier, subject, note or subject, "documents" if is_document else "company"
	)


@frappe.whitelist(methods=["POST"])
def review_service_report(name, decision, note=None):
	"""Approve finished work, which lets the supplier invoice it, or send it back with a reason."""
	doc = frappe.get_doc("Supplier Service Report", name, for_update=True)
	doc.check_permission("write")
	if doc.status != "Pending Review":
		frappe.throw(_("{0} has already been reviewed.").format(doc.name))
	if decision not in ("Approved", "Rejected"):
		frappe.throw(_("Invalid decision"))
	note = clean(note, _("Note"), required=decision == "Rejected", limit=1000)
	doc.db_set(
		{
			"status": decision,
			"reviewer_note": note,
			"reviewed_by": frappe.session.user,
			"reviewed_on": frappe.utils.today(),
		}
	)
	approved = decision == "Approved"
	notify_supplier(
		doc.supplier,
		(_("Your work on {0} was approved") if approved else _("Your work report for {0} was sent back")).format(
			doc.purchase_order
		),
		note or _("You can send your invoice for it now."),
		f"orders/{quote(doc.purchase_order, safe='')}",
	)


@frappe.whitelist(methods=["POST"])
def make_purchase_receipt(notice):
	"""Create a draft Purchase Receipt with exactly what the supplier says was shipped."""
	doc = frappe.get_doc("Supplier Shipment Notice", notice, for_update=True)
	doc.check_permission("read")
	frappe.has_permission("Purchase Receipt", "create", throw=True)
	if doc.status != "In Transit":
		frappe.throw(_("{0} is {1}.").format(doc.name, _(doc.status).lower()))
	if doc.purchase_receipt:
		frappe.throw(_("{0} already exists for this shipment.").format(doc.purchase_receipt))

	from erpnext.buying.doctype.purchase_order.purchase_order import (
		make_purchase_receipt as map_purchase_receipt,
	)

	shipped = {row.purchase_order_item: flt(row.qty) for row in doc.items}
	receipt = map_purchase_receipt(doc.purchase_order)
	rows = [row for row in receipt.items if row.purchase_order_item in shipped]
	if not rows:
		frappe.throw(_("Everything in this shipment has already been received."))
	for row in rows:
		row.qty = row.received_qty = min(shipped[row.purchase_order_item], flt(row.qty))
		row.stock_qty = row.qty * flt(row.conversion_factor)
		row.received_stock_qty = row.stock_qty
	receipt.set("items", rows)
	receipt.supplier_delivery_note = doc.supplier_delivery_note
	receipt.transporter_name = doc.transporter
	receipt.lr_no = doc.tracking_no
	receipt.insert()
	doc.db_set("purchase_receipt", receipt.name)
	return receipt.name


@frappe.whitelist(methods=["POST"])
def close_notice(notice):
	"""Mark a shipment as received when the receipt was entered separately."""
	doc = frappe.get_doc("Supplier Shipment Notice", notice, for_update=True)
	doc.check_permission("write")
	if doc.status != "In Transit":
		frappe.throw(_("{0} is {1}.").format(doc.name, _(doc.status).lower()))
	doc.db_set("status", "Received")


def attach_to_supplier(doc):
	"""Show an approved document's file in the Supplier's own attachments too.

	Both records point to the same stored file, so nothing is duplicated on disk. Frappe keeps
	the file until the last record that uses it is deleted.
	"""
	for file in frappe.get_all(
		"File",
		filters={"attached_to_doctype": doc.doctype, "attached_to_name": doc.name, "is_folder": 0},
		fields=["file_name", "file_url", "is_private", "content_hash"],
		order_by="creation asc",
	):
		target = {"attached_to_doctype": "Supplier", "attached_to_name": doc.supplier}
		if frappe.db.exists("File", {**target, "file_url": file.file_url}):
			continue
		if file.content_hash and frappe.db.exists("File", {**target, "content_hash": file.content_hash}):
			continue
		# the reviewer may approve documents without being allowed to edit the supplier
		frappe.get_doc({"doctype": "File", **file, **target}).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def review_price_request(name, decision, note=None):
	"""Approving adds an Item Price for this supplier and ends their previous one the day before."""
	doc = frappe.get_doc("Supplier Price Request", name, for_update=True)
	doc.check_permission("write")
	if doc.status != "Pending Review":
		frappe.throw(_("{0} has already been reviewed.").format(doc.name))
	if decision not in ("Approved", "Rejected"):
		frappe.throw(_("Invalid decision"))
	note = clean(note, _("Note"), required=decision == "Rejected", limit=1000)

	values = {"status": decision, "reviewer_note": note, "reviewed_by": frappe.session.user}
	if decision == "Approved":
		frappe.has_permission("Item Price", "create", throw=True)
		values["item_price"] = apply_price(doc)
	doc.db_set(values)
	notify_supplier(
		doc.supplier,
		(
			_("New price for {0} was approved") if decision == "Approved" else _("New price for {0} was not approved")
		).format(doc.item_name),
		note or _("It applies from {0}.").format(frappe.utils.formatdate(doc.effective_from)),
		"items",
	)


def apply_price(request):
	key = {
		"item_code": request.item_code,
		"supplier": request.supplier,
		"price_list": request.price_list,
		"uom": request.uom,
	}
	start = getdate(request.effective_from)
	for name in frappe.get_all("Item Price", filters=key, pluck="name"):
		price = frappe.get_doc("Item Price", name)
		if price.valid_from and getdate(price.valid_from) == start:
			# a second change on the same day replaces the first
			price.price_list_rate = request.proposed_rate
			price.valid_upto = None
			price.save()
			return price.name
		starts_earlier = not price.valid_from or getdate(price.valid_from) < start
		if starts_earlier and (not price.valid_upto or getdate(price.valid_upto) >= start):
			price.valid_upto = frappe.utils.add_days(start, -1)
			price.save()
	price = frappe.new_doc("Item Price")
	price.update({**key, "price_list_rate": request.proposed_rate, "valid_from": start, "buying": 1})
	price.insert()
	return price.name


# ---------- payments ----------


@frappe.whitelist(methods=["POST"])
def plan_payment(names, date=None):
	"""Tell suppliers when their invoices will be paid. An empty date goes back to the due date."""
	names = frappe.parse_json(names) if isinstance(names, str) and names.startswith("[") else [names]
	date = clean_date(date, _("Payment date"), not_before=frappe.utils.today())
	changed = {}
	for name in names[:200]:
		doc = frappe.get_doc("Purchase Invoice", str(name), for_update=True)
		doc.check_permission("write")
		if doc.docstatus != 1 or doc.is_return or flt(doc.outstanding_amount) <= 0:
			frappe.throw(_("{0} has nothing left to pay.").format(doc.name))
		if (getdate(doc.portal_payment_date) if doc.portal_payment_date else None) == date:
			continue
		doc.db_set("portal_payment_date", date)
		doc.add_comment(
			"Info",
			_("planned the payment for {0}").format(frappe.utils.formatdate(date))
			if date
			else _("removed the planned payment date"),
		)
		changed.setdefault(doc.supplier, []).append(doc)

	if date and cint(get_settings().alert_payment_date):
		for supplier, docs in changed.items():
			many = len(docs) > 1
			notify_supplier(
				supplier,
				_("Payment planned for {0}").format(frappe.utils.formatdate(date)),
				"\n".join(
					"{}: {}".format(
						doc.bill_no or doc.name,
						frappe.utils.fmt_money(doc.outstanding_amount, currency=doc.party_account_currency),
					)
					for doc in docs
				),
				"payments" if many else f"invoices/{quote(docs[0].name, safe='')}",
			)
	return sum(len(docs) for docs in changed.values())


# ---------- messages ----------


def check_message_access(doctype, name, supplier):
	if doctype not in MESSAGE_DOCTYPES:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	frappe.get_doc(doctype, name).check_permission("read")
	frappe.has_permission("Supplier Portal Message", "read", throw=True)
	return get_own_doc(doctype, name, supplier)


@frappe.whitelist()
def get_messages(doctype, name, supplier):
	check_message_access(doctype, name, supplier)
	return read_messages(doctype, name, supplier)


@frappe.whitelist(methods=["POST"])
def send_message(doctype, name, supplier, message):
	doc = check_message_access(doctype, name, supplier)
	add_message(doc, supplier, message, "Buyer")
	sections = {
		"Request for Quotation": "rfqs",
		"Purchase Order": "orders",
		"Purchase Receipt": "receipts",
		"Purchase Invoice": "invoices",
	}
	if doctype in sections:
		subject = _("New message about {0}").format(doc.name)
		route = f"{sections[doctype]}/{quote(doc.name, safe='')}"
	else:
		subject, route = _("New message from your buyer"), "messages/general"
	notify_supplier(supplier, subject, message, route)
	return read_messages(doctype, name, supplier)


# ---------- access ----------


@frappe.whitelist(methods=["POST"])
def invite_user(supplier, email, full_name):
	"""Give someone at the supplier a portal login. Existing staff accounts are refused."""
	doc = frappe.get_doc("Supplier", supplier)
	doc.check_permission("write")
	email = validate_email_address(clean(email, _("Email"), required=True).lower(), throw=True)
	full_name = clean(full_name, _("Name"), required=True)
	if email in [row.user for row in doc.portal_users]:
		frappe.throw(_("{0} already has access.").format(email))

	created = not frappe.db.exists("User", email)
	if created:
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": full_name,
				"user_type": "Website User",
				"send_welcome_email": 0,
				"roles": [{"role": "Supplier"}],
			}
		)
		user.flags.no_welcome_mail = True
		user.insert(ignore_permissions=True)
	else:
		user = frappe.get_doc("User", email)
		if user.user_type != "Website User":
			frappe.throw(_("{0} is a staff account and cannot be used as a supplier login.").format(email))
		if not user.enabled:
			frappe.throw(_("The account {0} is disabled.").format(email))
		if "Supplier" not in [row.role for row in user.roles]:
			user.append("roles", {"role": "Supplier"})
			user.save(ignore_permissions=True)

	doc.append("portal_users", {"user": email})
	doc.save()

	emailed = False
	if created:
		try:
			user.send_welcome_mail_to_user()
			emailed = True
		except Exception:
			frappe.clear_last_message()
			frappe.log_error(title="Supplier Portal: welcome email failed")
	return {"created": created, "emailed": emailed}
