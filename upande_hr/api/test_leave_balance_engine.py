import random
import time

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, getdate

from hrms.hr.doctype.leave_application.leave_application import get_number_of_leave_days

try:
	from hrms.hr.report.employee_leave_balance.employee_leave_balance import get_balance_details
except ImportError:  # HRMS < the release that split get_data's per-pair body out
	from hrms.hr.doctype.leave_application.leave_application import get_leaves_for_period
	from hrms.hr.report.employee_leave_balance.employee_leave_balance import (
		get_allocated_and_expired_leaves,
		get_opening_balance,
		is_opening_balance_on_allocation_boundary,
	)

	def get_balance_details(employee, leave_type, filters, precision):
		"""HRMS 16.19's Employee Leave Balance figures for one pair: the body of its get_data
		loop, verbatim but for the row dict."""
		leaves_taken = get_leaves_for_period(employee, leave_type, filters.from_date, filters.to_date) * -1
		new_allocation, expired_leaves, carry_forwarded_leaves = get_allocated_and_expired_leaves(
			filters.from_date, filters.to_date, employee, leave_type
		)
		on_allocation_boundary = is_opening_balance_on_allocation_boundary(employee, leave_type, filters)
		opening = get_opening_balance(employee, leave_type, filters, carry_forwarded_leaves, on_allocation_boundary)
		allocated_leaves = new_allocation + carry_forwarded_leaves
		if on_allocation_boundary:
			allocated_leaves -= carry_forwarded_leaves
		row = frappe._dict(
			leaves_allocated=flt(allocated_leaves, precision),
			leaves_expired=flt(expired_leaves, precision),
			opening_balance=flt(opening, precision),
			leaves_taken=flt(leaves_taken, precision),
		)
		row.closing_balance = flt(allocated_leaves + opening - (row.leaves_expired + leaves_taken), precision)
		return row


from upande_hr.api import hr_dashboard_testing as T
from upande_hr.api.leave_balance_engine import (
	FIGURES,
	compute_balances,
	days_in_range,
	pairs_with_ledger_entries,
)

# Kaitet used 01-01-2026; here the start of the current leave period on the site.
DEFAULT_FROM = str(T.leave_period_start())


def _active_employees():
	return frappe.get_all("Employee", filters={"status": "Active"}, pluck="name")


def _hrms(pair, from_date, to_date):
	return get_balance_details(
		pair[0], pair[1], frappe._dict(from_date=from_date, to_date=to_date), 2
	)


