# HR Dashboard — Leave Balances Section

Date: 2026-12-07
App: `upande_hr` (kaitet-bench, site `david.local`, base branch `upande-kaitet`)
Builds on: `2026-12-04-hr-dashboard-employees-design.md` (page shell, `window.HRDash`, company scoping).

## Intent

HR wants a **Leave Balances** tab (left of the existing "Leave" tab) that summarises every
employee's leave balance per allocated leave type, shows how the balance was reached (days
taken), and lets HR drill into an employee's leave applications. It is also the source for
payroll / leave-liability reporting, hence an Excel export. Audience: HR Managers only (same
gate as the rest of `/hr-dashboard`).

The other Leave ideas (pending-approval days, carry-forward column, summary cards, status
filter) are explicitly deferred to the later "Leave" section.

## Goals

- One row per **employee × leave type** with: Employee ID, Full Name, Company, Farm
  (Unit/Division = `custom_farm`), Department, Leave Type, **Opening Balance, Allocated,
  Taken, Expired, Closing Balance**, where
  `Opening + Allocated − Taken − Expired = Closing` (the "days taken to get to the balance").
- Filters: search (ID / name), Company, Farm, Department, Leave Type, date range From–To.
- Date range default: **From = start of the current leave period (1 Jan 2026), To = today.**
  Balances are as at To; Taken/Allocated/Expired are within From–To.
- **Negative-balance flag**: Closing < 0 shown with a red "Negative" pill, plus a
  "Negative balances only" toggle filter.
- **Drill-down**: clicking an employee opens a panel listing that employee's approved,
  submitted Leave Applications overlapping From–To (all leave types): Application ID (link to
  the Leave Application), Leave Type, From Date, To Date, Days.
- **Excel export** (`.xlsx`) of every row matching the current filters (not just the page).

## Non-goals

- Pending (Open) applications, carry-forward column, summary cards, Status filter, leave
  calendar — later "Leave" section.
- Editing anything; approving applications.
- Leave Without Pay and any `is_lwp` leave type — no allocation, so no balance (later section).

## Anti-goals

- Numbers that disagree with HRMS's own **Employee Leave Balance** report for the same
  employee, leave type and date range.
- A page that takes minutes: the HRMS report takes ~144 s for one range on this site
  (it loops per employee). Target: < 3 s for one leave type across all employees.
- Leaking rows/options from companies the user is restricted from.

## Data facts (david.local, 2026-12-07)

- Leave periods: 2026-01-01 → 2026-12-31 for Kaitet Ltd. and Karen Roses.
- Leave types with allocations: Annual Leave (1,828 employees; earned monthly; carry-forward),
  Sick Leave (Full Pay), Sick Leave (Half Pay), Compassionate, Suspension Period, Paternity,
  Maternity, Prorata (carry-forward, earned), Compensatory Off.
- Leave Ledger Entry is the source of truth (allocations +, applications −, expiries,
  encashment). Leave Application: 5,542 approved & submitted.

## Approaches considered

- **A. Batched Leave Ledger aggregation (chosen).** A few grouped queries over
  `tabLeave Ledger Entry` for all scoped employees, replicating the HRMS report's definitions.
  Fast; must be proven equal to HRMS by tests.
- B. Call HRMS per employee (`get_balance_details` / `get_leave_balance_on`) — exact but
  ~144 s per load. Rejected.
- C. Sum Leave Allocation / Leave Application docs directly — ignores expiries/encashment,
  disagrees with HRMS. Rejected.

User picked A. Table layout: one row per employee × leave type (user picked over
one-row-per-employee).

## Design

### Shell
- New nav tab **"Leave Balances"**, key `leave-balances`, placed immediately left of "Leave".
  New `<section data-section="leave-balances">`; registered via `HRDash.registerSection`.

