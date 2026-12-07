# HR Dashboard — Leave Balances Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a "Leave Balances" tab to `/hr-dashboard`: per employee × leave type Opening / Allocated / Taken / Expired / Closing for a date range, negative flag, drill-down to leave applications, Excel export.

**Architecture:** A batched balance engine reproduces HRMS's Employee Leave Balance report figures from `tabLeave Ledger Entry` for many pairs at once (falling back to HRMS per-pair functions only for edge cases). A section API module wraps it with filters, scoping, drill-down and export; a section script renders it in the existing shell.

**Tech Stack:** Frappe/ERPNext + HRMS (kaitet-bench, site `david.local`), Python `IntegrationTestCase`, vanilla JS + CSS, `frappe.utils.xlsxutils.make_xlsx`.

**Spec:** `docs/superpowers/specs/2026-12-07-hr-dashboard-leave-balances-design.md`

## Global Constraints

- Work on branch `feat/hr-dashboard-leave-balances` off `upande-kaitet`.
- HR Managers only: every whitelisted method calls `check_hr_manager()` (from `upande_hr.api.hr_dashboard`).
- Company scoping via `_company_conditions()` on every employee read, option list, drill-down and export; employees read with `frappe.get_list` (permission-aware).
- Only **Active** employees; `is_lwp` leave types excluded everywhere.
- Figures must equal HRMS `hrms.hr.report.employee_leave_balance.employee_leave_balance.get_balance_details(employee, leave_type, frappe._dict(from_date=…, to_date=…), precision=2)` within **0.01** days. Where the spec's prose and the HRMS code differ, follow the HRMS code. Equality beats speed.
- Speed: default view (Annual Leave, all employees) < 3 s; "All leave types" < 10 s (in-process).
- Rows with all five figures 0 are hidden (as HRMS does).
- Defaults: From = start of the current leave period (1 Jan 2026 on this site), To = today (`frappe.utils.getdate()`); Leave Type = "Annual Leave".
- From = To allowed; From > To → `frappe.ValidationError` from the API and a message (no reload) in the UI.
- Sort: Full Name ascending, then Employee ID, then Leave Type. Page size 50.
- Numbers shown with at most 2 decimals.
- No new DB fields/doctypes.
- Tests: `bench --site david.local run-tests --module <module>` from `/home/david/frappe/kaitet-bench`.
- Commit trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. Applications straddling From or To (e.g. range 2026-06-01 → 2026-06-30) must pro-rate Taken exactly as HRMS — Task 1 test.
2. Ranges crossing an allocation boundary (2025-12-01 → 2026-01-31) with carry-forward (Annual / Prorata Leave) must match HRMS Opening/Allocated — Task 1 test.
3. A company-restricted HR Manager must not reach another company's employee via drill-down or export — Task 2 test.
4. From > To must be rejected, not silently return nothing — Task 2 test.
5. The drill-down's "Days in Range" per leave type must sum to the table's Taken (excluding encashments) — Task 2 test.

---

### Task 1: Batched balance engine

**Files:**
- Create: `upande_hr/api/leave_balance_engine.py`
- Test: `upande_hr/api/test_leave_balance_engine.py`

**Interfaces:**
- Produces:
  - `pairs_with_ledger_entries(employees: list[str], to_date) -> set[tuple[str, str]]` — same semantics as HRMS `get_pairs_with_ledger_entries`, minus `is_lwp` leave types.
  - `compute_balances(pairs: set[tuple[str, str]], from_date, to_date) -> dict[tuple[str, str], dict]` — value keys exactly `opening_balance, leaves_allocated, leaves_taken, leaves_expired, closing_balance` (floats, rounded to 2), matching HRMS `get_balance_details`.
  - `days_in_range(rows: list[dict], from_date, to_date) -> dict[str, float]` — for Leave Application rows (`name, employee, leave_type, from_date, to_date, total_leave_days, half_day, half_day_date`), the days falling inside the range: `total_leave_days` when fully inside, else HRMS `get_number_of_leave_days` on the clipped dates (same as HRMS `get_leaves_for_period`). Keyed by application name.

- [ ] **Step 1: Write failing tests** (reference = HRMS `get_balance_details(emp, lt, frappe._dict(from_date=f, to_date=t), 2)`; compare all five keys with `assertAlmostEqual(..., delta=0.01)`; sample pairs with a fixed `random.Random(42)` from `pairs_with_ledger_entries` over Active employees):
  - `test_matches_hrms_default_range`: 2026-01-01 → today, 40 random pairs across all non-LWP types.
  - `test_matches_hrms_mid_year_range`: 2026-06-01 → 2026-06-30, 40 pairs including ≥5 whose applications straddle 06-01 or 06-30 (select them from Leave Ledger Entry; skip that part if none).
  - `test_matches_hrms_across_allocation_boundary`: 2025-12-01 → 2026-01-31, 30 pairs of Annual Leave / Prorata Leave.
  - `test_matches_hrms_single_day`: from = to = 2026-03-15, 20 pairs.
  - `test_excludes_lwp_types`: no pair's leave type has `is_lwp=1`.
  - `test_days_in_range_matches_taken`: for 20 pairs, sum of `days_in_range` over that employee's approved submitted applications of that type overlapping the range == `leaves_taken` minus Leave Encashment ledger days in range (delta 0.01).
  - `test_speed_annual_leave_all_active`: `compute_balances` for every Active-employee Annual Leave pair, default range, completes < 3 s (`time.perf_counter`).

