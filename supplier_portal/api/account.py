import frappe
from frappe import _
from frappe.utils import cint, today

from supplier_portal.utils import (
	MAX_TEXT,
	attach_upload,
	clean,
	clean_date,
	current_supplier,
	get_own_doc,
	list_files,
	notify_buyer,
	portal_users,
	require_feature,
	to_text,
)

PRINTABLE = ("Purchase Order", "Purchase Receipt", "Purchase Invoice", "Supplier Quotation")
DOWNLOADABLE = (
	"Request for Quotation",
	"Supplier Quotation",
	"Purchase Invoice",
	"Supplier Shipment Notice",
	"Supplier Service Report",
	"Supplier Portal Document",
	"Supplier Detail Request",
	"Supplier Price Request",
)
MESSAGE_DOCTYPES = (
	"Request for Quotation",
	"Purchase Order",
	"Purchase Receipt",
	"Purchase Invoice",
	"Supplier",  # general questions that are not about one document
)


# ---------- company profile ----------


@frappe.whitelist()
def get_profile(supplier=None):
	supplier = current_supplier(supplier)
	doc = frappe.get_doc("Supplier", supplier)
	banks = frappe.get_all(
		"Bank Account",
		filters={"party_type": "Supplier", "party": supplier, "disabled": 0},
		fields=["bank", "account_name", "bank_account_no", "branch_code", "is_default"],
		order_by="is_default desc, creation",
	)
	for bank in banks:
		number = bank.pop("bank_account_no") or ""
		bank.number = "•••• " + number[-4:] if len(number) > 4 else ""
	return {
		"supplier_name": doc.supplier_name,
		"name": doc.name,
		"tax_id": doc.get("gstin") or doc.tax_id,
		"address": to_text(doc.primary_address),
		"email": doc.email_id,
		"phone": doc.mobile_no,
		"payment_terms": doc.payment_terms,
		"banks": banks,
		"users": frappe.get_all(
			"User",
			filters={"name": ["in", portal_users(supplier)], "enabled": 1},
			fields=["full_name", "email"],
		),
		"requests": frappe.get_all(
			"Supplier Detail Request",
			filters={"supplier": supplier},
			fields=["name", "request_type", "details", "status", "reviewer_note", "creation"],
			order_by="creation desc",
			limit=20,
		),
	}


@frappe.whitelist(methods=["POST"])
def request_detail_change(request_type, details, supplier=None):
	supplier = current_supplier(supplier)
	doc = frappe.new_doc("Supplier Detail Request")
	doc.update(
		{
			"supplier": supplier,
			"request_type": clean(request_type, _("What to change"), required=True),
			"details": clean(details, _("New details"), required=True, limit=MAX_TEXT),
			"status": "Pending Review",
		}
	)
	doc.insert(ignore_permissions=True)
	file = attach_upload(doc.doctype, doc.name, required=doc.request_type == "Bank Details")
	if file:
		doc.db_set("attachment", file.file_url)
	notify_buyer(
		doc, _("{0} asked to change company details ({1})").format(supplier_name(supplier), doc.request_type)
	)


# ---------- company documents ----------


@frappe.whitelist()
def list_documents(supplier=None):
	supplier = current_supplier(supplier)
	rows = frappe.get_all(
		"Supplier Portal Document",
		filters={"supplier": supplier},
		fields=[
			"name",
			"document_type",
			"document_number",
			"expiry_date",
			"status",
			"reviewer_note",
			"creation",
		],
		order_by="creation desc",
		limit=200,
	)
	for row in rows:
		row.files = list_files("Supplier Portal Document", row.name)
	options = frappe.get_meta("Supplier Portal Document").get_field("document_type").options
	return {"rows": rows, "types": [option for option in options.split("\n") if option]}


@frappe.whitelist(methods=["POST"])
def upload_document(document_type, document_number=None, expiry_date=None, supplier=None):
	supplier = current_supplier(supplier)
	require_feature("allow_documents")
	doc = frappe.new_doc("Supplier Portal Document")
	doc.update(
		{
			"supplier": supplier,
			"document_type": clean(document_type, _("Document type"), required=True),
			"document_number": clean(document_number, _("Document number")),
			"expiry_date": clean_date(expiry_date, _("Expiry date"), not_before=today()),
			"status": "Pending Review",
		}
	)
	doc.insert(ignore_permissions=True)
	file = attach_upload(doc.doctype, doc.name, required=True)
	doc.db_set("attachment", file.file_url)
	notify_buyer(doc, _("{0} uploaded {1}").format(supplier_name(supplier), doc.document_type))


# ---------- messages ----------


@frappe.whitelist()
def get_messages(doctype, name, supplier=None):
	supplier = current_supplier(supplier)
	get_message_doc(doctype, name, supplier)
	return read_messages(doctype, name, supplier)


def get_message_doc(doctype, name, supplier):
	if doctype not in MESSAGE_DOCTYPES:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return get_own_doc(doctype, name, supplier)


def read_messages(doctype, name, supplier):
	return frappe.get_all(
		"Supplier Portal Message",
		filters={"reference_doctype": doctype, "reference_name": name, "supplier": supplier},
		fields=["message", "sent_by", "sender_name", "seen_by_supplier", "creation"],
		order_by="creation asc",
		limit=500,
	)


@frappe.whitelist(methods=["POST"])
def send_message(doctype, name, message, supplier=None):
	supplier = current_supplier(supplier)
	doc = get_message_doc(doctype, name, supplier)
	add_message(doc, supplier, message, "Supplier")
	notify_buyer(
		doc,
		_("{0} sent a message about {1}").format(supplier_name(supplier), doc.name),
		message_owner(doc, supplier),
	)
	return read_messages(doctype, name, supplier)


