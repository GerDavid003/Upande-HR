# HR Dashboard — Recruitment and Tenure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the "Coming soon" Recruitment and Tenure tabs on `/hr-dashboard` with full sections. Each has cards, charts, tables or lists with a drawer, and watch lists, as the spec describes.

**Architecture:**
- A small **leaver engine** dates every exit: Recorded, Estimated from last activity, or Before records. It is shared by Tenure (turnover, clean-up list) and Recruitment (rehire pool).
- Two section API modules build their payloads from permission-aware `frappe.get_list` reads, plus batched SQL restricted to the visible employees.
- Two section scripts render them with the shared shell, `HRDash.charts`, drawer, date picker and watch-list patterns.

**Tech Stack:**
- Frappe/ERPNext + HRMS (kaitet-bench, site `david.local`)
- Python `IntegrationTestCase`
- Vanilla JS, inline SVG (`HRDash.charts`), CSS

**Spec:** `docs/superpowers/specs/2026-12-10-hr-dashboard-recruitment-tenure-design.md`

## Global Constraints

**Process**
- Work on branch `feat/hr-dashboard-recruitment-tenure`, created from `upande-kaitet` (HEAD `93d3d89`).
- Run tests with `bench --site david.local run-tests --module <module>` from `/home/david/frappe/kaitet-bench`.
- Every commit ends with the trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Tests run as `HR = "teddy@upande.com"`, with `RESTRICTED = "pkiarie@karenroses.com"` for scoping and the same non-HR denial pattern as `upande_hr/api/test_hr_dashboard_attendance.py`.
- Tests that create or change records use a savepoint and roll back in `finally`. Data-dependent tests `skipTest` with a reason when no qualifying row exists.
- Never read `site_config.json` or any credentials.

**Access and scope**
- HR Managers only: every whitelisted method calls `check_hr_manager()` (from `upande_hr.api.hr_dashboard`).
- Employees are read with `frappe.get_list("Employee", filters=_company_conditions([...], company), ...)`. This applies to options, drawers and watch lists too.
- Recruitment doctypes are read with `frappe.get_list`. The company filter applies where the doctype has `company`. An applicant's company is the company of their opening (`Job Applicant.job_title` → Job Opening). Applicants without an opening appear only when no company filter is set and the user is unrestricted (`_allowed_companies()` is None).
- No new DB fields, doctypes, fixtures, patches or indexes.

**Definitions** (verbatim from the spec)
- **Leaver:** `status IN ('Left', 'Inactive')`.
- **Exit date**, first match wins:
  1. `relieving_date` → `recorded`
  2. latest of last Employee Checkin `date(time)`, last submitted Attendance with status Present / Half Day / Work From Home, last submitted Salary Slip `end_date` → `estimated`, with that source
  3. otherwise → `before_records`
- **Records start:** the earliest date across those three sources.
- **Tenure:** (today − `date_of_joining`) days ÷ 365.25.
- **Active population (Tenure):** `status = 'Active'` and `date_of_joining ≤ today`.
- **Turnover rate:** dated exits in the period ÷ ((headcount at start + headcount at end) ÷ 2) × 100.
  - Headcount at X = joined ≤ X and (Active, or dated leaver with exit date > X).
  - Before-records leavers count at X only when X < records start.
- **Funnel**, cumulative: Applied; Shortlisted (status Shortlisted/Accepted or has Interview); Interviewed (has Interview Feedback, or an Interview with status Cleared/Rejected/Under Review); Offered (Job Offer, status ≠ Cancelled); Accepted (Job Offer status Accepted); Joined (an Employee with `job_applicant` = applicant).
- **Stale interview:** `scheduled_on < today` and status Pending.
- **Offer waiting too long:** Awaiting Response and `offer_date < today − 7`.
- **Overdue opening:** Open and `closes_on < today`.
- **Overdue requisition:** status in (Pending, Open & Approved) and `expected_by < today`.
- **Pending onboarding:** `docstatus = 1`, `boarding_status` in (Pending, In Process).

