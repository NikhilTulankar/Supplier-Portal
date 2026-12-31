"""End-to-end tests of the portal, run as real portal users.

bench --site <test site> run-tests --module supplier_portal.tests.test_portal
"""

import io
import json
from contextlib import contextmanager

import frappe
from frappe.utils import add_days, flt, getdate, today
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from supplier_portal import buyer, events
from supplier_portal.api import account, billing, home, insights, items, orders, receipts, rfq

try:
	from frappe.tests import IntegrationTestCase as TestCase
except ImportError:
	from frappe.tests.utils import FrappeTestCase as TestCase



def blank_pdf():
	from pypdf import PdfWriter

	writer, stream = PdfWriter(), io.BytesIO()
	writer.add_blank_page(200, 200)
	writer.write(stream)
	return stream.getvalue()


PDF = blank_pdf()


@contextmanager
def as_user(user):
	previous = frappe.session.user
	frappe.set_user(user)
	try:
		yield
	finally:
		frappe.set_user(previous)


@contextmanager
def upload(name="invoice.pdf", content=PDF):
	builder = EnvironBuilder(method="POST", data={"file": (io.BytesIO(content), name)})
	previous = getattr(frappe.local, "request", None)
	frappe.local.request = Request(builder.get_environ())
	try:
		yield
	finally:
		frappe.local.request = previous


def make_supplier(name, email):
	if not frappe.db.exists("Supplier", name):
		group = frappe.db.get_value("Supplier Group", {"is_group": 0})
		frappe.get_doc({"doctype": "Supplier", "supplier_name": name, "supplier_group": group}).insert()
	if not frappe.db.exists("Portal User", {"parent": name, "user": email}):
		buyer.invite_user(name, email, name + " Sales")
	return name


def make_item(code, stock=1):
	if not frappe.db.exists("Item", code):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}),
				"stock_uom": "Nos",
				"is_stock_item": stock,
				"valuation_rate": 10,
			}
		).insert()
	return code


