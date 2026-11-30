# Contract & Leave Setup Prompt Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prompt HR, with one dialog, to create an employee's contract and Leave Policy Assignment (LPA) when the employee is first saved, and to assign leave again after a contract renewal or confirmation.

**Architecture:** One server module (`upande_hr/contracts/leave_setup.py`) computes what the dialog should show (`get_setup_context`) and creates+submits the records atomically (`setup_contract_and_leave`). One shared client file builds the dialog; small form scripts on Employee and Employee Contract open it at the right moments. Client scripts are wired with `doctype_js` so they vanish on uninstall.

**Tech Stack:** Frappe v16 / ERPNext v16 / HRMS v16, Python, Frappe desk JS (`frappe.ui.Dialog`).

**Spec:** `docs/superpowers/specs/2026-11-30-contract-leave-setup-design.md`

## Global Constraints

- Nothing destructive in install/uninstall hooks; this feature adds no install/uninstall code (no records to clean). Never run `bench uninstall-app` (even `--dry-run`).
- No role restrictions: use normal doctype permissions (`doc.insert()` / `doc.submit()` without `ignore_permissions`).
- Dates-based-on option labels, exactly: `Contract Dates`, `Confirmation Date`, `Joining Date`, `Leave Period`.
- `Contract Dates` / `Confirmation Date` → LPA `assignment_based_on` = "" with explicit `effective_from`/`effective_to`; `Joining Date` / `Leave Period` → the same HRMS value.
- Contract end date from duration: start + N months − 1 day (same as the contract form).
- Joining-date default To: HRMS's `get_last_day(add_months(date_of_joining, 12))`.
- Confirmation default To: `to_date` of the Leave Period (company = employee's company, `is_active` = 1) covering From; else From + 12 months − 1 day.
- Gap rule: From = max(event date, day after the latest submitted LPA whose `effective_to` ≥ event date). Nothing to assign when From > To.
- Tests extend `hrms.tests.utils.HRMSTestSuite`; run with `bench --site otieno.local run-tests --module <module>` from `/home/david/frappe/my-bench`.
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. Employee whose Date of Joining is in the future: "needs leave" must not be true just because no LPA covers *today* when one already starts at joining — the check is "no submitted LPA with `effective_to` ≥ today" (Task 1 test `test_context_future_joiner_with_lpa_does_not_need_leave`).
2. LPA submission fails after the contract was created (overlap, missing permission): no contract may remain (Task 1 `test_setup_is_atomic_on_lpa_failure`).
3. Employee's company has no active Leave Period: context must return `default_leave_period = None` and confirmation To falls back to +12 months − 1 day, not crash (Task 1 `test_context_confirmation_without_leave_period`).
4. Renewal fully covered by an existing LPA: no prompt (`needs_leave` False) (Task 1 `test_context_renewal_fully_covered`).
5. Calling `setup_contract_and_leave` with neither part: clear error, nothing created (Task 1 `test_setup_requires_contract_or_leave`).

---

### Task 1: Server — context and atomic creation

**Files:**
- Create: `upande_hr/contracts/leave_setup.py`
- Test: `upande_hr/contracts/test_leave_setup.py`

**Interfaces:**
- Consumes: `upande_hr.contracts.sync.get_latest_contract(employee) -> dict | None`; Employee Contract doctype (fields `employee, employment_type, start_date, duration_months, end_date, previous_contract, status, confirmation_date`).
- Produces (both `@frappe.whitelist()`):
  - `get_setup_context(employee: str, event: str = "setup", contract: str | None = None) -> dict`. `event` ∈ `setup | renewal | confirmation`; `contract` = the renewal contract (renewal) or the confirmed contract (confirmation). Returns keys:
    `employee, employee_name, company, date_of_joining`,
    `needs_contract` (setup only: no submitted contract AND no `final_confirmation_date`; always False for other events),
    `needs_leave` (setup: no submitted LPA with `effective_to` ≥ today; renewal/confirmation: `proposed_from <= proposed_to`),
    `latest_contract` (`{name, start_date, end_date, employment_type}` or None),
    `current_lpa` (latest submitted LPA by `effective_to`: `{name, leave_policy, effective_from, effective_to}` or None),
    `leave_covered_until` (max `effective_to` of submitted LPAs, or None),
    `basis_options` (setup/renewal: `["Contract Dates", "Joining Date", "Leave Period"]`; confirmation: `["Confirmation Date", "Leave Period", "Joining Date"]`),
    `default_basis` (setup with a contract to create or an existing latest contract, and renewal: `Contract Dates`; setup without any contract: `Leave Period`; confirmation: `Leave Period`),
    `proposed_from, proposed_to` (gap-adjusted dates for the Contract Dates / Confirmation Date basis; setup without existing contract: None),
    `joining_to` (HRMS default To for Joining Date),
    `default_leave_period` (name of active period for the company covering `proposed_from`, else covering today, else None).
  - `setup_contract_and_leave(employee: str, contract: dict | str | None = None, leave: dict | str | None = None) -> dict` — `contract` keys `employment_type, start_date, duration_months, end_date`; `leave` keys `leave_policy, basis, leave_period, effective_from, effective_to`. JSON strings accepted (`frappe.parse_json`). Creates+submits the contract first, then the LPA; returns `{"contract": name | None, "leave_policy_assignment": name | None}`. Wrap both in `frappe.db.savepoint("uhr_setup")`; on any exception roll back to it and re-raise.

- [ ] **Step 1: Write the failing tests** in `test_leave_setup.py` (class `TestLeaveSetup(HRMSTestSuite)`). Setup: ensure Employment Types `Contract`, `Permanent`; `employee = get_employee()` (from `hrms.hr.doctype.attendance_request.test_attendance_request`) with `date_of_joining` = `2026-01-01`, status Active, `final_confirmation_date` None; delete that employee's Employee Contracts and LPAs (cancel submitted ones via `frappe.db.delete` is fine in tests); a leave type via `create_leave_type(leave_type_name="UHR Setup Leave", ...)` and policy via `create_leave_policy(leave_type=..., annual_allocation=12)` then `.submit()`; delete Leave Periods for the employee's company and create one with `create_leave_period("2026-01-01", "2026-12-31", company)`. Tests (fixed dates; patch `frappe.utils.today`-dependent checks by choosing dates relative to `today()` where "today" matters):
  - `test_context_new_employee_needs_both` → `needs_contract` and `needs_leave` True, `default_basis == "Contract Dates"` (a contract is to be created), `basis_options == ["Contract Dates", "Joining Date", "Leave Period"]`.
  - `test_context_confirmation_date_without_contract_does_not_need_contract` → set `final_confirmation_date`; `needs_contract` False.
  - `test_context_expired_lpa_needs_leave` → submitted LPA ending yesterday → `needs_leave` True; ending today → False.
  - `test_context_future_joiner_with_lpa_does_not_need_leave` → DOJ = today+30, LPA from DOJ to DOJ+364 → `needs_leave` False.
  - `test_context_renewal_gap_after_current_lpa` → contract #1 2026-01-01..2026-03-31, renewal 2026-04-01..2026-06-30, LPA (blank basis) 2026-01-01..2026-04-30 → `proposed_from == 2026-05-01`, `proposed_to == 2026-06-30`, `needs_leave` True, `default_basis == "Contract Dates"`.
  - `test_context_renewal_fully_covered` → LPA 2026-01-01..2026-12-31 → `needs_leave` False.
  - `test_context_confirmation_to_end_of_leave_period` → confirmed contract with `confirmation_date` 2026-04-01, no LPA → `proposed_from == 2026-04-01`, `proposed_to == 2026-12-31`, `basis_options[0] == "Confirmation Date"`, `default_basis == "Leave Period"`, `default_leave_period` = the created period.
  - `test_context_confirmation_without_leave_period` → delete periods → `proposed_to == 2027-03-31`, `default_leave_period is None`.
  - `test_setup_creates_and_submits_both` → contract `{employment_type: "Contract", start_date: 2026-01-01, duration_months: 3}` + leave `{leave_policy, basis: "Contract Dates", effective_from: 2026-01-01, effective_to: 2026-03-31}` → contract docstatus 1, status Active, end 2026-03-31; LPA docstatus 1, `assignment_based_on` "", dates as sent; Employee `contract_end_date` 2026-03-31.
  - `test_setup_leave_period_basis` → leave only, basis Leave Period + period → LPA `assignment_based_on == "Leave Period"`, dates 2026-01-01..2026-12-31.
  - `test_setup_joining_date_basis` → basis Joining Date → `effective_from == date_of_joining`.
  - `test_setup_is_atomic_on_lpa_failure` → existing submitted LPA 2026-01-01..2026-12-31; call with contract + overlapping leave → raises `frappe.ValidationError`; no Employee Contract exists for the employee.
  - `test_setup_requires_contract_or_leave` → both None → raises `frappe.ValidationError`.
  - `test_reassign_after_expiry` → LPA 2026-01-01..2026-03-31 exists; leave-only with Contract Dates basis 2026-04-01..2026-06-30 succeeds.

- [ ] **Step 2: Run to verify failure**
Run: `bench --site otieno.local run-tests --module upande_hr.contracts.test_leave_setup`
Expected: errors (module `upande_hr.contracts.leave_setup` not found).

- [ ] **Step 3: Implement `leave_setup.py`** per the Interfaces block. Validate `event` and `basis` values (throw on unknown). For `Contract Dates`/`Confirmation Date` basis require both dates. Map basis → `assignment_based_on` per Global Constraints; for `Leave Period` set `leave_period`; for `Joining Date` pass `effective_to` if given (HRMS fills From).

- [ ] **Step 4: Run tests to verify pass**, plus the existing modules (no regressions): `upande_hr.contracts.test_reminders`, `upande_hr.contracts.test_backfill`, `upande_hr.upande_hr.doctype.employee_contract.test_employee_contract`. Expected: all OK.

- [ ] **Step 5: Commit** `feat: contract & leave setup server API`.

### Task 2: Client — setup dialog and prompts

**Files:**
- Create: `upande_hr/public/js/contract_leave_setup.js` (defines `upande_hr.contract_leave_setup.open(frm_or_employee, {event, contract, on_done})`)
- Create: `upande_hr/public/js/employee.js`
- Modify: `upande_hr/hooks.py` — `doctype_js = {"Employee": ["public/js/contract_leave_setup.js", "public/js/employee.js"], "Employee Contract": "public/js/contract_leave_setup.js"}`
- Modify: `upande_hr/upande_hr/doctype/employee_contract/employee_contract.js`

**Interfaces:**
- Consumes: Task 1 `get_setup_context`, `setup_contract_and_leave` (method paths `upande_hr.contracts.leave_setup.<name>`).
- Produces: `upande_hr.contract_leave_setup.open(employee: string, opts: {event?: "setup"|"renewal"|"confirmation", contract?: string, on_done?: fn})`.

- [ ] **Step 1: Dialog** (`frappe.provide("upande_hr.contract_leave_setup")`). Calls `get_setup_context`; for renewal/confirmation, if `!ctx.needs_leave` do nothing (optionally `frappe.show_alert` "Leave already covered until …"). Fields: Section "Contract" (hidden unless event = setup): `create_contract` Check (default `ctx.needs_contract`), `employment_type` Link Employment Type, `start_date` Date (default `ctx.date_of_joining`), `duration_months` Int, `end_date` Date — all `depends_on: create_contract`, and start/duration recompute end (start + N months − 1 day). Section "Leave": `assign_leave` Check (default `ctx.needs_leave`; hidden and forced on for renewal/confirmation), `leave_policy` Link Leave Policy filtered `docstatus = 1`, `basis` Select (`ctx.basis_options`, default `ctx.default_basis`), `leave_period` Link Leave Period filtered `{company: ctx.company, is_active: 1}` (shown only for Leave Period, default `ctx.default_leave_period`), `effective_from`/`effective_to` Date, an HTML note when `ctx.current_lpa` ("Current assignment {name} ({policy}) runs to {date}; the new one starts after it."). Date filling on basis/contract change: Contract Dates → from = contract-in-dialog start (or `ctx.proposed_from` when not creating one), to = contract end (or `ctx.proposed_to`), then apply gap rule with `ctx.leave_covered_until`; Confirmation Date → `ctx.proposed_from/to`; Joining Date → from = `ctx.date_of_joining` (read-only), to = `ctx.joining_to`; Leave Period → dates from the selected period (fetch `from_date,to_date`), read-only. Secondary "Skip" closes; primary "Create" sends only the ticked parts to `setup_contract_and_leave` (freeze), then alerts names created, hides, calls `on_done`.
- [ ] **Step 2: `employee.js`**: `before_save`/`validate` remember `frm.__uhr_was_new = frm.is_new()`; `after_save`: if was new and `status == "Active"` → `open(frm.doc.name, {event: "setup", on_done: () => frm.reload_doc()})`. `refresh`: if saved and Active, call `get_setup_context` and add button "Set up Contract & Leave" when `needs_contract || needs_leave`.
- [ ] **Step 3: `employee_contract.js`**: add `on_submit(frm)` → if `frm.doc.previous_contract` open with `{event: "renewal", contract: frm.doc.name}`; in the Confirm dialog callback, after `frm.reload_doc()`, open with `{event: "confirmation", contract: frm.doc.name}`.
- [ ] **Step 4: Verify in the browser** on `http://otieno.local:8001` (user's session; run `bench --site otieno.local clear-cache` first): (a) new Employee saved → dialog; Create with contract + Contract Dates → contract and LPA submitted; (b) Employee button hidden afterwards, shown after the LPA is cancelled; (c) Renew that contract and submit → leave-only dialog with From = day after the LPA end; (d) Confirm as Permanent → leave-only dialog defaulting to Leave Period. Requires a submitted Leave Policy and an active Leave Period on otieno.local (create test ones named "UHR Demo Policy" / for the employee's company if missing, and tell the user).
- [ ] **Step 5: Commit** `feat: contract & leave setup dialog on Employee, renewal and confirmation`.

### Task 3: Port to kaitet-bench

- [ ] **Step 1:** In `/home/david/frappe/kaitet-bench/apps/upande_hr` (branch `upande-kaitet`, clean tree), create branch `feature/contract-leave-setup`, cherry-pick this feature's commits from my-bench (`git fetch /home/david/frappe/my-bench/apps/upande_hr feature/contract-leave-setup`). Resolve `hooks.py` conflicts by keeping both apps' entries.
- [ ] **Step 2:** `bench --site david.local migrate` is not needed (no schema); run `bench --site david.local clear-cache`. Kaitet tests cannot bootstrap (ERPNext test-company setup fails); verify with a rolled-back script that calls `get_setup_context` and `setup_contract_and_leave` on a real Active employee with Kaitet's Leave Period, stubbing `frappe.db.commit`, then `frappe.db.rollback()`; confirm counts unchanged.
- [ ] **Step 3:** Fast-forward `upande-kaitet` only if the user asks; otherwise leave the branch.
