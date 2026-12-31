"""Access control, file handling and notifications shared by the portal API.

Every supplier-facing endpoint must start with `current_supplier()` and must read
documents through `get_own_doc()`. Portal users have no direct permission on the
app's doctypes, so these two functions are the only way in.
"""

import json
import os
import re
from contextlib import contextmanager
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint, escape_html, flt, get_url, getdate, strip_html_tags, today

MAX_TEXT = 2000
ALLOWED_FILES = {
	"pdf": (b"%PDF",),
	"png": (b"\x89PNG",),
	"jpg": (b"\xff\xd8\xff",),
	"jpeg": (b"\xff\xd8\xff",),
	"xlsx": (b"PK",),
	"docx": (b"PK",),
}


# ---------- access ----------


def get_settings():
	return frappe.get_cached_doc("Supplier Portal Settings")


def require_feature(fieldname):
	if not cint(get_settings().get(fieldname)):
		frappe.throw(_("This action is turned off. Please contact your buyer."), frappe.PermissionError)


def suppliers_of_user(user=None):
	"""Active suppliers this user is listed under in Supplier > Portal Users."""
	user = user or frappe.session.user
	if user == "Guest":
		return []
	portal_user = frappe.qb.DocType("Portal User")
	supplier = frappe.qb.DocType("Supplier")
	return (
		frappe.qb.from_(portal_user)
		.inner_join(supplier)
		.on(supplier.name == portal_user.parent)
		.select(supplier.name, supplier.supplier_name)
		.distinct()
		.where((portal_user.parenttype == "Supplier") & (portal_user.user == user) & (supplier.disabled == 0))
		.orderby(supplier.supplier_name)
	).run(as_dict=True)


def current_supplier(supplier=None):
	"""Return the supplier to act as, after checking that the user belongs to it."""
	allowed = [row.name for row in suppliers_of_user()]
	if not allowed:
		frappe.throw(_("Your login is not linked to a supplier."), frappe.PermissionError)
	if not supplier:
		return allowed[0]
	if supplier not in allowed:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return supplier


def portal_users(supplier):
	return frappe.get_all(
		"Portal User", filters={"parenttype": "Supplier", "parent": supplier}, pluck="user"
	)


def get_own_doc(doctype, name, supplier, for_update=False):
	"""Load a document only if it belongs to `supplier` and is meant for them to see."""
	name = cstr_name(name)
	doc = None
	if name and frappe.db.exists(doctype, name):
		doc = frappe.get_doc(doctype, name, for_update=for_update)

	if doc and doctype == "Request for Quotation":
		visible = doc.docstatus == 1 and supplier in [row.supplier for row in doc.suppliers]
	elif doc and doctype == "Payment Entry":
		visible = doc.docstatus == 1 and doc.party_type == "Supplier" and doc.party == supplier
	elif doc and doctype == "Supplier":
		visible = doc.name == supplier
	elif doc:
		visible = doc.supplier == supplier and is_visible_status(doc, supplier)
	else:
		visible = False

	if not visible:
		# same answer whether it is missing or someone else's, so names cannot be probed
		frappe.throw(_("{0} was not found.").format(name or _("Document")), frappe.DoesNotExistError)
	return doc


@contextmanager
def system_rights():
	"""Build a purchase document as the system, not as the supplier.

	ERPNext reads accounts, price lists and taxes that suppliers have no permission on.
	Use only after the request has been validated, and only around building and saving.
	"""
	user = frappe.session.user
	try:
		set_session_user("Administrator")
		yield
	finally:
		set_session_user(user)


def set_session_user(user):
	# frappe.set_user() would also discard the browser session of this request
	frappe.session.user = user
	frappe.local.role_permissions = {}
	frappe.local.user_perms = None


def save_as_supplier(doc):
	"""Save under system rights while recording the portal user as the author."""
	user = frappe.session.user
	is_new = doc.is_new()
	with system_rights():
		doc.save()
	values = {"modified_by": user}
	if is_new:
		values["owner"] = user
	doc.db_set(values, update_modified=False)


def is_visible_status(doc, supplier):
	if doc.doctype in ("Purchase Order", "Purchase Receipt"):
		return doc.docstatus == 1
	if doc.doctype in ("Purchase Invoice", "Supplier Quotation"):
		# internal drafts stay internal; the supplier's own drafts are shown as "under review"
		return doc.docstatus == 1 or (doc.docstatus == 0 and doc.owner in portal_users(supplier))
	return True


def cstr_name(name):
	if name is not None and not isinstance(name, str | int):
		frappe.throw(_("Invalid value"), frappe.ValidationError)
	return str(name) if name is not None else ""


# ---------- input ----------


def parse(data):
	if isinstance(data, str):
		try:
			data = json.loads(data)
		except ValueError:
			data = None
	if not isinstance(data, dict):
		frappe.throw(_("Invalid request"))
	return frappe._dict(data)


def parse_rows(rows):
	"""Return {row name: row} for the item rows sent by the browser."""
	if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
		frappe.throw(_("Invalid request"))
	return {cstr_name(row.get("name")): frappe._dict(row) for row in rows}


def clean(value, label=None, required=False, limit=140):
	value = str(value or "").strip()
	if required and not value:
		frappe.throw(_("{0} is required.").format(label))
	if len(value) > limit:
		frappe.throw(_("{0} is too long. Use up to {1} characters.").format(label or _("Text"), limit))
	return value