class TestSupplierPortal(TestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.company = frappe.get_all("Company", pluck="name", order_by="creation")[0]
		cls.warehouse = frappe.db.get_value(
			"Warehouse", {"company": cls.company, "is_group": 0, "warehouse_name": "Stores"}
		)
		cls.supplier = make_supplier("_Portal Supplier A", "portal-a@example.com")
		cls.other = make_supplier("_Portal Supplier B", "portal-b@example.com")
		cls.user, cls.other_user = "portal-a@example.com", "portal-b@example.com"
		cls.item, cls.item2 = make_item("_Portal Valve"), make_item("_Portal Gasket")
		cls.service = make_item("_Portal Calibration", stock=0)
		settings = frappe.get_doc("Supplier Portal Settings")
		settings.update(
			{
				"confirm_orders_from": add_days(today(), -30),
				"invoice_received_only": 1,
				"invoice_attachment_required": 1,
				"allow_invoices": 1,
				"service_approval_required": 0,  # covered in test_services
				"allow_price_requests": 1,
				"alert_new_order": 1,
				"alert_new_rfq": 1,
				"alert_rejection": 1,
			}
		)
		settings.save()

	def tearDown(self):
		frappe.set_user("Administrator")

	def make_rfq(self):
		doc = frappe.get_doc(
			{
				"doctype": "Request for Quotation",
				"company": self.company,
				"transaction_date": today(),
				"message_for_supplier": "<p>Please quote</p>",
				"subject": "RFQ",
				"suppliers": [
					{"supplier": self.supplier, "send_email": 0},
					{"supplier": self.other, "send_email": 0},
				],
				"items": [
					{
						"item_code": code,
						"qty": 10,
						"uom": "Nos",
						"stock_uom": "Nos",
						"conversion_factor": 1,
						"schedule_date": add_days(today(), 10),
						"warehouse": self.warehouse,
					}
					for code in (self.item, self.item2)
				],
			}
		)
		doc.insert()
		doc.submit()
		return doc

	def make_order(self, items=None, supplier=None):
		doc = frappe.get_doc(
			{
				"doctype": "Purchase Order",
				"company": self.company,
				"supplier": supplier or self.supplier,
				"transaction_date": today(),
				"schedule_date": add_days(today(), 5),
				"items": [
					{
						"item_code": code,
						"qty": 10,
						"rate": 100,
						"schedule_date": add_days(today(), 5),
						"warehouse": self.warehouse,
					}
					for code in (items or [self.item, self.item2])
				],
			}
		)
		doc.insert()
		doc.submit()
		return doc

	def ship(self, order, qty, **extra):
		return orders.create_shipment(
			json.dumps(
				{
					"order": order.name,
					"dispatch_date": today(),
					"expected_arrival": add_days(today(), 2),
					"tracking_no": "LR-1",
					"items": [{"name": row.name, "qty": qty} for row in order.items],
					**extra,
				}
			)
		)

	def invoice(self, order, qty, bill_no, **extra):
		with upload():
			return billing.submit_invoice(
				json.dumps(
					{
						"order": order.name,
						"bill_no": bill_no,
						"bill_date": today(),
						"items": [{"name": row.name, "qty": qty} for row in order.items],
						**extra,
					}
				)
			)

	# ---------- quoting ----------

	def test_quote_update_and_lock(self):
		doc = self.make_rfq()
		data = {
			"rfq": doc.name,
			"valid_till": add_days(today(), 30),
			"quotation_number": "Q-1",
			"items": [{"name": doc.items[0].name, "qty": 10, "rate": 95.5, "lead_time_days": 7}],
		}
		with as_user(self.user):
			self.assertIn(doc.name, [row.name for row in rfq.list_rfqs() if row.status == "Open"])
			result = rfq.save_quotation(json.dumps(data))
			sq = frappe.get_doc("Supplier Quotation", result["name"])
			self.assertEqual([(row.rate, row.qty) for row in sq.items], [(95.5, 10)])
			self.assertEqual(sq.items[0].request_for_quotation_item, doc.items[0].name)

			data["items"] = [{"name": row.name, "qty": 10, "rate": 90} for row in doc.items]
			again = rfq.save_quotation(json.dumps(data))
			self.assertEqual(again["name"], result["name"])
			self.assertEqual(again["grand_total"], 1800)
			detail = rfq.get_rfq(doc.name)
			self.assertEqual([row["rate"] for row in detail["items"]], [90, 90])
			self.assertNotIn(self.other, frappe.as_json(detail))
			self.assertRaises(frappe.ValidationError, rfq.decline_rfq, doc.name, "no")

		with as_user(self.other_user):
			self.assertIsNone(rfq.get_rfq(doc.name)["quotation"])
			rfq.decline_rfq(doc.name, "Out of range")
			self.assertEqual(rfq.get_rfq(doc.name)["status"], "Declined")

		frappe.get_doc("Supplier Quotation", result["name"]).submit()
		with as_user(self.user):
			self.assertRaises(frappe.ValidationError, rfq.save_quotation, json.dumps(data))

	# ---------- order to payment ----------

	def test_order_to_payment(self):
		order = self.make_order()
		with as_user(self.user):
			tasks = home.get_home()["tasks"]
			self.assertIn(("confirm", order.name), [(task["kind"], task["name"]) for task in tasks])
			orders.accept_order(order.name, "SO-77")
			self.assertRaises(frappe.ValidationError, orders.accept_order, order.name)
			self.assertRaises(frappe.ValidationError, self.invoice, order, 1, "EARLY-1")

			self.assertRaises(frappe.ValidationError, self.ship, order, 11)
			notice = self.ship(order, 6)
			self.assertRaises(frappe.ValidationError, self.ship, order, 5)
		order.reload()
		self.assertEqual((order.supplier_response, order.order_confirmation_no), ("Accepted", "SO-77"))
		self.assertTrue(
			frappe.db.exists("Notification Log", {"document_name": order.name, "for_user": order.owner})
		)

		receipt = frappe.get_doc("Purchase Receipt", buyer.make_purchase_receipt(notice))
		self.assertEqual([row.qty for row in receipt.items], [6, 6])
		self.assertRaises(frappe.ValidationError, buyer.make_purchase_receipt, notice)
		with as_user(self.user):
			self.assertRaises(frappe.ValidationError, orders.cancel_shipment, notice)
		receipt.submit()
		self.assertEqual(frappe.db.get_value("Supplier Shipment Notice", notice, "status"), "Received")

		with as_user(self.user):
			self.assertRaises(frappe.ValidationError, self.invoice, order, 7, "TOO-MANY")
			result = self.invoice(order, 6, "INV-001", invoice_total=1200)
			self.assertTrue(result["total_matches"])
			self.assertEqual(frappe.db.get_value("Purchase Invoice", result["name"], "owner"), self.user)
			self.assertEqual(frappe.session.user, self.user)
			self.assertEqual(result["grand_total"], 1200)
			# a draft already covers these goods
			self.assertRaises(frappe.ValidationError, self.invoice, order, 1, "INV-002")
			self.assertEqual(billing.get_invoice(result["name"]).state, "Under review")
			self.assertEqual(len(billing.get_invoice(result["name"]).files), 1)

		invoice = frappe.get_doc("Purchase Invoice", result["name"])
		self.assertEqual({row.purchase_receipt for row in invoice.items}, {receipt.name})
		invoice.submit()
		receipt.reload()
		self.assertEqual(flt(receipt.per_billed), 100)

		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		payment = get_payment_entry("Purchase Invoice", invoice.name)
		payment.update({"reference_no": "UTR-9", "reference_date": today()})
		payment.insert()
		payment.submit()

		with as_user(self.user):
			self.assertEqual(billing.get_invoice(invoice.name).state, "Paid")
			detail = orders.get_order(order.name)
			self.assertEqual(
				detail.progress,
				{"confirmed": 100, "shipped": 60, "received": 60, "invoiced": 60, "paid": 60},
			)
			paid = next(row for row in billing.list_payments()["rows"] if row.name == payment.name)
			self.assertEqual(paid.references[0].bill_no, "INV-001")
			statement = billing.get_statement()
			self.assertEqual(statement["closing"], statement["rows"][-1].balance)
			self.assertIn("INV-001", [row.reference for row in statement["rows"]])
			self.assertEqual(home.get_home()["on_time"]["percent"], 100)

		payment.cancel()
		invoice.reload()
		invoice.cancel()
		receipt.reload()
		receipt.cancel()
		self.assertEqual(frappe.db.get_value("Supplier Shipment Notice", notice, "status"), "In Transit")

	def test_invoice_mismatch_and_duplicate_number(self):
		order = self.make_order([self.service])
		with as_user(self.user):
			result = self.invoice(order, 4, "SRV-1", invoice_total=500)
			self.assertFalse(result["total_matches"])
			self.assertRaises(frappe.ValidationError, self.invoice, order, 1, "SRV-1")
			row = orders.get_order(order.name)
			self.assertFalse(row.can_ship)
			self.assertEqual(row["items"][0].to_invoice, 6)
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{
					"reference_name": result["name"],
					"comment_type": "Comment",
					"content": ["like", "%Check the total%"],
				},
			)
		)

	def test_invoice_file_is_checked(self):
		order = self.make_order([self.service])
		data = json.dumps(
			{
				"order": order.name,
				"bill_no": "F-1",
				"bill_date": today(),
				"items": [{"name": order.items[0].name, "qty": 1}],
			}
		)
		with as_user(self.user):
			for name, content in (
				("a.html", b"<script>"),
				("a.pdf", b"<html>"),
				("broken.pdf", b"%PDF-1.4 broken"),
			):
				frappe.db.savepoint("file")
				with upload(name, content):
					self.assertRaises(frappe.ValidationError, billing.submit_invoice, data)
				frappe.db.rollback(save_point="file")

	def test_change_request(self):
		order = self.make_order()
		date = add_days(today(), 12)
		change = {
			"name": order.name,
			"reason": "Casting delay",
			"items": [{"name": order.items[0].name, "date": date}],
		}
		with as_user(self.user):
			orders.request_change(json.dumps(change))
			self.assertRaises(frappe.ValidationError, orders.accept_order, order.name)
			self.assertRaises(frappe.ValidationError, orders.request_change, json.dumps(change))
			response = orders.get_order(order.name)["response"]
			self.assertRaises(
				frappe.PermissionError, buyer.review_order_response, response.name, "Approved"
			)
		buyer.review_order_response(response.name, "Approved")
		order.reload()
		self.assertEqual(order.supplier_response, "Accepted")
		self.assertEqual(getdate(order.items[0].schedule_date), getdate(date))
		self.assertEqual(getdate(order.schedule_date), getdate(add_days(today(), 5)))

		with as_user(self.user):
			orders.request_change(json.dumps(change | {"reason": "Again"}))
			response = orders.get_order(order.name)["response"]
		buyer.review_order_response(response.name, "Declined", "We need it on time")
		order.reload()
		self.assertEqual(order.supplier_response, "Change Declined")

	# ---------- account ----------

	def test_documents_details_messages(self):
		order = self.make_order()
		with as_user(self.user):
			with upload("gst.pdf"):
				account.upload_document("GST Certificate", "27ABC", add_days(today(), 10))
			document = account.list_documents()["rows"][0]
			self.assertRaises(
				frappe.PermissionError,
				buyer.review_submission,
				"Supplier Portal Document",
				document.name,
				"Approved",
			)
			account.request_detail_change("Address", "New address <b>x</b>")
			account.send_message("Purchase Order", order.name, "Can we ship early?")
		buyer.review_submission("Supplier Portal Document", document.name, "Approved")
		messages = buyer.send_message("Purchase Order", order.name, self.supplier, "Yes please")
		self.assertEqual([row.sent_by for row in messages], ["Supplier", "Buyer"])
		with as_user(self.user):
			tasks = [task["kind"] for task in home.get_home()["tasks"]]
			self.assertIn("document", tasks)
			account.download_file(document.files[0].name)
			self.assertEqual(frappe.response.filecontent, PDF)

	# ---------- receipts, prices, messages, insights (1.1) ----------

	def receive(self, order, rejected=0):
		from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_receipt

		doc = make_purchase_receipt(order.name)
		for row in doc.items:
			row.received_qty, row.qty, row.rejected_qty = 10, 10 - rejected, rejected
			row.rejected_warehouse = self.reject_warehouse if rejected else None
		doc.insert()
		doc.submit()
		return doc

	@property
	def reject_warehouse(self):
		name = frappe.db.get_value("Warehouse", {"warehouse_name": "_Portal Rejects", "company": self.company})
		return (
			name
			or frappe.get_doc(
				{"doctype": "Warehouse", "warehouse_name": "_Portal Rejects", "company": self.company}
			)
			.insert()
			.name
		)

	def test_rejection_and_return(self):
		order = self.make_order([self.item])
		receipt = self.receive(order, rejected=3)
		from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_return

		sent_back = make_purchase_return(receipt.name)
		sent_back.insert()
		sent_back.submit()
		with as_user(self.user):
			detail = receipts.get_receipt(receipt.name)
			self.assertEqual(detail["state"], "Partly rejected")
			self.assertEqual((detail["items"][0]["accepted"], detail["items"][0]["rejected"]), (7, 3))
			names = {row.name: row.state for row in receipts.list_receipts(view="problems")["rows"]}
			self.assertEqual(names[sent_back.name], "Returned")
			self.assertEqual(names[receipt.name], "Partly rejected")
			record = insights.get_performance()
			self.assertIn(receipt.name, [row["receipt"] for row in record["quality"]["rejected"]])
			account.send_message("Purchase Receipt", receipt.name, "Please share photos")
		with as_user(self.other_user):
			self.assertRaises(frappe.DoesNotExistError, receipts.get_receipt, receipt.name)
			self.assertFalse(receipts.list_receipts()["rows"])

	def test_price_request(self):
		self.make_order([self.item])
		start = add_days(today(), 3)
		request = {"item_code": self.item, "rate": 125, "effective_from": start, "reason": "Steel cost"}
		with as_user(self.user):
			row = next(row for row in items.list_items()["items"] if row.item_code == self.item)
			self.assertEqual(row.last_rate, 100)
			items.request_price(json.dumps(request))
			self.assertRaises(frappe.ValidationError, items.request_price, json.dumps(request))
			self.assertRaises(
				frappe.ValidationError, items.request_price, json.dumps(request | {"item_code": "Not mine"})
			)
			name = items.list_items()["requests"][0].name
			self.assertRaises(frappe.PermissionError, buyer.review_price_request, name, "Approved")
		old = frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": self.item,
				"price_list": frappe.db.get_value("Supplier Price Request", name, "price_list"),
				"supplier": self.supplier,
				"uom": "Nos",
				"price_list_rate": 100,
				"valid_from": add_days(today(), -10),
			}
		).insert()
		buyer.review_price_request(name, "Approved")
		doc = frappe.get_doc("Supplier Price Request", name)
		price = frappe.get_doc("Item Price", doc.item_price)
		self.assertEqual((price.price_list_rate, price.supplier), (125, self.supplier))
		self.assertEqual(getdate(price.valid_from), getdate(start))
		old.reload()
		self.assertEqual(getdate(old.valid_upto), getdate(add_days(start, -1)))
		with as_user(self.user):
			row = next(row for row in items.list_items()["items"] if row.item_code == self.item)
			self.assertEqual(row.agreed_rate, 100)  # the new price has not started yet

	def test_inbox(self):
		order = self.make_order()
		with as_user(self.user):
			before = home.get_home()["unread"]
			account.send_message("Supplier", self.supplier, "What are your holidays?")
			self.assertRaises(frappe.DoesNotExistError, account.send_message, "Supplier", self.other, "x")
		buyer.send_message("Supplier", self.supplier, self.supplier, "Closed on 26 January")
		buyer.send_message("Purchase Order", order.name, self.supplier, "Please hurry")
		with as_user(self.user):
			self.assertEqual(home.get_home()["unread"], before + 2)
			unread = {row.reference_name: row.unread for row in account.list_threads()}
			self.assertEqual((unread[order.name], unread[self.supplier]), (1, 1))
			account.mark_seen("Purchase Order", order.name)
			self.assertEqual(home.get_home()["unread"], before + 1)

	def test_calendar_and_slip(self):
		order = self.make_order()
		date = str(add_days(today(), 5))
		with as_user(self.user):
			found = insights.get_calendar(month=date[:7])["events"]
			self.assertIn((order.name, date), [(row["title"], str(row["date"])) for row in found])
			self.assertRaises(frappe.ValidationError, insights.get_calendar, month="x")
			notice = self.ship(order, 2)
			self.assertEqual(orders.get_packing_slip(notice)["items"][0].qty, 2)
			insights.get_performance()
		with as_user(self.other_user):
			self.assertRaises(frappe.DoesNotExistError, orders.get_packing_slip, notice)
			self.assertNotIn(order.name, frappe.as_json(insights.get_calendar(month=date[:7])))

	def test_email_alerts(self):
		from unittest.mock import patch

		with patch("supplier_portal.utils.frappe.sendmail") as sendmail:
			order = self.make_order()
			subjects = [call.kwargs["subject"] for call in sendmail.call_args_list]
			self.assertTrue(any(order.name in subject for subject in subjects))
			self.assertEqual(sendmail.call_args.kwargs["recipients"], [self.user])
			sendmail.reset_mock()
			self.make_rfq()
			recipients = [call.kwargs["recipients"] for call in sendmail.call_args_list]
			self.assertCountEqual(recipients, [[self.user], [self.other_user]])
			sendmail.reset_mock()
			for days, copies in ((7, 1), (400, 0)):
				frappe.get_doc(
					{
						"doctype": "Supplier Portal Document",
						"supplier": self.supplier,
						"document_type": "Insurance",
						"status": "Approved",
						"expiry_date": add_days(today(), days),
					}
				).insert()
				sendmail.reset_mock()
				events.remind_expiring_documents()
				subjects = [
					call.kwargs["subject"]
					for call in sendmail.call_args_list
					if call.kwargs["recipients"] == [self.user]
				]
				# the second document renews the first, so the reminder stops
				self.assertEqual(len([subject for subject in subjects if "Insurance" in subject]), copies)
			sendmail.reset_mock()
			self.receive(order, rejected=1)
			self.assertIn("rejected", sendmail.call_args.kwargs["subject"])

	def test_any_brand_color_stays_readable(self):
		from supplier_portal.branding import DARK_PANEL, WHITE, brand_style, contrast, mix

		def rgb(value):
			return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))

		for color in ("#ffe600", "#ffffff", "#000000", "#e4002b", "#7fd1ae", "#808080", "", "red;}</style>"):
			style = dict(part[2:].split(":") for part in brand_style(color).split(";"))
			brand = rgb(style["brand"])
			self.assertGreaterEqual(contrast(brand, rgb(style["on-brand"])), 4.4, color)
			self.assertGreaterEqual(contrast(mix(WHITE, brand, 0.10), rgb(style["brand-ink"])), 4.5, color)
			self.assertGreaterEqual(
				contrast(mix(DARK_PANEL, brand, 0.26), rgb(style["brand-ink-dark"])), 4.5, color
			)

	def test_approved_document_is_attached_to_supplier(self):
		def attached():
			return frappe.get_all(
				"File",
				filters={"attached_to_doctype": "Supplier", "attached_to_name": self.supplier},
				fields=["name", "file_name", "file_url", "is_private"],
			)

		def submit(name, content):
			with as_user(self.user), upload(name, content):
				account.upload_document("PAN Card")
			return frappe.get_last_doc("Supplier Portal Document", {"supplier": self.supplier})

		png = b"\x89PNG\r\n\x1a\n" + frappe.generate_hash().encode()
		before = len(attached())
		rejected = submit("wrong.png", png + b"rejected")
		buyer.review_submission(rejected.doctype, rejected.name, "Rejected", "Not readable")
		self.assertEqual(len(attached()), before)

		doc = submit("pan.png", png)
		self.assertEqual(len(attached()), before)
		buyer.review_submission(doc.doctype, doc.name, "Approved")
		added = [file for file in attached() if file.file_url == doc.attachment]
		self.assertEqual([(file.file_name, file.is_private) for file in added], [("pan.png", 1)])

		# approving the same file again does not list it twice
		again = submit("pan-copy.png", png)
		buyer.review_submission(again.doctype, again.name, "Approved")
		self.assertEqual(len(attached()), before + 1)

		# removing it from the supplier leaves the approved document's file in place
		frappe.delete_doc("File", added[0].name)
		with as_user(self.user):
			file = next(row for row in account.list_documents()["rows"] if row.name == doc.name).files[0]
			account.download_file(file.name)
			self.assertEqual(frappe.response.filecontent, png)
		with as_user(self.other_user):
			self.assertRaises(frappe.DoesNotExistError, account.download_file, file.name)

	def test_pdf_when_default_engine_is_broken(self):
		from unittest.mock import patch

		order = self.make_order([self.service])
		real = frappe.get_print
		frappe.cache.delete_value(account.PDF_FALLBACK)
		self.addCleanup(frappe.cache.delete_value, account.PDF_FALLBACK)

		def no_chromium(*args, **kwargs):
			if kwargs.get("pdf_generator") != "wkhtmltopdf":
				raise TimeoutError("Chromium took too long to start.")
			return real(*args, **kwargs)

		# printing needs a web request, which upload() provides
		with as_user(self.user), upload(), patch("frappe.get_print", side_effect=no_chromium) as get_print:
			for calls in (2, 3):  # the second download goes straight to the engine that works
				account.download_pdf("Purchase Order", order.name)
				self.assertTrue(frappe.response.filecontent.startswith(b"%PDF"))
				self.assertEqual(get_print.call_count, calls)
			get_print.side_effect = OSError("no engine at all")
			self.assertRaises(frappe.ValidationError, account.download_pdf, "Purchase Order", order.name)
		with as_user(self.other_user):
			self.assertRaises(frappe.DoesNotExistError, account.download_pdf, "Purchase Order", order.name)

	# ---------- isolation ----------

	def test_supplier_cannot_reach_others(self):
		order = self.make_order()
		with as_user(self.user):
			notice = self.ship(order, 1)
			with upload("gst.pdf"):
				account.upload_document("PAN Card")
			file = account.list_documents()["rows"][0].files[0].name

		invited = self.make_rfq()
		invited_only = frappe.copy_doc(invited)
		invited_only.suppliers = invited_only.suppliers[:1]
		invited_only.insert()
		invited_only.submit()

		with as_user(self.other_user):
			missing = frappe.DoesNotExistError
			self.assertRaises(missing, orders.get_order, order.name)
			self.assertRaises(missing, orders.accept_order, order.name)
			self.assertRaises(missing, orders.request_change, json.dumps({"name": order.name, "reason": "x"}))
			self.assertRaises(missing, self.ship, order, 1)
			self.assertRaises(missing, self.invoice, order, 1, "X")
			self.assertRaises(missing, orders.cancel_shipment, notice)
			self.assertRaises(missing, rfq.get_rfq, invited_only.name)
			self.assertRaises(missing, account.get_messages, "Purchase Order", order.name)
			self.assertRaises(missing, account.send_message, "Purchase Order", order.name, "x")
			self.assertRaises(missing, account.download_pdf, "Purchase Order", order.name)
			self.assertRaises(missing, account.download_file, file)
			self.assertRaises(frappe.PermissionError, account.get_messages, "User", "Administrator")
			self.assertRaises(frappe.PermissionError, home.get_home, self.supplier)
			self.assertRaises(frappe.PermissionError, buyer.make_purchase_receipt, notice)
			self.assertRaises(
				frappe.PermissionError, buyer.get_messages, "Purchase Order", order.name, self.supplier
			)
			self.assertRaises(
				frappe.PermissionError, buyer.invite_user, self.supplier, "x@example.com", "X"
			)
			for doctype in ("Supplier Shipment Notice", "Supplier Portal Document", "Supplier Portal Message"):
				self.assertFalse(frappe.has_permission(doctype, "read"))
			self.assertNotIn(order.name, frappe.as_json([orders.list_orders(view="all"), home.get_home()]))

		with as_user("Guest"):
			self.assertRaises(frappe.PermissionError, home.get_home)

	def test_internal_drafts_stay_internal(self):
		order = self.make_order([self.service])
		from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_invoice

		draft = make_purchase_invoice(order.name)
		draft.insert()
		with as_user(self.user):
			self.assertRaises(frappe.DoesNotExistError, billing.get_invoice, draft.name)
			self.assertNotIn(draft.name, [row.name for row in billing.list_invoices()["rows"]])

	def test_disabled_feature_and_supplier(self):
		order = self.make_order()
		frappe.db.set_single_value("Supplier Portal Settings", "allow_shipments", 0)
		frappe.clear_document_cache("Supplier Portal Settings", "Supplier Portal Settings")
		try:
			with as_user(self.user):
				self.assertRaises(frappe.PermissionError, self.ship, order, 1)
		finally:
			frappe.db.set_single_value("Supplier Portal Settings", "allow_shipments", 1)
			frappe.clear_document_cache("Supplier Portal Settings", "Supplier Portal Settings")
		frappe.db.set_value("Supplier", self.supplier, "disabled", 1)
		with as_user(self.user):
			self.assertRaises(frappe.PermissionError, home.get_home)
		frappe.db.set_value("Supplier", self.supplier, "disabled", 0)