**Display**
- Dates are dd-mm-yyyy (`HRDash.formatDate`). Numbers use thousands separators. Percentages use 1 decimal; years use 1 decimal ("3.1 y").
- Charts are single-series in `--signal`, with no legend, a tooltip, an empty state and "View as table". Status colours are never used for series.
- Chart points are `{label, value}`, the same shape as the existing sections. Extra keys are allowed for tooltips and tables.
- Applicant phone numbers and emails never appear in any payload or the UI.
- Record links open in a new tab: `/app/employee/<id>`, `/app/job-applicant/<name>`, `/app/job-opening/<name>`, `/app/job-requisition/<name>`, `/app/interview/<name>`, `/app/job-offer/<name>`, `/app/employee-onboarding/<name>`.

**Speed** (all companies, inputs not queried by earlier tests)
- `get_tenure_summary` and `get_recruitment_summary` < 2 s.
- Every other endpoint < 1 s.
- Leaver activity look-ups filter by `employee IN (...)`. Never scan all of Attendance or Employee Checkin.

## Review Focus

1. **Odd relieving dates.** A `relieving_date` in the future, or before `date_of_joining`, must not crash anything or produce negative tenure. A future exit is not counted in a past period; a negative tenure at exit is left out of "how long leavers stayed" and counted in that chart's subtitle. Test in Task 2.
2. **Applicants with no opening under a company restriction.** A restricted user never sees applicants whose opening is missing or belongs to another company. Test in Task 3.
3. **29 February joiners.** Their anniversary falls on 28-02 in non-leap years and still appears in "next 30 days". Test in Task 2.
4. **Blank or reversed period.** A blank From/To, or From > To, raises a clear `frappe.ValidationError` on the server; the UI shows an inline message and loads nothing. Tests in Tasks 2 and 3.
5. **Future joiners.** An Active employee with `date_of_joining > today` is left out of every tenure snapshot (no negative bands), but still counts as a joiner when the date falls in the period. Test in Task 2.

---

### Task 1: Leaver engine

**Files**
- Create: `upande_hr/api/leaver_engine.py`
- Test: `upande_hr/api/test_leaver_engine.py`

**Interfaces**
- Produces:
  - `BASES = ("recorded", "estimated", "before_records")`
  - `records_start() -> date | None`: the minimum of `min(attendance_date)` over submitted Attendance, `min(date(time))` over Employee Checkin, and `min(start_date)` over submitted Salary Slip. Uses indexed MIN queries only.
  - `exit_info(leavers: list[dict]) -> dict[str, dict]`
    - Input rows carry at least `name, relieving_date`.
    - Each value is `{exit_date, basis, source, last_checkin, last_attendance, last_salary_slip}`.
    - `source` is one of `relieving_date | checkin | attendance | salary_slip | None`.
    - It runs three grouped queries filtered by `employee IN` the leavers.
  - `tenure_years(joined: date, on: date) -> float`
  - `headcount_at(x: date, active: list[dict], leavers: list[dict], info: dict, start: date | None) -> int`. Rows carry `name, date_of_joining`.
  - `turnover(from_date, to_date, active, leavers, info, start) -> {"exits": int, "recorded": int, "estimated": int, "avg_headcount": float, "rate": float | None}`. `rate` is None when the average headcount is 0.

Steps:

- [ ] **Step 1: Create the branch** `feat/hr-dashboard-recruitment-tenure` from `upande-kaitet`.
- [ ] **Step 2: Write failing tests** (all leavers = Left + Inactive, read as Administrator inside the test).
  - `test_every_leaver_one_basis`: `exit_info` has one entry per leaver, and every basis is in `BASES`.
  - `test_recorded_count`: the recorded count equals an independent SQL count of leavers with `relieving_date` set.
  - `test_estimated_uses_latest_source`: for up to 20 estimated leavers, `exit_date` equals the max of independent SQL lookups of the three sources, and `source` names the one that produced it.
  - `test_before_records_have_no_activity`: before-records leavers have no checkin, qualifying attendance or salary slip in SQL.
  - `test_setting_relieving_date_makes_recorded`: synthetic. Set `relieving_date` on one estimated leaver, then roll back. That leaver is `recorded` with that date.
  - `test_records_start`: equals the min of the three independent SQL minimums.
  - `test_tenure_years`: `tenure_years(date(2020,1,1), date(2026,1,1))` rounds to 6.0 (1 decimal).
  - `test_turnover_identity`: with `exits = recorded + estimated`, `rate == round(exits / avg_headcount * 100, 1)`.
  - `test_speed`: `exit_info` over all leavers takes < 0.8 s.
