"""The "HR Dashboard" tile in the HR group of the v16 Desktop.

HRMS's own tiles (Tenure, Recruitment, Leaves, ...) are Desktop Icons with
icon_type "Link" and link_type "Workspace Sidebar", whose parent_icon is the HR
app group. Each opens the first link of the Workspace Sidebar with the same name.
This tile follows that pattern: a one-item Workspace Sidebar "HR Dashboard"
holding a URL link to /hr-dashboard, and a Link icon pointing at it.

Why not an "External" icon carrying the URL directly: get_desktop_icons() only
lets a non-App, non-Folder icon through when a Workspace Sidebar with its label
exists and has a visible item, so an External link icon never reaches the Desk.

Both records are created by code (no fixture) and are marked so that Frappe's
own migrate steps leave them alone:
- standard = 1 makes the icon visible to every user, as HRMS's are (a
  non-standard icon shows only to its owner and Administrator);
- app is left empty: remove_orphan_entities() deletes standard icons and
  sidebars whose app folder has no JSON for them, and Desktop Icon / Workspace
  Sidebar export themselves into the app's source tree in developer mode when
  app is set.

The icon is restricted to HR Manager through its Roles table, which
get_desktop_icons() honours. The sidebar has no role field; it is reachable only
through the icon, and the page itself refuses anyone but HR Manager.
"""

import frappe

from upande_hr.setup.workspace import _flag_set

ICON_LABEL = "HR Dashboard"
SIDEBAR_TITLE = "HR Dashboard"  # must equal the icon label: the Desk looks it up by label
DASHBOARD_URL = "/hr-dashboard"
ICON_ROLE = "HR Manager"
# A shipped HRMS tile whose parent is the HR group. Its parent_icon is read at run
# time because the group's name varies: HRMS ships "Frappe HR", and other apps
# (upande_ta) rename it "HR".
SIBLING_ICON = "Tenure"
FALLBACK_PARENT = "Frappe HR"
# The tile's image, set the way upande_core sets IT Operations': an absolute asset path in
# logo_url (icon_image stays empty). The template prefers logo_url over the `icon` glyph.
ICON_LOGO_URL = "/assets/upande_hr/images/hr-dashboard-icon.svg"
# Set once the tile has been added (or found), so a tile HR removes is not put back.
ICON_ADDED_FLAG = "upande_hr_hr_dashboard_desktop_icon_added"


def _hr_group():
	parent = frappe.db.get_value("Desktop Icon", SIBLING_ICON, "parent_icon")
	if parent and frappe.db.exists("Desktop Icon", parent):
		return parent
	if frappe.db.exists("Desktop Icon", FALLBACK_PARENT):
		return FALLBACK_PARENT
	return None


def _our_icons():
	"""Icons opening our sidebar, whatever their label (a renamed tile still counts)."""
	return frappe.get_all(
		"Desktop Icon",
		filters={"link_type": "Workspace Sidebar", "link_to": SIDEBAR_TITLE},
		pluck="name",
	)


def _clear_cache():
	frappe.cache.delete_key("desktop_icons")
	frappe.cache.delete_key("bootinfo")


def _ensure_sidebar():
	if frappe.db.exists("Workspace Sidebar", SIDEBAR_TITLE):
		return
	sidebar = frappe.new_doc("Workspace Sidebar")
	sidebar.title = SIDEBAR_TITLE
	sidebar.header_icon = "layout-dashboard"
	sidebar.append(
		"items",
		{
			"type": "Link",
			"label": ICON_LABEL,
			"link_type": "URL",
			"url": DASHBOARD_URL,
			"icon": "layout-dashboard",
		},
	)
	sidebar.insert(ignore_permissions=True)


def add_hr_dashboard_desktop_icon():
	"""Add the tile once. Run from after_install and after_migrate.

	- Already there (any icon opening the "HR Dashboard" sidebar, under any label):
	  only a missing image is filled in (see _set_missing_logo); nothing else changes.
	- Removed by HR: once added the flag is set, and the tile is not re-created.
	  `frappe.db.set_global(ICON_ADDED_FLAG, None)` lets the next migrate add it again.
	- No HR group on the site (HRMS without v16 Desktop icons): nothing is done and no
	  flag is set, so a later migrate can still add it.
	"""
	ours = _our_icons()
	if ours or frappe.db.exists("Desktop Icon", ICON_LABEL):
		_set_missing_logo(ours)
		frappe.db.set_global(ICON_ADDED_FLAG, "1")
		return
	if _flag_set(ICON_ADDED_FLAG):
		return
	parent = _hr_group()
	if not parent:
		return

	_ensure_sidebar()
	siblings = frappe.get_all("Desktop Icon", filters={"parent_icon": parent}, pluck="idx")
	icon = frappe.new_doc("Desktop Icon")
	icon.update(
		{
			"label": ICON_LABEL,
			"icon_type": "Link",
			"link_type": "Workspace Sidebar",
			"link_to": SIDEBAR_TITLE,
			"parent_icon": parent,
			"icon": "layout-dashboard",
			"bg_color": "blue",
			"logo_url": ICON_LOGO_URL,
			"standard": 1,
			"hidden": 0,
			"idx": max(siblings, default=0) + 1,
		}
	)
	if frappe.db.exists("Role", ICON_ROLE):
		icon.append("roles", {"role": ICON_ROLE})
	icon.insert(ignore_permissions=True)
	frappe.db.set_global(ICON_ADDED_FLAG, "1")
	_clear_cache()


def _set_missing_logo(names):
	"""Give our tile(s) the dashboard image when they have none. An image HR has set, in
	either logo_url or icon_image, is left alone."""
	changed = False
	for name in names:
		logo_url, icon_image = frappe.db.get_value("Desktop Icon", name, ["logo_url", "icon_image"])
		if not logo_url and not icon_image:
			frappe.db.set_value("Desktop Icon", name, "logo_url", ICON_LOGO_URL, update_modified=False)
			changed = True
	if changed:
		_clear_cache()


def remove_hr_dashboard_desktop_icon():
	"""Uninstall: drop the tile, its sidebar (if still only ours) and the added-once flag."""
	frappe.defaults.clear_default(ICON_ADDED_FLAG, parent="__global")
	for name in _our_icons():
		frappe.delete_doc("Desktop Icon", name, ignore_permissions=True, force=True)
	if frappe.db.exists("Workspace Sidebar", SIDEBAR_TITLE):
		items = frappe.get_all(
			"Workspace Sidebar Item",
			filters={"parent": SIDEBAR_TITLE, "parenttype": "Workspace Sidebar"},
			fields=["link_type", "url"],
		)
		if all(i.link_type == "URL" and (i.url or "").rstrip("/") == DASHBOARD_URL for i in items):
			# Workspace Sidebar.on_trash requires Workspace Manager; uninstall runs as
			# Administrator, who passes.
			frappe.delete_doc("Workspace Sidebar", SIDEBAR_TITLE, ignore_permissions=True, force=True)
	_clear_cache()
