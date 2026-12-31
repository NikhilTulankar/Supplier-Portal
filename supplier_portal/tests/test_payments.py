"""When an invoice will be paid. Run on a test site only."""

import json

import frappe
from frappe.utils import add_days, getdate, today

from supplier_portal import buyer
from supplier_portal.api import billing, home, insights
from supplier_portal.tests import test_portal as base
from supplier_portal.tests import test_services


class TestPaymentStatus(base.TestCase):
	make_order = base.TestSupplierPortal.make_order
	invoice = base.TestSupplierPortal.invoice
	configure = test_services.TestServiceReports.configure

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		test_services.TestServiceReports.prepare(cls)

	def setUp(self):
		self.configure(1, 0)
		frappe.db.set_single_value("Supplier Portal Settings", "alert_payment_date", 1)
		frappe.clear_document_cache("Supplier Portal Settings", "Supplier Portal Settings")

	def tearDown(self):
		frappe.set_user("Administrator")

	def approved_invoice(self, number, qty=5):
		order = self.make_order([self.service])
		with base.as_user(self.user):
			name = self.invoice(order, qty, number)["name"]
			self.assertIsNone(billing.get_invoice(name).payment)
			self.assertIn(name, [row.name for row in billing.get_upcoming()["review"]])
		doc = frappe.get_doc("Purchase Invoice", name)
		doc.submit()
		return doc

	def upcoming(self, name):
		return next((row for row in billing.get_upcoming()["rows"] if row.name == name), None)

	def test_planned_date_replaces_due_date(self):
		one, two = self.approved_invoice("PAY-1"), self.approved_invoice("PAY-2")
		date = add_days(today(), 9)
		with base.as_user(self.user):
			payment = billing.get_invoice(one.name).payment
			self.assertEqual((getdate(payment["date"]), payment["planned"]), (getdate(one.due_date), False))
			self.assertRaises(frappe.PermissionError, buyer.plan_payment, one.name, date)

		frappe.db.delete("Email Queue")
		self.assertEqual(buyer.plan_payment(json.dumps([one.name, two.name]), date), 2)
		self.assertEqual(buyer.plan_payment(json.dumps([one.name, two.name]), date), 0)
		self.assertRaises(frappe.ValidationError, buyer.plan_payment, one.name, add_days(today(), -1))

		with base.as_user(self.user):
			payment = self.upcoming(one.name).payment
			self.assertEqual((getdate(payment["date"]), payment["planned"]), (getdate(date), True))
			events = insights.get_calendar(month=str(getdate(date))[:7])
			self.assertIn("PAY-1", frappe.as_json(events))
			self.assertIsNotNone(home.get_home()["money"]["next"])
		buyer.plan_payment(one.name, None)
		with base.as_user(self.user):
			self.assertFalse(self.upcoming(one.name).payment["planned"])

	def test_hold_hides_the_reason_and_paid_leaves_the_list(self):
		doc = self.approved_invoice("PAY-3")
		buyer.plan_payment(doc.name, add_days(today(), 3))
		doc.reload()
		doc.db_set({"on_hold": 1, "hold_comment": "Dispute with stores"})
		with base.as_user(self.user):
			row = self.upcoming(doc.name)
			self.assertTrue(row.payment["held"])
			self.assertIsNone(row.payment["date"])
			self.assertNotIn("Dispute", frappe.as_json([row, billing.get_invoice(doc.name)]))
		doc.db_set("on_hold", 0)

		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		payment = get_payment_entry("Purchase Invoice", doc.name)
		payment.update({"reference_no": "UTR-P", "reference_date": today()})
		payment.insert()
		payment.submit()
		with base.as_user(self.user):
			self.assertIsNone(self.upcoming(doc.name))
			self.assertEqual(billing.get_invoice(doc.name).state, "Paid")
		self.assertRaises(frappe.ValidationError, buyer.plan_payment, doc.name, add_days(today(), 3))

	def test_other_suppliers_see_nothing(self):
		doc = self.approved_invoice("PAY-4")
		with base.as_user(self.other_user):
			self.assertIsNone(self.upcoming(doc.name))
			self.assertRaises(frappe.PermissionError, billing.get_upcoming, self.supplier)
