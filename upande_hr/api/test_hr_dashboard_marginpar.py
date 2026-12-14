"""Marginpar-specific rules of the HR dashboard, on synthetic records (rolled back).

- Branch scoping: an HR Manager with Branch User Permissions sees only those branches'
  employees on every tab, list, drawer and export, and asking for another branch
  returns nothing rather than everything.
- Leave workflow: Draft -> Pending Approval -> Approved / Rejected / Cancelled, no
  verification steps; the farm comes from the employee.
- Test Farm is left out of the Overview unless picked.
- The HR Dashboard shortcut is added once and HR's edits are kept.
"""

import json
from io import BytesIO

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate
from openpyxl import load_workbook

from upande_hr.api import hr_dashboard_testing as T
from upande_hr.api.hr_dashboard import TEST_FARM, _allowed_branches, _employee_conditions
from upande_hr.api import (
	hr_dashboard_attendance as att,
	hr_dashboard_employees as emp,
	hr_dashboard_leave as lv,
	hr_dashboard_leave_balances as lb,
	hr_dashboard_overview as ov,
	hr_dashboard_recruitment as rec,
	hr_dashboard_tenure as ten,
)
from upande_hr.setup import workspace as ws

TODAY = getdate()
FROM, TO = str(add_days(TODAY, -365)), str(TODAY)
OWN, OTHER = "HRD Test Branch Own", "HRD Test Branch Other"


def _names(rows, key="name"):
	return {r[key] for r in rows}


class _Rolled(IntegrationTestCase):
	"""Each test rolls back its own synthetic records, so counts never see another test's."""

	def setUp(self):
		frappe.db.savepoint("hrd_marginpar")
		frappe.set_user("Administrator")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()
		frappe.db.rollback(save_point="hrd_marginpar")