- [ ] **Step 3: Run** `--module upande_hr.api.test_leaver_engine`. Expected result: FAIL (module missing).
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run.** Expected result: PASS.
- [ ] **Step 6: Commit** `feat(hr-dashboard): leaver engine for exit dates`.

### Task 2: Tenure API

**Files**
- Create: `upande_hr/api/hr_dashboard_tenure.py`
- Test: `upande_hr/api/test_hr_dashboard_tenure.py`

**Interfaces**
- Consumes: Task 1; `check_hr_manager`, `_company_conditions`, `_allowed_companies`.
- Produces (all `@frappe.whitelist()`; filters are `company, farm, department, designation, employment_type, search`):
  - `get_tenure_filter_options(company=None) -> {companies, farms, departments, designations, employment_types}`
  - `get_tenure_summary(from_date, to_date, **filters) -> dict`, with keys:
    - `today`, `period: {from, to}`, `records_start`
    - `cards: {active, median_tenure, avg_tenure, under_1y, under_1y_pct, over_10y, over_10y_pct, exits, exits_recorded, exits_estimated, turnover_rate, joiners, undated_exits, contracts_due}`
    - `charts: {tenure_bands, joiners_by_month, leavers_by_month, tenure_by_department, tenure_by_employment_type, age_bands, stay_before_leaving, still_with_us}`
      - `leavers_by_month` points add `recorded` and `estimated`.
      - `still_with_us` points add `joined` and `active`; `value` is the %.
    - `notes: {before_records_hidden, negative_stay_excluded}`
  - `get_tenure_employees(kind, start=0, page_length=50, sort="tenure_desc", **filters) -> {total, rows}`
    - `kind` is `active` or `leavers`.
    - Leaver rows add `exit_date, basis, source`.
  - `get_tenure_employee(employee) -> dict`: the drawer. It holds the employee block, `tenure_years`, `employment_type`, `contract_end_date`, `date_of_retirement`, `work_history` (Employee Internal Work History rows), and for leavers the `exit_info` entry.
  - `get_tenure_watchlist(list_name, start=0, page_length=50, **filters) -> {total, rows}`
    - `list_name` is one of `anniversaries | contracts | retirements | cleanup`.
    - Rows follow the spec's columns.
    - Contracts rows carry `overdue` (bool). Retirements return `no_retirement_date` (count) beside `total`.
- Internal builders take `today` as a parameter. The whitelisted wrappers pass `getdate()`, so tests can pin a date.
- Band edges are exactly those in the spec. Chart order:
  - tenure bands, age bands and stay bands in band order;
  - department and type charts by value, descending;
  - months chronologically.
- `still_with_us` covers the 18 join months ending with the current month. Months with 0 joiners are omitted.

Steps:

