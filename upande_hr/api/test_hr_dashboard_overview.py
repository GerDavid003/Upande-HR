import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from upande_hr.api.hr_dashboard_overview import _context, _workforce
from upande_hr.api.hr_dashboard_tenure import get_tenure_summary
from upande_hr.api.leaver_engine import headcount_at

HR = "teddy@upande.com"
TODAY = getdate("2026-12-10")
FROM, TO = "2025-12-11", "2026-12-10"


def workforce(from_date=FROM, to_date=TO, company=None, farm=None, today=TODAY, state_only=False):
	return _workforce(_context(from_date, to_date, company, farm, today, state_only))


class IntegrationTestOverviewWorkforce(IntegrationTestCase):
	def setUp(self):
		frappe.set_user(HR)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.response.clear()

	def _nonempty(self, **kw):
		wf = workforce(**kw)
		if not wf["tiles"]["headcount"]["value"]:
			self.skipTest("no active employees in scope")
		return wf

	def test_headcount_matches_tenure(self):
		for company in (None, "Karen Roses"):
			wf = workforce(company=company)
			cards = get_tenure_summary(FROM, TO, company=company)["cards"]
			self.assertEqual(wf["tiles"]["headcount"]["value"], cards["active"])

	def test_exits_turnover_match_tenure(self):
		for company in (None, "Karen Roses"):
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
		self.assertEqual(
			bridge["end"],
			headcount_at(ctx["to"], ctx["active_all"], ctx["leavers"], ctx["info"], ctx["start"]),
		)

	def test_flow_by_month(self):
		wf = workforce()
		self.assertEqual(len(wf["flow_by_month"]), 13)
		self.assertEqual(sum(m["joiners"] for m in wf["flow_by_month"]), wf["tiles"]["joiners"]["value"])
		self.assertEqual(sum(m["exits"] for m in wf["flow_by_month"]), wf["tiles"]["exits"]["value"])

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