def clean_date(value, label, required=False, not_before=None, not_after=None):
	if not value:
		if required:
			frappe.throw(_("{0} is required.").format(label))
		return None
	try:
		date = getdate(value)
	except Exception:
		date = None
	if not date:
		frappe.throw(_("{0} is not a valid date.").format(label))
	if not_before and date < getdate(not_before):
		frappe.throw(_("{0} cannot be before {1}.").format(label, frappe.format(not_before, "Date")))
	if not_after and date > getdate(not_after):
		frappe.throw(_("{0} cannot be after {1}.").format(label, frappe.format(not_after, "Date")))
	return date


def clean_qty(value, label):
	qty = flt(value)
	if qty < 0 or qty != qty or qty == float("inf"):
		frappe.throw(_("Quantity for {0} is not valid.").format(label))
	return qty


def to_text(html):
	"""Plain text from a rich text field, keeping line breaks."""
	if not html:
		return ""
	text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d)>", "\n", str(html))
	text = frappe.utils.html_utils.unescape_html(strip_html_tags(text)) or ""
	return re.sub(r"\n\s*\n+", "\n", text.replace("\ufeff", "")).strip()


# ---------- files ----------


def attach_upload(doctype, name, required=False, key="file"):
	"""Attach the file sent with this request as a private file."""
	files = attach_uploads(doctype, name, required=required, key=key, limit=1)
	return files[0] if files else None


def attach_uploads(doctype, name, required=False, key="file", limit=5):
	"""Attach every file sent under `key`, up to `limit`."""
	sent = frappe.request.files.getlist(key) if getattr(frappe, "request", None) else []
	sent = [file for file in sent if file and file.filename]
	if required and not sent:
		frappe.throw(_("Please attach a file."))
	if len(sent) > limit:
		frappe.throw(_("Attach up to {0} files.").format(limit))
	return [save_upload(file, doctype, name) for file in sent]


def save_upload(uploaded, doctype, name):
	filename = os.path.basename(uploaded.filename.replace("\\", "/"))
	extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
	if extension not in ALLOWED_FILES:
		frappe.throw(_("Use one of these file types: {0}.").format(", ".join(ALLOWED_FILES)))

	limit = (cint(get_settings().max_file_size_mb) or 10) * 1024 * 1024
	content = uploaded.stream.read(limit + 1)
	if len(content) > limit:
		frappe.throw(_("The file is larger than {0} MB.").format(limit // 1024 // 1024))
	if not content.startswith(ALLOWED_FILES[extension]):
		frappe.throw(_("{0} does not look like a valid {1} file.").format(filename, extension.upper()))

	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": filename,
			"attached_to_doctype": doctype,
			"attached_to_name": name,
			"is_private": 1,
			"content": content,
		}
	)
	try:
		file.insert(ignore_permissions=True)
	except frappe.ValidationError:
		raise
	except Exception:
		# Frappe parses PDFs and images on upload and fails on damaged ones
		frappe.log_error(title="Supplier Portal: unreadable upload")
		frappe.throw(_("{0} could not be read. Please check the file and try again.").format(filename))
	return file


def list_files(doctype, name):
	return frappe.get_all(
		"File",
		filters={"attached_to_doctype": doctype, "attached_to_name": name, "is_folder": 0},
		fields=["name", "file_name"],
		order_by="creation asc",
	)


# ---------- notifications ----------


def notify_buyer(doc, subject, owner=None):
	"""Bell notification (and email, if the user has that on) for the responsible buyer."""
	recipients = []
	for user in (owner, get_settings().default_buyer):
		email = user and frappe.db.get_value(
			"User", {"name": user, "enabled": 1, "user_type": "System User"}, "email"
		)
		if email:
			recipients = [email]  # Frappe looks recipients up by email, not by user name
			break
	if not recipients:
		return

	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	enqueue_create_notification(
		recipients,
		{
			"type": "Alert",
			"document_type": doc.doctype,
			"document_name": doc.name,
			"subject": escape_html(subject),
			"from_user": frappe.session.user,
		},
	)


def notify_supplier(supplier, subject, message, route="", email=True):
	"""Tell everyone who uses the portal for this supplier, by WhatsApp and email.

	Never blocks the action itself. Pass `email=False` when ERPNext already sends its own email.
	"""
	from supplier_portal.whatsapp import queue_alert

	users = portal_users(supplier)
	frappe.db.savepoint("whatsapp_alert")
	try:
		queue_alert(supplier, users, subject, message)
	except Exception:
		frappe.db.rollback(save_point="whatsapp_alert")
		frappe.clear_last_message()
		frappe.log_error(title="Supplier Portal: WhatsApp alert failed")

	if not email or not cint(get_settings().email_suppliers):
		return
	recipients = frappe.get_all("User", filters={"name": ["in", users], "enabled": 1}, pluck="email")
	if not recipients:
		return
	# names the supplier, because one login can belong to several
	link = get_url(f"/supplier-portal#/{route or 'home'}?supplier={quote(supplier, safe='')}")
	try:
		frappe.sendmail(
			recipients=recipients,
			subject=subject,
			message="<p>{}</p><p><a href='{}'>{}</a></p>".format(
				escape_html(message).replace("\n", "<br>"),
				link,
				_("Open supplier portal"),
			),
		)
	except Exception:
		frappe.clear_last_message()
		frappe.log_error(title="Supplier Portal: email to supplier failed")


def is_overdue(date):
	return bool(date) and getdate(date) < getdate(today())
