import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

import time

from upande_hr.api.hr_dashboard_overview import (
	ATTENDANCE_SQL,
	_context,
	_workforce,
	get_overview,
	get_overview_filter_options,
)
from upande_hr.api.hr_dashboard_recruitment import _filters as _recruitment_filters
from upande_hr.api.hr_dashboard_recruitment import _summary as _recruitment_summary
from unittest import mock

from upande_hr.api import hr_dashboard_tenure
from upande_hr.api.hr_dashboard_overview import _is_test_employee
from upande_hr.api.hr_dashboard_tenure import _months
from upande_hr.api.hr_dashboard_tenure import get_tenure_summary as _tenure_summary


def get_tenure_summary(*args, **kwargs):
	"""The Tenure summary over the Overview's population: the Overview leaves Test Farm out
	by default and Tenure does not, so the comparison drops those employees on both sides."""
	load = hr_dashboard_tenure._load
	with mock.patch.object(
		hr_dashboard_tenure, "_load", lambda *a, **k: [e for e in load(*a, **k) if not _is_test_employee(e)]
	):
		return _tenure_summary(*args, **kwargs)
from upande_hr.api.leaver_engine import headcount_at
from upande_hr.api import hr_dashboard_testing as T
from upande_hr.api.hr_dashboard import TEST_FARM

HR = T.HR
RESTRICTED = T.RESTRICTED
TODAY = getdate()
FROM, TO = str(add_days(TODAY, -364)), str(TODAY)


def workforce(from_date=FROM, to_date=TO, company=None, farm=None, today=TODAY, state_only=False):
	return _workforce(_context(from_date, to_date, company, farm, today, state_only))


