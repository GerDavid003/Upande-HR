"""Batched equivalent of HRMS's Employee Leave Balance report (``get_balance_details``).

The HRMS report loops per employee x leave type and takes minutes on a large site. This
module computes the same five figures for many pairs with a handful of grouped queries.
Definitions follow the HRMS code exactly; pairs that hit a case this module does not
batch (see ``_opening_balances``) fall back to HRMS's own per-pair functions, so equality
with HRMS wins over speed.
"""

from collections import defaultdict

import frappe
from frappe.query_builder.functions import Max, Min, Sum
from frappe.utils import add_days, flt, getdate, nowdate

from hrms.hr.doctype.leave_application.leave_application import (
	get_leave_balance_on,
	get_number_of_leave_days,
)

PRECISION = 2
FIGURES = (
	"opening_balance",
	"leaves_allocated",
	"leaves_taken",
	"leaves_expired",
	"closing_balance",
)


def pairs_with_ledger_entries(employees, to_date):
	"""(employee, leave type) pairs with ledger entries up to `to_date`, excluding LWP types."""
	if not employees:
		return set()

	Ledger = frappe.qb.DocType("Leave Ledger Entry")
	LeaveType = frappe.qb.DocType("Leave Type")
	rows = (
		frappe.qb.from_(Ledger)
		.join(LeaveType)
		.on(LeaveType.name == Ledger.leave_type)
		.select(Ledger.employee, Ledger.leave_type)
		.distinct()
		.where(
			(Ledger.docstatus == 1)
			& (Ledger.from_date <= to_date)
			& (Ledger.employee.isin(list(employees)))
			& (LeaveType.is_lwp == 0)
		)
	).run()
	return {tuple(row) for row in rows}


def days_in_range(rows, from_date, to_date):
	"""Days of each Leave Application that fall inside [from_date, to_date], keyed by name.

	Mirrors HRMS `get_leaves_for_period`: an application fully inside the range counts its
	recorded days; one straddling a boundary is re-counted (holiday- and half-day-aware)
	on the dates clipped to the range.
	"""
	from_date, to_date = getdate(from_date), getdate(to_date)
	result = {}
	for row in rows:
		start, end = getdate(row["from_date"]), getdate(row["to_date"])
		if start >= from_date and end <= to_date:
			result[row["name"]] = flt(row["total_leave_days"])
			continue
		if end < from_date or start > to_date:
			result[row["name"]] = 0.0
			continue
		result[row["name"]] = get_number_of_leave_days(
			row["employee"],
			row["leave_type"],
			max(start, from_date),
			min(end, to_date),
			# HRMS derives half-day from the ledger's fractional days, not the application flag;
			# get_number_of_leave_days only counts the half day if its date is in the clipped range
			1 if flt(row["total_leave_days"]) % 1 else 0,
			row.get("half_day_date"),
		)
	return result


def compute_balances(pairs, from_date, to_date):
	"""{(employee, leave_type): {opening_balance, leaves_allocated, leaves_taken,
	leaves_expired, closing_balance}} matching HRMS `get_balance_details` (precision 2)."""
	pairs = set(pairs)
	if not pairs:
		return {}
	from_date, to_date = getdate(from_date), getdate(to_date)
	scope = _Scope(pairs)

	allocated = scope.sum_ledger(
		transaction_types=("Leave Allocation", "Leave Adjustment"),
		is_expired=0,
		is_carry_forward=0,
		date_filter="from_date",
		from_date=from_date,
		to_date=to_date,
	)
	carry_forwarded = scope.sum_ledger(
		transaction_types=("Leave Allocation",),
		is_expired=0,
		is_carry_forward=1,
		date_filter="from_date",
		from_date=from_date,
		to_date=to_date,
	)
	expired = scope.sum_ledger(
		transaction_types=("Leave Allocation",),
		is_expired=1,
		date_filter="either",
		from_date=from_date,
		to_date=to_date,
	)
	on_boundary = _on_allocation_boundary(scope, from_date)
	opening = _opening_balances(
		scope, from_date, [p for p in pairs if not on_boundary[p]], carry_forwarded
	)
	taken = scope.leaves_for_period({p: [(from_date, to_date)] for p in pairs})

	balances = {}
	for pair in pairs:
		new_allocation = allocated.get(pair, 0.0)
		carry = carry_forwarded.get(pair, 0.0)
		if on_boundary[pair]:
			opening_balance, allocated_leaves = carry, new_allocation
		else:
			opening_balance, allocated_leaves = opening[pair], new_allocation + carry
		leaves_taken = taken[pair][0] * -1
		leaves_expired = flt(abs(expired.get(pair, 0.0)), PRECISION)
		closing = allocated_leaves + opening_balance - (leaves_expired + leaves_taken)
		# `+ 0.0` turns a negative zero into 0.0
		balances[pair] = {
			"opening_balance": flt(opening_balance, PRECISION) + 0.0,
			"leaves_allocated": flt(allocated_leaves, PRECISION) + 0.0,
			"leaves_taken": flt(leaves_taken, PRECISION) + 0.0,
			"leaves_expired": leaves_expired + 0.0,
			"closing_balance": flt(closing, PRECISION) + 0.0,
		}
	return balances


