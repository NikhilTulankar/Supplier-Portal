"""WhatsApp alerts, with Meta's API replaced by a stand-in. Run on a test site only."""

from unittest.mock import MagicMock, patch

import frappe
import requests

from supplier_portal import whatsapp
from supplier_portal.api import alerts
from supplier_portal.tests import test_portal as base
from supplier_portal.tests import test_services
from supplier_portal.utils import notify_supplier


def answer(status=200, **data):
	return MagicMock(ok=status < 400, status_code=status, json=lambda: data)


ACCEPTED = answer(messages=[{"id": "wamid.1"}])


class TestWhatsapp(base.TestCase):
	make_order = base.TestSupplierPortal.make_order

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		test_services.TestServiceReports.prepare(cls)

	def setUp(self):
		frappe.db.delete("Supplier WhatsApp Message")
		frappe.db.delete("Supplier WhatsApp Contact")
		self.configure(1)

	def tearDown(self):
		frappe.set_user("Administrator")

	def configure(self, enabled):
		settings = frappe.get_doc("Supplier WhatsApp Settings")
		settings.update(
			{
				"enabled": enabled,
				"phone_number_id": "1065403",
				"access_token": "secret-token",
				"template_name": "supplier_portal_alert",
				"template_language": "en",
				"default_country_code": "+91",
				"api_version": "v26.0",
			}
		)
		settings.save()

	def turn_on(self, number="98765 43210"):
		with base.as_user(self.user):
			alerts.save_whatsapp(1, number)

	def logs(self):
		return frappe.get_all(
			"Supplier WhatsApp Message", fields=["name", "status", "mobile_no", "subject", "error"]
		)

	def test_numbers(self):
		for text, expected in (
			("98765 43210", "919876543210"),
			("098765-43210", "919876543210"),
			("+91 98765 43210", "919876543210"),
			("0091 98765 43210", "919876543210"),
			("+1 (650) 555-1234", "16505551234"),
		):
			self.assertEqual(whatsapp.clean_number(text), expected)
		for text in ("", "12345", "call me", "+91 98765 43210 ext 5", "1" * 20):
			self.assertRaises(frappe.ValidationError, whatsapp.clean_number, text)

	def test_only_after_the_supplier_turns_it_on(self):
		notify_supplier(self.supplier, "Before", "x")
		self.assertFalse(self.logs())
		self.turn_on()
		order = self.make_order([self.item])
		self.assertEqual([row.mobile_no for row in self.logs()], ["919876543210"])
		self.assertIn(order.name, self.logs()[0].subject)
		notify_supplier(self.other, "Someone else", "x")
		self.assertEqual(len(self.logs()), 1)
		with base.as_user(self.user):
			self.assertEqual(alerts.get_whatsapp()["mobile_no"], "+919876543210")
			alerts.save_whatsapp(0)
		notify_supplier(self.supplier, "After", "x")
		self.assertEqual(len(self.logs()), 1)

	def test_request_sent_to_whatsapp(self):
		self.turn_on()
		notify_supplier(self.supplier, "Goods rejected", "Valve: 2 Nos\nGasket: 1 Nos")
		with patch.object(whatsapp.requests, "post", return_value=ACCEPTED) as post:
			whatsapp.deliver(self.logs()[0].name)
			whatsapp.deliver(self.logs()[0].name)  # never twice
		post.assert_called_once()
		(url,), options = post.call_args
		self.assertEqual(url, "https://graph.facebook.com/v26.0/1065403/messages")
		self.assertEqual(options["headers"]["Authorization"], "Bearer secret-token")
		body = options["json"]
		self.assertEqual((body["to"], body["type"]), ("919876543210", "template"))
		values = [row["text"] for row in body["template"]["components"][0]["parameters"]]
		self.assertEqual(values, ["_Portal Supplier A", "Goods rejected", "Valve: 2 Nos, Gasket: 1 Nos"])
		self.assertEqual(self.logs()[0].status, "Sent")

	def test_failures_are_recorded_and_never_block(self):
		self.turn_on()
		notify_supplier(self.supplier, "Hello", "x")
		name = self.logs()[0].name
		refused = answer(400, error={"message": "Bad template", "code": 132001})
		with patch.object(whatsapp.requests, "post", return_value=refused):
			whatsapp.deliver(name)
		self.assertEqual((self.logs()[0].status, self.logs()[0].error), ("Failed", "Bad template (132001)"))
		with patch.object(whatsapp.requests, "post", side_effect=requests.ConnectionError("secret-token")):
			whatsapp.deliver(name)
		self.assertNotIn("secret-token", self.logs()[0].error)
		with patch.object(whatsapp.requests, "post", return_value=ACCEPTED):
			self.assertEqual(whatsapp.send_again(name), "Sent")
		with patch("supplier_portal.whatsapp.queue_alert", side_effect=RuntimeError):
			self.make_order([self.item])

	def test_access(self):
		with base.as_user(self.user):
			self.assertRaises(frappe.PermissionError, whatsapp.send_test, "9876543210")
			self.assertRaises(frappe.PermissionError, whatsapp.send_again, "x")
			for doctype in ("Settings", "Contact", "Message"):
				self.assertFalse(frappe.has_permission(f"Supplier WhatsApp {doctype}", "read"))
		self.configure(0)
		with base.as_user(self.user):
			self.assertFalse(alerts.get_whatsapp()["available"])
			self.assertRaises(frappe.ValidationError, alerts.save_whatsapp, 1, "9876543210")