class IntegrationTestBranchScope(_Rolled):
	"""Beth: an HR Manager with Branch = OWN. Two synthetic employees per branch."""

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.own = [T.make_employee(f"HRD Own {i}", branch=OWN) for i in range(2)]
		self.other = [T.make_employee(f"HRD Other {i}", branch=OTHER) for i in range(2)]
		self.no_branch = T.make_employee("HRD No Branch")
		T.branch_user(OWN)
		frappe.set_user(T.BRANCH_USER)


	def assertOnlyOwn(self, names, label):
		names = set(names)
		self.assertTrue(set(self.own) <= names, f"{label}: own branch missing")
		self.assertFalse(names & (set(self.other) | {self.no_branch}), f"{label}: leaked other branches")

	def test_allowed_branches_from_user_permissions(self):
		self.assertEqual(_allowed_branches(), [OWN])
		frappe.set_user(T.hr_manager())
		self.assertIsNone(_allowed_branches())

	def test_employee_conditions_never_match_empty_branch(self):
		# An empty allowed set must match nothing. frappe renders ["branch", "in", []] as
		# ifnull(branch, '') in (''), which would match every employee without a branch.
		rows = frappe.get_list("Employee", filters=_employee_conditions([], None, OTHER), pluck="name", limit=0)
		self.assertEqual(rows, [])

	def test_employees_tab(self):
		rows = emp.get_employees(page_length=500)["employees"]
		self.assertOnlyOwn(_names(rows), "employees")
		self.assertEqual(emp.get_employees(branch=OTHER)["total"], 0)
		self.assertEqual(emp.get_employee_filter_options()["branches"], [OWN])

	def test_employees_export(self):
		emp.export_employees()
		sheet = list(load_workbook(BytesIO(frappe.response["filecontent"])).active.values)
		self.assertOnlyOwn([r[0] for r in sheet[1:]], "employees export")
		frappe.response.clear()
		emp.export_employees(branch=OTHER)
		self.assertEqual(len(list(load_workbook(BytesIO(frappe.response["filecontent"])).active.values)), 1)

	def test_leave_balances_and_export(self):
		visible = lb._scoped_employees()
		self.assertOnlyOwn(_names(visible), "leave balances population")
		self.assertEqual(lb._scoped_employees(branch=OTHER), [])
		self.assertEqual(lb.get_leave_balance_options()["branches"], [OWN])
		with self.assertRaises(frappe.PermissionError):
			lb.get_leave_applications(self.other[0], FROM, TO)
		lb.export_leave_balances(from_date=FROM, to_date=TO, leave_type=None)
		sheet = list(load_workbook(BytesIO(frappe.response["filecontent"])).active.values)
		self.assertFalse({r[0] for r in sheet[1:]} & (set(self.other) | {self.no_branch}))
		self.assertIn("Branch", sheet[0])

	def test_leave_tab(self):
		for employee in self.own + self.other:
			_leave(employee, "Pending Approval", 0, "Open")
		rows = lv.get_leave_applications(**_wide(), page_length=500)["rows"]
		self.assertOnlyOwn(_names(rows, "employee"), "leave applications")
		self.assertEqual(lv.get_leave_applications(**_wide(), branch=OTHER)["total"], 0)
		summary = lv.get_leave_summary(**_wide())
		self.assertEqual(summary["cards"]["pending_approval"], len(self.own))
		self.assertEqual(lv.get_leave_summary(**_wide(), branch=OTHER)["cards"]["total"], 0)
		self.assertEqual(lv.get_leave_filter_options()["branches"], [OWN])
		other_app = frappe.get_all("Leave Application", {"employee": self.other[0]}, pluck="name")[0]
		with self.assertRaises(frappe.PermissionError):
			lv.get_leave_application_detail(other_app)

	def test_attendance_tab(self):
		employees, _rc = att._population(TODAY, None, None, None, None, None, None)
		self.assertOnlyOwn(_names(employees), "attendance population")
		summary = att.get_attendance_summary()
		self.assertEqual(summary["cards"]["active"], len(employees))
		self.assertEqual(att.get_attendance_summary(branch=OTHER)["cards"]["active"], 0)
		self.assertEqual(att.get_attendance_filter_options()["branches"], [OWN])
		for kind in att.EXCEPTION_KINDS:
			rows = att.get_attendance_exceptions(kind, page_length=500)["rows"]
			self.assertFalse(_names(rows, "employee") & set(self.other), kind)
			self.assertEqual(att.get_attendance_exceptions(kind, branch=OTHER)["total"], 0, kind)
		watch = att.get_attendance_watchlists(branch=OTHER)
		self.assertEqual((watch["absentees_total"], watch["requests"], watch["reasons"]), (0, [], []))
		att.get_employee_day(self.own[0])
		with self.assertRaises(frappe.PermissionError):
			att.get_employee_day(self.other[0])

	def test_tenure_tab(self):
		self.assertOnlyOwn(_names(ten._load(ten._filters(*[None] * 6))), "tenure population")
		self.assertEqual(ten._load(ten._filters(*[None] * 6, branch=OTHER)), [])
		cards = ten.get_tenure_summary(FROM, TO)["cards"]
		self.assertEqual(cards["active"], len(self.own))
		self.assertEqual(ten.get_tenure_summary(FROM, TO, branch=OTHER)["cards"]["active"], 0)
		rows = ten.get_tenure_employees("active", page_length=500)["rows"]
		self.assertOnlyOwn(_names(rows, "employee"), "tenure list")
		for name in ten.WATCHLISTS:
			self.assertEqual(ten.get_tenure_watchlist(name, branch=OTHER)["total"], 0, name)
		self.assertEqual(ten.get_tenure_filter_options()["branches"], [OWN])
		ten.get_tenure_employee(self.own[0])
		with self.assertRaises(frappe.PermissionError):
			ten.get_tenure_employee(self.other[0])

	def test_overview(self):
		data = ov.get_overview(FROM, TO)
		self.assertEqual(data["tiles"]["headcount"]["value"], len(self.own))
		self.assertEqual(sum(r["headcount"] for r in data["scorecard"]["rows"]), len(self.own))
		self.assertEqual(ov.get_overview(FROM, TO, branch=OTHER)["tiles"]["headcount"]["value"], 0)
		self.assertEqual(ov.get_overview_filter_options()["branches"], [OWN])

	def test_recruitment_employee_reads(self):
		frappe.set_user("Administrator")
		frappe.db.set_value("Employee", self.other[0], "status", "Left", update_modified=False)
		designation = frappe.db.get_value("Employee", self.other[0], "designation")
		frappe.set_user(T.BRANCH_USER)
		leavers = rec._leavers({designation} if designation else {"__none__"})
		self.assertNotIn(self.other[0], _names(leavers))
		self.assertEqual(rec._hires([self.other[0]]), [])


