from io import BytesIO
from unittest.mock import patch

import frappe
from openpyxl import load_workbook
from frappe.tests import IntegrationTestCase
from dateutil.relativedelta import relativedelta
from frappe.utils import getdate

from upande_hr.api.hr_dashboard_employees import (
	EXPORT_HEADER,
	export_employees,
	NOT_ASSIGNED,
	effective_holiday_lists,
	effective_shifts,
	get_employee_filter_options,
	_add_age_and_service,
	_natural_key,
	get_employees,
)
from upande_hr.api import hr_dashboard_testing as T


def _active_shift_assignments():
	today = getdate()
	return frappe.get_all(
		"Shift Assignment",
		filters=[
			["docstatus", "=", 1],
			["status", "=", "Active"],
			["start_date", "<=", today],
		],
		or_filters=[["end_date", "is", "not set"], ["end_date", ">=", today]],
		fields=["employee", "shift_type"],
		order_by="creation desc",
		limit=500,
	)


def _employee_row(name):
	return frappe.db.get_value(
		"Employee", name, ["name", "default_shift", "holiday_list"], as_dict=True
	)


class IntegrationTestEffectiveResolvers(IntegrationTestCase):
	def test_empty_input_returns_empty_dict(self):
		self.assertEqual(effective_shifts([]), {})
		self.assertEqual(effective_holiday_lists([]), {})

	def test_active_assignment_wins_over_default_shift(self):
		rows = _active_shift_assignments()
		if not rows:
			self.skipTest("no active shift assignment in site data")
		# first row per employee is the latest by creation
		latest = {}
		for r in rows:
			latest.setdefault(r.employee, r.shift_type)
		employee, shift_type = next(iter(latest.items()))
		self.assertEqual(
			effective_shifts([_employee_row(employee)])[employee], (shift_type, False)
		)

	def test_no_active_assignment_falls_back_to_default_shift(self):
		active = {r.employee for r in _active_shift_assignments()}
		candidates = frappe.get_all(
			"Employee",
			filters=[["default_shift", "is", "set"]],
			fields=["name", "default_shift", "holiday_list"],
			limit=200,
		)
		row = next((c for c in candidates if c.name not in active), None)
		if not row:
			self.skipTest("no employee with default shift and no active assignment")
		self.assertEqual(effective_shifts([row])[row.name], (row.default_shift, True))

	def test_no_assignment_and_no_default_is_none(self):
		active = {r.employee for r in _active_shift_assignments()}
		candidates = frappe.get_all(
			"Employee",
			filters=[["default_shift", "is", "not set"]],
			fields=["name", "default_shift", "holiday_list"],
			limit=200,
		)
		row = next((c for c in candidates if c.name not in active), None)
		if not row:
			self.skipTest("no employee without default shift or active assignment")
		self.assertEqual(effective_shifts([row])[row.name], (None, False))

	def test_cancelled_holiday_assignment_is_ignored(self):
		row, holiday_list = self._employee_without_assignments_and_a_list()
		self._insert_assignment(row.name, holiday_list, docstatus=2)
		self.assertEqual(effective_holiday_lists([row])[row.name], row.holiday_list)

	def test_current_holiday_assignment_returns_list_name(self):
		today = getdate()
		current_lists = {
			h.name
			for h in frappe.get_all(
				"Holiday List",
				filters=[["from_date", "<=", today]],
				or_filters=[["to_date", "is", "not set"], ["to_date", ">=", today]],
				fields=["name"],
			)
		}
		rows = frappe.get_all(
			"Holiday List Assignment",
			filters=[["applicable_for", "=", "Employee"], ["docstatus", "=", 1]],
			fields=["assigned_to", "holiday_list"],
			order_by="creation desc",
		)
		latest_current = {}
		for r in rows:
			if r.holiday_list in current_lists:
				latest_current.setdefault(r.assigned_to, r.holiday_list)
		for employee, holiday_list in latest_current.items():
			row = _employee_row(employee)
			if row:
				self.assertEqual(
					effective_holiday_lists([row])[employee], holiday_list
				)
				return
		self.skipTest("no employee with a current submitted holiday assignment")

	def test_expired_holiday_list_falls_back(self):
		row, _ = self._employee_without_assignments_and_a_list()
		expired = frappe.get_all(
			"Holiday List",
			filters=[["to_date", "<", getdate()], ["name", "!=", row.holiday_list or ""]],
			pluck="name",
			limit=1,
		)
		if not expired:
			self.skipTest("no expired Holiday List in site data")
		self._insert_assignment(row.name, expired[0], docstatus=1)
		self.assertEqual(effective_holiday_lists([row])[row.name], row.holiday_list)

	def _employee_without_assignments_and_a_list(self):
		"""Employee with no Holiday List Assignment at all, plus a Holiday List covering today."""
		assigned = set(
			frappe.get_all("Holiday List Assignment", pluck="assigned_to")
		)
		candidates = frappe.get_all(
			"Employee", fields=["name", "default_shift", "holiday_list"], limit=500
		)
		row = next((c for c in candidates if c.name not in assigned), None)
		# Must cover today, so only the docstatus filter can exclude it.
		covering = frappe.get_all(
			"Holiday List",
			filters=[
				["from_date", "<=", getdate()],
				["name", "!=", (row.holiday_list if row else None) or ""],
			],
			or_filters=[["to_date", "is", "not set"], ["to_date", ">=", getdate()]],
			pluck="name",
			limit=1,
		)
		holiday_list = covering[0] if covering else None
		if not row or not holiday_list:
			self.skipTest("no suitable Employee/Holiday List in site data")
		return row, holiday_list

	def _insert_assignment(self, employee, holiday_list, docstatus):
		# Raw insert bypasses submit/overlap validation; rolled back in tearDown.
		frappe.db.savepoint("hda_fixture")
		self.addCleanup(frappe.db.rollback, save_point="hda_fixture")
		frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"applicable_for": "Employee",
				"assigned_to": employee,
				"holiday_list": holiday_list,
				"docstatus": docstatus,
			}
		).db_insert()