class _Scope:
	"""The employees / leave types of a set of pairs, with batched ledger readers."""

	def __init__(self, pairs):
		self.pairs = pairs
		self.employees = sorted({e for e, _ in pairs})
		self.leave_types = sorted({lt for _, lt in pairs})

	def _ledger_query(self, Ledger, *fields):
		return frappe.qb.from_(Ledger).select(*fields).where(
			(Ledger.docstatus == 1)
			& Ledger.employee.isin(self.employees)
			& Ledger.leave_type.isin(self.leave_types)
		)

	def sum_ledger(self, transaction_types, is_expired, date_filter, from_date, to_date, is_carry_forward=None):
		Ledger = frappe.qb.DocType("Leave Ledger Entry")
		query = self._ledger_query(
			Ledger, Ledger.employee, Ledger.leave_type, Sum(Ledger.leaves).as_("total")
		).where(
			Ledger.transaction_type.isin(list(transaction_types)) & (Ledger.is_expired == is_expired)
		)
		if is_carry_forward is not None:
			query = query.where(Ledger.is_carry_forward == is_carry_forward)
		in_from = Ledger.from_date[from_date:to_date]
		query = query.where(in_from | Ledger.to_date[from_date:to_date] if date_filter == "either" else in_from)
		rows = query.groupby(Ledger.employee, Ledger.leave_type).run()
		return {(e, lt): flt(total) for e, lt, total in rows if (e, lt) in self.pairs}

	def leaves_for_period(self, requests):
		"""HRMS `get_leaves_for_period` for many (pair -> [(from, to), ...]) at once.

		Returns {pair: [days for each range]} (negative numbers, as in the ledger)."""
		ranges = [r for rs in requests.values() for r in rs if r[0] is not None and r[1] is not None]
		entries = defaultdict(list)
		if ranges:
			Ledger = frappe.qb.DocType("Leave Ledger Entry")
			rows = (
				self._ledger_query(
					Ledger,
					Ledger.employee,
					Ledger.leave_type,
					Ledger.from_date,
					Ledger.to_date,
					Ledger.leaves,
					Ledger.transaction_name,
					Ledger.transaction_type,
					Ledger.is_expired,
				)
				.where(
					((Ledger.leaves < 0) | (Ledger.is_expired == 1))
					& (Ledger.from_date <= max(r[1] for r in ranges))
					& (Ledger.to_date >= min(r[0] for r in ranges))
				)
				.run(as_dict=True)
			)
			for row in rows:
				entries[(row.employee, row.leave_type)].append(row)

		half_day_dates = {}
		result = {}
		for pair, pair_ranges in requests.items():
			values = []
			for start, end in pair_ranges:
				values.append(
					self._period(pair, entries.get(pair, ()), start, end, half_day_dates)
					if start is not None and end is not None
					else 0.0
				)
			result[pair] = values
		return result

	@staticmethod
	def _period(pair, entries, start, end, half_day_dates):
		start, end = getdate(start), getdate(end)
		days = 0.0
		for entry in entries:
			if not (entry.from_date <= end and entry.to_date >= start):
				continue
			inclusive = entry.from_date >= start and entry.to_date <= end
			if inclusive and entry.transaction_type == "Leave Encashment":
				days += entry.leaves
			elif entry.transaction_type == "Leave Application":
				if inclusive:
					days += entry.leaves
					continue
				half_day, half_day_date = 0, None
				if entry.leaves % 1:
					half_day = 1
					if entry.transaction_name not in half_day_dates:
						half_day_dates[entry.transaction_name] = frappe.db.get_value(
							"Leave Application", entry.transaction_name, "half_day_date"
						)
					half_day_date = half_day_dates[entry.transaction_name]
				days += (
					get_number_of_leave_days(
						pair[0],
						pair[1],
						max(entry.from_date, start),
						min(entry.to_date, end),
						half_day,
						half_day_date,
					)
					* -1
				)
		return days


