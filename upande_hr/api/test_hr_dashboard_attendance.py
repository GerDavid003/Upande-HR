import time
from collections import Counter

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from upande_hr.api.attendance_rollcall import punch_date_sql, roll_call
from upande_hr.api.hr_dashboard import _allowed_companies
from upande_hr.api.hr_dashboard_attendance import (
	EXCEPTION_KINDS,
	NO_SHIFT,
	_population,
	get_attendance_exceptions,
	get_attendance_filter_options,
	get_attendance_summary,
	get_attendance_watchlists,
	get_employee_day,
)
from upande_hr.api import hr_dashboard_testing as T

HR = T.HR
RESTRICTED = T.RESTRICTED
# Kaitet used 14-10-2026; here the latest fully marked day on the site.
REF_DAY = T.reference_day() or getdate()
DAY = str(REF_DAY)
PRESENT = ("Present", "Work From Home", "Half Day")


def _summary(**kw):
	return get_attendance_summary(date=DAY, **kw)


def _pop(**kw):
	args = dict(company=None, farm=None, department=None, designation=None, shift=None, search=None)
	args.update(kw)
	return _population(REF_DAY, **args)


class IntegrationTestAttendanceApi(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def _top_farm(self):
		employees, _rc = _pop()
		farms = Counter(e["custom_farm"] for e in employees if e["custom_farm"])
		if not farms:
			self.skipTest("no employee has a farm")
		return farms.most_common(1)[0][0]

	def _identities(self, cards):
		self.assertEqual(
			cards["active"], cards["on_leave"] + cards["week_off"] + cards["holiday"] + cards["expected"]
		)
		self.assertEqual(
			cards["expected"], cards["clocked_in"] - cards["day_off_clock_in"] + cards["no_clock_in"]
		)

	def test_identities_unfiltered_and_farm(self):
		cards = _summary()["cards"]
		if not cards["active"]:
			self.skipTest("no active employees on the reference day")
		self._identities(cards)
		self._identities(_summary(farm=self._top_farm())["cards"])

	def test_present_absent_match_sql(self):
		employees, _rc = _pop()
		names = [e["name"] for e in employees]
		if not names:
			self.skipTest("no employees")

		def count(where):
			return frappe.db.sql(
				f"""SELECT COUNT(*) FROM `tabAttendance` WHERE docstatus = 1
				AND attendance_date = %(d)s AND employee IN %(e)s AND {where}""",
				{"d": REF_DAY, "e": names},
			)[0][0]

		cards = _summary()["cards"]
		self.assertEqual(cards["present"], count("status IN ('Present', 'Work From Home', 'Half Day')"))
		self.assertEqual(cards["absent"], count("status = 'Absent'"))
		self.assertEqual(cards["late"], count("late_entry = 1"))
		self.assertEqual(cards["left_early"], count("early_exit = 1"))

	def test_present_day_off_counted(self):
		employees, rc = _pop()
		present = [r for r in rc.values() if r["attendance"] and r["attendance"]["status"] in PRESENT]
		if not present:
			self.skipTest("no present attendance on the reference day")
		cards = _summary()["cards"]
		self.assertEqual(cards["present_day_off"], sum(1 for r in present if r["bucket"] != "expected"))
		in_expected = sum(1 for r in present if r["bucket"] == "expected")
		self.assertTrue(cards["expected"])
		self.assertEqual(cards["attendance_rate"], round(100 * in_expected / cards["expected"], 1))

	def test_not_marked_day(self):
		result = get_attendance_summary(date=str(add_days(REF_DAY, 400)))
		self.assertFalse(result["marked"])
		self.assertEqual(result["cards"]["present"], 0)
		self.assertEqual(result["cards"]["absent"], 0)
		self.assertIsNone(result["cards"]["attendance_rate"])
		self.assertIsNone(result["cards"]["absence_rate"])
		self.assertEqual(result["charts"]["absence_by_farm"], [])
		self.assertEqual(result["charts"]["absence_by_department"], [])
		self.assertEqual(result["charts"]["hours_by_shift"], [])

	def test_exception_totals_match_cards(self):
		cards = _summary()["cards"]
		card_for = {
			"no_clock_in": "no_clock_in",
			"no_clock_out": "no_clock_out",
			"late": "late",
			"left_early": "left_early",
			"absent": "absent",
			"no_shift": "no_shift",
			"day_off_clock_in": "day_off_clock_in",
			"week_off": "week_off",
			"on_leave": "on_leave",
		}
		self.assertEqual(set(card_for), set(EXCEPTION_KINDS))
		for kind, card in card_for.items():
			result = get_attendance_exceptions(kind, date=DAY, page_length=0)
			self.assertEqual(result["total"], cards[card], kind)
			self.assertEqual(result["rows"], [])

	def test_coverage_sums_to_cards(self):
		result = _summary()
		cards, coverage = result["cards"], result["coverage"]
		if not coverage:
			self.skipTest("no coverage rows")
		for key, card in (
			("assigned", "active"),
			("expected", "expected"),
			("clocked_in", "clocked_in"),
			("present", "present"),
			("absent", "absent"),
		):
			self.assertEqual(sum(c[key] for c in coverage), cards[card], key)
		no_shift = [c for c in coverage if c["shift"] == NO_SHIFT]
		self.assertEqual(sum(c["assigned"] for c in no_shift), cards["no_shift"])
		self.assertEqual([c["assigned"] for c in coverage], sorted((c["assigned"] for c in coverage), reverse=True))

	def test_no_shift_filter(self):
		full = _summary()["cards"]
		if not full["no_shift"]:
			self.skipTest("no employee without a shift")
		self.assertEqual(_summary(shift=NO_SHIFT)["cards"]["active"], full["no_shift"])

	def test_shift_filter_and_search(self):
		coverage = [c for c in _summary()["coverage"] if c["shift"] != NO_SHIFT]
		if not coverage:
			self.skipTest("no shifts")
		self.assertEqual(_summary(shift=coverage[0]["shift"])["cards"]["active"], coverage[0]["assigned"])
		employees, _rc = _pop()
		target = employees[0]
		found = _pop(search=target["name"])[0]
		self.assertIn(target["name"], {e["name"] for e in found})

	def test_exception_rows(self):
		result = get_attendance_exceptions("no_clock_in", date=DAY, page_length=500)
		if not result["rows"]:
			self.skipTest("no no_clock_in rows")
		names = [r["employee_name"] or "" for r in result["rows"]]
		self.assertEqual(names, sorted(names))
		for key in (
			"employee", "shift", "shift_is_default", "shift_start", "shift_end", "farm", "department",
			"designation", "first_in", "last_out", "attendance_status", "half_day_leave", "leave_type",
		):
			self.assertIn(key, result["rows"][0])
		page = get_attendance_exceptions("no_clock_in", date=DAY, start=-5, page_length=2)
		self.assertEqual([r["employee"] for r in page["rows"]], [r["employee"] for r in result["rows"][:2]])
		self.assertEqual(
			len(get_attendance_exceptions("no_clock_in", date=DAY, page_length=9999)["rows"]),
			min(result["total"], 500),
		)

	def test_employee_day_punches(self):
		employees, rc = _pop()
		pick = next((n for n, r in rc.items() if r["punches"]), None)
		if not pick:
			self.skipTest("no employee with punches on the reference day")
		expected = frappe.db.sql(
			f"""SELECT c.time, c.log_type FROM `tabEmployee Checkin` c
			WHERE c.employee = %(e)s AND {punch_date_sql("c")} = %(d)s ORDER BY c.time, c.creation""",
			{"e": pick, "d": REF_DAY},
		)
		result = get_employee_day(pick, DAY)
		self.assertEqual([(p["time"], p["log_type"]) for p in result["punches"]], list(expected))
		self.assertEqual(result["employee"]["name"], pick)
		self.assertEqual(result["bucket"], rc[pick]["bucket"])
		if rc[pick]["shift"]:
			for key in ("start_time", "end_time", "late_entry_grace_period", "early_exit_grace_period"):
				self.assertIn(key, result["shift"])
		else:
			self.assertIsNone(result["shift"])

	def test_restricted_scoping(self):
		T.as_restricted(self)
		allowed = _allowed_companies()
		if not allowed:
			self.skipTest("restricted user has no company restriction")
		options = get_attendance_filter_options()
		self.assertTrue(set(options["companies"]) <= set(allowed))
		self.assertEqual(options["shifts"][0], {"value": NO_SHIFT, "label": "No shift"})
		for kind in EXCEPTION_KINDS:
			rows = get_attendance_exceptions(kind, date=DAY, page_length=500)["rows"]
			ids = [r["employee"] for r in rows]
			if ids:
				companies = frappe.get_all(
					"Employee", filters={"name": ["in", ids]}, pluck="company", ignore_permissions=True
				)
				self.assertTrue(set(companies) <= set(allowed), kind)
		wl = get_attendance_watchlists(date=DAY)
		for key in ("absentees", "requests", "reasons"):
			ids = list({r["employee"] for r in wl[key]})
			if ids:
				companies = frappe.get_all(
					"Employee", filters={"name": ["in", ids]}, pluck="company", ignore_permissions=True
				)
				self.assertTrue(set(companies) <= set(allowed), key)
		self.assertGreaterEqual(wl["absentees_total"], len(wl["absentees"]))
		frappe.set_user("Administrator")
		in_scope = frappe.db.count("Employee", {"company": ["in", allowed], "status": "Active"})
		T.as_restricted(self)
		# joined-by-D filtering can only lower the active count
		self.assertLessEqual(_summary()["cards"]["active"], in_scope)
		self.assertGreater(_summary()["cards"]["active"], 0)
		frappe.set_user("Administrator")
		outside = frappe.get_all(
			"Employee",
			filters={"company": ["not in", allowed], "status": "Active"},
			pluck="name",
			limit=1,
			ignore_permissions=True,
		)
		T.as_hr()
		if not outside:
			self.skipTest("no employee outside the restricted user's companies")
		T.as_restricted(self)
		with self.assertRaises(frappe.PermissionError):
			get_employee_day(outside[0], DAY)

	def test_non_hr_manager_denied(self):
		user = frappe.db.sql(
			"""SELECT u.name FROM `tabUser` u WHERE u.enabled = 1 AND u.user_type = 'System User'
			AND u.name NOT IN ('Administrator', 'Guest') AND NOT EXISTS (SELECT 1 FROM `tabHas Role` r
			WHERE r.parent = u.name AND r.role = 'HR Manager') LIMIT 1"""
		)
		if not user:
			self.skipTest("no enabled system user without the HR Manager role")
		frappe.set_user(user[0][0])
		for call in (
			lambda: get_attendance_filter_options(),
			lambda: get_attendance_summary(),
			lambda: get_attendance_exceptions("late"),
			lambda: get_attendance_watchlists(),
			lambda: get_employee_day("X"),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_bad_kind_and_date(self):
		with self.assertRaises(frappe.ValidationError):
			get_attendance_exceptions("nonsense", date=DAY)
		for call in (
			lambda: get_attendance_summary(date="not-a-date"),
			lambda: get_attendance_exceptions("late", date="not-a-date"),
		):
			with self.assertRaises(frappe.ValidationError):
				call()

	def test_speed(self):
		# a date no other test queries, so no warm caches help
		cold = str(add_days(REF_DAY, -5))
		for label, limit, call in (
			("summary", 2, lambda: get_attendance_summary(date=cold)),
			("exceptions", 1, lambda: get_attendance_exceptions("no_clock_in", date=cold)),
			("options", 1, lambda: get_attendance_filter_options()),
		):
			started = time.perf_counter()
			call()
			self.assertLess(time.perf_counter() - started, limit, label)


class IntegrationTestAttendanceCharts(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def _charts_and_cards(self, **kw):
		result = _summary(**kw)
		if not result["cards"]["active"]:
			self.skipTest("no active employees on the reference day")
		return result["charts"], result["cards"]

	def test_arrival_sums_to_clocked_in(self):
		charts, cards = self._charts_and_cards()
		if not cards["clocked_in"]:
			self.skipTest("nobody clocked in on the reference day")
		arrival = charts["arrival"]
		self.assertEqual(sum(p["value"] for p in arrival["points"]), cards["clocked_in"])
		labels = {p["label"] for p in arrival["points"]}
		self.assertLessEqual(len(arrival["markers"]), 3)
		for m in arrival["markers"]:
			self.assertIn(m["at"], labels)

	def test_arrival_markers_are_top_three_shifts(self):
		result = _summary()
		if not result["cards"]["clocked_in"]:
			self.skipTest("nobody clocked in on the reference day")
		points = {p["label"] for p in result["charts"]["arrival"]["points"]}
		top = sorted(
			(c for c in result["coverage"] if c["shift"] != NO_SHIFT),
			key=lambda c: (-c["assigned"], c["shift"]),
		)[:3]
		expected = {}
		for c in top:
			minutes = int(c["start"][:2]) * 60 + int(c["start"][3:5])
			at = f"{minutes // 60 * 1:02d}:{minutes % 60 // 30 * 30:02d}"
			if at in points:
				expected.setdefault(at, []).append(c["shift"])
		markers = result["charts"]["arrival"]["markers"]
		self.assertEqual({m["at"] for m in markers}, set(expected))
		self.assertEqual(len(markers), len(expected))
		for m in markers:
			for name in expected[m["at"]]:
				self.assertIn(name, m["label"])

	def test_trend_last_point_equals_card(self):
		charts, cards = self._charts_and_cards()
		trend = charts["trend"]
		self.assertLessEqual(len(trend["points"]), 30)
		self.assertEqual(trend["to"], DAY)
		if cards["attendance_rate"] is None:
			self.skipTest("reference day is not marked")
		last = trend["points"][-1]
		self.assertEqual(last["date"], DAY)
		self.assertEqual(last["label"], REF_DAY.strftime("%d-%m"))
		self.assertEqual(last["value"], cards["attendance_rate"])

	def test_trend_matches_bucket_rules(self):
		charts, _cards = self._charts_and_cards()
		day = add_days(REF_DAY, -1)
		point = next((p for p in charts["trend"]["points"] if p["date"] == str(day)), None)
		if not point:
			self.skipTest("previous day is not marked")
		employees = _population(day, None, None, None, None, None, None)[0]
		rc = roll_call(employees, day)
		expected = [r for r in rc.values() if r["bucket"] == "expected"]
		present = [r for r in expected if r["attendance"] and r["attendance"]["status"] in PRESENT]
		self.assertEqual(point["value"], round(100 * len(present) / len(expected), 1))

	def test_absence_rates(self):
		charts, cards = self._charts_and_cards()
		if cards["absence_rate"] is None:
			self.assertEqual(charts["absence_by_farm"], [])
			self.skipTest("reference day is not marked")
		employees, rc = _pop()
		groups = {}
		for e in employees:
			r = rc[e["name"]]
			if r["bucket"] != "expected":
				continue
			g = groups.setdefault(e["custom_farm"] or "(None)", [0, 0])
			g[1] += 1
			g[0] += bool(r["attendance"] and r["attendance"]["status"] == "Absent")
		bars = charts["absence_by_farm"]
		self.assertEqual({b["label"]: b["value"] for b in bars}, {k: round(100 * a / n, 1) for k, (a, n) in groups.items()})
		self.assertEqual([b["value"] for b in bars], sorted((b["value"] for b in bars), reverse=True))
		self.assertLessEqual(len(charts["absence_by_department"]), 16)
		empty = get_attendance_summary(date=str(add_days(REF_DAY, 400)))["charts"]
		self.assertEqual(empty["absence_by_farm"], [])

	def test_shift_charts_match_sql(self):
		charts, _cards = self._charts_and_cards()
		employees, rc = _pop()
		names = [e["name"] for e in employees]
		rows = frappe.db.sql(
			"""SELECT employee, status, late_entry, early_exit, working_hours FROM `tabAttendance`
			WHERE docstatus = 1 AND attendance_date = %(d)s AND employee IN %(e)s""",
			{"d": REF_DAY, "e": names},
			as_dict=True,
		)
		if not rows:
			self.skipTest("no attendance on the reference day")
		late, early, hours = Counter(), Counter(), {}
		for r in rows:
			shift = rc[r.employee]["shift"] or "(No shift)"
			late[shift] += bool(r.late_entry)
			early[shift] += bool(r.early_exit)
			if r.status in PRESENT and (r.working_hours or 0) > 0:
				hours.setdefault(shift, []).append(r.working_hours)
		self.assertEqual({b["label"]: b["value"] for b in charts["late_by_shift"]}, {k: v for k, v in late.items() if v})
		self.assertEqual({b["label"]: b["value"] for b in charts["early_by_shift"]}, {k: v for k, v in early.items() if v})
		got = {b["label"]: b["value"] for b in charts["hours_by_shift"]}
		self.assertEqual(set(got), set(hours))
		for label, values in hours.items():
			self.assertAlmostEqual(got[label], sum(values) / len(values), delta=0.01)
		for key in ("late_by_shift", "early_by_shift", "hours_by_shift"):
			values = [b["value"] for b in charts[key]]
			self.assertEqual(values, sorted(values, reverse=True))

	def test_devices_sum(self):
		charts, _cards = self._charts_and_cards()
		names = [e["name"] for e in _pop()[0]]
		total = frappe.db.sql(
			f"""SELECT COUNT(*) FROM `tabEmployee Checkin` c
			WHERE c.employee IN %(e)s AND c.time >= %(lo)s AND c.time < %(hi)s
				AND {punch_date_sql("c")} = %(d)s""",
			{"e": names, "d": REF_DAY, "lo": add_days(REF_DAY, -1), "hi": add_days(REF_DAY, 2)},
		)[0][0]
		if not total:
			self.skipTest("no punches on the reference day")
		self.assertEqual(sum(b["value"] for b in charts["punches_by_device"]), total)

	def test_absentees_threshold(self):
		rows = get_attendance_watchlists(date=DAY)["absentees"]
		if not rows:
			self.skipTest("nobody has 3+ absences in the window")
		self.assertLessEqual(len(rows), 50)
		self.assertEqual([r["count"] for r in rows], sorted((r["count"] for r in rows), reverse=True))
		for r in rows:
			self.assertGreaterEqual(r["count"], 3)
			count, last = frappe.db.sql(
				"""SELECT COUNT(*), MAX(attendance_date) FROM `tabAttendance`
				WHERE docstatus = 1 AND status = 'Absent' AND employee = %s
					AND attendance_date BETWEEN %s AND %s""",
				(r["employee"], add_days(REF_DAY, -29), REF_DAY),
			)[0]
			self.assertEqual(r["count"], count)
			self.assertEqual(r["last_absent"], last)

	def test_absentees_paging_and_total(self):
		first = get_attendance_watchlists(date=DAY)
		total = first["absentees_total"]
		if total <= 50:
			self.skipTest("fewer than 51 frequent absentees in the window")
		self.assertEqual(len(first["absentees"]), 50)
		second = get_attendance_watchlists(date=DAY, absentee_start=50)
		self.assertEqual(second["absentees_total"], total)
		self.assertTrue(second["absentees"])
		seen = {r["employee"] for r in first["absentees"]}
		self.assertFalse(seen & {r["employee"] for r in second["absentees"]})
		counts = [r["count"] for r in first["absentees"] + second["absentees"]]
		self.assertEqual(counts, sorted(counts, reverse=True))

	def test_requests_pending_only(self):
		rows = get_attendance_watchlists(date=DAY)["requests"]
		if not rows:
			self.skipTest("no pending attendance requests in the window")
		for r in rows:
			self.assertEqual(frappe.db.get_value("Attendance Request", r["name"], "docstatus"), 0)
			self.assertGreaterEqual(r["days_waiting"], 0)

	def test_reasons_nonempty(self):
		rows = get_attendance_watchlists(date=DAY)["reasons"]
		if not rows:
			self.skipTest("no marking reasons in the window")
		self.assertLessEqual(len(rows), 100)
		self.assertEqual([r["date"] for r in rows], sorted((r["date"] for r in rows), reverse=True))
		for r in rows:
			self.assertTrue(r["reason"])

	def test_watchlists_speed(self):
		started = time.perf_counter()
		get_attendance_watchlists(date=str(add_days(REF_DAY, -8)))  # a date no other test queries
		self.assertLess(time.perf_counter() - started, 1)