class IntegrationTestAccessGate(_Rolled):

	def test_hr_user_without_hr_manager_is_refused_everywhere(self):
		frappe.set_user(T.hr_user_only())
		calls = (
			emp.get_employees, emp.get_employee_filter_options, emp.export_employees,
			lb.get_leave_balance_options, lambda: lb.get_leave_balances(), lambda: lb.export_leave_balances(),
			lambda: lb.get_leave_applications("x", FROM, TO),
			lv.get_leave_filter_options, lv.get_leave_summary, lv.get_leave_applications,
			lambda: lv.get_leave_application_detail("x"),
			att.get_attendance_filter_options, att.get_attendance_summary, att.get_attendance_watchlists,
			lambda: att.get_attendance_exceptions("absent"), lambda: att.get_employee_day("x"),
			ten.get_tenure_filter_options, lambda: ten.get_tenure_summary(FROM, TO),
			lambda: ten.get_tenure_employees("active"), lambda: ten.get_tenure_employee("x"),
			lambda: ten.get_tenure_watchlist("contracts"),
			rec.get_recruitment_filter_options, lambda: rec.get_recruitment_summary(FROM, TO),
			lambda: rec.get_recruitment_openings(FROM, TO), lambda: rec.get_opening_detail("x"),
			lambda: rec.get_staffing_plan(FROM, TO), lambda: rec.get_recruitment_watchlist("rehire_pool"),
			ov.get_overview_filter_options, lambda: ov.get_overview(FROM, TO),
		)  # fmt: skip
		for call in calls:
			with self.assertRaises(frappe.PermissionError):
				call()


def _wide():
	return {"from_date": str(add_days(TODAY, -30)), "to_date": str(add_days(TODAY, 30))}


def _leave(employee, workflow_state, docstatus, status, **extra):
	"""A Leave Application row written straight to the table: the dashboard only reads these
	columns, and a real submit would need allocations, approvers and the live workflow."""
	doc = frappe.get_doc(
		{
			"doctype": "Leave Application",
			"employee": employee,
			"employee_name": frappe.db.get_value("Employee", employee, "employee_name"),
			"company": frappe.db.get_value("Employee", employee, "company"),
			"leave_type": frappe.db.get_value("Leave Type", {}, "name") or "Casual Leave",
			"from_date": TODAY,
			"to_date": TODAY,
			"total_leave_days": 1,
			"posting_date": TODAY,
			"status": status,
			"docstatus": docstatus,
			**extra,
		}
	)
	doc.set_new_name()
	doc.db_insert()
	if frappe.get_meta("Leave Application").has_field("workflow_state"):
		frappe.db.set_value("Leave Application", doc.name, "workflow_state", workflow_state, update_modified=False)
	return doc.name