class IntegrationTestOverviewWorkforce(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def _nonempty(self, **kw):
		wf = workforce(**kw)
		if not wf["tiles"]["headcount"]["value"]:
			self.skipTest("no active employees in scope")
		return wf

	def test_headcount_matches_tenure(self):
		for company in (None, T.restricted_company()):
			wf = workforce(company=company)
			cards = get_tenure_summary(FROM, TO, company=company)["cards"]
			self.assertEqual(wf["tiles"]["headcount"]["value"], cards["active"])

	def test_gender_tiles_match_direct_count(self):
		for company in (None, T.restricted_company()):
			wf = self._nonempty(company=company)
			tiles = wf["tiles"]
			cond, args = ("", {"t": TODAY}) if not company else (" AND company = %(c)s", {"t": TODAY, "c": company})
			for key, gender in (("pct_female", "Female"), ("pct_male", "Male")):
				expected = frappe.db.sql(
					"SELECT COUNT(*) FROM `tabEmployee` WHERE status = 'Active' AND date_of_joining <= %(t)s AND gender = %(g)s"
					" AND IFNULL(custom_farm, '') != %(tf)s AND IFNULL(branch, '') != %(tf)s" + cond,
					{**args, "g": gender, "tf": TEST_FARM},
				)[0][0]
				self.assertEqual(tiles[key]["count"], expected, key)
				self.assertEqual(tiles[key]["value"], round(expected * 100 / tiles["headcount"]["value"], 1), key)
			self.assertLessEqual(tiles["pct_female"]["value"] + tiles["pct_male"]["value"], 100.1)
			for row in wf["scorecard_rows"].values():
				self.assertIn("pct_male", row)

	def test_exits_turnover_match_tenure(self):
		for company in (None, T.restricted_company()):
			tiles = workforce(company=company)["tiles"]
			cards = get_tenure_summary(FROM, TO, company=company)["cards"]
			self.assertEqual(tiles["exits"]["value"], cards["exits"])
			self.assertEqual(tiles["exits"]["recorded"], cards["exits_recorded"])
			self.assertEqual(tiles["exits"]["estimated"], cards["exits_estimated"])
			self.assertEqual(tiles["turnover"]["value"], cards["turnover_rate"])
			self.assertEqual(tiles["joiners"]["value"], cards["joiners"])
			self.assertEqual(tiles["median_tenure"]["value"], cards["median_tenure"])

	def test_farm_rows_sum_to_tiles(self):
		wf = self._nonempty()
		rows = wf["scorecard_rows"].values()
		for key, tile in (("headcount", "headcount"), ("joiners", "joiners"), ("exits", "exits")):
			self.assertEqual(sum(r[key] for r in rows), wf["tiles"][tile]["value"], key)

	def test_gender_segments_sum(self):
		wf = self._nonempty()
		for name, groups in wf["distribution"].items():
			for group in groups:
				self.assertEqual(sum(s["value"] for s in group["segments"]), group["total"], (name, group["label"]))
		self.assertEqual(sum(g["total"] for g in wf["distribution"]["farm"]), wf["tiles"]["headcount"]["value"])

	def test_designation_top15_other(self):
		wf = self._nonempty()
		rows = wf["distribution"]["designation"]
		self.assertLessEqual(len(rows), 16)
		if len(rows) == 16:
			self.assertTrue(rows[-1]["label"].startswith("Other ("))
		self.assertEqual(sum(r["total"] for r in rows), wf["tiles"]["headcount"]["value"])
		totals = [r["total"] for r in rows[:15]]
		self.assertEqual(totals, sorted(totals, reverse=True))

	def test_bridge_reconciles(self):
		ctx = _context(FROM, TO, None, None, TODAY)
		bridge = _workforce(ctx)["bridge"]
		self.assertEqual(bridge["start"] + bridge["joiners"] - bridge["exits"] + bridge["adjustment"], bridge["end"])
		self.assertEqual(bridge["start"], headcount_at(add_days(ctx["from"], -1), ctx["active_all"], ctx["leavers"], ctx["info"], ctx["start"]))
		previous = _workforce(ctx)["tiles"]["headcount"]["previous"]
		if add_days(ctx["from"], -1) >= ctx["start"]:
			self.assertEqual(previous, bridge["start"])
		else:
			self.assertIsNone(previous)
		self.assertEqual(
			bridge["end"],
			headcount_at(ctx["to"], ctx["active_all"], ctx["leavers"], ctx["info"], ctx["start"]),
		)

	def test_flow_by_month(self):
		wf = workforce()
		self.assertEqual(len(wf["flow_by_month"]), len(list(_months(getdate(FROM), getdate(TO)))))
		self.assertEqual(sum(m["joiners"] for m in wf["flow_by_month"]), wf["tiles"]["joiners"]["value"])
		self.assertEqual(sum(m["exits"] or 0 for m in wf["flow_by_month"]), wf["tiles"]["exits"]["value"])

	def test_previous_period_same_length(self):
		ctx = _context("2026-03-01", "2026-05-31", None, None, TODAY)
		self.assertEqual(ctx["prev_from"], getdate("2025-11-29"))
		self.assertEqual(ctx["prev_to"], getdate("2026-02-28"))

	def test_future_to_capped(self):
		self.assertEqual(workforce(to_date=str(add_days(TODAY, 20)))["tiles"], workforce()["tiles"])

	def test_farm_filter_narrows(self):
		wf = self._nonempty()
		farms = [r for r in wf["scorecard_rows"].values() if r["farm"] != "(No farm)"]
		if not farms:
			self.skipTest("no farms")
		largest = max(farms, key=lambda r: r["headcount"])
		narrowed = workforce(farm=largest["farm"])
		self.assertEqual(narrowed["tiles"]["headcount"]["value"], largest["headcount"])
		self.assertEqual(list(narrowed["scorecard_rows"]), [largest["farm"]])

	def test_state_only_skips_period(self):
		wf = workforce(from_date=None, to_date=None, state_only=True)
		ctx = _context(None, None, None, None, TODAY, state_only=True)
		self.assertIsNone(ctx["from"])
		self.assertIsNone(ctx["prev_from"])
		for tile in ("joiners", "exits", "turnover"):
			self.assertIsNone(wf["tiles"][tile])
		self.assertIsNone(wf["bridge"])
		self.assertIsNone(wf["flow_by_month"])
		self.assertEqual(wf["tiles"]["headcount"]["value"], workforce()["tiles"]["headcount"]["value"])
		for row in wf["scorecard_rows"].values():
			self.assertIsNone(row["joiners"])
			self.assertIsNone(row["exits"])
			self.assertIsNone(row["turnover"])

	def test_invalid_period_raises(self):
		with self.assertRaises(frappe.ValidationError):
			_context("2026-05-01", "2026-04-01", None, None, TODAY)

	def test_synthetic_other_designations_and_no_farm(self):
		def emp(i, designation, farm, gender="Female"):
			return {
				"name": f"E{i}", "status": "Active", "gender": gender, "custom_farm": farm,
				"department": None, "designation": designation, "date_of_joining": "2020-01-01",
			}

		people = [emp(i, f"D{i:02d}", "F1" if i % 2 else None, "Male" if i % 3 else None) for i in range(20)]
		ctx = {
			"today": TODAY, "from": getdate(FROM), "to": TODAY, "prev_from": add_days(getdate(FROM), -365),
			"prev_to": add_days(getdate(FROM), -1), "state_only": False, "everyone": people,
			"snapshot": people, "active_all": people, "leavers": [], "info": {}, "start": None, "coverage": "full",
		}
		wf = _workforce(ctx)
		rows = wf["distribution"]["designation"]
		self.assertEqual(len(rows), 16)
		self.assertEqual(rows[-1]["label"], "Other (5 designations)")
		self.assertEqual(rows[-1]["total"], 5)
		self.assertEqual(sum(r["total"] for r in rows), 20)
		for r in rows:
			self.assertEqual(sum(s["value"] for s in r["segments"]), r["total"])
		self.assertEqual(sorted(wf["scorecard_rows"]), ["(No farm)", "F1"])
		self.assertEqual(wf["scorecard_rows"]["(No farm)"]["headcount"], 10)


def overview(**kw):
	T.as_hr()
	args = {"from_date": FROM, "to_date": TO}
	args.update(kw)
	return get_overview(**args)


def available_mb():
	with open("/proc/meminfo") as f:
		for line in f:
			if line.startswith("MemAvailable:"):
				return int(line.split()[1]) // 1024
	return 0


class IntegrationTestOverviewEndpoints(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def _nonempty(self, **kw):
		data = overview(**kw)
		if not data["tiles"]["headcount"]["value"]:
			self.skipTest("no active employees in scope")
		return data

	def test_requires_hr_manager(self):
		user = frappe.db.sql(
			"""SELECT u.name FROM `tabUser` u WHERE u.enabled = 1 AND u.user_type = 'System User'
			AND u.name NOT IN ('Administrator', 'Guest') AND NOT EXISTS (SELECT 1 FROM `tabHas Role` r
			WHERE r.parent = u.name AND r.role = 'HR Manager') LIMIT 1"""
		)
		if not user:
			self.skipTest("no enabled system user without the HR Manager role")
		frappe.set_user(user[0][0])
		for call in (lambda: get_overview(FROM, TO), get_overview_filter_options):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_restricted_user_scope(self):
		T.as_restricted(self)
		company = T.restricted_company()
		# Overview leaves Test Farm out by default (TEST_FARM), so the count does too.
		own = frappe.db.sql(
			"""SELECT COUNT(*) FROM `tabEmployee` WHERE status = 'Active' AND date_of_joining <= %s
			AND company = %s AND IFNULL(custom_farm, '') != %s AND IFNULL(branch, '') != %s""",
			(TODAY, company, TEST_FARM, TEST_FARM),
		)[0][0]
		data = get_overview(FROM, TO)
		farms = {r["farm"] for r in data["scorecard"]["rows"]}
		other_farms = {
			r[0] for r in frappe.db.sql(
				"SELECT DISTINCT custom_farm FROM `tabEmployee` WHERE company != %s AND custom_farm IS NOT NULL", company
			)
		} - {
			r[0] for r in frappe.db.sql(
				"SELECT DISTINCT custom_farm FROM `tabEmployee` WHERE company = %s AND custom_farm IS NOT NULL", company
			)
		}
		self.assertFalse(farms & other_farms)
		self.assertEqual(data["tiles"]["headcount"]["value"], own)
		self.assertTrue(set(get_overview_filter_options()["companies"]) <= {T.restricted_company()})

	def test_total_equals_tiles(self):
		data = self._nonempty()
		total, tiles = data["scorecard"]["total"], data["tiles"]
		for col in ("headcount", "pct_female", "pct_male", "attendance_rate", "on_leave_today", "joiners", "exits", "turnover", "median_tenure", "open_vacancies"):
			self.assertEqual(total[col], tiles[col]["value"], col)
		self.assertEqual(total["farm"], "Total")
		summary = _recruitment_summary(FROM, TO, TODAY, _recruitment_filters(None))
		self.assertEqual(total["open_vacancies"], summary["cards"]["vacancies"])
		self.assertEqual(data["charts"]["funnel"], summary["charts"]["funnel"])

	def test_scorecard_sorted_and_farm_sums(self):
		data = self._nonempty()
		rows = data["scorecard"]["rows"]
		counts = [r["headcount"] for r in rows]
		self.assertEqual(counts, sorted(counts, reverse=True))
		for col in ("headcount", "joiners", "exits", "on_leave_today"):
			self.assertEqual(sum(r[col] for r in rows), data["tiles"][col]["value"], col)

	def test_on_leave_farm_sum(self):
		data = self._nonempty()
		self.assertEqual(
			sum(r["on_leave_today"] for r in data["scorecard"]["rows"]), data["tiles"]["on_leave_today"]["value"]
		)
		expected = frappe.db.sql(
			"""SELECT COUNT(DISTINCT la.employee) FROM `tabLeave Application` la
			JOIN `tabEmployee` e ON e.name = la.employee AND e.status = 'Active' AND e.date_of_joining <= %(t)s
			WHERE la.docstatus = 1 AND la.status = 'Approved' AND la.from_date <= %(t)s AND la.to_date >= %(t)s""",
			{"t": TODAY},
		)[0][0]
		self.assertEqual(data["tiles"]["on_leave_today"]["value"], expected)

	def test_attendance_rate_definition(self):
		data = self._nonempty()
		to = getdate(TO)
		window = (add_days(to, -29), to)
		rows = frappe.db.sql(
			"""SELECT a.status, COUNT(*) FROM `tabAttendance` a
			JOIN `tabEmployee` e ON e.name = a.employee AND e.status = 'Active' AND e.date_of_joining <= %s
				AND IFNULL(e.custom_farm, '') != %s AND IFNULL(e.branch, '') != %s
			WHERE a.docstatus = 1 AND a.attendance_date BETWEEN %s AND %s GROUP BY a.status""",
			(TODAY, TEST_FARM, TEST_FARM, *window),
		)
		counts = dict(rows)
		present = sum(counts.get(s, 0) for s in ("Present", "Work From Home", "Half Day"))
		marked = present + counts.get("Absent", 0)
		expected = round(100 * present / marked, 1) if marked else None
		self.assertEqual(data["tiles"]["attendance_rate"]["value"], expected)
		self.assertEqual(data["period"]["att_from"], str(window[0]))
		self.assertEqual(data["period"]["att_prev_to"], str(add_days(window[0], -1)))
		by_farm = data["charts"]["attendance_by_farm"]
		rates = [c["value"] for c in by_farm]
		known = [r for r in rates if r is not None]
		self.assertEqual(known, sorted(known))
		self.assertEqual(rates[len(known):], [None] * (len(rates) - len(known)))
		self.assertEqual(sum(c["marked"] for c in by_farm), marked)

	def test_leave_days_per_employee(self):
		data = self._nonempty()
		for c in data["charts"]["leave_by_farm"]:
			self.assertEqual(c["value"], round(c["days"] / c["headcount"], 1), c["label"])
		self.assertEqual(
			sum(c["headcount"] for c in data["charts"]["leave_by_farm"]), data["tiles"]["headcount"]["value"]
		)

	def test_vacancy_attribution(self):
		data = self._nonempty()
		cells = [r["open_vacancies"] for r in data["scorecard"]["rows"]]
		for cell in cells:
			self.assertTrue(cell is None or isinstance(cell, int))
		total = data["tiles"]["open_vacancies"]
		self.assertLessEqual(sum(c for c in cells if c is not None), total["value"])
		self.assertEqual(total["attributable"], sum(c for c in cells if c is not None))

	def test_vacancy_with_farm_filter(self):
		data = self._nonempty()
		farms = [r for r in data["scorecard"]["rows"] if r["farm"] != "(No farm)"]
		if not farms:
			self.skipTest("no farms")
		farm = farms[0]
		narrowed = overview(farm=farm["farm"])
		self.assertEqual(narrowed["tiles"]["open_vacancies"]["value"], farm["open_vacancies"])
		self.assertEqual(narrowed["tiles"]["headcount"]["value"], farm["headcount"])

	def test_invalid_period(self):
		with self.assertRaises(frappe.ValidationError):
			get_overview("2026-05-01", "2026-04-01")
		data = get_overview("2026-05-01", "2026-04-01", state_only=1)
		self.assertIsNone(data["period"])
		self.assertTrue(data["tiles"]["headcount"]["value"])
		self.assertTrue(data["distribution"]["farm"])
		self.assertIsNone(data["tiles"]["attendance_rate"])
		for key in ("joiners", "exits", "turnover"):
			self.assertIsNone(data["tiles"][key])
		for key in ("bridge", "flow_by_month", "attendance_by_farm", "leave_by_farm", "funnel"):
			self.assertIsNone(data["charts"][key], key)
		for row in data["scorecard"]["rows"]:
			for col in ("joiners", "exits", "turnover", "attendance_rate"):
				self.assertIsNone(row[col])
		self.assertIsNotNone(data["tiles"]["open_vacancies"]["value"])

	def test_empty_scope(self):
		data = overview(farm="No Such Farm 123")
		self.assertEqual(data["tiles"]["headcount"]["value"], 0)
		self.assertIsNone(data["tiles"]["attendance_rate"]["value"])
		self.assertEqual(data["scorecard"]["rows"], [])
		self.assertEqual(data["scorecard"]["total"]["headcount"], 0)
		for key in ("attendance_by_farm", "leave_by_farm", "flow_by_month", "tenure_bands"):
			self.assertEqual(data["charts"][key], [], key)

	def test_filter_options(self):
		options = get_overview_filter_options()
		self.assertEqual(sorted(options), ["branches", "companies", "farms", "test_farm"])
		self.assertEqual(options["test_farm"], TEST_FARM)

	def test_attendance_uses_index(self):
		window = {"from": add_days(TODAY, -29), "to": TODAY}
		plan = frappe.db.sql("EXPLAIN " + ATTENDANCE_SQL, window, as_dict=True)
		self.assertIn("attendance_date", plan[0]["possible_keys"] or "", plan)
		# The optimizer rightly scans when the window holds most of the table (a young site:
		# Marginpar's attendance starts Sep 2026). Insist on the range plan once it is a minority.
		share = frappe.db.sql(
			"SELECT SUM(attendance_date BETWEEN %(from)s AND %(to)s) / COUNT(*) FROM `tabAttendance`", window
		)[0][0]
		if share is not None and share < 0.3:
			self.assertEqual(plan[0]["type"], "range", plan)
			self.assertEqual(plan[0]["key"], "attendance_date", plan)

	def test_speed(self):
		if available_mb() < 1024:
			self.skipTest(f"only {available_mb()} MB memory available (< 1 GB): timing would measure swap")
		overview()
		start = time.perf_counter()
		overview()
		self.assertLess(time.perf_counter() - start, 1.0)


class IntegrationTestOverviewFixes(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def test_previous_exits_none_before_records(self):
		ctx = _context(FROM, TO, None, None, TODAY)
		if ctx["start"] is None or not ctx["prev_from"] < ctx["start"]:
			self.skipTest("previous period is not before records start")
		tiles = _workforce(ctx)["tiles"]
		self.assertIsNone(tiles["exits"]["previous"])
		self.assertIsNone(tiles["turnover"]["previous"])
		self.assertIsNotNone(tiles["joiners"]["previous"])

	def test_previous_exits_number_after_records(self):
		start = _context(FROM, TO, None, None, TODAY)["start"]
		if start is None:
			self.skipTest("no records start")
		from_date = add_days(start, 30)
		to_date = add_days(from_date, 29)
		if to_date > TODAY:
			self.skipTest("records start is too recent for a period whose previous period follows it")
		tiles = _workforce(_context(str(from_date), str(to_date), None, None, TODAY))["tiles"]
		self.assertIsNotNone(tiles["exits"]["previous"])
		self.assertIsNotNone(tiles["turnover"]["previous"])

	def test_farm_vacancy_attributable_is_that_farm_only(self):
		from unittest.mock import patch

		import upande_hr.api.hr_dashboard_overview as mod

		openings = {
			"A": {"name": "A", "status": "Open", "vacancies": 3, "department": "D1"},
			"B": {"name": "B", "status": "Open", "vacancies": 5, "department": "D2"},
		}
		people = [
			{"name": "E1", "status": "Active", "department": "D1", "custom_farm": "F1"},
			{"name": "E2", "status": "Active", "department": "D2", "custom_farm": "F2"},
		]
		with patch.object(mod, "_openings_in_scope", return_value=openings), patch.object(
			mod, "_load", return_value=people
		):
			total, credits = mod._vacancies({"active_all": people}, None, "F1")
		self.assertEqual((total, dict(credits)), (8, {"F1": 3, "F2": 5}))
		ctx = _context(FROM, TO, None, None, TODAY)
		with patch.object(mod, "_vacancies", return_value=(8, credits)), patch.object(
			mod, "_recruitment_summary", return_value={"charts": {"funnel": []}}
		):
			tile = mod._overview(ctx, None, "F1")["tiles"]["open_vacancies"]
		self.assertEqual(tile, {"value": 3, "attributable": 3})

	def _records_start(self):
		start = _context(FROM, TO, None, None, TODAY)["start"]
		if start is None:
			self.skipTest("no records start")
		return start

	def test_period_before_records_is_unknown(self):
		start = self._records_start()
		to_date = add_days(start, -1)
		data = get_overview(str(add_days(to_date, -89)), str(to_date))
		self.assertEqual(data["period"]["coverage"], "none")
		self.assertEqual(data["period"]["records_start"], str(start))
		tiles = data["tiles"]
		for key in ("exits", "turnover"):
			self.assertIsNone(tiles[key]["value"], key)
		self.assertIsNone(tiles["exits"]["recorded"])
		self.assertIsNone(tiles["exits"]["estimated"])
		self.assertIsNotNone(tiles["joiners"]["value"])
		for row in data["scorecard"]["rows"] + [data["scorecard"]["total"]]:
			self.assertIsNone(row["exits"], row["farm"])
			self.assertIsNone(row["turnover"], row["farm"])
		self.assertIsNone(data["charts"]["bridge"])
		for month in data["charts"]["flow_by_month"]:
			self.assertIsNone(month["exits"], month["label"])

	def test_period_partly_before_records_keeps_numbers(self):
		start = self._records_start()
		from_date, to_date = add_days(start, -60), add_days(start, 29)
		if to_date > TODAY:
			self.skipTest("records start is too recent")
		data = get_overview(str(from_date), str(to_date))
		self.assertEqual(data["period"]["coverage"], "partial")
		cards = get_tenure_summary(str(from_date), str(to_date))["cards"]
		self.assertEqual(data["tiles"]["exits"]["value"], cards["exits"])
		self.assertEqual(data["tiles"]["exits"]["recorded"], cards["exits_recorded"])
		self.assertEqual(data["tiles"]["exits"]["estimated"], cards["exits_estimated"])
		self.assertEqual(data["tiles"]["turnover"]["value"], cards["turnover_rate"])
		self.assertIsNotNone(data["charts"]["bridge"])
		self.assertIsNone(data["tiles"]["headcount"]["previous"])

	def test_full_coverage(self):
		start = self._records_start()
		from_date = add_days(start, 30)
		to_date = add_days(from_date, 29)
		if to_date > TODAY:
			self.skipTest("records start is too recent")
		data = get_overview(str(from_date), str(to_date))
		self.assertEqual(data["period"]["coverage"], "full")
		self.assertIsNotNone(data["tiles"]["headcount"]["previous"])
