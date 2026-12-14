import time

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from upande_hr.api.hr_dashboard import _allowed_companies
from upande_hr.api.hr_dashboard_recruitment import (
	WATCHLISTS,
	_filters,
	_openings_table,
	_staffing,
	_summary,
	_watchlist,
	applicant_stages,
	get_opening_detail,
	get_recruitment_filter_options,
	get_recruitment_openings,
	get_recruitment_summary,
	get_recruitment_watchlist,
	get_staffing_plan,
)
from upande_hr.api import hr_dashboard_testing as T

HR = T.HR
RESTRICTED = T.RESTRICTED
TODAY = getdate("2026-12-10")
FROM, TO = "2026-01-01", "2026-12-10"
NO_FILTERS = _filters()
CONTACT_KEYS = {"email_id", "phone_number", "applicant_email"}
# Not used by any other test, so timings are not served from a warm cache.
SPEED_FROM, SPEED_TO = "2024-03-05", "2026-07-19"


def summary(from_date=FROM, to_date=TO, **filters):
	return _summary(from_date, to_date, TODAY, {**NO_FILTERS, **filters})


def watchlist(name, **filters):
	return _watchlist(name, TODAY, 0, 5000, {**NO_FILTERS, **filters})


def walk(value):
	"""Every dict key anywhere inside a payload."""
	if isinstance(value, dict):
		for k, v in value.items():
			yield k
			yield from walk(v)
	elif isinstance(value, (list, tuple)):
		for v in value:
			yield from walk(v)