def _on_allocation_boundary(scope, from_date):
	"""HRMS `is_opening_balance_on_allocation_boundary` for every pair."""
	Allocation = frappe.qb.DocType("Leave Allocation")
	rows = (
		frappe.qb.from_(Allocation)
		.select(Allocation.employee, Allocation.leave_type, Max(Allocation.to_date))
		.where(
			(Allocation.docstatus == 1)
			& (Allocation.to_date < from_date)
			& Allocation.employee.isin(scope.employees)
			& Allocation.leave_type.isin(scope.leave_types)
		)
		.groupby(Allocation.employee, Allocation.leave_type)
		.run()
	)
	last_to_date = {(e, lt): d for e, lt, d in rows}
	opening_date = add_days(from_date, -1)
	return {
		pair: bool(last_to_date.get(pair)) and getdate(last_to_date[pair]) == getdate(opening_date)
		for pair in scope.pairs
	}


def _opening_balances(scope, from_date, pairs, carry_forwarded):
	"""Batched `get_leave_balance_on(employee, leave_type, from_date - 1)` for `pairs`.

	Follows `get_leave_balance_on` / `get_remaining_leaves` branch for branch. Pairs whose
	data does not fit the batched reading (several distinct carry-forward expiries or
	several manual-expiry entries, where HRMS silently takes an arbitrary first row) fall
	back to HRMS itself.
	"""
	if not pairs:
		return {}
	date = add_days(from_date, -1)
	sub = _Scope(set(pairs))
	records = _allocation_records(sub, date)
	cf_expiries = _cf_expiries(sub)
	manual_expiries = _manual_expiries(sub)

	opening, fallback, requests, plan = {}, [], {}, {}
	today = getdate(nowdate())
	for pair in pairs:
		record = records.get(pair)
		if not record:
			opening[pair] = 0.0  # HRMS: no allocation covers the date -> nothing to balance
			continue
		expiries = {d for d in cf_expiries.get(pair, ()) if record.from_date <= d <= today}
		manual = [
			leaves
			for start, end, leaves in manual_expiries.get(pair, ())
			if start >= record.from_date and end < date
		]
		if len(expiries) > 1 or len(manual) > 1:
			fallback.append(pair)
			continue
		cf_expiry = next(iter(expiries), None)
		plan[pair] = (record, cf_expiry, flt(manual[0]) if manual else 0.0)
		if cf_expiry and record.unused_leaves:
			requests[pair] = [
				(record.from_date, cf_expiry),
				(add_days(cf_expiry, 1), record.to_date),
			]
		else:
			requests[pair] = [(record.from_date, date)]

	periods = sub.leaves_for_period(requests)
	for pair, (record, cf_expiry, manual) in plan.items():
		if cf_expiry and record.unused_leaves:
			cf_taken, new_taken = periods[pair][0], periods[pair][1]
			if abs(cf_taken) > record.unused_leaves:
				new_taken += -(abs(cf_taken) - record.unused_leaves)
				cf_taken = -record.unused_leaves
			cf_leaves = 0 if getdate(date) > getdate(cf_expiry) else flt(record.unused_leaves) + flt(cf_taken)
			opening[pair] = flt(record.new_leaves) + flt(new_taken) + flt(cf_leaves) + manual
		else:
			opening[pair] = flt(record.total) + flt(periods[pair][0]) + manual

	for pair in fallback:
		opening[pair] = flt(get_leave_balance_on(pair[0], pair[1], date))
	return opening