class IntegrationTestLeaveWorkflow(_Rolled):
	def setUp(self):
		super().setUp()
		if not frappe.get_meta("Leave Application").has_field("workflow_state"):
			self.skipTest("Leave Application has no workflow_state (no Leave Application Workflow on this site)")
		frappe.set_user("Administrator")
		self.employee = T.make_employee("HRD Leave", branch=OWN, farm=None)
		frappe.db.set_value("Employee", self.employee, "custom_farm", "HRD Farm", update_modified=False)
		T.as_hr()


	def test_states_and_buckets(self):
		cases = {
			_leave(self.employee, lv.STATE_DRAFT, 0, "Open"): "draft",
			_leave(self.employee, lv.STATE_PENDING_APPROVAL, 0, "Open"): "pending_approval",
			_leave(self.employee, lv.STATE_APPROVED, 1, "Approved"): "approved",
			_leave(self.employee, lv.STATE_REJECTED, 0, "Rejected"): "rejected",
			_leave(self.employee, lv.STATE_CANCELLED, 2, "Cancelled"): "cancelled",
			_leave(self.employee, lv.STATE_DRAFT, 0, "Approved"): "draft",
		}
		rows = {r["name"]: r for r in lv.get_leave_applications(**_wide(), search=self.employee, page_length=50)["rows"]}
		self.assertEqual({name: rows[name]["bucket"] for name in cases}, cases)
		self.assertTrue(all(r["farm"] == "HRD Farm" for r in rows.values()))
		self.assertEqual(lv.BUCKETS, ("approved", "pending_approval", "draft", "rejected", "cancelled"))
		summary = lv.get_leave_summary(**_wide(), search=self.employee)
		self.assertFalse({"pending_verification", "verified"} & set(summary["cards"]))
		self.assertEqual([s["label"] for s in summary["charts"]["funnel"]["steps"]], ["Submitted for approval", "Approved"])
		# Submitted = everything past Draft, cancelled included (it was submitted first).
		self.assertEqual(summary["charts"]["funnel"]["steps"][0]["value"], 4)
		self.assertEqual(sum(a["value"] for a in summary["charts"]["ageing"]), 1)  # pending approval only
		self.assertEqual(lv.get_leave_summary(**_wide(), farm="HRD Farm", search=self.employee)["cards"]["total"], 6)


class IntegrationTestTestFarm(_Rolled):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		# Before the synthetic employees: a site may already have real Test Farm staff, so
		# the assertions below are on the change these three employees make.
		T.branch_user(OWN, TEST_FARM)
		frappe.set_user(T.BRANCH_USER)
		self.before = self._snapshot()
		frappe.set_user("Administrator")
		self.real = T.make_employee("HRD Real", branch=OWN)
		self.by_farm = T.make_employee("HRD Test By Farm", branch=OWN)
		frappe.db.set_value("Employee", self.by_farm, "custom_farm", TEST_FARM, update_modified=False)
		self.by_branch = T.make_employee("HRD Test By Branch", branch=TEST_FARM)
		frappe.set_user(T.BRANCH_USER)

	def _snapshot(self):
		default = ov.get_overview(FROM, TO)
		return {
			"headcount": default["tiles"]["headcount"]["value"],
			"hidden": default["notes"]["test_farm_hidden"],
			"farm_picked": ov.get_overview(FROM, TO, farm=TEST_FARM)["tiles"]["headcount"]["value"],
			"branch_picked": ov.get_overview(FROM, TO, branch=TEST_FARM)["tiles"]["headcount"]["value"],
			"tenure_active": ten.get_tenure_summary(FROM, TO)["cards"]["active"],
		}

	def test_excluded_by_default_and_shown_when_selected(self):
		after = self._snapshot()
		delta = {k: after[k] - self.before[k] for k in after}
		# Only the real-farm employee counts by default; both test employees are hidden.
		self.assertEqual(delta["headcount"], 1)
		self.assertEqual(delta["hidden"], 2)
		# Picking Test Farm as a farm shows the farm one; as a branch, the branch one.
		self.assertEqual(delta["farm_picked"], 1)
		self.assertEqual(delta["branch_picked"], 1)
		# Other tabs list test employees like anyone else.
		self.assertEqual(delta["tenure_active"], 3)
		data = ov.get_overview(FROM, TO)
		self.assertNotIn(TEST_FARM, {r["farm"] for r in data["scorecard"]["rows"]})
		self.assertIn(TEST_FARM, ov.get_overview_filter_options()["farms"])
		self.assertEqual(ov.get_overview(FROM, TO, farm=TEST_FARM)["notes"]["test_farm_hidden"], 0)


