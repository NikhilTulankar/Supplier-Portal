"""Supplier alerts on WhatsApp, through Meta's WhatsApp Cloud API.

The company needs its own WhatsApp Business account. Alerts use one approved template with
three variables: supplier name, subject and details. A supplier login gets alerts only after
turning them on for its own number.
"""

import re

import frappe
import requests
from frappe import _
from frappe.utils import cint

GRAPH_URL = "https://graph.facebook.com"
LIMITS = (60, 200, 500)  # the filled template may not be longer than 1024 characters


def get_whatsapp_settings():
	return frappe.get_cached_doc("Supplier WhatsApp Settings")


def is_available():
	settings = get_whatsapp_settings()
	return bool(cint(settings.enabled) and settings.phone_number_id and settings.template_name)


def clean_number(value):
	"""Digits with country code, the way WhatsApp expects them."""
	text = str(value or "").strip()
	digits = re.sub(r"\D", "", text)
	if re.search(r"[^\d\s()+.\-]", text):
		digits = ""
	if text.startswith("+"):
		pass
	elif digits.startswith("00"):
		digits = digits[2:]
	else:
		digits = digits.lstrip("0")
		if len(digits) == 10:
			digits = (get_whatsapp_settings().default_country_code or "") + digits
	if not 8 <= len(digits) <= 15:
		frappe.throw(_("Enter a valid WhatsApp number with country code, such as +91 98765 43210."))
	return digits


def queue_alert(supplier, users, subject, message):
	"""Send an alert to everyone at this supplier who asked for it. Never blocks the action itself."""
	if not users or not is_available():
		return
	numbers = frappe.get_all(
		"Supplier WhatsApp Contact",
		filters={"user": ["in", users], "enabled": 1},
		fields=["user", "mobile_no"],
	)
	active = set(frappe.get_all("User", {"name": ["in", users], "enabled": 1}, pluck="name"))
	sent_to = set()
	for row in numbers:
		if row.user not in active or not row.mobile_no or row.mobile_no in sent_to:
			continue
		sent_to.add(row.mobile_no)  # two logins can share one phone
		log = new_log(row.mobile_no, subject, message, supplier=supplier, user=row.user)
		frappe.enqueue(
			"supplier_portal.whatsapp.deliver", queue="short", enqueue_after_commit=True, name=log.name
		)


def new_log(mobile_no, subject, message, supplier=None, user=None):
	return frappe.get_doc(
		{
			"doctype": "Supplier WhatsApp Message",
			"supplier": supplier,
			"user": user,
			"mobile_no": mobile_no,
			"subject": str(subject)[:140],
			"message": str(message or "")[:1000],
			"status": "Queued",
		}
	).insert(ignore_permissions=True)


def deliver(name):
	"""Hand one message to WhatsApp and record the answer."""
	log = frappe.get_doc("Supplier WhatsApp Message", name, for_update=True)
	if log.status == "Sent":
		return log
	try:
		log.db_set({"status": "Sent", "message_id": call_api(log), "error": None})
	except Exception as problem:
		log.db_set({"status": "Failed", "error": str(problem)[:1000]})
	return log


def call_api(log):
	if not is_available():
		raise ValueError(_("WhatsApp alerts are turned off or not set up."))
	settings = get_whatsapp_settings()
	name = log.supplier and frappe.db.get_value("Supplier", log.supplier, "supplier_name")
	values = [name or _("supplier"), log.subject, log.message]
	try:
		response = requests.post(
			f"{GRAPH_URL}/{(settings.api_version or 'v26.0').strip()}/{settings.phone_number_id.strip()}/messages",
			headers={"Authorization": f"Bearer {settings.get_password('access_token')}"},
			json={
				"messaging_product": "whatsapp",
				"recipient_type": "individual",
				"to": log.mobile_no,
				"type": "template",
				"template": {
					"name": settings.template_name.strip(),
					"language": {"code": (settings.template_language or "en").strip()},
					"components": [
						{
							"type": "body",
							"parameters": [
								{"type": "text", "text": one_line(value, limit)}
								for value, limit in zip(values, LIMITS, strict=True)
							],
						}
					],
				},
			},
			timeout=15,
		)
	except requests.RequestException:
		# the exception text can hold the address and headers, so it is not passed on
		raise ValueError(_("WhatsApp could not be reached from this server.")) from None
	try:
		data = response.json()
	except ValueError:
		data = {}
	if response.ok and data.get("messages"):
		return data["messages"][0].get("id")
	error = data.get("error") or {}
	details = (error.get("error_data") or {}).get("details")
	raise ValueError(
		"{} ({})".format(details or error.get("message") or _("WhatsApp refused the message"), error.get("code") or response.status_code)
	)


def one_line(value, limit):
	"""WhatsApp refuses template values that are empty or contain line breaks."""
	text = re.sub(r"\s+", " ", re.sub(r"\s*\n\s*", ", ", str(value or "").strip()))
	return (text[: limit - 1] + "…" if len(text) > limit else text) or "-"


# ---------- desk ----------


@frappe.whitelist(methods=["POST"])
def send_test(mobile_no):
	frappe.has_permission("Supplier WhatsApp Settings", "write", throw=True)
	log = new_log(clean_number(mobile_no), _("Test message"), _("WhatsApp alerts are working."))
	log = deliver(log.name)
	return {"status": log.status, "error": log.error}


@frappe.whitelist(methods=["POST"])
def send_again(name):
	frappe.has_permission("Supplier WhatsApp Settings", "write", throw=True)
	return deliver(name).status