- [ ] **Step 1: Write failing tests** (pinned `TODAY = getdate("2026-12-10")`; period 2025-12-11..2026-12-10).

  **Access**
  - `test_non_hr_denied`: every whitelisted method raises `frappe.PermissionError` for a non-HR user.
  - `test_restricted_scope`: for `RESTRICTED`, every employee in summary counts, employee lists and watch lists belongs to an allowed company.

  **Cards**
  - `test_cards_match_sql`: `active`, `under_1y`, `over_10y` and `joiners` equal independent SQL counts. `exits_recorded + exits_estimated == exits`.
  - `test_card_equals_list_totals`: `undated_exits == get_tenure_watchlist("cleanup").total`, and `contracts_due == get_tenure_watchlist("contracts").total`.

  **Charts**
  - `test_bands_sum`: the tenure-band values sum to `active`, and the age-band values sum to `active`.
  - `test_leavers_by_month_dated_only`: the sum of `leavers_by_month` values equals `exits`. `notes.before_records_hidden` equals the count of before-records leavers.

  **Watch lists**
  - `test_anniversaries_milestones`: every row's years are in (5, 10, 15, 20, 25, 30, 35), with the date within today..today+30.
  - `test_feb29_anniversary`: synthetic. Set one Active employee's `date_of_joining` to 2016-02-29 (rolled back), and build the anniversaries list with `today = 2026-02-10`. That employee appears with date 28-02-2026 and 10 years.

  **Review Focus**
  - `test_future_joiner_excluded_from_snapshot`: synthetic. Set an Active employee's `date_of_joining` to TODAY + 10. They are absent from `active` and the bands, and present in `joiners` when the period covers that date.
  - `test_odd_relieving_dates`: synthetic. One leaver gets a future `relieving_date`, another one before their joining date. The summary does not raise; neither is counted in a period ending TODAY; `notes.negative_stay_excluded ≥ 1`.
  - `test_period_validation`: a blank `from_date`, or `from_date > to_date`, raises `frappe.ValidationError`.

  **Speed**
  - `test_speed`: summary < 2 s; the employees list, drawer and each watch list < 1 s, with a period not used by other tests.
- [ ] **Step 2: Run** `--module upande_hr.api.test_hr_dashboard_tenure`. Expected result: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run it, and `--module upande_hr.api.test_leaver_engine`.** Expected result: PASS.
- [ ] **Step 5: Commit** `feat(hr-dashboard): tenure API`.

### Task 3: Recruitment API

**Files**
- Create: `upande_hr/api/hr_dashboard_recruitment.py`
- Test: `upande_hr/api/test_hr_dashboard_recruitment.py`

**Interfaces**
- Consumes: Task 1 (`exit_info`, `tenure_years`) for the rehire pool; `check_hr_manager`, `_company_conditions`, `_allowed_companies`.
- Produces (all `@frappe.whitelist()`; filters are `company, department, designation, opening`):
  - `get_recruitment_filter_options(company=None) -> {companies, departments, designations, openings: [{name, job_title, status}]}`
  - `applicant_stages(applicants: list[str]) -> dict[str, int]`: the furthest funnel stage, 1–6. Not whitelisted.
  - `get_recruitment_summary(from_date, to_date, **filters) -> dict`, with keys:
    - `cards: {open_requisitions, positions_requested, open_openings, vacancies, in_pipeline, interviews_awaiting, offers_awaiting, applicants, hires, avg_time_to_fill, avg_time_to_hire}`. The averages are None when there is nothing to average.
    - `charts: {funnel, sources, applicants_by_week, interview_results, days_to_fill, applicants_by_status}`
      - `funnel` is `[{label, value, pct}]`, where `pct` is the conversion from the previous stage (None for the first).
      - `sources` labels empty as "Not recorded".
      - `interview_results` points add `cleared` and `total`.
  - `get_recruitment_openings(from_date, to_date, start=0, page_length=50, **filters) -> {total, rows}`. A row is Open, or `posted_on` in the period, with the spec's columns plus `overdue` (bool).
  - `get_opening_detail(name) -> {opening, requisition, stages: [{stage, label, applicants: [...]}], rehire_pool: [...]}`
  - `get_staffing_plan(from_date, to_date, company=None, designation=None) -> {rows}`. Each row: `plan, company, from_date, to_date, designation, planned, live_headcount, gap, open_vacancies, estimated_cost`.
  - `get_recruitment_watchlist(list_name, start=0, page_length=50, **filters) -> {total, rows}`, where `list_name` is one of `overdue_openings | stale_interviews | waiting_offers | pending_onboarding | overdue_requisitions | rehire_pool`.
- Applicant rows never include `email_id` or `phone_number`.

Steps:

