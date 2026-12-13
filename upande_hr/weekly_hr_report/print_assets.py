"""Asset URLs for the Weekly HR Report print format (registered as a Jinja method in hooks.py).

wkhtmltopdf fetches fonts and images over HTTP, so they need absolute URLs. Frappe's PDF path
rewrites relative CSS ``url()`` values but appends ``!important``, which breaks ``@font-face``;
absolute URLs are left alone. A missing image makes the wkhtmltopdf PDF fail, so the optional
cover photo is only offered when the file is actually there.
"""

import os

import frappe
from frappe.utils import get_url

ASSET_PATH = "/assets/upande_hr"
COVER_PHOTO = "images/weekly_hr_report/cover_roses.jpg"


def weekly_hr_report_assets() -> dict:
	base = get_url().rstrip("/") + ASSET_PATH
	cover = os.path.exists(frappe.get_app_path("upande_hr", "public", *COVER_PHOTO.split("/")))
	return {
		"fonts": f"{base}/fonts/weekly_hr_report",
		"images": f"{base}/images/weekly_hr_report",
		"cover_photo": f"{base}/{COVER_PHOTO}" if cover else "",
	}
