import time
from collections import Counter

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from upande_hr.api.attendance_rollcall import punch_date_sql
from upande_hr.api.hr_dashboard import _allowed_companies
from upande_hr.api.hr_dashboard_attendance import (
	EXCEPTION_KINDS,
	NO_SHIFT,
	_population,
	get_attendance_exceptions,
	get_attendance_filter_options,
	get_attendance_summary,
	get_employee_day,
)

HR = "teddy@upande.com"
RESTRICTED = "pkiarie@karenroses.com"
REF_DAY = getdate("2026-10-14")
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
		frappe.set_user(HR)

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
		self.assertEqual(result["charts"], {})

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
		frappe.set_user(RESTRICTED)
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
		frappe.set_user("Administrator")
		outside = frappe.get_all(
			"Employee",
			filters={"company": ["not in", allowed], "status": "Active"},
			pluck="name",
			limit=1,
			ignore_permissions=True,
		)
		frappe.set_user(HR)
		if not outside:
			self.skipTest("no employee outside the restricted user's companies")
		frappe.set_user(RESTRICTED)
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
		for label, limit, call in (
			("summary", 2, lambda: _summary()),
			("exceptions", 1, lambda: get_attendance_exceptions("no_clock_in", date=DAY)),
			("options", 1, lambda: get_attendance_filter_options()),
		):
			started = time.perf_counter()
			call()
			self.assertLess(time.perf_counter() - started, limit, label)
