import re

import frappe
from frappe import _
from frappe.model.document import Document


class SupplierWhatsAppSettings(Document):
	def validate(self):
		if self.phone_number_id and not str(self.phone_number_id).strip().isdigit():
			frappe.throw(_("Phone Number ID contains only digits."))
		if self.default_country_code:
			self.default_country_code = str(self.default_country_code).strip().lstrip("+")
			if not self.default_country_code.isdigit():
				frappe.throw(_("Default Country Code contains only digits."))
		if self.api_version and not re.fullmatch(r"v\d+\.\d+", self.api_version.strip()):
			frappe.throw(_("API Version looks like v26.0."))
