"""Finished work on service orders. Run on a test site only."""

import io
import json

import frappe
from frappe.utils import add_days, today
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from supplier_portal import buyer
from supplier_portal.api import account, home, orders, services
from supplier_portal.tests import test_portal as base


class TestServiceReports(base.TestCase):
	make_order = base.TestSupplierPortal.make_order
	invoice = base.TestSupplierPortal.invoice

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.prepare(cls)

	@staticmethod
	def prepare(cls):
		frappe.set_user("Administrator")
		cls.company = frappe.get_all("Company", pluck="name", order_by="creation")[0]
		cls.warehouse = frappe.db.get_value(
			"Warehouse", {"company": cls.company, "is_group": 0, "warehouse_name": "Stores"}
		)
		cls.user, cls.other_user = "portal-a@example.com", "portal-b@example.com"
		cls.supplier = base.make_supplier("_Portal Supplier A", cls.user)
		cls.other = base.make_supplier("_Portal Supplier B", cls.other_user)
		cls.item = base.make_item("_Portal Valve")
		cls.service = base.make_item("_Portal Calibration", stock=0)

	def setUp(self):
		self.configure(1, 1)

	def tearDown(self):
		frappe.set_user("Administrator")

	def configure(self, reports, approval):
		settings = frappe.get_doc("Supplier Portal Settings")
		settings.update(
			{
				"allow_service_reports": reports,
				"service_approval_required": approval,
				"allow_invoices": 1,
				"confirm_orders_from": add_days(today(), 1),
			}
		)
		settings.save()

	def report(self, order, qty, line=0, **extra):
		return services.create_report(
			json.dumps(
				{
					"order": order.name,
					"finished_on": today(),
					"remarks": "Calibrated and tested",
					"items": [{"name": order.items[line].name, "qty": qty}],
					**extra,
				}
			)
		)

	def test_report_approve_invoice(self):
		order = self.make_order([self.service])
		with base.as_user(self.user):
			tasks = [(task["kind"], task["name"]) for task in home.get_home()["tasks"]]
			self.assertIn(("service", order.name), tasks)
			self.assertNotIn(("invoice", order.name), tasks)
			self.assertRaises(frappe.ValidationError, self.invoice, order, 1, "EARLY")
			self.assertRaises(frappe.ValidationError, self.report, order, 11)
			self.assertRaises(frappe.ValidationError, self.report, order, 0)
			self.assertRaises(frappe.ValidationError, self.report, order, 1, finished_on=add_days(today(), 1))
			name = self.report(order, 6)
			# waiting for approval: counted as reported, but not yet billable
			self.assertRaises(frappe.ValidationError, self.report, order, 5)
			self.assertRaises(frappe.ValidationError, self.invoice, order, 1, "EARLY")
			self.assertRaises(frappe.PermissionError, buyer.review_service_report, name, "Approved")
			row = orders.get_order(order.name)
			self.assertEqual((row.progress["shipped"], row.progress["received"]), (60, 0))
			self.assertTrue(row.progress["service"])

		self.assertTrue(frappe.db.exists("Notification Log", {"document_name": name}))
		buyer.review_service_report(name, "Approved")
		self.assertRaises(frappe.ValidationError, buyer.review_service_report, name, "Approved")
		with base.as_user(self.user):
			self.assertRaises(frappe.ValidationError, services.cancel_report, name)
			self.assertRaises(frappe.ValidationError, self.invoice, order, 7, "TOO-MANY")
			self.invoice(order, 6, "SVC-1")
			row = orders.get_order(order.name)
			self.assertFalse(row.can_invoice)
			self.assertEqual(row["items"][0].to_report, 4)

	def test_sent_back_and_withdrawn_work_can_be_reported_again(self):
		order = self.make_order([self.service])
		with base.as_user(self.user):
			name = self.report(order, 10)
		self.assertRaises(frappe.ValidationError, buyer.review_service_report, name, "Rejected")
		buyer.review_service_report(name, "Rejected", "Certificate is missing")
		with base.as_user(self.user):
			row = orders.get_order(order.name)
			self.assertEqual(row.reports[0].reviewer_note, "Certificate is missing")
			self.assertTrue(row.can_report)
			services.cancel_report(self.report(order, 10))
			self.report(order, 10)
			self.assertFalse(orders.get_order(order.name).can_report)

	def test_goods_and_services_on_one_order(self):
		order = self.make_order([self.item, self.service])
		with base.as_user(self.user):
			row = orders.get_order(order.name)
			self.assertEqual([line.to_report for line in row["items"]], [0, 10])
			self.assertEqual([line.to_ship for line in row["items"]], [10, 0])
			self.assertNotIn("service", row.progress)
			self.assertRaises(frappe.ValidationError, self.report, order, 1)

	def test_earlier_invoices_count_as_finished(self):
		order = self.make_order([self.service])
		self.configure(1, 0)
		with base.as_user(self.user):
			self.invoice(order, 4, "OLD-1")
		self.configure(1, 1)
		with base.as_user(self.user):
			row = orders.get_order(order.name)["items"][0]
			self.assertEqual((row.to_report, row.to_invoice), (6, 0))

	def test_switched_off(self):
		order = self.make_order([self.service])
		self.configure(0, 1)
		with base.as_user(self.user):
			self.assertRaises(frappe.PermissionError, self.report, order, 1)
			row = orders.get_order(order.name)
			self.assertIsNone(row.progress["shipped"])
			self.assertEqual(row["items"][0].to_invoice, 10)

	def test_files_and_other_suppliers(self):
		order = self.make_order([self.service])
		builder = EnvironBuilder(
			method="POST",
			data={"file": [(io.BytesIO(base.PDF), "report.pdf"), (io.BytesIO(base.PDF), "signed.pdf")]},
		)
		previous = getattr(frappe.local, "request", None)
		frappe.local.request = Request(builder.get_environ())
		try:
			with base.as_user(self.user):
				name = self.report(order, 1)
		finally:
			frappe.local.request = previous
		with base.as_user(self.user):
			files = orders.get_order(order.name).reports[0].files
			self.assertEqual(len(files), 2)
			account.download_file(files[0].name)
			self.assertEqual(frappe.response.filecontent, base.PDF)
		with base.as_user(self.other_user):
			missing = frappe.DoesNotExistError
			self.assertRaises(missing, self.report, order, 1)
			self.assertRaises(missing, services.cancel_report, name)
			self.assertRaises(missing, account.download_file, files[0].name)
			self.assertFalse(frappe.has_permission("Supplier Service Report", "read"))
