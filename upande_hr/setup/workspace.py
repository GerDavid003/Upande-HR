# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Case Management card on the Tenure workspace.

Tenure is shipped by HRMS (`hrms/hr/workspace/tenure/tenure.json`, module HR), so the
card cannot live in that file — it is not ours to edit, and an HRMS upgrade would drop
the change on the next pull.

It is not a one-shot patch either. `import_file` re-imports a workspace whenever the
shipped JSON's hash changes, which replaces the Workspace row wholesale. A patch runs
once, so the card would survive until the next HRMS upgrade and then vanish silently.
Running from after_migrate instead re-asserts the card after any such re-import, and
the idempotency guard makes the repeat runs free.
"""

import json

import frappe

WORKSPACE = "Tenure"
CARD_LABEL = "Case Management"
CARD_COLUMN_WIDTH = 4
# The content block id only has to be unique within the workspace; a fixed value keeps
# repeat runs from piling up near-identical blocks.
CONTENT_BLOCK_ID = "upandeHrCaseMgmt"

CARD_LINKS = (
	("Disciplinary Case", "DocType"),
	("Disciplinary Warning", "DocType"),
)


def add_case_management_card():
	"""Append the Case Management card to Tenure, skipping if it is already there."""
	if not frappe.db.exists("Workspace", WORKSPACE):
		return

	# after_migrate runs once doctypes have synced, but guard anyway: a link pointing at
	# a missing DocType renders a dead card.
	missing = [name for name, link_type in CARD_LINKS
			   if link_type == "DocType" and not frappe.db.exists("DocType", name)]
	if missing:
		frappe.log_error(
			title="upande_hr: Tenure card skipped",
			message=f"Missing DocTypes: {', '.join(missing)}",
		)
		return

	workspace = frappe.get_doc("Workspace", WORKSPACE)

	if any(row.type == "Card Break" and row.label == CARD_LABEL for row in workspace.links):
		return

	workspace.append("links", {
		"type": "Card Break",
		"label": CARD_LABEL,
		"link_count": len(CARD_LINKS),
		# No link_type: it is a Select, so Frappe stores the first option ("DocType")
		# whatever we pass. Harmless - a Card Break carries no target and the renderer
		# keys off type, not link_type - but it is why this row reads "DocType" in the
		# database while the break rows HRMS imports from JSON read null.
		"hidden": 0,
		"onboard": 0,
		"is_query_report": 0,
	})
	for label, link_type in CARD_LINKS:
		workspace.append("links", {
			"type": "Link",
			"label": label,
			"link_type": link_type,
			"link_to": label,
			"link_count": 0,
			"hidden": 0,
			"onboard": 0,
			"is_query_report": 0,
		})

	# The card only renders if a matching block exists in `content`, and card_name has
	# to equal the Card Break label exactly or the card comes out empty.
	content = json.loads(workspace.content or "[]")
	already_there = any(
		block.get("type") == "card" and (block.get("data") or {}).get("card_name") == CARD_LABEL
		for block in content
	)
	if not already_there:
		content.append({
			"id": CONTENT_BLOCK_ID,
			"type": "card",
			"data": {"card_name": CARD_LABEL, "col": CARD_COLUMN_WIDTH},
		})
		workspace.content = json.dumps(content)

	workspace.save(ignore_permissions=True)


# ---------------------------------------------------------------- HR Dashboard shortcut

DASHBOARD_WORKSPACE = "HR"
DASHBOARD_LABEL = "HR Dashboard"
DASHBOARD_URL = "/hr-dashboard"
DASHBOARD_BLOCK_ID = "upandeHrDashboard"
DASHBOARD_SHORTCUT_COLUMN_WIDTH = 3
# Set once the shortcut has been added, so a shortcut HR later removes is not put back.
DASHBOARD_ADDED_FLAG = "upande_hr_hr_dashboard_shortcut_added"


def _flag_set(key):
	"""Read the added-once flag from the table: frappe.db.get_global goes through a
	per-process cache whose invalidation waits for commit."""
	return bool(frappe.db.get_value("DefaultValue", {"parent": "__global", "defkey": key}, "defvalue"))


def add_hr_dashboard_shortcut():
	"""Add a URL shortcut to /hr-dashboard on the HR workspace, once.

	Same shape as add_case_management_card (no Workspace fixture, run from after_install
	and after_migrate), with one difference the brief asks for: HR's own edits win.

	- Already there: any shortcut pointing at /hr-dashboard, whatever its label, so a
	  renamed shortcut counts as present. Nothing is changed.
	- Removed by HR: once added, a flag is set and the shortcut is never re-added. The
	  cost is that a workspace re-import from HRMS's JSON (which replaces the row
	  wholesale) drops it for good too; `frappe.db.set_global(DASHBOARD_ADDED_FLAG, None)`
	  lets the next migrate add it again.
	"""
	if not frappe.db.exists("Workspace", DASHBOARD_WORKSPACE):
		return

	workspace = frappe.get_doc("Workspace", DASHBOARD_WORKSPACE)
	if any(
		row.type == "URL" and (row.url or "").rstrip("/") == DASHBOARD_URL for row in workspace.shortcuts
	):
		frappe.db.set_global(DASHBOARD_ADDED_FLAG, "1")
		return
	if _flag_set(DASHBOARD_ADDED_FLAG):
		return

	workspace.append(
		"shortcuts",
		{"type": "URL", "label": DASHBOARD_LABEL, "url": DASHBOARD_URL, "color": "Grey"},
	)
	# A shortcut only renders if a block in `content` names it; shortcut_name has to equal
	# the shortcut's label.
	content = json.loads(workspace.content or "[]")
	if not any(
		block.get("type") == "shortcut" and (block.get("data") or {}).get("shortcut_name") == DASHBOARD_LABEL
		for block in content
	):
		# First in the shortcut row, or at the top when the workspace has none.
		first_shortcut = next((i for i, b in enumerate(content) if b.get("type") == "shortcut"), 0)
		content.insert(
			first_shortcut,
			{
				"id": DASHBOARD_BLOCK_ID,
				"type": "shortcut",
				"data": {"shortcut_name": DASHBOARD_LABEL, "col": DASHBOARD_SHORTCUT_COLUMN_WIDTH},
			},
		)
		workspace.content = json.dumps(content)

	workspace.save(ignore_permissions=True)
	frappe.db.set_global(DASHBOARD_ADDED_FLAG, "1")


def remove_hr_dashboard_shortcut():
	"""Uninstall: drop the shortcut (the page goes with the app) and the added-once flag."""
	frappe.db.delete("DefaultValue", {"parent": "__global", "defkey": DASHBOARD_ADDED_FLAG})
	frappe.clear_cache()
	if not frappe.db.exists("Workspace", DASHBOARD_WORKSPACE):
		return
	workspace = frappe.get_doc("Workspace", DASHBOARD_WORKSPACE)
	ours = [r for r in workspace.shortcuts if r.type == "URL" and (r.url or "").rstrip("/") == DASHBOARD_URL]
	if not ours:
		return
	labels = {r.label for r in ours}
	workspace.shortcuts = [r for r in workspace.shortcuts if r not in ours]
	content = json.loads(workspace.content or "[]")
	workspace.content = json.dumps(
		[
			b
			for b in content
			if not (b.get("type") == "shortcut" and (b.get("data") or {}).get("shortcut_name") in labels)
		]
	)
	workspace.save(ignore_permissions=True)