class IntegrationTestEmployeesEndpoints(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")

	def _first_option(self, key):
		values = get_employee_filter_options()[key]
		if not values:
			self.skipTest(f"no {key} options in site data")
		return values[0]

	def test_non_hr_manager_denied_on_both_endpoints(self):
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": "no-hr-role@example.com",
				"first_name": "No HR Role",
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)
		frappe.set_user(user.name)
		self.assertRaises(frappe.PermissionError, get_employees)
		self.assertRaises(frappe.PermissionError, get_employee_filter_options)
		self.assertRaises(frappe.PermissionError, export_employees)

	def _export(self, **filters):
		frappe.response.clear()
		export_employees(**filters)
		self.assertEqual(frappe.response["type"], "binary")
		sheet = load_workbook(BytesIO(frappe.response["filecontent"])).active
		return sheet, list(sheet.iter_rows(values_only=True))

	def test_export_matches_get_employees(self):
		for filters in ({}, {"status": "Active"}, {"status": "Active", "sort_by": "department", "sort_order": "desc"}):
			sheet, rows = self._export(**filters)
			self.assertEqual(sheet.title, "Employees")
			self.assertEqual(list(rows[0]), EXPORT_HEADER)
			# all matching rows, not just one page
			self.assertEqual(len(rows) - 1, get_employees(**filters)["total"])
		self.assertRegex(frappe.response["filename"], r"^employees-\d{2}-\d{2}-\d{4}\.xlsx$")

	def test_export_respects_search_and_dates_are_text(self):
		first = get_employees(status="Active", page_length=1)["employees"][0]
		_, rows = self._export(status="Active", search=first["name"])
		self.assertEqual(len(rows) - 1, get_employees(status="Active", search=first["name"])["total"])
		row = next(r for r in rows[1:] if r[0] == first["name"])
		joined = getdate(first["date_of_joining"]).strftime("%d-%m-%Y")
		self.assertEqual(row[EXPORT_HEADER.index("Date of Joining")], joined)

	def test_total_and_cards_match_db(self):
		result = get_employees()
		self.assertEqual(result["total"], frappe.db.count("Employee"))
		self.assertEqual(result["cards"]["total"], result["total"])
		self.assertEqual(result["cards"]["male"], frappe.db.count("Employee", {"gender": "Male"}))
		self.assertEqual(result["cards"]["female"], frappe.db.count("Employee", {"gender": "Female"}))
		self.assertEqual(len(result["employees"]), 50)

	def test_status_filter(self):
		result = get_employees(status="Active")
		self.assertEqual(result["total"], frappe.db.count("Employee", {"status": "Active"}))
		self.assertTrue(all(r["status"] == "Active" for r in result["employees"]))

	def test_each_simple_filter_narrows(self):
		for key, param, field in (
			("designations", "designation", "designation"),
			("departments", "department", "department"),
			("employment_types", "employment_type", "employment_type"),
			("farms", "farm", "custom_farm"),
			("units", "unit", "custom_unit"),
			("branches", "branch", "branch"),
		):
			value = self._first_option(key)
			result = get_employees(**{param: value})
			self.assertEqual(result["total"], frappe.db.count("Employee", {field: value}), key)
			self.assertTrue(all(r[field] == value for r in result["employees"]), key)

	def test_search_matches_id_and_name(self):
		emp = get_employees()["employees"][0]
		for term in (emp["name"], emp["employee_name"]):
			names = [r["name"] for r in get_employees(search=term, page_length=500)["employees"]]
			self.assertIn(emp["name"], names)

	def test_search_special_characters_do_not_error(self):
		self.assertIsInstance(get_employees(search="%'_"), dict)
		# "%" must be matched literally, not as a wildcard
		unfiltered = get_employees(status=None)["total"]
		self.assertLess(get_employees(search="%", status=None)["total"], unfiltered)

	def test_negative_start_and_page_length_are_clamped(self):
		result = get_employees(start=-5, page_length=-1)
		self.assertEqual(result["employees"], [])
		first = get_employees(start=-5, page_length=3)
		self.assertEqual([r["name"] for r in first["employees"]], [r["name"] for r in get_employees(start=0, page_length=3)["employees"]])

	def test_shift_filter_agrees_with_column(self):
		shift = self._first_option("shifts")
		result = get_employees(shift=shift, page_length=500)
		self.assertGreater(result["total"], 0)
		self.assertTrue(all(r["shift"] == shift for r in result["employees"]))
		self.assertEqual(result["total"], result["cards"]["total"])

	def test_not_assigned_shift_and_holiday_filters(self):
		all_rows = frappe.get_all("Employee", fields=["name", "default_shift", "holiday_list"], limit=0)
		shifts = effective_shifts(all_rows)
		holidays = effective_holiday_lists(all_rows)

		result = get_employees(shift=NOT_ASSIGNED, page_length=10000)
		self.assertEqual(result["total"], sum(1 for v in shifts.values() if v[0] is None))
		self.assertTrue(all(r["shift"] is None for r in result["employees"]))

		result = get_employees(holiday_list=NOT_ASSIGNED, page_length=10000)
		self.assertEqual(result["total"], sum(1 for v in holidays.values() if v is None))
		self.assertTrue(all(r["holiday_list"] is None for r in result["employees"]))

	def test_start_beyond_total(self):
		total = get_employees()["total"]
		result = get_employees(start=total + 10)
		self.assertEqual(result["employees"], [])
		self.assertEqual(result["total"], total)

	def test_rows_have_all_spec_keys(self):
		expected = {
			"name", "company", "employee_name", "gender", "date_of_birth", "date_of_joining",
			"status", "designation", "department", "employment_type", "custom_category",
			"custom_farm", "custom_unit", "branch", "holiday_list", "shift",
			"shift_is_default", "custom_national_id_no", "custom_kra_pin", "custom_sha_no", "custom_nssf_no",
			"relieving_date", "custom_separation_type",
		}  # fmt: skip
		row = get_employees()["employees"][0]
		self.assertTrue(expected <= set(row), expected - set(row))
		self.assertNotIn("default_shift", row)
		self.assertNotIn("custom_business_unit", row)  # Kaitet-only field, not on Marginpar


