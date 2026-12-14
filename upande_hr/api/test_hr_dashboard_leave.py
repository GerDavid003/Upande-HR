import time

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from upande_hr.api.hr_dashboard import _allowed_companies
from upande_hr.api.leave_balance_engine import days_in_range
from upande_hr.api.hr_dashboard_leave_balances import _default_from_date
from upande_hr.api.hr_dashboard_leave import (
	BUCKETS,
	_group_chart,
	get_leave_summary,
	get_leave_application_detail,
	get_leave_applications,
	get_leave_filter_options,
)
from upande_hr.api import hr_dashboard_testing as T

HR = T.HR
RESTRICTED = T.RESTRICTED
WIDE = {"from_date": "2025-01-01", "to_date": "2027-12-31"}


def _bucket(state, status, docstatus):
	"""Independent statement of the bucket spec (first match wins)."""
	if docstatus == 1 and status == "Approved":
		return "approved"
	if docstatus == 2 or state == "Cancelled":
		return "cancelled"
	if status == "Rejected" or state == "Rejected":
		return "rejected"
	# Marginpar's workflow has no Pending Verification / Verified steps.
	if state == "Pending Approval":
		return "pending_approval"
	return "draft"


def _all_rows(**kwargs):
	return get_leave_applications(page_length=500, **kwargs)