### Definitions (must equal HRMS `employee_leave_balance` report `get_balance_details`)
Reference: `hrms/hr/report/employee_leave_balance/employee_leave_balance.py`. For a given
employee, leave type, From, To:
- **Opening Balance**: HRMS `get_opening_balance` semantics (balance as at From − 1, with the
  report's allocation-boundary rule).
- **Allocated**: HRMS `get_allocated_and_expired_leaves` semantics — new + carry-forwarded
  allocations in range, except on the allocation boundary where HRMS moves carry-forward into
  Opening (`is_opening_balance_on_allocation_boundary`). **Follow the HRMS code, not this prose,
  wherever they differ.**
- **Taken**: HRMS `get_leaves_for_period(From, To) × −1` — applications fully inside the range
  use the ledger value; applications straddling From or To are pro-rated by HRMS's holiday-aware
  day count. Encashments in range count as taken (as HRMS does).
- **Expired**: HRMS `get_expired_leaves(From, To)`.
- **Closing** = Opening + Allocated − Taken − Expired.
Builder strategy: batch everything that can be batched; for the (rare) application ledger
entries straddling From/To, it is acceptable to call HRMS's per-entry day-count helper for
those entries only. Correctness is defined by equality with the HRMS report.
**If exact equality and speed conflict, equality wins** (my call): a hybrid is fine — batch the
common case and fall back to HRMS per-pair functions (e.g. `get_leave_balance_on` for Opening)
only for pairs that hit edge cases (carry-forward expiry inside the range, allocation boundary).
Speed targets: default view (one leave type, all employees) < 3 s; "All leave types" < 10 s.
Equality tolerance: 0.01 days.

### Rows included
- Employees: **Active** status, in allowed companies (existing `_company_conditions`), matching
  filters; read via `frappe.get_list` (permission-aware) like the Employees section. Equality
  tests compare against HRMS for the same employees. (My call — the Status filter is deferred; left employees' balances are out of scope.)
- Employee × leave type pairs that have ledger entries relevant to the range, as HRMS's
  `get_pairs_with_ledger_entries` does; `is_lwp` leave types excluded.
- Rows whose Opening, Allocated, Taken, Expired and Closing are all 0 are hidden, as the HRMS
  report does (my call — keeps the "equals HRMS" rule exact).
- Leave Type filter: defaults to **Annual Leave**; an "All leave types" option shows every type.
- Sort: Full Name ascending, then Employee ID, then Leave Type. Pagination 50.

### Filters / options
- Company, Farm, Department options follow the selected Company (same behaviour as Employees).
- Leave Type options: non-LWP leave types that have allocations in allowed companies.
- Date inputs: From ≤ To; From = To (a single day) is allowed; From > To is rejected with a
  message and no reload (my call). The endpoint must not call HRMS's report `execute`, which
  rejects From = To.
- "Negative balances only" toggle: rows with Closing < 0.
- Clear resets to defaults (dates back to 1 Jan 2026 → today, Annual Leave).

### Drill-down
- Click employee ID or name → side panel / modal (builder's call) titled with the employee name,
  listing approved submitted Leave Applications overlapping From–To, all non-LWP leave types,
  sorted by From Date: Application ID (link `/app/leave-application/<name>`, new tab), Leave
  Type, From, To, Total Days (`total_leave_days`), and **Days in Range** (the days falling
  inside From–To, computed the same way as Taken, so per leave type the drill-down's Days in
  Range sum equals the table's Taken excluding encashments) (my call). A link to the Employee record is also shown.
- Close via button / Esc / backdrop.

### Export
- Button "Export to Excel" → `.xlsx` download of all rows matching current filters, columns as
  the table plus a "Negative" Yes/No column; file name `leave-balances-<from>-to-<to>.xlsx`.
  Use Frappe's `frappe.utils.xlsxutils.make_xlsx`. Same HR-Manager + company scoping.

### Code layout
- `upande_hr/api/hr_dashboard_leave_balances.py` (whitelisted: options, data, drill-down,
  export) reusing `check_hr_manager`, `_company_conditions` from `hr_dashboard.py`.
- `public/js/hr-dashboard-leave-balances.js`; markup in `www/hr-dashboard.html`; CSS in
  `public/css/hr-dashboard.css`; add the JS to the cache-busted asset list in `hr_dashboard.py`.
- Tests: `upande_hr/api/test_hr_dashboard_leave_balances.py`.

## Constraints

- No new DB fields/doctypes; uninstall leaves nothing.
- `bench --site david.local run-tests --module …` works on this site.
- Numbers formatted to 2 decimals max (Annual Leave accrues fractions, e.g. 20.25).

## Left to the builder

- Exact batching strategy and query shapes.
- Drill-down as side panel vs modal; date-input UI; button styling within the design system.
