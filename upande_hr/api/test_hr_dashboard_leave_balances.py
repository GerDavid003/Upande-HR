import io

import frappe
import openpyxl
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate

from upande_hr.api.hr_dashboard_leave_balances import (
	EXPORT_HEADER,
	export_leave_balances,
	get_leave_applications,
	get_leave_balance_options,
	get_leave_balances,
)
from upande_hr.api.leave_balance_engine import compute_balances
from upande_hr.api import hr_dashboard_testing as T

HR = T.HR
RESTRICTED = T.RESTRICTED
FIGURE_KEYS = ("opening_balance", "leaves_allocated", "leaves_taken", "leaves_expired", "closing_balance")


def _all_rows(**kwargs):
	"""Every row across pages, in the same shape as one get_leave_balances result."""
	rows, start = [], 0
	while True:
		page = get_leave_balances(start=start, page_length=500, **kwargs)
		rows += page["rows"]
		start += 500
		if start >= page["total"]:
			return {"rows": rows, "total": page["total"]}


class IntegrationTestLeaveBalancesApi(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def test_non_hr_manager_denied_everywhere(self):
		frappe.set_user("Guest")
		for call in (
			lambda: get_leave_balance_options(),
			lambda: get_leave_balances(),
			lambda: get_leave_applications("X", "2026-01-01", "2026-06-01"),
			lambda: export_leave_balances(),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_defaults(self):
		options = get_leave_balance_options()
		expected = get_leave_balances(
			from_date=options["default_from_date"],
			to_date=str(getdate()),
			leave_type="Annual Leave",
		)
		self.assertEqual(get_leave_balances(), expected)
		self.assertEqual(options["default_to_date"], str(getdate()))
		self.assertEqual(options["default_from_date"], str(T.leave_period_start()))

	def test_rows_match_engine(self):
		result = get_leave_balances()
		self.assertTrue(result["rows"])
		from_date = get_leave_balance_options()["default_from_date"]
		pairs = {(r["employee"], r["leave_type"]) for r in result["rows"]}
		balances = compute_balances(pairs, from_date, getdate())
		for row in result["rows"]:
			for key in FIGURE_KEYS:
				self.assertEqual(row[key], balances[(row["employee"], row["leave_type"])][key])

	def test_filters_narrow(self):
		base = get_leave_balances(leave_type="")
		self.assertTrue(base["rows"])
		sample = base["rows"][0]
		cases = {
			"company": sample["company"],
			"unit": sample["custom_farm"],
			"department": sample["department"],
			"search": sample["employee_name"],
		}
		fieldmap = {"company": "company", "unit": "custom_farm", "department": "department"}
		for key, value in cases.items():
			if not value:
				continue
			result = _all_rows(leave_type="", **{key: value})
			self.assertGreater(result["total"], 0)
			self.assertLessEqual(result["total"], base["total"])
			for row in result["rows"]:
				if key == "search":
					self.assertTrue(
						value.lower() in row["employee_name"].lower() or value.lower() in row["employee"].lower()
					)
				else:
					self.assertEqual(row[fieldmap[key]], value)
		narrowed = get_leave_balances(leave_type="", search=sample["employee_name"])
		self.assertLess(narrowed["total"], base["total"])

	def test_search_escapes_wildcards(self):
		self.assertEqual(get_leave_balances(leave_type="", search="%")["total"], 0)

	def test_all_types_when_leave_type_blank(self):
		rows = _all_rows(leave_type="")["rows"]
		types = {r["leave_type"] for r in rows}
		self.assertGreater(len(types), 1)
		lwp = set(frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name"))
		self.assertFalse(types & lwp)

	def test_negative_only(self):
		rows = _all_rows(leave_type="", negative_only=1)["rows"]
		if not rows:
			self.skipTest("no negative balances on site")
		for row in rows:
			self.assertLess(row["closing_balance"], 0)
			self.assertTrue(row["is_negative"])
		all_negative = [r for r in _all_rows(leave_type="", negative_only=0)["rows"] if r["closing_balance"] < 0]
		self.assertEqual(len(all_negative), len(rows))
		self.assertTrue(all(r["is_negative"] for r in all_negative))

	def test_zero_rows_hidden(self):
		for row in _all_rows(leave_type="")["rows"]:
			self.assertTrue(any(row[k] for k in FIGURE_KEYS))

	def test_from_after_to_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			get_leave_balances(from_date="2026-06-30", to_date="2026-06-01")

	def test_sort_order(self):
		rows = _all_rows(leave_type="")["rows"]
		keys = [((r["employee_name"] or "").casefold(), r["employee"], r["leave_type"]) for r in rows]
		self.assertEqual(keys, sorted(keys))

	def test_paging_clamped(self):
		total = get_leave_balances()["total"]
		result = get_leave_balances(start=-5, page_length=10)
		self.assertEqual(len(result["rows"]), min(10, total))
		self.assertEqual(result["total"], total)
		self.assertEqual(get_leave_balances(page_length=0)["rows"], [])

	def test_drilldown_days_in_range_sum_to_taken(self):
		from_date, to_date = str(T.leave_period_start()), str(getdate())
		for row in _all_rows(leave_type="")["rows"]:
			if row["leaves_taken"] <= 0:
				continue
			if frappe.db.exists(
				"Leave Ledger Entry",
				{"employee": row["employee"], "leave_type": row["leave_type"], "transaction_type": "Leave Encashment", "docstatus": 1},
			):
				continue
			apps = get_leave_applications(row["employee"], from_date, to_date)["applications"]
			total = sum(a["days_in_range"] for a in apps if a["leave_type"] == row["leave_type"])
			self.assertAlmostEqual(total, row["leaves_taken"], delta=0.01)
			return
		self.skipTest("no row with leaves taken and no encashment")

	def test_drilldown_shape(self):
		row = next((r for r in _all_rows(leave_type="")["rows"] if r["leaves_taken"] > 0), None)
		if not row:
			self.skipTest("no leaves taken")
		result = get_leave_applications(row["employee"], str(T.leave_period_start()), str(getdate()))
		self.assertEqual(result["employee"], row["employee"])
		self.assertEqual(result["employee_name"], row["employee_name"])
		starts = [a["from_date"] for a in result["applications"]]
		self.assertEqual(starts, sorted(starts))
		self.assertEqual(
			set(result["applications"][0]),
			{"name", "leave_type", "from_date", "to_date", "total_leave_days", "days_in_range"},
		)

	def test_export_matches_rows(self):
		total = get_leave_balances(leave_type="")["total"]
		export_leave_balances(leave_type="")
		sheet = _sheet()
		self.assertEqual(list(sheet[0]), EXPORT_HEADER)
		self.assertEqual(len(sheet) - 1, total)
		self.assertEqual(frappe.response["type"], "binary")
		self.assertRegex(frappe.response["filename"], r"^leave-balances-\d{4}-\d{2}-\d{2}-to-\d{4}-\d{2}-\d{2}\.xlsx$")

	def test_options_follow_company(self):
		options = get_leave_balance_options(company=T.restricted_company())
		employees = frappe.get_all(
			"Employee", filters={"company": T.restricted_company(), "status": "Active"}, fields=["custom_farm", "department"]
		)
		self.assertTrue(set(options["units"]) <= {e.custom_farm for e in employees})
		self.assertTrue(set(options["departments"]) <= {e.department for e in employees})
		self.assertNotIn("is_lwp", options)
		lwp = set(frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name"))
		self.assertFalse(set(options["leave_types"]) & lwp)


def _sheet():
	workbook = openpyxl.load_workbook(io.BytesIO(frappe.response["filecontent"]))
	return [tuple(c for c in row) for row in workbook.active.iter_rows(values_only=True)]


class IntegrationTestLeaveBalancesScoping(IntegrationTestCase):
	def setUp(self):
		T.as_restricted(self)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def test_restricted_user_scoping(self):
		rows = _all_rows(leave_type="")["rows"]
		self.assertEqual(get_leave_balance_options()["companies"], [T.restricted_company()])
		if not rows:
			self.skipTest(f"no leave ledger entries in {T.restricted_company()}")
		self.assertEqual({r["company"] for r in rows}, {T.restricted_company()})

		frappe.set_user("Administrator")
		outsider = frappe.get_all("Employee", filters={"company": T.other_company(), "status": "Active"}, limit=1, pluck="name")
		T.as_restricted(self)
		self.assertTrue(outsider)
		with self.assertRaises(frappe.PermissionError):
			get_leave_applications(outsider[0], "2026-01-01", "2026-06-01")

		export_leave_balances(leave_type="")
		sheet = _sheet()
		self.assertEqual(len(sheet) - 1, len(rows))
		self.assertEqual({r[2] for r in sheet[1:]}, {T.restricted_company()})
