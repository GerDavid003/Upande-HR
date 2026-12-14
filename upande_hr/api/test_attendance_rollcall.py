import time
from datetime import timedelta

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from upande_hr.api.attendance_rollcall import BUCKETS, bucket_series, punch_date_sql, roll_call
from upande_hr.api.hr_dashboard_employees import effective_shifts
from upande_hr.api import hr_dashboard_testing as T

HR = T.HR
# Kaitet used 14-10-2026; here the latest fully marked day on the site.
REF_DAY = T.reference_day() or getdate()
FIELDS = [
	"name",
	"employee_name",
	"company",
	"custom_farm",
	"department",
	"designation",
	"default_shift",
	"holiday_list",
]


def _population():
	return frappe.get_list(
		"Employee",
		filters=[["status", "=", "Active"], ["date_of_joining", "<=", REF_DAY]],
		fields=FIELDS,
		limit=0,
	)


def _scalar(sql, **params):
	return frappe.db.sql(sql, params)[0][0]


class IntegrationTestAttendanceRollcall(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		T.as_hr()
		cls.emps = _population()
		cls.rc = roll_call(cls.emps, REF_DAY)
		frappe.set_user("Administrator")

	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")

	def _active_names_sql(self):
		return {e["name"] for e in self.emps}

	def _distinct(self, log_type):
		names = list(self._active_names_sql())
		total = 0
		for i in range(0, len(names), 1000):
			total += _scalar(
				f"""SELECT COUNT(DISTINCT c.employee) FROM `tabEmployee Checkin` c
				WHERE c.log_type = %(lt)s AND {punch_date_sql("c")} = %(day)s
					AND c.employee IN %(emps)s""",
				lt=log_type,
				day=REF_DAY,
				emps=names[i : i + 1000],
			)
		return total

	def test_every_employee_one_bucket(self):
		if not self.emps:
			self.skipTest("no active employees")
		self.assertEqual(set(self.rc), self._active_names_sql())
		self.assertEqual(len(self.rc), len(self.emps))
		for rec in self.rc.values():
			self.assertIn(rec["bucket"], BUCKETS)

	def test_identities(self):
		rc = self.rc.values()
		count = {b: sum(1 for r in rc if r["bucket"] == b) for b in BUCKETS}
		self.assertEqual(sum(count.values()), len(self.emps))
		clocked_in = sum(1 for r in rc if r["clocked_in"])
		off_day = sum(1 for r in rc if r["clocked_in"] and r["bucket"] != "expected")
		no_clock_in = sum(1 for r in rc if r["bucket"] == "expected" and not r["clocked_in"])
		self.assertEqual(count["expected"], clocked_in - off_day + no_clock_in)

	def test_leave_beats_week_off(self):
		rows = frappe.db.sql(
			"""SELECT DISTINCT employee FROM `tabLeave Application`
			WHERE docstatus = 1 AND status = 'Approved' AND from_date <= %(d)s AND to_date >= %(d)s
				AND (half_day_date IS NULL OR half_day_date != %(d)s)""",
			{"d": REF_DAY},
		)
		leave_emps = {r[0] for r in rows} & set(self.rc)
		series = bucket_series(self.emps, REF_DAY, REF_DAY)[REF_DAY]
		# week off without leave is the baseline; find a leave person whose roster says week off
		from upande_hr.api.attendance_rollcall import _holiday_map

		hol = _holiday_map(self.emps, REF_DAY, REF_DAY)
		both = [n for n in leave_emps if hol.get(n, {}).get(REF_DAY) == "week_off"]
		if not both:
			self.skipTest("no employee with approved leave and a week off on REF_DAY")
		for n in both:
			self.assertEqual(self.rc[n]["bucket"], "on_leave")
			self.assertEqual(series[n], "on_leave")

	def test_half_day_leave_is_expected(self):
		cands = [
			r[0]
			for r in frappe.db.sql(
				"""SELECT name, employee FROM `tabLeave Application`
				WHERE docstatus = 1 AND status = 'Approved' AND from_date <= %(d)s AND to_date >= %(d)s""",
				{"d": REF_DAY},
			)
		]
		# The half day leaves the rest of the day rostered, so the employee must otherwise be
		# expected that day: skip anyone whose day is a holiday or week off.
		tried = 0
		for name in cands:
			emp = frappe.db.get_value("Leave Application", name, "employee")
			if emp not in self.rc or self.rc[emp]["bucket"] != "on_leave":
				continue
			tried += 1
			frappe.db.savepoint("t")
			try:
				frappe.db.set_value("Leave Application", name, "half_day_date", REF_DAY, update_modified=False)
				rec = roll_call([e for e in self.emps if e["name"] == emp], REF_DAY)[emp]
				if rec["bucket"] in ("holiday", "week_off"):
					continue
				self.assertEqual(rec["bucket"], "expected")
				self.assertTrue(rec["half_day_leave"])
				return
			finally:
				frappe.db.rollback(save_point="t")
		self.skipTest(f"no approved leave covering REF_DAY on a rostered day ({tried} on leave, all off that day)")

	def test_attendance_on_leave_without_application(self):
		with_app = {
			r[0]
			for r in frappe.db.sql(
				"""SELECT employee FROM `tabLeave Application`
				WHERE docstatus = 1 AND status = 'Approved' AND from_date <= %(d)s AND to_date >= %(d)s""",
				{"d": REF_DAY},
			)
		}
		pick = next(
			(
				e
				for e in self.emps
				if self.rc[e["name"]]["bucket"] == "expected"
				and e["name"] not in with_app
				and not self.rc[e["name"]]["attendance"]
			),
			None,
		)
		if not pick:
			self.skipTest("no expected employee without attendance on REF_DAY")
		frappe.db.savepoint("t")
		try:
			frappe.db.sql(
				"""INSERT INTO `tabAttendance`
				(name, creation, modified, modified_by, owner, docstatus, employee, employee_name,
				company, attendance_date, status)
				VALUES ('ROLLCALL-TEST-1', NOW(), NOW(), 'Administrator', 'Administrator', 1, %s, %s, %s, %s, 'On Leave')""",
				(pick["name"], pick["employee_name"], pick["company"], REF_DAY),
			)
			rec = roll_call([pick], REF_DAY)[pick["name"]]
			self.assertEqual(rec["bucket"], "on_leave")
		finally:
			frappe.db.rollback(save_point="t")

	def test_public_holiday_bucket(self):
		from upande_hr.utils.holiday_compat import get_holiday_list_ranges_for_employees

		pick, holiday_list = None, None
		for e in self.emps:
			if self.rc[e["name"]]["bucket"] != "expected":
				continue
			ranges = get_holiday_list_ranges_for_employees({e["name"]: e["company"]}, REF_DAY, REF_DAY)
			if ranges.get(e["name"]):
				pick, holiday_list = e, ranges[e["name"]][0]["holiday_list"]
				break
		if not pick:
			self.skipTest("no expected employee with a resolvable holiday list")
		frappe.db.savepoint("t")
		try:
			frappe.db.sql(
				"""INSERT INTO `tabHoliday`
				(name, creation, modified, modified_by, owner, docstatus, idx, parent, parentfield,
				parenttype, holiday_date, description, weekly_off)
				VALUES ('ROLLCALL-HOL-1', NOW(), NOW(), 'Administrator', 'Administrator', 0, 999, %s,
				'holidays', 'Holiday List', %s, 'Test holiday', 0)""",
				(holiday_list, REF_DAY),
			)
			rec = roll_call([pick], REF_DAY)[pick["name"]]
			self.assertEqual(rec["bucket"], "holiday")
		finally:
			frappe.db.rollback(save_point="t")

	def test_night_shift_out_counts_for_shift_day(self):
		rows = frappe.db.sql(
			"""SELECT employee FROM `tabEmployee Checkin`
			WHERE log_type = 'OUT' AND DATE(time) = %(next)s AND DATE(shift_start) = %(d)s""",
			{"next": add_days(REF_DAY, 1), "d": REF_DAY},
		)
		names = [r[0] for r in rows if r[0] in self.rc]
		if not names:
			self.skipTest("no night-shift OUT punch after midnight for an active employee")
		for n in names:
			self.assertTrue(self.rc[n]["clocked_out"])

	def test_punch_counts_match_sql(self):
		self.assertEqual(sum(1 for r in self.rc.values() if r["clocked_in"]), self._distinct("IN"))
		self.assertEqual(sum(1 for r in self.rc.values() if r["clocked_out"]), self._distinct("OUT"))

	def test_attendance_matches_sql(self):
		names = list(self._active_names_sql())
		if not names:
			self.skipTest("no active employees")

		def sql_count(extra=""):
			total = 0
			for i in range(0, len(names), 1000):
				total += _scalar(
					f"""SELECT COUNT(DISTINCT employee) FROM `tabAttendance`
					WHERE docstatus = 1 AND attendance_date = %(d)s AND employee IN %(e)s {extra}""",
					d=REF_DAY,
					e=names[i : i + 1000],
				)
			return total

		att = [r["attendance"] for r in self.rc.values() if r["attendance"]]
		self.assertEqual(len(att), sql_count())
		self.assertEqual(sum(1 for a in att if a["late_entry"]), sql_count("AND late_entry = 1"))
		self.assertEqual(sum(1 for a in att if a["early_exit"]), sql_count("AND early_exit = 1"))
		self.assertEqual(
			sum(1 for a in att if a["status"] == "Absent"), sql_count("AND status = 'Absent'")
		)

	def test_effective_shifts_on_date(self):
		row = frappe.db.sql(
			"""SELECT employee, start_date FROM `tabShift Assignment`
			WHERE docstatus = 1 AND status = 'Active' AND start_date > %(d)s
			ORDER BY start_date LIMIT 1""",
			{"d": REF_DAY},
			as_dict=True,
		)
		if not row:
			self.skipTest("no shift assignment starting after REF_DAY")
		emp = next((e for e in self.emps if e["name"] == row[0].employee), None)
		if not emp:
			self.skipTest("assignee is not in the active population")
		later = frappe.db.get_value(
			"Shift Assignment",
			{"employee": emp["name"], "docstatus": 1, "start_date": row[0].start_date},
			"shift_type",
		)
		past = effective_shifts([emp], on_date=REF_DAY)[emp["name"]]
		# the assignment that began after REF_DAY must not be the answer unless an earlier one is the same type
		earlier = frappe.db.sql(
			"""SELECT shift_type FROM `tabShift Assignment`
			WHERE employee = %(e)s AND docstatus = 1 AND status = 'Active' AND start_date <= %(d)s
				AND (end_date IS NULL OR end_date >= %(d)s) ORDER BY creation DESC LIMIT 1""",
			{"e": emp["name"], "d": REF_DAY},
		)
		if earlier:
			self.assertEqual(past, (earlier[0][0], False))
		else:
			self.assertEqual(past, (emp.get("default_shift"), True) if emp.get("default_shift") else (None, False))
		self.assertTrue(later)
		# default call equals explicit today
		self.assertEqual(effective_shifts([emp]), effective_shifts([emp], on_date=getdate()))

	def test_bucket_series_matches_roll_call(self):
		series = bucket_series(self.emps, add_days(REF_DAY, -2), REF_DAY)
		self.assertEqual(len(series), 3)
		self.assertEqual(series[REF_DAY], {n: r["bucket"] for n, r in self.rc.items()})

	def test_speed(self):
		start = time.perf_counter()
		roll_call(self.emps, REF_DAY)
		self.assertLess(time.perf_counter() - start, 1.2)
