import time

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate

from upande_hr.api.hr_dashboard import _allowed_companies
from upande_hr.api.hr_dashboard_leave_balances import _default_from_date
from upande_hr.api.hr_dashboard_leave import (
	BUCKETS,
	get_leave_application_detail,
	get_leave_applications,
	get_leave_filter_options,
)

HR = "teddy@upande.com"
RESTRICTED = "pkiarie@karenroses.com"
WIDE = {"from_date": "2025-01-01", "to_date": "2027-12-31"}


def _bucket(state, status, docstatus):
	"""Independent statement of the bucket spec (first match wins)."""
	if docstatus == 1 and status == "Approved":
		return "approved"
	if docstatus == 2 or state == "Cancelled":
		return "cancelled"
	if status == "Rejected" or state == "Rejected":
		return "rejected"
	if state in ("Pending Verification", "Verified", "Pending Approval"):
		return state.lower().replace(" ", "_")
	return "draft"


def _all_rows(**kwargs):
	return get_leave_applications(page_length=500, **kwargs)


class IntegrationTestLeaveApi(IntegrationTestCase):
	def setUp(self):
		frappe.set_user(HR)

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
			("Approved by HR", 1, "Approved", "approved", True),
			("Draft", 0, "Rejected", "rejected", False),
			("Draft", 0, "Approved", "draft", False),
		)
		for state, docstatus, status, bucket, legacy in cases:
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
			self.assertEqual(match[0]["legacy"], legacy)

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
		farm = frappe.db.sql(
			"""SELECT custom_farm FROM `tabLeave Application` WHERE custom_farm IS NOT NULL
			AND custom_farm != '' GROUP BY custom_farm ORDER BY COUNT(*) DESC LIMIT 1"""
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
		expected = {
			f[0]
			for f in frappe.db.sql(
				"SELECT DISTINCT custom_farm FROM `tabLeave Application` WHERE company = %s", company
			)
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
		frappe.set_user(RESTRICTED)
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