class IntegrationTestRecruitmentApi(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def _sql(self, query, params=None):
		return frappe.db.sql(query, params or {})[0][0]

	def _period_applicants(self):
		return frappe.db.sql_list(
			"select name from `tabJob Applicant` where date(creation) between %s and %s", (FROM, TO)
		)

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
			lambda: get_recruitment_filter_options(),
			lambda: get_recruitment_summary(FROM, TO),
			lambda: get_recruitment_openings(FROM, TO),
			lambda: get_opening_detail("X"),
			lambda: get_staffing_plan(FROM, TO),
			lambda: get_recruitment_watchlist("overdue_openings"),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_restricted_scope(self):
		T.as_restricted(self)
		allowed = _allowed_companies()
		if not allowed:
			self.skipTest("restricted user has no company restriction")
		openings = _openings_table(FROM, TO, TODAY, 0, 500, NO_FILTERS)["rows"]
		self.assertTrue({o["company"] for o in openings} <= set(allowed))
		ids = [o["name"] for o in openings]
		onboardings = watchlist("pending_onboarding")["rows"]
		offers = watchlist("waiting_offers")["rows"]
		self.assertTrue({r["company"] for r in onboardings + offers} <= set(allowed))
		plans = _staffing(FROM, TO, TODAY, None, None)["rows"]
		self.assertTrue({r["company"] for r in plans} <= set(allowed))
		# Applicants are visible only through an opening in an allowed company.
		frappe.set_user("Administrator")
		outside = set(
			frappe.db.sql_list(
				"select name from `tabJob Applicant` where job_title is null or job_title = '' "
				"or job_title not in (select name from `tabJob Opening` where company in %(c)s)",
				{"c": allowed},
			)
		)
		T.as_restricted(self)
		seen = set()
		for o in ids:
			for stage in get_opening_detail(o)["stages"]:
				seen |= {a["name"] for a in stage["applicants"]}
		self.assertFalse(seen & outside)
		inside = self._sql(
			"select count(*) from `tabJob Applicant` a join `tabJob Opening` o on o.name = a.job_title "
			"where date(a.creation) between %s and %s and o.company in %s",
			(FROM, TO, tuple(allowed)),
		)
		self.assertEqual(summary()["cards"]["applicants"], inside)

	def test_unlinked_applicant_hidden_when_restricted(self):
		unlinked = self._sql(
			"""select count(*) from `tabJob Applicant` where date(creation) between %s and %s
			and (job_title is null or job_title = '' or job_title not in (select name from `tabJob Opening`))""",
			(FROM, TO),
		)
		if not unlinked:
			self.skipTest("no applicant without a known opening in the period")
		total = self._sql("select count(*) from `tabJob Applicant` where date(creation) between %s and %s", (FROM, TO))
		self.assertEqual(summary()["cards"]["applicants"], total)
		company = frappe.db.get_value("Job Opening", {}, "company")
		self.assertEqual(
			summary(company=company)["cards"]["applicants"],
			self._sql(
				"select count(*) from `tabJob Applicant` a join `tabJob Opening` o on o.name = a.job_title "
				"where date(a.creation) between %s and %s and o.company = %s",
				(FROM, TO, company),
			),
		)
		T.as_restricted(self)
		if _allowed_companies():
			frappe.set_user("Administrator")
			known = self._sql(
				"select count(*) from `tabJob Applicant` a join `tabJob Opening` o on o.name = a.job_title "
				"where date(a.creation) between %s and %s and o.company in %s",
				(FROM, TO, tuple(_allowed_for(RESTRICTED))),
			)
			T.as_restricted(self)
			self.assertEqual(summary()["cards"]["applicants"], known)

	# ---- funnel and cards

	def test_funnel_monotonic(self):
		result = summary()
		funnel = result["charts"]["funnel"]
		self.assertEqual([p["label"] for p in funnel][0], "Applied")
		self.assertEqual(len(funnel), 6)
		values = [p["value"] for p in funnel]
		self.assertEqual(values, sorted(values, reverse=True))
		self.assertEqual(values[0], result["cards"]["applicants"])
		self.assertIsNone(funnel[0]["pct"])

	def test_funnel_matches_sql(self):
		funnel = {p["label"]: p["value"] for p in summary()["charts"]["funnel"]}
		names = self._period_applicants()
		if not names:
			self.skipTest("no applicants in the period")
		accepted = self._sql(
			"select count(distinct job_applicant) from `tabJob Offer` where docstatus < 2 and status = 'Accepted' "
			"and job_applicant in %(n)s",
			{"n": tuple(names)},
		)
		joined = self._sql(
			"select count(*) from `tabEmployee` where job_applicant in %(n)s", {"n": tuple(names)}
		)
		self.assertEqual(funnel["Accepted"], accepted)
		self.assertEqual(funnel["Joined"], joined)

	def test_applicant_stages_range(self):
		names = self._period_applicants()
		stages = applicant_stages(names)
		self.assertEqual(set(stages), set(names))
		self.assertTrue(all(1 <= s <= 6 for s in stages.values()))

	def test_cards_match_sql(self):
		cards = summary()["cards"]
		self.assertEqual(cards["open_openings"], self._sql("select count(*) from `tabJob Opening` where status = 'Open'"))
		self.assertEqual(
			cards["interviews_awaiting"],
			self._sql(
				"select count(*) from `tabInterview` where docstatus < 2 and status in ('Pending', 'Under Review')"
			),
		)
		self.assertEqual(
			cards["offers_awaiting"],
			self._sql("select count(*) from `tabJob Offer` where docstatus < 2 and status = 'Awaiting Response'"),
		)
		self.assertEqual(
			cards["in_pipeline"],
			self._sql("select count(*) from `tabJob Applicant` where status in ('Open', 'Shortlisted')"),
		)
		self.assertEqual(
			cards["open_requisitions"],
			self._sql("select count(*) from `tabJob Requisition` where status in ('Pending', 'Open & Approved')"),
		)

	def test_time_to_fill(self):
		rows = frappe.db.sql(
			"""select datediff(completed_on, posting_date) from `tabJob Requisition`
			where status = 'Filled' and completed_on is not null and posting_date between %s and %s""",
			(FROM, TO),
		)
		result = summary()
		if not rows:
			self.assertIsNone(result["cards"]["avg_time_to_fill"])
			self.skipTest("no filled requisition in the period")
		days = [r[0] for r in rows]
		self.assertAlmostEqual(result["cards"]["avg_time_to_fill"], sum(days) / len(days), places=1)
		self.assertEqual(len(result["charts"]["days_to_fill"]), len(days))

	def test_weekly_chart_zero_filled(self):
		weeks = summary("2026-12-07", "2026-12-20")["charts"]["applicants_by_week"]
		self.assertEqual([w["label"] for w in weeks], ["07-12", "14-12"])

	# ---- watch lists and tables

	def test_watchlists_match_rules(self):
		for row in watchlist("overdue_openings")["rows"]:
			o = frappe.db.get_value("Job Opening", row["name"], ["status", "closes_on"], as_dict=True)
			self.assertEqual(o.status, "Open")
			self.assertLess(getdate(o.closes_on), TODAY)
		for row in watchlist("stale_interviews")["rows"]:
			i = frappe.db.get_value("Interview", row["name"], ["status", "scheduled_on"], as_dict=True)
			self.assertEqual(i.status, "Pending")
			self.assertLess(getdate(i.scheduled_on), TODAY)
		for row in watchlist("waiting_offers")["rows"]:
			o = frappe.db.get_value("Job Offer", row["name"], ["status", "offer_date"], as_dict=True)
			self.assertEqual(o.status, "Awaiting Response")
			self.assertLess(getdate(o.offer_date), add_days(TODAY, -7))
		for row in watchlist("pending_onboarding")["rows"]:
			o = frappe.db.get_value("Employee Onboarding", row["name"], ["docstatus", "boarding_status"], as_dict=True)
			self.assertEqual(o.docstatus, 1)
			self.assertIn(o.boarding_status, ("Pending", "In Process"))
		for row in watchlist("overdue_requisitions")["rows"]:
			r = frappe.db.get_value("Job Requisition", row["name"], ["status", "expected_by"], as_dict=True)
			self.assertIn(r.status, ("Pending", "Open & Approved"))
			self.assertLess(getdate(r.expected_by), TODAY)
		self.assertEqual(
			watchlist("stale_interviews")["total"],
			self._sql(
				"select count(*) from `tabInterview` where docstatus < 2 and status = 'Pending' and scheduled_on < %s",
				(TODAY,),
			),
		)

	def test_unknown_watchlist(self):
		with self.assertRaises(frappe.ValidationError):
			watchlist("nope")

	def test_no_contact_details(self):
		payloads = [summary(), _openings_table(FROM, TO, TODAY, 0, 500, NO_FILTERS)]
		payloads += [watchlist(name) for name in WATCHLISTS]
		for name in frappe.get_all("Job Opening", pluck="name", limit=6):
			payloads.append(get_opening_detail(name))
		for payload in payloads:
			self.assertFalse(CONTACT_KEYS & set(walk(payload)))

	def test_openings_table(self):
		table = _openings_table(FROM, TO, TODAY, 0, 500, NO_FILTERS)
		open_count = self._sql("select count(*) from `tabJob Opening` where status = 'Open'")
		self.assertGreaterEqual(table["total"], open_count)
		for row in table["rows"]:
			self.assertLessEqual(row["joined"], row["offered"])
			self.assertLessEqual(row["offered"], row["interviewed"])
			self.assertLessEqual(row["interviewed"], row["shortlisted"])
			self.assertLessEqual(row["shortlisted"], row["applicants"])
			self.assertEqual(
				row["overdue"],
				row["status"] == "Open" and bool(row["closes_on"]) and getdate(row["closes_on"]) < TODAY,
			)
		paged = _openings_table(FROM, TO, TODAY, 1, 1, NO_FILTERS)
		self.assertEqual(paged["total"], table["total"])
		self.assertLessEqual(len(paged["rows"]), 1)

	def test_staffing_live_headcount(self):
		# Kaitet checked Kaitet Ltd. / Packer; here the first staffing plan row on the site.
		detail = frappe.db.sql(
			"""SELECT sp.company, d.designation FROM `tabStaffing Plan Detail` d
			JOIN `tabStaffing Plan` sp ON sp.name = d.parent WHERE sp.docstatus < 2 ORDER BY sp.name, d.idx LIMIT 1"""
		)
		if not detail:
			self.skipTest("no staffing plan on this site")
		company, designation = detail[0]
		rows = [
			r
			for r in _staffing(FROM, TO, TODAY, company, designation)["rows"]
			if r["company"] == company and r["designation"] == designation
		]
		if not rows:
			self.skipTest(f"staffing plan for {company} / {designation} is outside the period")
		live = frappe.db.count("Employee", {"status": "Active", "designation": designation, "company": company})
		for r in rows:
			self.assertEqual(r["live_headcount"], live)
			self.assertEqual(r["gap"], r["planned"] - live)

	def test_rehire_pool_matches_designation(self):
		designations = set(
			frappe.db.sql_list("select distinct designation from `tabJob Opening` where status = 'Open'")
		)
		rows = watchlist("rehire_pool")["rows"]
		if not rows:
			self.skipTest("no leaver matches the designation of an Open opening")
		for r in rows:
			e = frappe.db.get_value("Employee", r["employee"], ["status", "designation"], as_dict=True)
			self.assertIn(e.status, ("Left", "Inactive"))
			self.assertIn(e.designation, designations)
		opening = next((o for o in frappe.get_all("Job Opening", fields=["name", "designation"]) if o.designation == rows[0]["designation"]), None)
		detail = get_opening_detail(opening.name)
		for r in detail["rehire_pool"]:
			self.assertEqual(r["designation"], opening.designation)

	def test_rehire_pool_reports_true_total(self):
		designations = frappe.db.sql_list("select distinct designation from `tabJob Opening` where designation is not null")
		best = None
		for o in frappe.get_all("Job Opening", fields=["name", "designation"], filters={"designation": ["is", "set"]}):
			detail = get_opening_detail(o.name)
			self.assertIn("rehire_total", detail)
			self.assertGreaterEqual(detail["rehire_total"], len(detail["rehire_pool"]))
			self.assertLessEqual(len(detail["rehire_pool"]), 50)
			self.assertEqual(detail["rehire_total"] > 50, len(detail["rehire_pool"]) == 50)
			best = best or detail
		if not designations or best is None:
			self.skipTest("no opening with a designation")

	def test_interview_results_by_opening_and_submitted_feedback(self):
		data = summary()["charts"]["interview_results"]
		labels = [r["label"] for r in data]
		self.assertEqual(len(labels), len(set(labels)))
		# Only submitted feedback on interviews scheduled in the period is counted.
		expected = self._sql(
			"""select count(*) from `tabInterview Feedback` f join `tabInterview` i on i.name = f.interview
			where f.docstatus = 1 and i.scheduled_on between %s and %s""",
			(FROM, TO),
		)
		self.assertEqual(sum(r["total"] for r in data), expected)
		# One bar per Job Opening, labelled with its title (plus the ID when titles repeat).
		titles = frappe.db.sql_list("select job_title from `tabJob Opening`")
		for r in data:
			if r["label"] == "Not recorded":
				continue
			self.assertTrue(any(r["label"] == t or r["label"].startswith(f"{t} (") for t in titles))
		repeated = {t for t in titles if titles.count(t) > 1}
		for r in data:
			if r["label"] in repeated:
				self.fail(f"{r['label']} is shared by two openings but has no ID")

	def test_cancelled_and_draft_feedback_not_counted(self):
		fb = frappe.db.sql("select name, interview, docstatus from `tabInterview Feedback` where docstatus = 1 limit 1")
		if not fb:
			self.skipTest("no submitted interview feedback")
		name = fb[0][0]
		base = summary(FROM, TO)["charts"]["interview_results"]
		frappe.db.savepoint("fb")
		try:
			frappe.db.set_value("Interview Feedback", name, "docstatus", 2)
			after = summary(FROM, TO)["charts"]["interview_results"]
			self.assertLessEqual(sum(r["total"] for r in after), sum(r["total"] for r in base))
			frappe.db.set_value("Interview Feedback", name, "docstatus", 0)
			again = summary(FROM, TO)["charts"]["interview_results"]
			self.assertEqual(sum(r["total"] for r in again), sum(r["total"] for r in after))
		finally:
			frappe.db.rollback(save_point="fb")

	# ---- other

	def test_period_validation(self):
		for call in (
			lambda: get_recruitment_summary("", TO),
			lambda: get_recruitment_summary(FROM, None),
			lambda: get_recruitment_summary(TO, FROM),
			lambda: get_recruitment_openings(TO, FROM),
			lambda: get_staffing_plan("", ""),
		):
			with self.assertRaises(frappe.ValidationError):
				call()

	def test_filter_options(self):
		options = get_recruitment_filter_options()
		self.assertEqual(set(options), {"companies", "departments", "designations", "openings"})
		if options["openings"]:
			self.assertEqual(set(options["openings"][0]), {"name", "job_title", "status"})

	def test_speed(self):
		def timed(label, limit, call):
			t = time.perf_counter()
			call()
			took = time.perf_counter() - t
			self.assertLess(took, limit, f"{label} took {took:.2f}s")

		timed("summary", 2, lambda: get_recruitment_summary(SPEED_FROM, SPEED_TO))
		timed("openings", 1, lambda: get_recruitment_openings(SPEED_FROM, SPEED_TO, start=1))
		name = frappe.db.get_value("Job Opening", {}, "name")
		if name:
			timed("detail", 1, lambda: get_opening_detail(name))
		timed("staffing", 1, lambda: get_staffing_plan(SPEED_FROM, SPEED_TO))
		timed("options", 1, lambda: get_recruitment_filter_options())
		for list_name in WATCHLISTS:
			timed(list_name, 1, lambda: get_recruitment_watchlist(list_name, start=1))


def _allowed_for(user):
	frappe.set_user(user)
	try:
		return _allowed_companies()
	finally:
		frappe.set_user("Administrator")