- [ ] **Step 1: Write failing tests** (pinned `TODAY = getdate("2026-12-10")`; period 2026-01-01..2026-12-10).

  **Access**
  - `test_non_hr_denied`: every whitelisted method raises `frappe.PermissionError` for a non-HR user.
  - `test_restricted_scope`: for `RESTRICTED`, openings, applicants (via their opening), offers, onboardings and staffing rows are all in allowed companies.
  - `test_unlinked_applicant_hidden_when_restricted`: applicants whose `job_title` is blank or unknown are counted for HR with no company filter, and never for `RESTRICTED` or with a company filter.

  **Funnel and cards**
  - `test_funnel_monotonic`: funnel values never increase stage to stage, and `funnel[0].value == cards.applicants`.
  - `test_funnel_matches_sql`: Accepted equals the SQL count of applicants in the period with an Accepted Job Offer; Joined equals the count of Employees whose `job_applicant` is in that set.
  - `test_cards_match_sql`: `open_openings`, `interviews_awaiting` (Pending + Under Review), `offers_awaiting` and `in_pipeline` equal independent SQL counts.
  - `test_time_to_fill`: `avg_time_to_fill` equals the mean of `completed_on − posting_date` for Filled requisitions posted in the period.

  **Watch lists and tables**
  - `test_watchlists_match_rules`: every row in each watch list satisfies its rule from Global Constraints. `stale_interviews.total` equals the SQL count.
  - `test_no_contact_details`: no applicant dict returned by any endpoint has the keys `email_id`, `phone_number` or `applicant_email`.
  - `test_staffing_live_headcount`: `live_headcount` for Kaitet Ltd. / Packer equals the SQL count of Active employees with that designation and company.
  - `test_rehire_pool_matches_designation`: every rehire-pool row is a leaver whose `designation` equals the opening's designation. If no Open opening has a matching leaver, `skipTest`.

  **Other**
  - `test_period_validation`: a blank or reversed period raises `frappe.ValidationError`.
  - `test_speed`: summary < 2 s; every other endpoint < 1 s.
- [ ] **Step 2: Run** `--module upande_hr.api.test_hr_dashboard_recruitment`. Expected result: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected result: PASS.
- [ ] **Step 5: Commit** `feat(hr-dashboard): recruitment API`.

### Task 4: Tenure UI

**Files**
- Modify: `upande_hr/www/hr-dashboard.html` — replace the contents of `<section data-section="tenure">`, and add `<script src="/assets/upande_hr/js/hr-dashboard-tenure.js?v={{ asset_version }}">` after the attendance script.
- Modify: `upande_hr/www/hr_dashboard.py` — add `("js", "hr-dashboard-tenure.js")` to `ASSET_FILES`.
- Create: `upande_hr/public/js/hr-dashboard-tenure.js`
- Modify: `upande_hr/public/css/hr-dashboard.css` (`hrt-*` classes)
- Test: `upande_hr/www/test_hr_dashboard_context.py` — assert the asset is in `ASSET_FILES` and its script tag is in the template.

**Interfaces**
- Consumes: the Task 2 endpoints; `HRDash.esc, formatDate, parseDate, debounce, apiCall, populateSelect, registerSection, attachDatePicker, charts`; the drawer markup; the patterns in `hr-dashboard-attendance.js` (stale guards, error flags, paged watch-list cards with total, card → list click).
- Produces: `HRDash.registerSection("tenure", {init})`.

Behaviour:
- **Filter bar:**
  - Period From/To with `attachDatePicker`, defaulting to today − 12 months + 1 day .. today.
  - Chips: Last 12 months, This year, Last year.
  - Company, Farm, Department, Designation, Employment type, search, Clear.
  - A blank or reversed period shows an inline message and loads nothing.
- **Cards** in two rows, as in the spec:
  - Exits shows "x recorded · y estimated".
  - Turnover rate shows "–" when None.
  - "Exits without a leaving date" scrolls to and opens the clean-up list. "Contracts ending ≤ 60 days" goes to the contracts list.
- **Charts** in the 2-column grid, with subtitles naming the measure and the period:
  - The leavers chart subtitle says "N left before records (not shown)" when N > 0.
  - The stay chart subtitle notes excluded rows.
  - Clicking a department or employment-type bar sets that filter.
