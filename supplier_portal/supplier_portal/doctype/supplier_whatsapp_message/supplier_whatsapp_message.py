import frappe
from frappe.query_builder import Interval
from frappe.query_builder.functions import Now
from frappe.model.document import Document


class SupplierWhatsAppMessage(Document):
	@staticmethod
	def clear_old_logs(days=90):
		"""Called by Frappe's Log Settings."""
		log = frappe.qb.DocType("Supplier WhatsApp Message")
		frappe.db.delete(log, filters=(log.creation < (Now() - Interval(days=days))))