@frappe.whitelist()
def list_threads(supplier=None):
	"""One row per conversation, newest first, with the number of unread replies."""
	supplier = current_supplier(supplier)
	threads = {}
	for row in frappe.get_all(
		"Supplier Portal Message",
		filters={"supplier": supplier},
		fields=[
			"reference_doctype",
			"reference_name",
			"message",
			"sent_by",
			"sender_name",
			"seen_by_supplier",
			"creation",
		],
		order_by="creation desc",
		limit=2000,
	):
		unread = row.sent_by == "Buyer" and not cint(row.pop("seen_by_supplier"))
		thread = threads.setdefault((row.reference_doctype, row.reference_name), row)
		thread.unread = cint(thread.unread) + unread
	return list(threads.values())


@frappe.whitelist(methods=["POST"])
def mark_seen(doctype, name, supplier=None):
	supplier = current_supplier(supplier)
	get_message_doc(doctype, name, supplier)
	message = frappe.qb.DocType("Supplier Portal Message")
	(
		frappe.qb.update(message)
		.set(message.seen_by_supplier, 1)
		.where(
			(message.supplier == supplier)
			& (message.reference_doctype == doctype)
			& (message.reference_name == name)
			& (message.seen_by_supplier == 0)
		)
	).run()


def message_owner(doc, supplier):
	if doc.doctype == "Supplier":
		return None  # goes to the default buyer
	if doc.doctype != "Purchase Receipt" and doc.owner not in portal_users(supplier):
		return doc.owner
	# an invoice the supplier created, or a receipt entered by the store: ask whoever placed the order
	order = next((row.purchase_order for row in doc.get("items") or [] if row.get("purchase_order")), None)
	return frappe.db.get_value("Purchase Order", order, "owner") if order else None


def add_message(doc, supplier, message, sent_by):
	frappe.get_doc(
		{
			"doctype": "Supplier Portal Message",
			"reference_doctype": doc.doctype,
			"reference_name": doc.name,
			"supplier": supplier,
			"sent_by": sent_by,
			"sender": frappe.session.user,
			"sender_name": frappe.utils.get_fullname(frappe.session.user),
			"message": clean(message, _("Message"), required=True, limit=MAX_TEXT),
		}
	).insert(ignore_permissions=True)


def supplier_name(supplier):
	return frappe.db.get_value("Supplier", supplier, "supplier_name")


# ---------- downloads ----------


@frappe.whitelist()
def download_file(file, supplier=None):
	supplier = current_supplier(supplier)
	row = frappe.db.get_value(
		"File", str(file), ["name", "attached_to_doctype", "attached_to_name", "owner"], as_dict=True
	)
	if not row or row.attached_to_doctype not in DOWNLOADABLE:
		frappe.throw(_("File was not found."), frappe.DoesNotExistError)
	doc = get_own_doc(row.attached_to_doctype, row.attached_to_name, supplier)
	if doc.doctype == "Request for Quotation":
		allowed = cint(doc.get("send_attached_files"))
	elif doc.doctype == "Purchase Invoice":
		allowed = row.owner in portal_users(supplier)
	else:
		allowed = True
	if not allowed:
		frappe.throw(_("File was not found."), frappe.DoesNotExistError)

	content = frappe.get_doc("File", row.name)
	frappe.response.filename = content.file_name
	frappe.response.filecontent = content.get_content()
	frappe.response.type = "download"


@frappe.whitelist()
def download_pdf(doctype, name, supplier=None):
	supplier = current_supplier(supplier)
	if doctype not in PRINTABLE:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	doc = get_own_doc(doctype, name, supplier)
	if doc.docstatus != 1:
		frappe.throw(_("A PDF is available once your buyer has approved {0}.").format(doc.name))
	frappe.response.filename = f"{doc.name}.pdf".replace("/", "-")
	frappe.response.filecontent = make_pdf(doc)
	frappe.response.type = "pdf"


PDF_FALLBACK = "supplier_portal:pdf_fallback"


def make_pdf(doc):
	"""Print the default format, or the plain Standard format if its PDF engine is not working.

	ERPNext v16 formats need Chromium, which does not start on servers that lack its system libraries.
	"""
	if not frappe.cache.get_value(PDF_FALLBACK, expires=True):
		try:
			return print_pdf(doc)
		except Exception:
			frappe.log_error(title="Supplier Portal: default PDF format failed, using Standard")
			frappe.clear_messages()
			# do not make every supplier wait for the same failure; try the default again later
			frappe.cache.set_value(PDF_FALLBACK, 1, expires_in_sec=600)
	try:
		return print_pdf(doc, print_format="Standard", pdf_generator="wkhtmltopdf")
	except Exception:
		frappe.log_error(title="Supplier Portal: PDF failed")
		frappe.clear_messages()
		frappe.throw(_("The PDF could not be created. Please ask your buyer to send it to you."))


def print_pdf(doc, **options):
	# Frappe prefers an engine left in the request over the one asked for here
	frappe.local.form_dict.pop("pdf_generator", None)
	frappe.local.flags.ignore_print_permissions = True
	try:
		return frappe.get_print(doc.doctype, doc.name, doc=doc, as_pdf=True, **options)
	finally:
		frappe.local.flags.ignore_print_permissions = False
		frappe.local.form_dict.pop("pdf_generator", None)