class IntegrationTestDashboardShortcut(_Rolled):
	"""Runs against a stand-in workspace: the stock HR workspace may not exist on a site."""

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		# An HRMS workspace: any other public one may belong to an app missing from the bench.
		self.workspace = next(
			(w for w in ("Recruitment", "Tenure", "Leaves") if frappe.db.exists("Workspace", w)),
			frappe.db.get_value("Workspace", {"public": 1}, "name"),
		)
		if not self.workspace:
			self.skipTest("no public workspace")
		self._name = ws.DASHBOARD_WORKSPACE
		ws.DASHBOARD_WORKSPACE = self.workspace
		# In developer mode a standard Workspace's save also exports its JSON into the owning
		# app's source tree, which a rollback does not undo.
		self._developer_mode = frappe.conf.developer_mode
		frappe.conf.developer_mode = 0
		frappe.db.delete("DefaultValue", {"parent": "__global", "defkey": ws.DASHBOARD_ADDED_FLAG})
		frappe.clear_cache()

	def tearDown(self):
		ws.DASHBOARD_WORKSPACE = self._name
		frappe.conf.developer_mode = self._developer_mode
		super().tearDown()

	def _shortcuts(self):
		doc = frappe.get_doc("Workspace", self.workspace)
		blocks = [b for b in json.loads(doc.content or "[]") if b.get("type") == "shortcut"]
		return [r for r in doc.shortcuts if r.url == ws.DASHBOARD_URL], blocks

	def test_added_once_and_idempotent(self):
		ws.add_hr_dashboard_shortcut()
		ws.add_hr_dashboard_shortcut()
		rows, blocks = self._shortcuts()
		self.assertEqual([(r.label, r.type) for r in rows], [(ws.DASHBOARD_LABEL, "URL")])
		self.assertEqual(sum(b["data"]["shortcut_name"] == ws.DASHBOARD_LABEL for b in blocks), 1)

	def test_renamed_shortcut_is_left_alone(self):
		ws.add_hr_dashboard_shortcut()
		doc = frappe.get_doc("Workspace", self.workspace)
		next(r for r in doc.shortcuts if r.url == ws.DASHBOARD_URL).label = "People Dashboard"
		doc.save(ignore_permissions=True)
		frappe.db.delete("DefaultValue", {"parent": "__global", "defkey": ws.DASHBOARD_ADDED_FLAG})
		frappe.clear_cache()
		ws.add_hr_dashboard_shortcut()
		rows, _blocks = self._shortcuts()
		self.assertEqual([r.label for r in rows], ["People Dashboard"])

	def test_removed_shortcut_is_not_put_back(self):
		ws.add_hr_dashboard_shortcut()
		doc = frappe.get_doc("Workspace", self.workspace)
		doc.shortcuts = [r for r in doc.shortcuts if r.url != ws.DASHBOARD_URL]
		doc.save(ignore_permissions=True)
		ws.add_hr_dashboard_shortcut()
		self.assertEqual(self._shortcuts()[0], [])

	def test_uninstall_removes_shortcut_and_flag(self):
		ws.add_hr_dashboard_shortcut()
		ws.remove_hr_dashboard_shortcut()
		rows, blocks = self._shortcuts()
		self.assertEqual(rows, [])
		self.assertFalse(any(b["data"]["shortcut_name"] == ws.DASHBOARD_LABEL for b in blocks))
		self.assertFalse(ws._flag_set(ws.DASHBOARD_ADDED_FLAG))