- **Employee list** with tabs Active by tenure / Leavers:
  - 50 per page, with columns per the spec.
  - Clicking a row opens the drawer. Esc, backdrop and the close button close it, and focus returns to the row.
- **Four watch-list cards**, each with a total, Previous/Next paging and an empty state. Clean-up rows link to `/app/employee/<id>` with the hint "Set Relieving Date in ERPNext".

Steps:

- [ ] **Step 1:** Update the context test. Run `--module upande_hr.www.test_hr_dashboard_context`; expected result: FAIL.
- [ ] **Step 2:** Implement.
- [ ] **Step 3:** Run the context test (expected: PASS) and `node --check` on the new JS (expected: PASS).
- [ ] **Step 4:** The controller checks it in the browser at http://localhost:8002/hr-dashboard#tenure.
- [ ] **Step 5: Commit** `feat(hr-dashboard): Tenure section UI`.

### Task 5: Recruitment UI

**Files**
- Modify: `upande_hr/www/hr-dashboard.html` — replace the contents of `<section data-section="recruitment">`, and add the `hr-dashboard-recruitment.js` script tag after the tenure script.
- Modify: `upande_hr/www/hr_dashboard.py` — add `("js", "hr-dashboard-recruitment.js")` to `ASSET_FILES`.
- Create: `upande_hr/public/js/hr-dashboard-recruitment.js`
- Modify: `upande_hr/public/css/hr-dashboard.css` (`hrr-*` classes)
- Test: `upande_hr/www/test_hr_dashboard_context.py` — the same assertions for the new asset.

**Interfaces**
- Consumes: the Task 3 endpoints, the same `HRDash` helpers, and `HRDash.charts.funnel(el, steps, opts)`.
- Produces: `HRDash.registerSection("recruitment", {init})`.

Behaviour:
- **Filter bar:** the period as in Task 4; Company, Department, Designation, Opening (options from `openings`, labelled `job_title · name`), Clear.
- **Cards:** current-state and flow rows, as in the spec. Each card with a list behind it scrolls to that list. Averages show "–" when None, and "d" after the number of days.
- **Charts:**
  - funnel, with conversion %
  - sources
  - applicants per week
  - interview results (tooltip "x of y")
  - days to fill
  - applicants by status
- **Openings table:**
  - Days open and the stage counts. "Overdue" tag. 50 per page.
  - Clicking a row opens the drawer: opening block, requisition block, applicants grouped by furthest stage (name linked, source, applied date, rating), and the rehire pool.
- **Staffing plan vs actual:** a table. When there are no rows, the empty state is "No staffing plan covers this period".
- **Six watch-list cards**, each with a total, paging and an empty state.

Steps:

- [ ] **Step 1:** Update the context test. Run it; expected result: FAIL.
- [ ] **Step 2:** Implement.
- [ ] **Step 3:** Run the context test (expected: PASS) and `node --check` (expected: PASS).
- [ ] **Step 4:** The controller checks it in the browser at http://localhost:8002/hr-dashboard#recruitment.
- [ ] **Step 5: Commit** `feat(hr-dashboard): Recruitment section UI`.

### Task 6: Final verification

- [ ] Run each module and record the pass counts:
  - `upande_hr.api.test_leaver_engine`
  - `upande_hr.api.test_hr_dashboard_tenure`
  - `upande_hr.api.test_hr_dashboard_recruitment`
  - `upande_hr.www.test_hr_dashboard_context`
  - `upande_hr.api.test_attendance_rollcall`
  - `upande_hr.api.test_hr_dashboard_attendance`
  - `upande_hr.api.test_hr_dashboard_employees`
  - `upande_hr.api.test_hr_dashboard_leave`
  - `upande_hr.api.test_leave_days`
  - `upande_hr.api.test_hr_dashboard_leave_balances`

  If a speed test fails, check `free -m` and uptime first: memory pressure on david.local inflates timings.
- [ ] Time both summaries on uncached inputs in a warm process.
- [ ] In the browser, check:
  - Recruitment and Tenure with all companies, a company filter, and a restricted period;
  - the drawers;
  - the watch-list paging;
  - that the Employees, Leave Balances, Leave and Attendance tabs still load.