- [ ] **Step 2: Run, expect FAIL** — `bench --site david.local run-tests --module upande_hr.api.test_leave_balance_engine` → ImportError.

- [ ] **Step 3: Implement** the three functions. Approach: one grouped query per component (allocated/cf/expired/encashment/fully-inside applications) over the pairs' employees and leave types; straddling application entries go through HRMS's day-count helper; Opening uses a batched equivalent of `get_leave_balance_on(from_date − 1)` and, for pairs with carry-forward expiry within the allocation or on the allocation boundary (`is_opening_balance_on_allocation_boundary`), falls back to HRMS's per-pair `get_opening_balance` / `get_balance_details`. Mirror HRMS's `allocated -= carry_forwarded` boundary rule.

- [ ] **Step 4: Run, expect PASS**; if a sample mismatches, widen the fallback rather than loosening the tolerance.

- [ ] **Step 5: Commit** — `feat(hr-dashboard): batched leave balance engine matching HRMS`.

### Task 2: Leave Balances API (data, options, drill-down, export)

**Files:**
- Create: `upande_hr/api/hr_dashboard_leave_balances.py`
- Test: `upande_hr/api/test_hr_dashboard_leave_balances.py`

**Interfaces:**
- Consumes: Task 1 functions; `check_hr_manager`, `_company_conditions` from `upande_hr.api.hr_dashboard`.
- Produces (all `@frappe.whitelist()`, all call `check_hr_manager()` first):
  - `get_leave_balance_options(company=None) -> dict` keys: `companies, units, departments, leave_types, default_from_date, default_to_date` (units/departments follow `company` like the Employees section; `leave_types` = non-LWP types with allocations among allowed employees; `default_from_date` = earliest `from_date` of active Leave Periods covering today among allowed companies, else 1 Jan of the current year; `default_to_date` = today; dates as `YYYY-MM-DD`).
  - `get_leave_balances(from_date=None, to_date=None, company=None, unit=None, department=None, leave_type="Annual Leave", search=None, negative_only=0, start=0, page_length=50) -> dict` → `{"rows": [...], "total": int}`; `leave_type=""` means all types; row keys: `employee, employee_name, company, custom_farm, department, leave_type, opening_balance, leaves_allocated, leaves_taken, leaves_expired, closing_balance, is_negative`. Search over employee `name` / `employee_name` (LIKE-escaped as in `hr_dashboard_employees._like_term`). Missing dates → defaults. `start` clamped ≥ 0, `page_length` to 0..500.
  - `get_leave_applications(employee, from_date, to_date) -> dict` → `{"employee": name, "employee_name": str, "applications": [{name, leave_type, from_date, to_date, total_leave_days, days_in_range}]}`; approved (`status="Approved"`, `docstatus=1`), overlapping the range, non-LWP types, sorted by `from_date`. Employee outside allowed companies / not readable → `frappe.PermissionError`.
  - `export_leave_balances(<same filters as get_leave_balances minus start/page_length>)` → sets `frappe.response` to an `.xlsx` download (`filename = f"leave-balances-{from}-to-{to}.xlsx"`, `type = "binary"`); header row: Employee ID, Full Name, Company, Farm, Department, Leave Type, Opening Balance, Allocated, Taken, Expired, Closing Balance, Negative (Yes/No).

