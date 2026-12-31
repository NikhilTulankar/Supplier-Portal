import os

import frappe
from frappe import _
from frappe.utils import cint

import supplier_portal
from supplier_portal.branding import brand_style
from supplier_portal.utils import get_settings, suppliers_of_user
from supplier_portal.whatsapp import is_available

no_cache = 1

FEATURES = (
	"allow_quotations",
	"allow_order_response",
	"allow_shipments",
	"allow_service_reports",
	"allow_invoices",
	"allow_statement",
	"allow_documents",
	"allow_price_requests",
	"invoice_attachment_required",
)


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/supplier-portal"
		raise frappe.Redirect(302)  # not permanent: the page opens after signing in

	settings = get_settings()
	context.portal_title = settings.portal_title or _("Supplier portal")
	design = str(settings.portal_design or "").lower()
	context.design = design if design in ("classic", "modern", "express") else "fusion"
	context.brand_style = brand_style(settings.brand_color)
	context.version = asset_version()
	context.csrf_token = frappe.sessions.get_csrf_token()
	context.boot = {
		"csrf_token": context.csrf_token,
		"title": context.portal_title,
		"design": context.design,
		"logo": public_image(settings.portal_logo),
		"welcome": settings.welcome_note or "",
		"user": frappe.utils.get_fullname(frappe.session.user),
		"suppliers": suppliers_of_user(),
		"features": {field: cint(settings.get(field)) for field in FEATURES},
		"whatsapp": is_available(),
		"today": frappe.utils.today(),
		"date_format": frappe.db.get_default("date_format") or "dd-mm-yyyy",
		"max_mb": cint(settings.max_file_size_mb) or 10,
	}
	# "<" is escaped so that no value can close the script tag
	context.boot_json = frappe.as_json(context.boot, indent=None).replace("<", "\\u003c")
	frappe.db.commit()  # keeps the CSRF token that was just created for this session
	return context


def public_image(url):
	"""Private files would show as a broken image, because suppliers cannot open them."""
	url = str(url or "")
	return url if url.startswith(("/files/", "https://")) else ""


def asset_version():
	folder = frappe.get_app_path("supplier_portal", "public")
	files = ("js/portal.js", "js/portal-icons.js", "css/portal.css", "css/portal-modern.css", "css/portal-express.css", "css/portal-fusion.css")
	changed = max(os.path.getmtime(os.path.join(folder, path)) for path in files)
	return f"{supplier_portal.__version__}-{int(changed)}"