class IntegrationTestLeaveBalanceEngine(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.employees = _active_employees()

	def _pairs(self, to_date, count, leave_types=None, seed=42):
		pairs = sorted(pairs_with_ledger_entries(self.employees, to_date))
		if leave_types:
			pairs = [p for p in pairs if p[1] in leave_types]
		if not pairs:
			self.skipTest("no matching leave ledger pairs in site data")
		return random.Random(seed).sample(pairs, min(count, len(pairs)))

	def _assert_matches_hrms(self, pairs, from_date, to_date):
		engine = compute_balances(set(pairs), from_date, to_date)
		self.assertEqual(set(engine), set(pairs))
		for pair in pairs:
			expected = _hrms(pair, from_date, to_date)
			self.assertEqual(set(engine[pair]), set(FIGURES))
			for key in FIGURES:
				self.assertAlmostEqual(
					engine[pair][key], expected[key], delta=0.01, msg=f"{pair} {key}"
				)

	def test_matches_hrms_default_range(self):
		to_date = str(getdate())
		self._assert_matches_hrms(self._pairs(to_date, 40), DEFAULT_FROM, to_date)

	def _signature_pairs(self, where, params=None, limit=15):
		"""Active, non-LWP pairs having a ledger entry matching `where`, deterministic order."""
		rows = frappe.db.sql(
			f"""select distinct l.employee, l.leave_type
			from `tabLeave Ledger Entry` l join `tabLeave Type` t on t.name = l.leave_type
			where l.docstatus = 1 and t.is_lwp = 0 and {where}
			order by l.employee, l.leave_type""",
			params or {},
		)
		active = set(self.employees)
		pairs = [tuple(r) for r in rows if r[0] in active]
		return random.Random(42).sample(pairs, min(limit, len(pairs)))

	def _assert_signature(self, pairs, from_date, to_date, label, minimum=1):
		if not pairs:
			self.skipTest(f"site has no {label} ledger data for active employees")
		self.assertGreaterEqual(len(pairs), minimum, label)
		self._assert_matches_hrms(pairs, from_date, to_date)
		nonzero = sum(
			1 for pair in pairs for key in FIGURES if _hrms(pair, from_date, to_date)[key]
		)
		self.assertGreater(nonzero, 0, f"{label}: every compared figure was zero")

	def test_matches_hrms_mid_year_range(self):
		from_date, to_date = T.last_month()
		pairs = self._pairs(to_date, 25)
		straddlers = self._straddlers(from_date, to_date)
		pairs = list(dict.fromkeys(pairs + straddlers))
		self._assert_matches_hrms(pairs, from_date, to_date)

	def _straddlers(self, from_date, to_date, limit=15):
		return self._signature_pairs(
			"""l.transaction_type = 'Leave Application' and l.leaves < 0
			and ((l.from_date < %(f)s and l.to_date >= %(f)s) or (l.from_date <= %(t)s and l.to_date > %(t)s))""",
			{"f": from_date, "t": to_date},
			limit,
		)

	def test_matches_hrms_straddling_applications(self):
		from_date, to_date = T.last_month()
		pairs = self._straddlers(from_date, to_date)
		self._assert_signature(pairs, from_date, to_date, "straddling application")

	def test_matches_hrms_leave_adjustment(self):
		pairs = self._signature_pairs("l.transaction_type = 'Leave Adjustment'")
		self._assert_signature(pairs, DEFAULT_FROM, str(getdate()), "Leave Adjustment")

	def test_matches_hrms_expired_entries(self):
		pairs = self._signature_pairs("l.is_expired = 1")
		self._assert_signature(pairs, DEFAULT_FROM, str(getdate()), "expired")

	def test_matches_hrms_expired_entries_wide_range(self):
		pairs = self._signature_pairs("l.is_expired = 1")
		self._assert_signature(pairs, "2024-01-01", str(getdate()), "expired")

	def test_matches_hrms_leave_encashment(self):
		pairs = self._signature_pairs("l.transaction_type = 'Leave Encashment'")
		if not pairs:
			self.skipTest("site has no Leave Encashment ledger data for active employees")
		date = frappe.db.get_value(
			"Leave Ledger Entry",
			{"docstatus": 1, "transaction_type": "Leave Encashment", "employee": pairs[0][0]},
			"from_date",
		)
		self._assert_signature(pairs, f"{date.year}-01-01", str(max(date, getdate())), "Leave Encashment")

	def test_matches_hrms_carry_forward_allocations(self):
		pairs = self._signature_pairs("l.is_carry_forward = 1 and l.transaction_type = 'Leave Allocation'")
		self._assert_signature(pairs, DEFAULT_FROM, str(getdate()), "carry-forward allocation")
		# mid-year opening reads the carry-forward branch of get_leave_balance_on
		self._assert_signature(pairs, "2026-04-01", "2026-09-30", "carry-forward allocation")

	def test_matches_hrms_allocation_boundary_pairs(self):
		rows = frappe.db.sql(
			"""select distinct employee, leave_type from `tabLeave Allocation`
			where docstatus = 1 and to_date = '2025-12-31' order by employee, leave_type"""
		)
		active = set(self.employees)
		pairs = [tuple(r) for r in rows if r[0] in active]
		lwp = set(frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name"))
		pairs = [p for p in pairs if p[1] not in lwp]
		pairs = random.Random(42).sample(pairs, min(15, len(pairs)))
		self._assert_signature(pairs, DEFAULT_FROM, str(getdate()), "allocation-boundary")

	def test_matches_hrms_across_allocation_boundary(self):
		pairs = self._pairs("2026-01-31", 30, {"Annual Leave", "Prorata Leave"})
		self._assert_matches_hrms(pairs, "2025-12-01", "2026-01-31")

	def test_matches_hrms_single_day(self):
		self._assert_matches_hrms(self._pairs("2026-03-15", 20), "2026-03-15", "2026-03-15")

	def test_excludes_lwp_types(self):
		lwp = set(frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name"))
		pairs = pairs_with_ledger_entries(self.employees, str(getdate()))
		self.assertTrue(pairs)
		self.assertFalse({lt for _, lt in pairs} & lwp)

	def test_days_in_range_matches_taken(self):
		from_date, to_date = T.last_month()
		active = set(self.employees)
		in_range = frappe.db.sql(
			"""select distinct a.employee, a.leave_type, (a.from_date < %(f)s or a.to_date > %(t)s)
			from `tabLeave Application` a join `tabLeave Type` t on t.name = a.leave_type
			where a.docstatus = 1 and a.status = 'Approved' and t.is_lwp = 0
			and a.from_date <= %(t)s and a.to_date >= %(f)s order by a.employee, a.leave_type""",
			{"f": from_date, "t": to_date},
		)
		in_range = [r for r in in_range if r[0] in active]
		if not in_range:
			self.skipTest("site has no approved applications in 2026-06 for active employees")
		rng = random.Random(42)
		straddle = [(e, lt) for e, lt, s in in_range if s]
		inside = [(e, lt) for e, lt, s in in_range if not s]
		pairs = list(
			dict.fromkeys(
				rng.sample(straddle, min(8, len(straddle))) + rng.sample(inside, min(12, len(inside)))
			)
		)
		engine = compute_balances(set(pairs), from_date, to_date)
		fields = ["name", "employee", "leave_type", "from_date", "to_date", "total_leave_days", "half_day", "half_day_date"]
		compared = 0
		for employee, leave_type in pairs:
			applications = frappe.get_all(
				"Leave Application",
				filters={
					"employee": employee,
					"leave_type": leave_type,
					"docstatus": 1,
					"status": "Approved",
					"from_date": ["<=", to_date],
					"to_date": [">=", from_date],
				},
				fields=fields,
			)
			encashed = frappe.db.sql(
				"""select coalesce(sum(leaves), 0) from `tabLeave Ledger Entry`
				where docstatus = 1 and transaction_type = 'Leave Encashment'
				and employee = %s and leave_type = %s and from_date >= %s and to_date <= %s""",
				(employee, leave_type, from_date, to_date),
			)[0][0]
			total = sum(days_in_range(applications, from_date, to_date).values())
			taken = engine[(employee, leave_type)]["leaves_taken"]
			compared += bool(total)
			# encashment ledger days are negative, so they sit inside leaves_taken
			self.assertAlmostEqual(total, taken + flt(encashed), delta=0.01, msg=f"{employee} {leave_type}")
		self.assertGreater(compared, 0, "no pair had non-zero days in range")

	def test_days_in_range_half_day_outside_clipped_range(self):
		apps = frappe.db.sql(
			"""select a.name, a.employee, a.leave_type, a.from_date, a.to_date, a.total_leave_days,
			a.half_day, a.half_day_date from `tabLeave Application` a
			join `tabLeave Type` t on t.name = a.leave_type
			where a.docstatus = 1 and a.status = 'Approved' and t.is_lwp = 0 and a.half_day = 1
			and a.total_leave_days > 1 and a.half_day_date is not null
			and a.half_day_date > date_add(a.from_date, interval 1 day) order by a.name""",
			as_dict=True,
		)
		if not apps:
			self.skipTest("site has no multi-day half-day applications with a later half-day date")
		app = apps[0]
		first, second = app.from_date, add_days(app.from_date, 1)  # clip excluding half_day_date
		expected = get_number_of_leave_days(app.employee, app.leave_type, first, second, 0, None)
		self.assertEqual(days_in_range([app], first, second)[app.name], expected)
		# HRMS quirk, mirrored: a one-day clip of a fractional application counts 0.5
		self.assertEqual(days_in_range([app], first, first)[app.name], 0.5)

	def test_balances_have_no_negative_zero(self):
		to_date = str(getdate())
		engine = compute_balances(set(self._pairs(to_date, 40)), DEFAULT_FROM, to_date)
		for balance in engine.values():
			for value in balance.values():
				self.assertFalse(value == 0 and str(value).startswith("-"), balance)

	def test_speed_annual_leave_all_active(self):
		to_date = getdate()
		pairs = {
			p for p in pairs_with_ledger_entries(self.employees, to_date) if p[1] == "Annual Leave"
		}
		self.assertTrue(pairs)
		start = time.perf_counter()
		compute_balances(pairs, DEFAULT_FROM, to_date)
		elapsed = time.perf_counter() - start
		print(f"\nAnnual Leave, {len(pairs)} pairs: {elapsed:.2f}s")
		self.assertLess(elapsed, 3)