def _allocation_records(scope, date):
	"""HRMS `get_leave_allocation_records` for many pairs, as {pair: _dict}."""
	Ledger = frappe.qb.DocType("Leave Ledger Entry")
	LeaveAllocation = frappe.qb.DocType("Leave Allocation")
	LeaveAdjustment = frappe.qb.DocType("Leave Adjustment")
	cf_case = frappe.qb.terms.Case().when(Ledger.is_carry_forward == "1", Ledger.leaves).else_(0)
	new_case = frappe.qb.terms.Case().when(Ledger.is_carry_forward == "0", Ledger.leaves).else_(0)
	rows = (
		frappe.qb.from_(Ledger)
		.left_join(LeaveAllocation)
		.on(Ledger.transaction_name == LeaveAllocation.name)
		.left_join(LeaveAdjustment)
		.on(Ledger.transaction_name == LeaveAdjustment.name)
		.select(
			Sum(cf_case).as_("cf_leaves"),
			Sum(new_case).as_("new_leaves"),
			Min(Ledger.from_date).as_("from_date"),
			Max(Ledger.to_date).as_("to_date"),
			Ledger.leave_type,
			Ledger.employee,
		)
		.where(
			(Ledger.from_date <= date)
			& (Ledger.docstatus == 1)
			& Ledger.transaction_type.isin(["Leave Allocation", "Leave Adjustment"])
			& Ledger.employee.isin(scope.employees)
			& Ledger.leave_type.isin(scope.leave_types)
			& (Ledger.is_expired == 0)
			& (Ledger.is_lwp == 0)
			& (
				((Ledger.is_carry_forward == 0) & (Ledger.to_date >= date))
				| (
					(Ledger.is_carry_forward == 1)
					& (
						Ledger.to_date.between(LeaveAllocation.from_date, LeaveAllocation.to_date)
						| Ledger.to_date.between(LeaveAdjustment.from_date, LeaveAdjustment.to_date)
					)
					& ((LeaveAllocation.from_date <= date) | (LeaveAdjustment.from_date <= date))
					& ((date <= LeaveAllocation.to_date) | (date <= LeaveAdjustment.to_date))
				)
			)
		)
		.groupby(Ledger.employee, Ledger.leave_type)
		.run(as_dict=True)
	)
	return {
		(r.employee, r.leave_type): frappe._dict(
			from_date=r.from_date,
			to_date=r.to_date,
			total=flt(r.cf_leaves) + flt(r.new_leaves),
			unused_leaves=r.cf_leaves,
			new_leaves=r.new_leaves,
		)
		for r in rows
		if (r.employee, r.leave_type) in scope.pairs
	}


def _cf_expiries(scope):
	Ledger = frappe.qb.DocType("Leave Ledger Entry")
	rows = (
		scope._ledger_query(Ledger, Ledger.employee, Ledger.leave_type, Ledger.to_date)
		.where((Ledger.is_carry_forward == 1) & (Ledger.transaction_type == "Leave Allocation"))
		.distinct()
		.run()
	)
	result = defaultdict(set)
	for employee, leave_type, to_date in rows:
		result[(employee, leave_type)].add(getdate(to_date))
	return result


def _manual_expiries(scope):
	Ledger = frappe.qb.DocType("Leave Ledger Entry")
	rows = (
		scope._ledger_query(
			Ledger, Ledger.employee, Ledger.leave_type, Ledger.from_date, Ledger.to_date, Ledger.leaves
		)
		.where(
			(Ledger.transaction_type == "Leave Allocation")
			& (Ledger.is_expired == 1)
			& (Ledger.is_carry_forward == 0)
		)
		.run()
	)
	result = defaultdict(list)
	for employee, leave_type, start, end, leaves in rows:
		result[(employee, leave_type)].append((start, end, leaves))
	return result