class IntegrationTestDashboardDesktopIcon(_Rolled):
	def setUp(self):
		super().setUp()
		from upande_hr.setup import desktop_icon as di

		self.di = di
		if not di._hr_group():
			self.skipTest("no HR group Desktop Icon on this site")
		# Start from a site without our tile, whatever this one has.
		self._developer_mode = frappe.conf.developer_mode
		frappe.conf.developer_mode = 0
		di.remove_hr_dashboard_desktop_icon()

	def tearDown(self):
		frappe.conf.developer_mode = self._developer_mode
		super().tearDown()

	def _icons(self):
		return frappe.get_all(
			"Desktop Icon",
			filters={"link_to": self.di.SIDEBAR_TITLE},
			fields=["name", "label", "icon_type", "link_type", "parent_icon", "standard", "app"],
		)

	def test_added_once_like_hrms_tiles(self):
		self.di.add_hr_dashboard_desktop_icon()
		self.di.add_hr_dashboard_desktop_icon()
		icons = self._icons()
		self.assertEqual(len(icons), 1)
		icon = icons[0]
		sibling = frappe.db.get_value("Desktop Icon", self.di.SIBLING_ICON, ["icon_type", "link_type", "parent_icon"], as_dict=True)
		self.assertEqual((icon.icon_type, icon.link_type, icon.parent_icon), (sibling.icon_type, sibling.link_type, sibling.parent_icon))
		self.assertEqual((icon.standard, icon.app), (1, None))
		self.assertEqual(frappe.get_all("Has Role", {"parent": icon.name, "parenttype": "Desktop Icon"}, pluck="role"), ["HR Manager"])
		items = frappe.get_doc("Workspace Sidebar", self.di.SIDEBAR_TITLE).items
		self.assertEqual([(i.link_type, i.url) for i in items], [("URL", "/hr-dashboard")])

	def test_visible_to_hr_manager_only(self):
		from frappe.boot import get_sidebar_items
		from frappe.desk.doctype.desktop_icon.desktop_icon import get_desktop_icons

		self.di.add_hr_dashboard_desktop_icon()

		def labels(user):
			frappe.set_user(user)
			self.di._clear_cache()
			boot = frappe._dict(workspace_sidebar_item=get_sidebar_items(None))
			return {i.label for i in get_desktop_icons(user, bootinfo=boot)}

		self.assertIn(self.di.ICON_LABEL, labels(T.hr_manager()))
		self.assertNotIn(self.di.ICON_LABEL, labels(T.hr_user_only()))

	def test_renamed_or_removed_tile_is_left_alone(self):
		from frappe.model.rename_doc import rename_doc

		self.di.add_hr_dashboard_desktop_icon()
		rename_doc("Desktop Icon", self.di.ICON_LABEL, "People Dashboard", force=True, ignore_permissions=True, show_alert=False)
		frappe.defaults.clear_default(self.di.ICON_ADDED_FLAG, parent="__global")
		self.di.add_hr_dashboard_desktop_icon()
		self.assertEqual([i.name for i in self._icons()], ["People Dashboard"])
		frappe.delete_doc("Desktop Icon", "People Dashboard", ignore_permissions=True, force=True)
		self.di.add_hr_dashboard_desktop_icon()
		self.assertEqual(self._icons(), [])

	def test_logo_set_on_create_and_backfilled_but_hr_choice_kept(self):
		self.di.add_hr_dashboard_desktop_icon()
		name = self.di._our_icons()[0]
		self.assertEqual(frappe.db.get_value("Desktop Icon", name, "logo_url"), self.di.ICON_LOGO_URL)
		# An existing tile from before the image shipped gets it on the next migrate.
		frappe.db.set_value("Desktop Icon", name, "logo_url", None)
		self.di.add_hr_dashboard_desktop_icon()
		self.assertEqual(frappe.db.get_value("Desktop Icon", name, "logo_url"), self.di.ICON_LOGO_URL)
		# A logo HR chose stays.
		frappe.db.set_value("Desktop Icon", name, "logo_url", "/files/our-own.png")
		self.di.add_hr_dashboard_desktop_icon()
		self.assertEqual(frappe.db.get_value("Desktop Icon", name, "logo_url"), "/files/our-own.png")
		frappe.db.set_value("Desktop Icon", name, {"logo_url": None, "icon_image": "/files/uploaded.png"})
		self.di.add_hr_dashboard_desktop_icon()
		self.assertIsNone(frappe.db.get_value("Desktop Icon", name, "logo_url"))

	def test_uninstall_removes_tile_sidebar_and_flag(self):
		self.di.add_hr_dashboard_desktop_icon()
		self.di.remove_hr_dashboard_desktop_icon()
		self.assertEqual(self._icons(), [])
		self.assertFalse(frappe.db.exists("Workspace Sidebar", self.di.SIDEBAR_TITLE))
		self.assertFalse(ws._flag_set(self.di.ICON_ADDED_FLAG))