class IntegrationTestEmployeesCompanyScoping(IntegrationTestCase):
	def setUp(self):
		T.as_restricted(self)

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_restricted_user_sees_only_their_company(self):
		result = get_employees()
		self.assertEqual(result["total"], frappe.db.count("Employee", {"company": T.restricted_company()}))
		self.assertTrue(all(r["company"] == T.restricted_company() for r in result["employees"]))

	def test_restricted_user_requesting_other_company_gets_nothing(self):
		self.assertEqual(get_employees(company=T.other_company())["total"], 0)

	def test_restricted_user_options_scoped(self):
		options = get_employee_filter_options()
		self.assertEqual(options["companies"], [T.restricted_company()])
		employees = frappe.get_all(
			"Employee",
			filters={"company": T.restricted_company()},
			fields=["name", "branch", "designation", "default_shift", "holiday_list"],
			limit=0,
		)
		used = {
			"branches": {e.branch for e in employees},
			"designations": {e.designation for e in employees},
			"shifts": {v[0] for v in effective_shifts(employees).values()},
		}
		for key, allowed in used.items():
			for value in options[key]:
				self.assertIn(value, allowed, key)


class IntegrationTestEmployeesCompanyDependentOptions(IntegrationTestCase):
	def tearDown(self):
		frappe.set_user("Administrator")

	def test_company_scopes_departments_and_units(self):
		T.as_hr()
		options = get_employee_filter_options(company=T.restricted_company())
		employees = frappe.get_all(
			"Employee", filters={"company": T.restricted_company()}, fields=["department", "custom_farm", "custom_unit"], limit=0
		)
		self.assertEqual(set(options["departments"]), {e.department for e in employees if e.department})
		self.assertEqual(set(options["farms"]), {e.custom_farm for e in employees if e.custom_farm})
		self.assertEqual(set(options["units"]), {e.custom_unit for e in employees if e.custom_unit})
		self.assertGreater(len(options["companies"]), 1)

	def test_company_scopes_all_dependent_lists(self):
		T.as_hr()
		options = get_employee_filter_options(company=T.restricted_company())
		employees = frappe.get_all(
			"Employee",
			filters={"company": T.restricted_company()},
			fields=[
				"name", "department", "custom_farm", "custom_unit", "designation", "branch", "default_shift", "holiday_list",
			],
			limit=0,
		)  # fmt: skip
		for key, field in (
			("departments", "department"),
			("farms", "custom_farm"),
			("units", "custom_unit"),
			("designations", "designation"),
			("branches", "branch"),
		):
			self.assertEqual(set(options[key]), {e[field] for e in employees if e[field]}, key)
		self.assertEqual(
			set(options["shifts"]), {v[0] for v in effective_shifts(employees).values() if v[0]}
		)
		self.assertEqual(
			set(options["holiday_lists"]), {v for v in effective_holiday_lists(employees).values() if v}
		)
		unscoped = get_employee_filter_options()
		self.assertEqual(options["employment_types"], unscoped["employment_types"])
		self.assertEqual(options["companies"], unscoped["companies"])

	def test_restricted_user_other_company_gets_empty_departments_and_units(self):
		T.as_restricted(self)
		options = get_employee_filter_options(company=T.other_company())
		for key in ("departments", "farms", "units", "designations", "branches", "shifts", "holiday_lists"):
			self.assertEqual(options[key], [], key)