class IntegrationTestLeaveApi(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def _wide_total(self, **extra):
		return get_leave_applications(page_length=0, **WIDE, **extra)["total"]

	def test_bucket_precedence(self):
		rows = frappe.db.sql(
			"""SELECT name, workflow_state, status, docstatus FROM `tabLeave Application`
			WHERE from_date <= '2027-12-31' AND to_date >= '2025-01-01'""",
			as_dict=True,
		)
		expected = {r["name"]: _bucket(r["workflow_state"], r["status"], r["docstatus"]) for r in rows}
		got, start = {}, 0
		while True:
			page = get_leave_applications(start=start, page_length=500, **WIDE)
			for r in page["rows"]:
				got[r["name"]] = r
			start += 500
			if start >= page["total"]:
				break
		self.assertEqual({k: v["bucket"] for k, v in got.items()}, expected)

		meta = {
			r["name"]: r
			for r in frappe.db.sql(
				"SELECT name, workflow_state, status, docstatus FROM `tabLeave Application`", as_dict=True
			)
		}
		cases = (
			("Approved", 1, "Approved", "approved"),
			("Pending Approval", 0, "Open", "pending_approval"),
			("Draft", 0, "Rejected", "rejected"),
			("Draft", 0, "Approved", "draft"),
		)
		for state, docstatus, status, bucket in cases:
			match = [
				r
				for r in got.values()
				if (m := meta[r["name"]])["workflow_state"] == state
				and m["docstatus"] == docstatus
				and m["status"] == status
			]
			if not match:
				self.skipTest(f"no {state}/{docstatus}/{status} application in range")
			self.assertEqual(match[0]["bucket"], bucket)
			self.assertNotIn("legacy", match[0])

	def test_status_filter_matches_bucket(self):
		counts = {b: 0 for b in BUCKETS}
		for r in frappe.db.sql(
			"""SELECT workflow_state, status, docstatus FROM `tabLeave Application`
			WHERE from_date <= '2027-12-31' AND to_date >= '2025-01-01'""",
			as_dict=True,
		):
			counts[_bucket(r["workflow_state"], r["status"], r["docstatus"])] += 1
		for bucket in BUCKETS:
			self.assertEqual(self._wide_total(status=bucket), counts[bucket], bucket)

	def test_all_buckets_sum_to_total_with_filters(self):
		def check(**filters):
			total = self._wide_total(**filters)
			self.assertEqual(sum(self._wide_total(status=b, **filters) for b in BUCKETS), total)

		check()
		# The farm is the employee's (Leave Application has none on Marginpar).
		farm = frappe.db.sql(
			"""SELECT e.custom_farm FROM `tabLeave Application` la JOIN `tabEmployee` e ON e.name = la.employee
			WHERE IFNULL(e.custom_farm, '') != '' GROUP BY e.custom_farm ORDER BY COUNT(*) DESC LIMIT 1"""
		)
		if not farm:
			self.skipTest("no application with a farm")
		check(farm=farm[0][0], leave_type="Annual Leave")

	def test_overlap_today(self):
		today = str(getdate())
		expected = frappe.db.sql(
			"SELECT COUNT(*) FROM `tabLeave Application` WHERE from_date <= %s AND to_date >= %s",
			(today, today),
		)[0][0]
		self.assertEqual(get_leave_applications(from_date=today, to_date=today)["total"], expected)
		self.assertEqual(get_leave_applications()["total"], expected)

	def test_search_by_application_id(self):
		name = frappe.db.sql("SELECT name FROM `tabLeave Application` ORDER BY modified DESC LIMIT 1")
		if not name:
			self.skipTest("no leave applications")
		result = get_leave_applications(search=name[0][0], from_date="2000-01-01", to_date="2099-12-31")
		self.assertIn(name[0][0], [r["name"] for r in result["rows"]])

	def test_days_in_range_only_for_approved(self):
		rows = _all_rows(**WIDE)["rows"]
		for r in rows:
			if r["bucket"] != "approved":
				self.assertIsNone(r["days_in_range"])
		approved = [r for r in rows if r["bucket"] == "approved"]
		if not approved:
			self.skipTest("no approved application in range")
		self.assertTrue(all(r["days_in_range"] is not None for r in approved))

	def test_pagination_clamp_and_sort_whitelist(self):
		self.assertLessEqual(len(get_leave_applications(page_length=10000, **WIDE)["rows"]), 500)
		self.assertEqual(get_leave_applications(page_length=-5, start=-3, **WIDE)["rows"], [])
		get_leave_applications(sort_by="x; drop", sort_order="x; drop", **WIDE)
		by_bucket = get_leave_applications(sort_by="bucket", sort_order="asc", page_length=500, **WIDE)
		order = [BUCKETS.index(r["bucket"]) for r in by_bucket["rows"]]
		self.assertEqual(order, sorted(order))

	def test_options_follow_company(self):
		options = get_leave_filter_options()
		self.assertEqual(
			[s["value"] for s in options["statuses"]], list(BUCKETS)
		)
		if not options["companies"]:
			self.skipTest("no companies")
		company = options["companies"][0]
		farms = get_leave_filter_options(company)["farms"]
		# Farms of the company's employees, as on the other tabs (not only those with leave).
		expected = {
			f[0]
			for f in frappe.db.sql("SELECT DISTINCT custom_farm FROM `tabEmployee` WHERE company = %s", company)
			if f[0]
		}
		self.assertEqual(set(farms), expected)

	def test_detail_fields_and_balance(self):
		rows = _all_rows(leave_type="Annual Leave", status="approved", **WIDE)["rows"]
		if not rows:
			self.skipTest("no approved Annual Leave in range")
		row = next((r for r in rows if frappe.db.sql(
			"SELECT 1 FROM `tabLeave Ledger Entry` WHERE employee=%s AND leave_type='Annual Leave' AND docstatus=1 LIMIT 1",
			r["employee"],
		)), None)
		if not row:
			self.skipTest("no approved Annual Leave with ledger entries")
		detail = get_leave_application_detail(row["name"])
		self.assertIsInstance(detail["balance"], float)
		doc = frappe.db.get_value(
			"Leave Application", row["name"], ["employee", "employee_name", "company", "leave_type"], as_dict=True
		)
		for key in doc:
			self.assertEqual(detail[key], doc[key])
		self.assertEqual(detail["employee_block"]["name"], doc.employee)
		self.assertEqual(
			detail["employee_block"]["designation"],
			frappe.db.get_value("Employee", doc.employee, "designation"),
		)

	def test_detail_missing(self):
		with self.assertRaises(frappe.DoesNotExistError):
			get_leave_application_detail("HR-LAP-DOES-NOT-EXIST")

	def test_restricted_user_scoping(self):
		T.as_restricted(self)
		allowed = _allowed_companies()
		if allowed is None:
			self.skipTest("restricted user has no company restriction")
		rows = _all_rows(**WIDE)["rows"]
		self.assertTrue(all(r["company"] in allowed for r in rows))
		self.assertEqual(
			self._wide_total(),
			frappe.db.sql(
				"SELECT COUNT(*) FROM `tabLeave Application` WHERE company IN %s "
				"AND from_date <= '2027-12-31' AND to_date >= '2025-01-01'",
				(tuple(allowed),),
			)[0][0],
		)
		outside = frappe.db.sql(
			"SELECT name, company FROM `tabLeave Application` WHERE company NOT IN %s LIMIT 1",
			(tuple(allowed),),
		)
		if not outside:
			self.skipTest("no application outside the restricted user's companies")
		with self.assertRaises(frappe.PermissionError):
			get_leave_application_detail(outside[0][0])
		self.assertEqual(self._wide_total(company=outside[0][1]), 0)

	def test_filter_options_restricted_to_allowed_companies(self):
		T.as_restricted(self)
		allowed = _allowed_companies()
		if allowed is None:
			self.skipTest("restricted user has no company restriction")
		options = get_leave_filter_options()
		self.assertTrue(
			set(options["farms"])
			<= {f[0] for f in frappe.db.sql("SELECT custom_farm FROM `tabEmployee` WHERE company IN %s", (tuple(allowed),))}
		)
		columns = {
			"companies": "la.company",
			"departments": "la.department",
			"designations": "e.designation",
			"leave_types": "la.leave_type",
		}
		for key, column in columns.items():
			expected = frappe.db.sql(
				f"SELECT DISTINCT {column} FROM `tabLeave Application` la JOIN `tabEmployee` e ON e.name = la.employee "
				f"WHERE la.company IN %s AND {column} IS NOT NULL AND {column} != ''",
				(tuple(allowed),),
				pluck=True,
			)
			self.assertEqual(set(options[key]), set(expected), key)
		self.assertTrue(set(options["companies"]) <= set(allowed))

	def test_only_visible_employees(self):
		visible = set(frappe.get_list("Employee", pluck="name", limit=0))
		rows = _all_rows(**WIDE)["rows"]
		self.assertTrue(all(r["employee"] in visible for r in rows))
		hidden = [
			r[0]
			for r in frappe.db.sql(
				"SELECT name, employee FROM `tabLeave Application` LIMIT 100000"
			)
			if r[1] not in visible
		]
		if not hidden:
			self.skipTest("every applicant is visible to this user; cannot build a hidden case")
		with self.assertRaises(frappe.PermissionError):
			get_leave_application_detail(hidden[0])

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
			lambda: get_leave_filter_options(),
			lambda: get_leave_applications(),
			lambda: get_leave_application_detail("X"),
			lambda: get_leave_summary(),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_first_page_speed_from_leave_period_start(self):
		start = _default_from_date(getdate())
		began = time.monotonic()
		get_leave_applications(from_date=str(start), to_date=str(getdate()))
		self.assertLess(time.monotonic() - began, 2)

	def test_from_after_to_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			get_leave_applications(from_date="2026-02-01", to_date="2026-01-01")


# Kaitet used June 2026; Marginpar's leave data starts later, so use last calendar month.
_LAST_MONTH_END = add_days(getdate().replace(day=1), -1)
JUNE = {"from_date": str(_LAST_MONTH_END.replace(day=1)), "to_date": str(_LAST_MONTH_END)}


def _approved_in(from_date, to_date, extra=""):
	"""Independent: approved overlapping applications visible to the current user."""
	return frappe.db.sql(
		f"""SELECT la.name, la.employee, la.company, la.from_date, la.to_date, la.leave_type,
		la.total_leave_days, la.half_day_date, la.department, e.custom_farm, e.designation
		FROM `tabLeave Application` la JOIN `tabEmployee` e ON e.name = la.employee
		WHERE la.docstatus = 1 AND la.status = 'Approved' AND la.from_date <= %s AND la.to_date >= %s {extra}""",
		(to_date, from_date),
		as_dict=True,
	)


class IntegrationTestLeaveSummary(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def test_cards_match_table(self):
		period = {"from_date": str(_default_from_date(getdate())), "to_date": str(getdate())}
		for status in (None, *BUCKETS):
			summary = get_leave_summary(status=status, **period)
			table = get_leave_applications(page_length=0, status=status, **period)
			self.assertEqual(summary["cards"]["total"], table["total"], status)

	def test_cards_sum(self):
		cards = get_leave_summary(**WIDE)["cards"]
		self.assertEqual(sum(cards[b] for b in BUCKETS), cards["total"])
		self.assertEqual(get_leave_summary(**WIDE)["range"], {"from": "2025-01-01", "to": "2027-12-31"})

	def test_on_leave_today(self):
		today = str(getdate())
		expected = frappe.db.sql(
			"""SELECT COUNT(DISTINCT employee) FROM `tabLeave Application`
			WHERE docstatus = 1 AND status = 'Approved' AND from_date <= %s AND to_date >= %s""",
			(today, today),
		)[0][0]
		self.assertEqual(get_leave_summary(from_date=today, to_date=today)["cards"]["on_leave"], expected)
		# Status is ignored by on_leave
		self.assertEqual(
			get_leave_summary(from_date=today, to_date=today, status="draft")["cards"]["on_leave"], expected
		)

	def test_dimension_charts_sum_to_approved_days(self):
		rows = _approved_in(JUNE["from_date"], JUNE["to_date"])
		if not rows:
			self.skipTest("no approved application in June 2026")
		expected = sum(days_in_range(rows, JUNE["from_date"], JUNE["to_date"]).values())
		charts = get_leave_summary(**JUNE)["charts"]
		for key in ("by_farm", "by_department", "by_designation", "by_leave_type"):
			bars = charts[key]
			self.assertAlmostEqual(sum(b["value"] for b in bars), expected, delta=0.05, msg=key)
			values = [b["value"] for b in bars if b["label"] != "Other"]
			self.assertEqual(values, sorted(values, reverse=True), key)
		self.assertLessEqual(len(charts["by_department"]), 16)

	def test_null_department_application_is_counted(self):
		row = frappe.db.sql(
			"""SELECT la.name, la.from_date, la.to_date FROM `tabLeave Application` la
			WHERE (la.department IS NULL OR la.department = '') ORDER BY la.from_date DESC LIMIT 1""",
			as_dict=True,
		)
		if not row:
			self.skipTest("no application with an empty department")
		window = {"from_date": str(row[0].from_date), "to_date": str(row[0].to_date)}
		listed = {r["name"]: r for r in _all_rows(**window)["rows"]}
		if row[0].name not in listed:
			self.skipTest("empty-department application not visible to this user")
		self.assertFalse(listed[row[0].name]["department"])
		self.assertGreaterEqual(get_leave_summary(**window)["cards"]["total"], 1)

	def test_group_chart_labels_empty_none(self):
		rows = [("A", 1.0), ("", 3.0), (None, 2.0), ("B", 0.504)]
		bars = _group_chart(rows)
		self.assertEqual(bars[0], {"label": "(None)", "value": 5.0})
		self.assertEqual([b["label"] for b in bars], ["(None)", "A", "B"])
		self.assertEqual(bars[2]["value"], 0.5)
		many = _group_chart([(f"D{i}", float(i)) for i in range(1, 21)], top=15)
		self.assertEqual(len(many), 16)
		self.assertEqual(many[-1], {"label": "Other", "value": float(sum(range(1, 6)))})

	def test_trend_granularity(self):
		first, last = T.last_month()
		day = get_leave_summary(from_date=first, to_date=last)["charts"]["trend"]
		self.assertEqual(day["granularity"], "day")
		self.assertEqual(len(day["points"]), (getdate(last) - getdate(first)).days + 1)
		period = get_leave_summary(from_date=str(_default_from_date(getdate())), to_date=str(getdate()))
		self.assertEqual(period["charts"]["trend"]["granularity"], "month")
		self.assertRegex(period["charts"]["trend"]["points"][0]["label"], r"^[A-Z][a-z]{2} \d{4}$")
		one = get_leave_summary(from_date=last, to_date=last)["charts"]["trend"]
		self.assertEqual(one["granularity"], "day")
		self.assertEqual(len(one["points"]), 30)
		self.assertEqual(one["note"], "Last 30 days")
		self.assertEqual((one["from"], one["to"]), (str(add_days(last, -29)), last))

	def test_trend_sums_match(self):
		rows = _approved_in(JUNE["from_date"], JUNE["to_date"])
		if not rows:
			self.skipTest("no approved application in June 2026")
		expected = sum(days_in_range(rows, JUNE["from_date"], JUNE["to_date"]).values())
		points = get_leave_summary(**JUNE)["charts"]["trend"]["points"]
		self.assertAlmostEqual(sum(p["value"] for p in points), expected, delta=0.05)

	def test_funnel_math(self):
		summary = get_leave_summary(status="draft", **WIDE)
		counts = {b: self._count(b) for b in BUCKETS}
		submitted = sum(counts.values()) - counts["draft"]
		funnel = summary["charts"]["funnel"]
		self.assertEqual([s["value"] for s in funnel["steps"]], [submitted, counts["approved"]])
		self.assertEqual([s["label"] for s in funnel["steps"]], ["Submitted for approval", "Approved"])
		self.assertEqual(funnel["steps"][0]["pct"], 100.0 if submitted else 0)
		if submitted:
			self.assertEqual(funnel["steps"][1]["pct"], round(counts["approved"] * 100 / submitted, 1))
		self.assertEqual((funnel["rejected"], funnel["cancelled"]), (counts["rejected"], counts["cancelled"]))

	def _count(self, bucket):
		return get_leave_applications(page_length=0, status=bucket, **WIDE)["total"]

	def test_ageing_only_open_states(self):
		today = getdate()
		visible_names = set()
		start = 0
		while True:
			page = get_leave_applications(from_date="1900-01-01", to_date="2999-12-31", start=start, page_length=500)
			visible_names.update(r["name"] for r in page["rows"])
			start += 500
			if start >= page["total"]:
				break
		expected = [0, 0, 0]
		for r in frappe.db.sql(
			"SELECT name, workflow_state, status, docstatus, modified FROM `tabLeave Application`", as_dict=True
		):
			if r["name"] not in visible_names:
				continue
			if _bucket(r["workflow_state"], r["status"], r["docstatus"]) == "pending_approval":
				age = (today - getdate(r["modified"])).days
				expected[0 if age <= 3 else 1 if age <= 7 else 2] += 1
		ageing = get_leave_summary(**JUNE)["charts"]["ageing"]
		self.assertEqual([a["label"] for a in ageing], ["0\u20133 days", "4\u20137 days", "8+ days"])
		self.assertEqual([a["value"] for a in ageing], expected)

	def test_next_7_days_shape(self):
		nxt = get_leave_summary()["charts"]["next_7_days"]
		self.assertEqual(len(nxt["days"]), 7)
		self.assertEqual(nxt["days"][0]["date"], str(getdate()))
		self.assertEqual(nxt["days"][0]["label"], getdate().strftime("%a %d-%m"))
		for day in nxt["days"]:
			people = [p for p in nxt["people"] if p["date"] == day["date"]]
			self.assertEqual(day["value"], len({p["employee"] for p in people}))
			self.assertEqual(len(people), len({p["employee"] for p in people}))

	def test_next_7_days_matches_on_leave_and_sql(self):
		today = getdate()
		summary = get_leave_summary(from_date=str(today), to_date=str(today))
		days = summary["charts"]["next_7_days"]["days"]
		self.assertEqual(days[0]["value"], summary["cards"]["on_leave"])
		for day in days:
			expected = frappe.db.sql(
				"""SELECT COUNT(DISTINCT employee) FROM `tabLeave Application`
				WHERE docstatus = 1 AND status = 'Approved' AND from_date <= %s AND to_date >= %s""",
				(day["date"], day["date"]),
			)[0][0]
			self.assertEqual(day["value"], expected, day["date"])

	def test_sick_by_weekday_labels_and_sum(self):
		sick = _approved_in(JUNE["from_date"], JUNE["to_date"], "AND la.leave_type LIKE '%%Sick%%'")
		sick_summary = get_leave_summary(**JUNE)["charts"]["sick_by_weekday"]
		self.assertEqual(
			[p["label"] for p in sick_summary["points"]], ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
		)
		expected = sum(days_in_range(sick, JUNE["from_date"], JUNE["to_date"]).values()) if sick else 0
		self.assertAlmostEqual(sum(p["value"] for p in sick_summary["points"]), expected, delta=0.05)
		one = get_leave_summary(from_date=JUNE["to_date"], to_date=JUNE["to_date"])["charts"]["sick_by_weekday"]
		self.assertEqual(one["note"], "Leave period")
		self.assertEqual(one["to"], JUNE["to_date"])

	def test_summary_speed(self):
		began = time.monotonic()
		get_leave_summary(from_date=str(_default_from_date(getdate())), to_date=str(getdate()))
		self.assertLess(time.monotonic() - began, 2)