- [ ] **Step 1: Write failing tests** (users: `teddy@upande.com` unrestricted HR Manager, `pkiarie@karenroses.com` restricted to Karen Roses):
  - `test_non_hr_manager_denied_everywhere` (all four endpoints).
  - `test_defaults`: no dates → `rows` equal those for (`default_from_date`, today, "Annual Leave").
  - `test_rows_match_engine`: for the first page, each row's five figures == `compute_balances` for its pair.
  - `test_filters_narrow`: company / unit / department / search each narrow `total` and every row matches.
  - `test_all_types_when_leave_type_blank`: `leave_type=""` returns >1 distinct leave type and no `is_lwp` type.
  - `test_negative_only`: every row `closing_balance < 0` and `is_negative` true (skip if none on site); and with `negative_only=0` the negative rows still appear with `is_negative` true.
  - `test_zero_rows_hidden`: no row has all five figures 0.
  - `test_from_after_to_rejected`: `from_date="2026-06-30", to_date="2026-06-01"` → `frappe.ValidationError`.
  - `test_sort_order`: rows sorted by (employee_name casefold, employee, leave_type).
  - `test_drilldown_days_in_range_sum_to_taken`: pick a row with Taken > 0 and no encashment; sum of that leave type's `days_in_range` == row `leaves_taken` (delta 0.01).
  - `test_restricted_user_scoping`: pkiarie → every row company "Karen Roses"; `get_leave_applications` for a Kaitet Ltd. employee → `frappe.PermissionError`; export as pkiarie contains only Karen Roses rows (parse with `openpyxl.load_workbook(io.BytesIO(frappe.response["filecontent"]))`).
  - `test_export_matches_rows`: export row count == `total`, header row exactly as listed above.
  - `test_options_follow_company`: with company="Karen Roses", units/departments ⊆ that company's employees' values.

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** the four endpoints in `hr_dashboard_leave_balances.py` (compute balances for all filtered pairs, then filter `negative_only`, hide all-zero rows, sort, slice).
- [ ] **Step 4: Run, expect PASS**; record in-process timing of `get_leave_balances()` (default) and with `leave_type=""` in the report.
- [ ] **Step 5: Commit** — `feat(hr-dashboard): leave balances API with drill-down and Excel export`.

### Task 3: Leave Balances UI

**Files:**
- Modify: `upande_hr/www/hr-dashboard.html` (nav + section markup + script tag), `upande_hr/www/hr_dashboard.py` (`ASSET_FILES` gains `("js", "hr-dashboard-leave-balances.js")`)
- Create: `upande_hr/public/js/hr-dashboard-leave-balances.js`
- Modify: `upande_hr/public/css/hr-dashboard.css`
- Test: `upande_hr/www/test_hr_dashboard_context.py` (must stay green)

**Interfaces:**
- Consumes: `window.HRDash` (`esc, dash, formatDate, debounce, apiCall, populateSelect, registerSection`); Task 2 endpoints.

- [ ] **Step 1: Markup.** Nav link `<a data-nav="leave-balances" href="#leave-balances">Leave Balances</a>` immediately before the Leave link; `<section class="dash-section" data-section="leave-balances" hidden>` with heading "Leave Balances", subtitle, filter bar (search; selects Company, Farm, Department, Leave Type with an "All leave types" option; From and To `<input type="date">`; "Negative balances only" checkbox; Clear; "Export to Excel" button), table (columns: Employee ID, Full Name, Company, Farm, Department, Leave Type, Opening Balance, Allocated, Taken, Expired, Closing Balance), empty state, pagination, and a drill-down panel (modal or side panel) with a close button. Script tag after the employees script, cache-busted with `?v={{ asset_version }}`.
- [ ] **Step 2: JS.** `HRDash.registerSection("leave-balances", {init})`: load options; set dates to `default_from_date`/`default_to_date`, Leave Type to "Annual Leave"; load. Company change refreshes Farm/Department options (keep value if present) then reloads once; other filter changes reload from page 1; search debounced 300 ms; From > To shows an inline message and does not reload. Clear resets search, Company/Farm/Department (restoring unscoped options), Leave Type → "Annual Leave", dates → defaults, negative toggle off, then reloads once. Closing Balance < 0 renders in red with a "Negative" pill. Numbers to ≤ 2 decimals. Clicking Employee ID or Full Name opens the drill-down for that employee with the current dates: header with employee name + link to `/app/employee/<id>` (new tab); table Application (link `/app/leave-application/<name>`, new tab), Leave Type, From, To, Total Days, Days in Range; empty state "No approved leave applications in this period."; close on button, Esc, backdrop. Export builds a URL to `/api/method/upande_hr.api.hr_dashboard_leave_balances.export_leave_balances` with the current filters (encodeURIComponent) and navigates to it (download). Stale-response guard like the Employees section. All values escaped.
- [ ] **Step 3: CSS.** Negative pill (reuse `--danger`), numeric columns right-aligned with tabular numbers, drill-down panel styled with existing card tokens, date inputs styled like the selects.
- [ ] **Step 4: Verify.** `bench --site david.local run-tests --module upande_hr.www.test_hr_dashboard_context` → PASS; `node --check` on the new JS; `bench --site david.local clear-cache`. Live-browser check is done by the controller.
- [ ] **Step 5: Commit** — `feat(hr-dashboard): Leave Balances tab with drill-down and export`.

### Task 4: Final verification

- [ ] **Step 1:** Run `upande_hr.api.test_leave_balance_engine`, `upande_hr.api.test_hr_dashboard_leave_balances`, `upande_hr.api.test_hr_dashboard_employees`, `upande_hr.www.test_hr_dashboard_context` → all PASS.
- [ ] **Step 2:** Controller browser check as an HR Manager: default view loads < 3 s with Annual Leave; switch to All leave types; Company filter narrows Farm/Department; negative toggle; drill-down opens/closes and Days in Range sums to Taken for one employee; Export downloads an .xlsx; Employees tab still works; no console errors.
