import time
from unittest.mock import patch
from datetime import date

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from upande_hr.api.hr_dashboard import _allowed_companies
from upande_hr.api.hr_dashboard_tenure import (
	MILESTONES,
	_filters,
	_summary,
	_watchlist,
	get_tenure_employee,
	get_tenure_employees,
	get_tenure_filter_options,
	get_tenure_summary,
	get_tenure_watchlist,
)
from upande_hr.api.leaver_engine import exit_info, records_start

HR = "teddy@upande.com"
RESTRICTED = "pkiarie@karenroses.com"
TODAY = getdate("2026-12-10")
FROM, TO = "2025-12-11", "2026-12-10"
NO_FILTERS = _filters(None, None, None, None, None, None)
# Not used by any other test, so timings are not served from a warm cache.
SPEED_FROM, SPEED_TO = "2024-03-05", "2026-07-19"


def summary(from_date=FROM, to_date=TO, **filters):
	return _summary(from_date, to_date, TODAY, {**NO_FILTERS, **filters})


def watchlist(name, today=TODAY, **kw):
	return _watchlist(name, today, 0, 5000, NO_FILTERS)


class IntegrationTestTenureApi(IntegrationTestCase):
	def setUp(self):
		frappe.set_user(HR)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def _employee(self, status="Active"):
		rows = frappe.get_all(
			"Employee",
			filters={"status": status, "date_of_joining": ["<", add_days(TODAY, -400)]},
			pluck="name",
			limit=1,
			ignore_permissions=True,
		)
		if not rows:
			self.skipTest(f"no {status} employee")
		return rows[0]

	def _sql(self, where, params=None):
		return frappe.db.sql(f"select count(*) from `tabEmployee` where {where}", params or {})[0][0]

	# ---- access

	def test_non_hr_denied(self):
		user = frappe.db.sql(
			"""SELECT u.name FROM `tabUser` u WHERE u.enabled = 1 AND u.user_type = 'System User'
			AND u.name NOT IN ('Administrator', 'Guest') AND NOT EXISTS (SELECT 1 FROM `tabHas Role` r
			WHERE r.parent = u.name AND r.role = 'HR Manager') LIMIT 1"""
		)
		if not user:
			self.skipTest("no enabled system user without the HR Manager role")
		frappe.set_user(user[0][0])
		for call in (
			lambda: get_tenure_filter_options(),
			lambda: get_tenure_summary(FROM, TO),
			lambda: get_tenure_employees("active"),
			lambda: get_tenure_employee("X"),
			lambda: get_tenure_watchlist("contracts"),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_restricted_scope(self):
		frappe.set_user(RESTRICTED)
		allowed = _allowed_companies()
		if not allowed:
			self.skipTest("restricted user has no company restriction")
		options = get_tenure_filter_options()
		self.assertTrue(set(options["companies"]) <= set(allowed))
		frappe.set_user("Administrator")
		in_scope = self._sql(
			"status = 'Active' and date_of_joining <= %(t)s and company in %(c)s", {"t": TODAY, "c": allowed}
		)
		frappe.set_user(RESTRICTED)
		self.assertEqual(summary()["cards"]["active"], in_scope)

		ids = []
		for kind in ("active", "leavers"):
			ids += [r["employee"] for r in get_tenure_employees(kind, page_length=500)["rows"]]
		for name in ("anniversaries", "contracts", "retirements", "cleanup"):
			ids += [r["employee"] for r in get_tenure_watchlist(name, page_length=500)["rows"]]
		if ids:
			companies = frappe.get_all(
				"Employee", filters={"name": ["in", list(set(ids))]}, pluck="company", ignore_permissions=True
			)
			self.assertTrue(set(companies) <= set(allowed))

		frappe.set_user("Administrator")
		outside = frappe.get_all(
			"Employee",
			filters={"company": ["not in", allowed]},
			pluck="name",
			limit=1,
			ignore_permissions=True,
		)
		frappe.set_user(RESTRICTED)
		if outside:
			with self.assertRaises(frappe.PermissionError):
				get_tenure_employee(outside[0])

	# ---- cards

	def test_cards_match_sql(self):
		cards = summary()["cards"]
		if not cards["active"]:
			self.skipTest("no active employees")
		p = {"t": TODAY, "f": FROM, "to": TO}
		self.assertEqual(cards["active"], self._sql("status = 'Active' and date_of_joining <= %(t)s", p))
		self.assertEqual(
			cards["under_1y"],
			self._sql(
				"status = 'Active' and date_of_joining <= %(t)s and datediff(%(t)s, date_of_joining) / 365.25 < 1", p
			),
		)
		self.assertEqual(
			cards["over_10y"],
			self._sql(
				"status = 'Active' and date_of_joining <= %(t)s and datediff(%(t)s, date_of_joining) / 365.25 >= 10", p
			),
		)
		self.assertEqual(
			cards["joiners"],
			self._sql(
				"status in ('Active', 'Left', 'Inactive') and date_of_joining between %(f)s and %(to)s", p
			),
		)
		self.assertEqual(cards["exits_recorded"] + cards["exits_estimated"], cards["exits"])

	def test_card_equals_list_totals(self):
		cards = summary()["cards"]
		self.assertEqual(cards["undated_exits"], watchlist("cleanup")["total"])
		self.assertEqual(cards["contracts_due"], watchlist("contracts")["total"])

	def test_filters_narrow_population(self):
		options = get_tenure_filter_options()
		if not options["departments"]:
			self.skipTest("no departments")
		dept = options["departments"][0]
		narrowed = summary(department=dept)["cards"]["active"]
		self.assertEqual(
			narrowed,
			self._sql("status = 'Active' and date_of_joining <= %(t)s and department = %(d)s", {"t": TODAY, "d": dept}),
		)

	# ---- charts

	def test_bands_sum(self):
		data = summary()
		active = data["cards"]["active"]
		self.assertEqual(sum(p["value"] for p in data["charts"]["tenure_bands"]), active)
		self.assertEqual(sum(p["value"] for p in data["charts"]["age_bands"]), active)
		values = [p["value"] for p in data["charts"]["tenure_by_department"]]
		self.assertEqual(values, sorted(values, reverse=True))

	def test_leavers_by_month_dated_only(self):
		data = summary()
		points = [p for p in data["charts"]["leavers_by_month"] if p["value"] is not None]
		self.assertEqual(sum(p["value"] for p in points), data["cards"]["exits"])
		for p in points:
			self.assertEqual(p["recorded"] + p["estimated"], p["value"])
		leavers = frappe.get_all(
			"Employee",
			filters={"status": ["in", ["Left", "Inactive"]]},
			fields=["name", "relieving_date"],
			limit=0,
			ignore_permissions=True,
		)
		info = exit_info(leavers)
		self.assertEqual(
			data["notes"]["before_records_hidden"],
			sum(1 for v in info.values() if v["basis"] == "before_records"),
		)

	def test_period_before_records_start_is_unknown(self):
		rec_start = records_start()
		if rec_start is None or rec_start.year < 2:
			self.skipTest("no records start")
		end = add_days(rec_start, -1)
		data = summary(str(add_days(end, -364)), str(end))
		self.assertEqual(data["period"]["coverage"], "none")
		for key in ("exits", "exits_recorded", "exits_estimated", "turnover_rate"):
			self.assertIsNone(data["cards"][key])
		for p in data["charts"]["leavers_by_month"]:
			self.assertIsNone(p["value"])
			self.assertIsNone(p["recorded"])
			self.assertIsNone(p["estimated"])

	def test_period_straddling_records_start_is_partial(self):
		rec_start = records_start()
		if rec_start is None:
			self.skipTest("no records start")
		data = summary(str(add_days(rec_start, -100)), str(add_days(rec_start, 100)))
		self.assertEqual(data["period"]["coverage"], "partial")
		for key in ("exits", "exits_recorded", "exits_estimated", "turnover_rate"):
			self.assertIsNotNone(data["cards"][key])
		self.assertEqual(summary()["period"]["coverage"], "partial" if getdate(FROM) < rec_start else "full")

	def test_still_with_us_shape(self):
		points = summary()["charts"]["still_with_us"]
		self.assertLessEqual(len(points), 18)
		for p in points:
			self.assertGreater(p["joined"], 0)
			self.assertLessEqual(p["active"], p["joined"])
			self.assertEqual(p["value"], round(100 * p["active"] / p["joined"], 1))

	# ---- watch lists

	def test_anniversaries_milestones(self):
		rows = watchlist("anniversaries")["rows"]
		if not rows:
			self.skipTest("no milestone anniversaries in the next 30 days")
		for r in rows:
			self.assertIn(r["years"], MILESTONES)
			self.assertTrue(TODAY <= getdate(r["date"]) <= add_days(TODAY, 30))

	def test_feb29_anniversary(self):
		name = self._employee()
		frappe.db.savepoint("feb29")
		try:
			frappe.db.set_value("Employee", name, "date_of_joining", "2016-02-29")
			rows = watchlist("anniversaries", today=getdate("2026-02-10"))["rows"]
			mine = [r for r in rows if r["employee"] == name]
			self.assertEqual(len(mine), 1)
			self.assertEqual(str(mine[0]["date"]), "2026-02-28")
			self.assertEqual(mine[0]["years"], 10)
		finally:
			frappe.db.rollback(save_point="feb29")

	def test_retirements_and_contracts(self):
		retire = watchlist("retirements")
		self.assertIn("no_retirement_date", retire)
		for r in retire["rows"]:
			self.assertTrue(TODAY <= getdate(r["date_of_retirement"]) <= getdate("2028-12-10"))
		for r in watchlist("contracts")["rows"]:
			self.assertEqual(r["overdue"], getdate(r["contract_end_date"]) < TODAY)
			self.assertLessEqual(getdate(r["contract_end_date"]), add_days(TODAY, 60))

	def test_unknown_watchlist(self):
		with self.assertRaises(frappe.ValidationError):
			get_tenure_watchlist("nope")

	def test_employees_lists(self):
		active = get_tenure_employees("active", page_length=10)
		self.assertEqual(active["total"], get_tenure_summary(FROM, TO)["cards"]["active"])
		tenures = [r["tenure_years"] for r in active["rows"]]
		self.assertEqual(tenures, sorted(tenures, reverse=True))
		leavers = get_tenure_employees("leavers", page_length=10)
		for r in leavers["rows"]:
			self.assertIn(r["basis"], ("recorded", "estimated", "before_records"))
		if active["rows"]:
			hit = get_tenure_employees("active", search=active["rows"][0]["employee"])
			self.assertIn(active["rows"][0]["employee"], [r["employee"] for r in hit["rows"]])

	def test_drawer(self):
		name = self._employee()
		drawer = get_tenure_employee(name)
		self.assertEqual(drawer["employee"]["employee"], name)
		self.assertIn("work_history", drawer)
		self.assertNotIn("exit_info", drawer)

	def test_drawer_leaver_activity_for_recorded_leaver(self):
		leavers = frappe.get_all(
			"Employee",
			filters={"status": ["in", ["Left", "Inactive"]], "relieving_date": ["is", "set"]},
			pluck="name",
			limit=200,
			ignore_permissions=True,
		)
		with_slip = frappe.db.sql(
			"select employee from `tabSalary Slip` where docstatus = 1 and employee in %s limit 1",
			(tuple(leavers) or ("",),),
		)
		if not with_slip:
			self.skipTest("no recorded leaver with a salary slip")
		drawer = get_tenure_employee(with_slip[0][0])
		self.assertEqual(drawer["exit_info"]["basis"], "recorded")
		self.assertIsNotNone(drawer["exit_info"]["last_salary_slip"])

	# ---- review focus

	def test_future_joiner_excluded_from_snapshot(self):
		name = self._employee()
		before = summary(TO, TO)["cards"]
		frappe.db.savepoint("future")
		try:
			future = add_days(TODAY, 10)
			frappe.db.set_value("Employee", name, "date_of_joining", future)
			data = summary(FROM, str(add_days(TODAY, 30)))
			self.assertEqual(data["cards"]["active"], before["active"] - 1)
			self.assertEqual(sum(p["value"] for p in data["charts"]["tenure_bands"]), data["cards"]["active"])
			self.assertTrue(all(p["value"] >= 0 for p in data["charts"]["tenure_bands"]))
			self.assertNotIn(name, [r["employee"] for r in get_tenure_employees("active", page_length=5000)["rows"]])
			self.assertEqual(
				data["cards"]["joiners"],
				self._sql(
					"status in ('Active', 'Left', 'Inactive') and date_of_joining between %(f)s and %(t)s",
					{"f": FROM, "t": add_days(TODAY, 30)},
				),
			)
			self.assertGreaterEqual(data["cards"]["joiners"], 1)
		finally:
			frappe.db.rollback(save_point="future")

	def test_odd_relieving_dates(self):
		leavers = frappe.get_all(
			"Employee",
			filters={"status": ["in", ["Left", "Inactive"]], "date_of_joining": ["<", add_days(TODAY, -400)]},
			pluck="name",
			limit=2,
			ignore_permissions=True,
		)
		if len(leavers) < 2:
			self.skipTest("fewer than two leavers")
		future_one, early_one = leavers
		base = summary()
		frappe.db.savepoint("odd")
		try:
			doj = frappe.db.get_value("Employee", early_one, "date_of_joining")
			frappe.db.set_value("Employee", future_one, "relieving_date", add_days(TODAY, 90))
			frappe.db.set_value("Employee", early_one, "relieving_date", add_days(doj, -30))
			data = summary()
			self.assertGreaterEqual(data["notes"]["negative_stay_excluded"], 1)
			# Neither odd leaver is an exit in a period ending today.
			self.assertLessEqual(data["cards"]["exits"], base["cards"]["exits"])
			self.assertEqual(
				sum(p["value"] or 0 for p in data["charts"]["leavers_by_month"]), data["cards"]["exits"])
			self.assertEqual(
				sum(p["value"] for p in data["charts"]["stay_before_leaving"]) + data["notes"]["negative_stay_excluded"],
				self._dated_exit_count(),
			)
			for r in get_tenure_employees("leavers", page_length=5000)["rows"]:
				self.assertTrue(r["tenure_years"] is None or r["tenure_years"] >= 0)
		finally:
			frappe.db.rollback(save_point="odd")

	@patch("upande_hr.api.hr_dashboard_tenure.records_start", lambda: date(2000, 1, 1))
	def test_leaver_before_joining_still_counts_as_exit(self):
		# records start is moved back so the odd exit date is inside the covered period
		name = self._employee("Left")
		doj = getdate(frappe.db.get_value("Employee", name, "date_of_joining"))
		odd = add_days(doj, -30)
		day = str(odd)
		frappe.db.savepoint("negexit")
		try:
			before = summary(day, day)
			frappe.db.set_value("Employee", name, "relieving_date", odd)
			after = summary(day, day)
			self.assertEqual(after["cards"]["exits"], before["cards"]["exits"] + 1)
			self.assertEqual(after["cards"]["exits_recorded"], before["cards"]["exits_recorded"] + 1)
			self.assertEqual(sum(p["value"] for p in after["charts"]["leavers_by_month"]), after["cards"]["exits"])
			# Left out of the stay chart only, and reported in its note.
			self.assertEqual(after["notes"]["negative_stay_excluded"], before["notes"]["negative_stay_excluded"] + 1)
			self.assertLessEqual(
				sum(p["value"] for p in after["charts"]["stay_before_leaving"]),
				sum(p["value"] for p in before["charts"]["stay_before_leaving"]),
			)
			# The employee is still in the Leavers list.
			rows = get_tenure_employees("leavers", page_length=5000)["rows"]
			self.assertIn(name, [r["employee"] for r in rows])
		finally:
			frappe.db.rollback(save_point="negexit")

	def _dated_exit_count(self):
		leavers = frappe.get_all(
			"Employee",
			filters={"status": ["in", ["Left", "Inactive"]]},
			fields=["name", "relieving_date"],
			limit=0,
			ignore_permissions=True,
		)
		return sum(1 for v in exit_info(leavers).values() if v["exit_date"] is not None)

	def test_period_validation(self):
		for bad in (("", TO), (FROM, ""), (None, None), ("2026-12-11", "2026-12-10")):
			with self.assertRaises(frappe.ValidationError):
				get_tenure_summary(*bad)

	# ---- speed

	def test_speed(self):
		def timed(label, limit, call):
			t = time.perf_counter()
			call()
			took = time.perf_counter() - t
			self.assertLess(took, limit, f"{label} took {took:.2f}s")

		timed("summary", 2, lambda: get_tenure_summary(SPEED_FROM, SPEED_TO))
		timed("employees", 1, lambda: get_tenure_employees("leavers", start=20, sort="exit_desc"))
		name = self._employee("Left") if frappe.db.exists("Employee", {"status": "Left"}) else self._employee()
		timed("drawer", 1, lambda: get_tenure_employee(name))
		for list_name in ("anniversaries", "contracts", "retirements", "cleanup"):
			timed(list_name, 1, lambda: get_tenure_watchlist(list_name, start=10))