SORT_KEYS = {
	"employee_id": "name",
	"full_name": "employee_name",
	"department": "department",
	"employment_type": "employment_type",
	"farm": "custom_farm",
	"unit": "custom_unit",
}


class IntegrationTestEmployeesSorting(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")

	def _rows(self, **kw):
		return get_employees(status=None, page_length=500, **kw)["employees"]

	def test_sort_each_key_both_directions(self):
		for key, field in SORT_KEYS.items():
			for order in ("asc", "desc"):
				rows = self._rows(sort_by=key, sort_order=order)
				values = [r[field] for r in rows]
				filled = [v for v in values if v]
				self.assertEqual(
					filled,
					sorted(filled, key=_natural_key, reverse=(order == "desc")),
					(key, order),
				)
				# empties come after every non-empty value
				self.assertEqual(values, filled + [v for v in values if not v], (key, order))

	def test_natural_key_orders_digit_runs_numerically(self):
		self.assertLess(_natural_key("9"), _natural_key("10"))
		self.assertLess(_natural_key("400408"), _natural_key("1000001"))
		self.assertEqual(_natural_key("abc"), _natural_key("ABC"))

	def test_sort_spans_pages(self):
		first = get_employees(status=None, sort_by="employee_id", sort_order="desc", start=0)
		second = get_employees(status=None, sort_by="employee_id", sort_order="desc", start=50)
		if not second["employees"]:
			self.skipTest("fewer than 51 employees")
		self.assertGreaterEqual(
			_natural_key(first["employees"][0]["name"]), _natural_key(second["employees"][0]["name"])
		)

	def test_unknown_sort_falls_back_to_full_name(self):
		bogus = [r["name"] for r in self._rows(sort_by="bogus")]
		default = [r["name"] for r in self._rows()]
		explicit = [r["name"] for r in self._rows(sort_by="full_name", sort_order="asc")]
		self.assertEqual(bogus, default)
		self.assertEqual(default, explicit)

	def test_age_and_years_of_service(self):
		today = getdate()
		rows = self._rows()
		current = next(
			(
				r
				for r in rows
				if r["date_of_birth"] and r["date_of_joining"] and not r["relieving_date"]
			),
			None,
		)
		if not current:
			self.skipTest("no employee with DOB and joining date and no relieving date")
		self.assertEqual(current["age"], relativedelta(today, getdate(current["date_of_birth"])).years)
		delta = relativedelta(today, getdate(current["date_of_joining"]))
		self.assertEqual(current["years_of_service"], {"years": delta.years, "months": delta.months})

		left = next(
			(
				r
				for r in rows
				if r["date_of_joining"]
				and r["relieving_date"]
				and getdate(r["relieving_date"]) < today
				and getdate(r["relieving_date"]) >= getdate(r["date_of_joining"])
			),
			None,
		)
		if not left:
			self.skipTest("no employee with a past relieving date")
		delta = relativedelta(getdate(left["relieving_date"]), getdate(left["date_of_joining"]))
		self.assertEqual(left["years_of_service"], {"years": delta.years, "months": delta.months})

	def test_missing_dates_give_none(self):
		row = next((r for r in self._rows() if not r["date_of_birth"]), None)
		if row:
			self.assertIsNone(row["age"])


class TestAddAgeAndService(IntegrationTestCase):
	TODAY = "2026-06-15"

	def _compute(self, **row):
		real_getdate = getdate

		def fake(value=None):
			return real_getdate(self.TODAY if value is None else value)

		rows = [row]
		with patch("upande_hr.api.hr_dashboard_employees.getdate", side_effect=fake):
			_add_age_and_service(rows)
		return rows[0]

	def test_age_whole_years(self):
		self.assertEqual(self._compute(date_of_birth="1990-06-16")["age"], 35)
		self.assertEqual(self._compute(date_of_birth="1990-06-15")["age"], 36)

	def test_future_dob_gives_none(self):
		self.assertIsNone(self._compute(date_of_birth="2030-01-01")["age"])

	def test_no_joining_date_gives_none(self):
		self.assertIsNone(self._compute(date_of_joining=None)["years_of_service"])

	def test_relieving_before_joining_gives_none(self):
		row = self._compute(date_of_joining="2020-01-01", relieving_date="2019-01-01")
		self.assertIsNone(row["years_of_service"])

	def test_future_relieving_measured_to_today(self):
		row = self._compute(date_of_joining="2020-01-10", relieving_date="2030-01-01")
		self.assertEqual(row["years_of_service"], {"years": 6, "months": 5})

	def test_past_relieving_measured_to_relieving_date(self):
		row = self._compute(date_of_joining="2020-01-10", relieving_date="2022-03-09")
		self.assertEqual(row["years_of_service"], {"years": 2, "months": 1})
