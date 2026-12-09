# HR Dashboard — Shift & Attendance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the "Coming soon" Shift & Attendance tab on `/hr-dashboard` with a daily roll call. It has:
- reconciling cards
- a shift coverage table
- an exceptions list with a punch drawer
- eight charts
- three watch lists

**Architecture:**
- A roll-call engine resolves every in-scope active employee for day D: bucket, effective shift, punches and marked attendance. It uses batched queries plus HRMS's batched holiday helpers.
- A section API module builds cards, coverage, exceptions, charts and watch lists from that one result, then a section script renders them with the shared shell, chart toolkit, drawer and date picker.

**Tech Stack:**
- Frappe/ERPNext + HRMS (kaitet-bench, site `david.local`)
- Python `IntegrationTestCase`
- Vanilla JS, inline SVG (`HRDash.charts`), CSS

**Spec:** `docs/superpowers/specs/2026-12-08-hr-dashboard-attendance-design.md`

## Global Constraints

**Process**
- Work on branch `feat/hr-dashboard-attendance`, created from `upande-kaitet`.
- Run tests with `bench --site david.local run-tests --module <module>` from `/home/david/frappe/kaitet-bench`.
- Every commit ends with the trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- The reference day for tests is **2026-10-14** (`REF_DAY`). The dev data ends on 2026-10-15.

**Access and scope**
- HR Managers only: every whitelisted method calls `check_hr_manager()` (from `upande_hr.api.hr_dashboard`).
- Scope employees with `frappe.get_list("Employee", filters=_company_conditions([...], company), ...)`. This is permission-aware: company scoping plus the visible-employee gate. It applies to every endpoint, including options and the drawer.
- No new DB fields or doctypes.

**Population**
- **Population for day D:** Employees with `status = 'Active'` and `date_of_joining <= D`, in scope, matching Farm (`custom_farm`), Department, Designation and search (ID or name). The Shift filter applies to the effective shift on D. The sentinel `__no_shift__` means "no effective shift".

**Buckets** (first match wins, exactly one per person)
1. `on_leave` — an approved Leave Application (`docstatus = 1 AND status = 'Approved'`) covers D and D ≠ its `half_day_date`, **or** submitted Attendance on D has status "On Leave".
2. `week_off` — the person's holiday on D has `weekly_off = 1`.
3. `holiday` — any other holiday on D.
4. `expected` — everyone else.

Holidays come from `hrms.utils.holiday_list.get_holiday_list_ranges_for_employees` and `get_holidays_in_ranges_map`, which include HRMS's own fallbacks.

**Punches**
- **Shift date of a punch:** `date(shift_start)` when `shift_start` is set, otherwise `date(time)`.
- **Clocked in / Clocked out:** at least one `IN` / `OUT` punch with shift date D.
- **No clock-in:** an `expected` person with no IN.
- **No clock-out:** clocked in, with no OUT.
- **Clocked in on a day off:** clocked in while the bucket is `on_leave`, `week_off` or `holiday`.

**Attendance status**
- **Present:** submitted Attendance on D with status in (Present, Work From Home, Half Day).
- **Absent:** status Absent.
- **Late:** `late_entry = 1`.
- **Left early:** `early_exit = 1`.

**Rates**
- `rate = 100 × (count among expected) ÷ expected`, with 1 decimal.
- `None` (shown as "–") when `expected == 0`, or when nothing is marked on D.

**Identities** (must hold for every filter combination)
- `active = on_leave + week_off + holiday + expected`
- `expected = (clocked_in − day_off_clock_in) + no_clock_in`

**Display**
- Dates are dd-mm-yyyy (`HRDash.formatDate`) and times are HH:MM.
- Numbers use thousands separators with at most 2 decimals; percentages use 1 decimal.
- Charts are single-series in `--signal`, with no legend, a tooltip, an empty state and "View as table". Status colours are never used for series.

**Speed**
- `get_attendance_summary(date=REF_DAY)` must take < 2 s in-process across all companies.
- Every other endpoint must take < 1 s.

## Review Focus

1. A night-shift OUT punch after midnight, with a `shift_start` on D, must count as clocked out on D and not on D+1. Test in Task 1.
2. A person on their week off who clocked in and was marked Present must appear under "Clocked in on a day off". Present counts them; Attendance % does not. Tests in Tasks 1 and 3.
3. Today with no marked attendance must give `marked = false`, Present = Absent = 0, and rates of None — not 0%. Test in Task 2.
4. A company-restricted HR Manager must not open another company's employee in the drawer. Test in Task 2.
5. The "No shift" filter and coverage row must contain exactly the people with no effective shift. Test in Task 2.

---

### Task 1: Roll-call engine

**Files**
- Modify: `upande_hr/api/hr_dashboard_employees.py` — `effective_shifts(employees, on_date=None)`. When `on_date` is None, use today; the existing callers stay unchanged.
- Create: `upande_hr/api/attendance_rollcall.py`
- Test: `upande_hr/api/test_attendance_rollcall.py`

**Interfaces**
- Consumes: `effective_shifts`; the HRMS holiday helpers.
- Produces:
  - `BUCKETS = ("on_leave", "week_off", "holiday", "expected")`
  - `punch_date_sql(alias="c") -> str` — the SQL expression for a punch's shift date.
  - `roll_call(employees: list[dict], day: date) -> dict[str, dict]`
    - `employees` rows carry at least `name, employee_name, company, custom_farm, department, designation, default_shift, holiday_list`.
    - The result is keyed by employee. Each value has:
      - `bucket`, `half_day_leave` (bool), `leave_type` (or None)
      - `shift`, `shift_is_default`
      - `first_in`, `last_out` (datetime or None), `clocked_in`, `clocked_out` (bool), `punches` (int)
      - `attendance`: None or `{name, status, late_entry, early_exit, working_hours, custom_marking_reason}`
  - `bucket_series(employees, from_date, to_date) -> dict[date, dict[str, str]]` — the bucket of every employee for each day in the window. It makes one holiday resolution and one leave query for the whole window, for the 30-day trend.

Steps:

- [ ] **Step 1: Write failing tests** as `teddy@upande.com`, using `REF_DAY = getdate("2026-10-14")` and the active population (`status = 'Active'`, joined ≤ REF_DAY).

  **Totals and identities**
  - `test_every_employee_one_bucket`: the result has exactly one entry per input employee, and every `bucket` is in `BUCKETS`.
  - `test_identities`: both identities hold.

  **Bucket rules**
  - `test_leave_beats_week_off`: someone with approved leave covering REF_DAY and a week off that day is `on_leave`. If no such person exists, `skipTest`.
  - `test_half_day_leave_is_expected`: synthetic. Inside the test, set an approved application's `half_day_date` to REF_DAY with `frappe.db.set_value`, then roll back. That person is `expected` with `half_day_leave` True.
  - `test_attendance_on_leave_without_application`: synthetic. Insert an On Leave Attendance for an expected person via `frappe.db.sql`, then roll back. That person becomes `on_leave`.
  - `test_public_holiday_bucket`: synthetic. Add a non-weekly Holiday row on REF_DAY to one person's holiday list, then roll back. That person becomes `holiday`.

  **Punch rules**
  - `test_night_shift_out_counts_for_shift_day`: pick an OUT punch with `date(time) = REF_DAY + 1` and `date(shift_start) = REF_DAY`. Its employee has `clocked_out` True for REF_DAY.
  - `test_punch_counts_match_sql`: the clocked-in and clocked-out totals equal independent SQL counts of distinct active employees, using the shift-date rule.

  **Attendance**
  - `test_attendance_matches_sql`: the counts of attendance status, late entries and early exits equal independent SQL counts.

  **Other**
  - `test_effective_shifts_on_date`: `effective_shifts(rows, on_date=REF_DAY)` ignores assignments that started after REF_DAY. `effective_shifts(rows)` still equals the old today behaviour.
  - `test_bucket_series_matches_roll_call`: `bucket_series(emps, REF_DAY - 2, REF_DAY)[REF_DAY]` agrees with `roll_call(emps, REF_DAY)` on every bucket.
  - `test_speed`: `roll_call` over all active employees takes < 1.2 s.
- [ ] **Step 2: Run** `--module upande_hr.api.test_attendance_rollcall`. Expected result: FAIL.
- [ ] **Step 3: Implement.** Use batched queries: one each for shift assignments, holidays, leave, punches (grouped per employee over shift-date D, with MIN IN and MAX OUT) and attendance. Run the existing `--module upande_hr.api.test_hr_dashboard_employees` too.
- [ ] **Step 4: Run both modules.** Expected result: PASS.
- [ ] **Step 5: Commit** `feat(hr-dashboard): attendance roll-call engine`.

### Task 2: Attendance API — options, cards, coverage, exceptions, drawer

**Files**
- Create: `upande_hr/api/hr_dashboard_attendance.py`
- Test: `upande_hr/api/test_hr_dashboard_attendance.py`

**Interfaces**
- Consumes: `roll_call`, `punch_date_sql` (Task 1); `check_hr_manager`, `_company_conditions` (`hr_dashboard`); `_like_term` (`hr_dashboard_employees`).
- Produces:
  - `NO_SHIFT = "__no_shift__"`
  - `EXCEPTION_KINDS = ("no_clock_in", "no_clock_out", "late", "left_early", "absent", "no_shift", "day_off_clock_in", "week_off", "on_leave")`
  - `_population(day, company, farm, department, designation, shift, search) -> (employees, rc)` — a shared helper. The shift filter is applied after `roll_call`.
  - `get_attendance_filter_options(company=None) -> {companies, farms, departments, designations, shifts}`. `shifts` comes first with `{value: NO_SHIFT, label: "No shift"}`, then the Shift Types in effect for the scoped active employees.
  - `get_attendance_summary(date=None, company=None, farm=None, department=None, designation=None, shift=None, search=None)` returns:
    ```
    {date, is_today, marked,
     cards: {active, on_leave, week_off, holiday, expected, clocked_in, clocked_out, no_clock_in, no_clock_out,
             day_off_clock_in, present, present_wfh, present_half_day, present_day_off, absent, late, left_early,
             no_shift, attendance_rate, absence_rate},
     coverage: [{shift, start, end, assigned, away, on_leave, week_off, holiday, expected, clocked_in, no_clock_in,
                 present, absent, late, attendance_rate}],
     charts: {}}
    ```
    - `marked` = at least one Attendance in the population on D whose status is not "On Leave".
    - `charts` stays `{}` in this task; Task 3 fills it.
  - `get_attendance_exceptions(kind, date=None, …filters, start=0, page_length=50) -> {rows, total}`.
    - Each row: `employee, employee_name, shift, shift_is_default, shift_start, shift_end, farm, department, designation, first_in, last_out, attendance_status, half_day_leave, leave_type`.
    - Rows are sorted by `employee_name`.
    - An unknown `kind` raises `frappe.ValidationError`.
  - `get_employee_day(employee, date=None)` returns:
    - `employee` block, `bucket`, `shift` (with `start_time`, `end_time`, grace periods)
    - `punches: [{time, log_type, device_id, shift, attendance}]` for shift-date D
    - `attendance` (or None)
    - An out-of-scope employee raises `frappe.PermissionError`.
- Dates: None → today; a bad date raises `frappe.ValidationError`. `start` is clamped to ≥ 0 and `page_length` to 0..500.

Steps:

- [ ] **Step 1: Write failing tests** (same users as `test_hr_dashboard_leave.py`: `teddy@upande.com`, `pkiarie@karenroses.com`).

  **Cards**
  - `test_identities_unfiltered_and_farm`: both identities hold, on REF_DAY and with the most common farm.
  - `test_present_absent_match_sql`: `present`, `absent`, `late` and `left_early` equal independent SQL counts over the population.
  - `test_present_day_off_counted`: `present_day_off` = the number of Present people whose bucket is not `expected`. `attendance_rate` = 100 × Present among expected ÷ expected, rounded to 1 decimal.
  - `test_not_marked_day`: for a future date (REF_DAY + 400 days), `marked` is False, `present == absent == 0` and both rates are None.

  **Exceptions and coverage**
  - `test_exception_totals_match_cards`: for each kind, `total` equals the matching card (`no_shift` matches `cards.no_shift`, `on_leave` matches `cards.on_leave`, and so on).
  - `test_coverage_sums_to_cards`: Σ assigned = active; Σ expected, Σ clocked_in, Σ present and Σ absent equal their cards. The `NO_SHIFT` row equals `cards.no_shift` assigned.
  - `test_no_shift_filter`: with `shift=NO_SHIFT`, `cards.active == cards.no_shift` from the unfiltered call.

  **Drawer**
  - `test_employee_day_punches`: for an employee with punches on REF_DAY, the drawer's punches equal an independent SQL query under the shift-date rule.

  **Access**
  - `test_restricted_scoping`: as the restricted user, every exception row and every option is from their companies. `get_employee_day` for another company's employee raises PermissionError.
  - `test_non_hr_manager_denied`: all four endpoints raise PermissionError for an enabled System User without HR Manager. If no such user exists, `skipTest`.
  - `test_bad_kind_and_date`: both raise ValidationError.

  **Speed**
  - `test_speed`: the summary takes < 2 s; exceptions and options each take < 1 s.
- [ ] **Step 2: Run** `--module upande_hr.api.test_hr_dashboard_attendance`. Expected result: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected result: PASS.
- [ ] **Step 5: Commit** `feat(hr-dashboard): attendance roll-call API`.

### Task 3: Attendance API — charts and watch lists

**Files**
- Modify: `upande_hr/api/hr_dashboard_attendance.py`
- Test: `upande_hr/api/test_hr_dashboard_attendance.py`

**Interfaces**
- Consumes: `_population`, `bucket_series`, `punch_date_sql`.
- Produces:
  - `get_attendance_summary(...)["charts"]`:
    ```
    {arrival: {points: [{label "HH:MM", value}], markers: [{at, label}]},
     trend: {from, to, skipped_days, points: [{label "dd-mm", date, value}]},
     absence_by_farm, absence_by_department: [{label, value}],
     late_by_shift, early_by_shift, hours_by_shift, punches_by_device: [{label, value}]}
    ```
  - `get_attendance_watchlists(date=None, …filters) -> {absentees, requests, reasons}`
    - `absentees: [{employee, employee_name, farm, department, count, last_absent}]`
    - `requests: [{name, employee, employee_name, reason, from_date, to_date, workflow_state, approver, days_waiting}]`
    - `reasons: [{employee, employee_name, date, status, reason}]`

Chart rules (from the spec):
- **arrival**: 30-minute buckets of each person's first IN, from the earliest bucket to the latest. `markers` gives the start times of the 3 shifts with the most assigned people, snapped to the bucket that contains them.
- **trend**: D−29 → D. Per day: 100 × Present among expected ÷ expected, 1 decimal. Days with nothing marked are left out of `points` and listed in `skipped_days`.
- **absence_by_farm / absence_by_department**: rate among expected. Department shows the top 15 plus "Other", computed over pooled counts. Empty values are labelled "(None)". The list is empty when not `marked`.
- **late_by_shift / early_by_shift**: counts. **hours_by_shift**: mean of `working_hours` over Present with hours > 0, 2 decimals. **punches_by_device**: punch count on shift-date D; empty `device_id` → "(No device)". All of these are sorted descending.

Watch-list rules:
- **absentees**: Absent count ≥ 3 over D−29..D, in the population; top 50.
- **requests**: Attendance Request with `docstatus = 0`, overlapping D−29..D+7, in the population. `days_waiting` = today − date(creation).
- **reasons**: submitted Attendance in D−29..D with a non-empty `custom_marking_reason`, in the population, newest first, top 100.

Steps:

- [ ] **Step 1: Write failing tests**, appended to the Task 2 file.

  **Charts**
  - `test_arrival_sums_to_clocked_in`: Σ arrival values = `cards.clocked_in`, and every marker's `at` is one of the point labels.
  - `test_trend_last_point_equals_card`: the point for REF_DAY equals `cards.attendance_rate`, and there are at most 30 points.
  - `test_trend_matches_bucket_rules`: for REF_DAY − 1, an independent recompute with `roll_call` gives the same rate.
  - `test_absence_rates`: each farm bar equals an independent per-farm recompute, and the bars are empty on a not-marked day.
  - `test_shift_charts_match_sql`: late and early counts per shift equal SQL counts. Hours equal the SQL mean within 0.01.
  - `test_devices_sum`: Σ device punches = the SQL count of punches with shift date D in the population.

  **Watch lists**
  - `test_absentees_threshold`: every absentee's count is ≥ 3 and equals SQL.
  - `test_requests_pending_only`: every request has docstatus 0.
  - `test_reasons_nonempty`: every reason is non-empty.

  **Speed**
  - `test_summary_speed_with_charts`: < 2 s.
  - `test_watchlists_speed`: < 1 s.
- [ ] **Step 2: Run.** Expected result: the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected result: PASS.
- [ ] **Step 5: Commit** `feat(hr-dashboard): attendance charts and watch lists`.

### Task 4: Attendance UI — cards, coverage, exceptions, drawer

**Files**
- Modify: `upande_hr/www/hr-dashboard.html` — replace the contents of `<section data-section="attendance">`, and add `<script src="/assets/upande_hr/js/hr-dashboard-attendance.js?v={{ asset_version }}">` after the leave script.
- Modify: `upande_hr/www/hr_dashboard.py` — add `("js", "hr-dashboard-attendance.js")` to `ASSET_FILES`.
- Create: `upande_hr/public/js/hr-dashboard-attendance.js`
- Modify: `upande_hr/public/css/hr-dashboard.css` (`hra-*` classes)
- Test: `upande_hr/www/test_hr_dashboard_context.py` — assert the new asset is in `ASSET_FILES` and its script tag is in the template.

**Interfaces**
- Consumes: the Task 2 endpoints; `HRDash.esc, formatDate, parseDate, debounce, apiCall, populateSelect, registerSection, attachDatePicker`; the `hrd-drawer*` markup and classes; the patterns in `hr-dashboard-leave.js` (request-id stale guards, `num()` formatter, per-request error flags, company-dependent option refresh, pagination).
- Produces: `HRDash.registerSection("attendance", {init})`, plus a `renderCharts(summary)` hook (a stub in this task) and a `loadWatchlists()` stub that Task 5 fills in.

Behaviour:
- **Filter bar**
  - A date input with `attachDatePicker`, chips Today and Yesterday, defaulting to today. A blank or invalid date shows an inline message and nothing loads.
  - Company, Farm, Department, Designation, Shift (including "No shift"), search, Clear.
- **Card rows** (three rows with "→" separators, as in the spec):
  - Row 1: Active → On leave → Week off → Public holiday → **Expected**
  - Row 2: Clocked in → Clocked out → No clock-in → No clock-out → Clocked in on a day off
  - Row 3: Present → Absent → Late → Left early → No shift assigned
  - Card notes:
    - The Present subtitle lists WFH, Half day and "on a day off".
    - When `marked` is false, Present and Absent show the note "Marked after each shift ends".
    - When `is_today`, the No clock-out subtitle says "so far".
  - Clicking a card that has an exception kind opens that tab and scrolls to it.
- **Shift coverage table**
  - The coverage columns from the spec. "Away" has a tooltip breaking it into On leave, Week off and Holiday.
  - Attendance % shows "–" when None.
  - Clicking a shift name sets the Shift filter.
- **Exceptions**
  - Tabs in `EXCEPTION_KINDS` order, each labelled with its count from the cards.
  - Table columns:
    - Employee ID (link to `/app/employee/<id>`, new tab), Name, Shift (with "(default)" marker), Start–End, Farm, Department, Designation
    - First IN and Last OUT as HH:MM, with "+1" or "−1" when the punch's calendar date differs from D
    - Status, plus a "half-day leave" tag when applicable
  - 50 rows per page.
- **Drawer**
  - Clicking a row opens the drawer. It shows the employee block, the bucket, the shift with its grace periods, and a punch table (time, IN/OUT, device, linked attendance).
  - When attendance exists, it shows the record with a link to `/app/attendance/<name>` (new tab).
  - Esc, the close button and the backdrop close it, and focus returns to the row.

Steps:

- [ ] **Step 1:** Update the context test. Run `--module upande_hr.www.test_hr_dashboard_context`; expected result: FAIL.
- [ ] **Step 2:** Implement.
- [ ] **Step 3:** Run the context test (expected: PASS) and `node --check` on the new JS (expected: PASS).
- [ ] **Step 4:** The controller checks it in the browser at http://localhost:8002/hr-dashboard#attendance, with date 14-10-2026 and with today.
- [ ] **Step 5: Commit** `feat(hr-dashboard): Shift & Attendance roll-call UI`.

### Task 5: Attendance UI — charts and watch lists

**Files**
- Modify: `upande_hr/public/js/hr-dashboard-charts.js` — add `opts.markers: [{at, label}]` to `column()`. Each marker draws a dashed vertical rule in `--ink-mute` at the centre of the band whose label equals `at`, with a small label at the top. Unknown `at` values are ignored. The toolkit stays leave-agnostic.
- Modify: `upande_hr/public/js/hr-dashboard-attendance.js`, `upande_hr/public/css/hr-dashboard.css`

**Interfaces**
- Consumes: the Task 3 endpoint shapes; `HRDash.charts.hbar/column/line` with `valueFormat`, `emptyText` and `onClick`.
- Produces: no new interfaces; this fills in the Task 4 stubs.

Behaviour:
- **Chart grid** (8 panels: 2 columns at ≥ 1100px, 1 below), each with a title and a subtitle giving the measure and the date or window.
  - Arrival curve: column chart with `markers`.
  - Attendance rate over 30 days: line chart, values in %. The subtitle notes `skipped_days` when there are any.
  - Absence rate by farm and by department: hbar in %, with the empty text "Attendance not yet marked for this day" when `marked` is false. Clicking a bar sets Farm or Department; "Other" and "(None)" are not clickable.
  - Late arrivals by shift and early exits by shift: hbar. Clicking a bar sets Shift.
  - Average hours by shift: hbar, `valueFormat` gives "8.5 h".
  - Punches by clocking device: hbar.
- **Watch lists**: three cards below the charts.
  - Frequent absentees: employee link, name, farm, department, count, last absent.
  - Pending attendance requests: ID linked to `/app/attendance-request/<name>`, employee, reason, from–to, state, approver, days waiting.
  - Special marking reasons: employee, date, status, reason.
  - Each has an empty state.
- Every filter change reloads the summary (cards, coverage, charts), the watch lists and the active exceptions tab, in parallel, with stale guards.

Steps:

- [ ] **Step 1:** Implement `markers` and render the harness case. Then implement the charts and watch lists.
- [ ] **Step 2:** Run `node --check` on both JS files and the context test. Expected result: PASS.
- [ ] **Step 3:** The controller checks it in the browser: chart sums, markers, the empty states on today, bar-click filters and the watch lists.
- [ ] **Step 4: Commit** `feat(hr-dashboard): attendance charts and watch lists UI`.

### Task 6: Final verification

- [ ] Run each module and record the pass counts:
  - `upande_hr.api.test_attendance_rollcall`
  - `upande_hr.api.test_hr_dashboard_attendance`
  - `upande_hr.www.test_hr_dashboard_context`
  - `upande_hr.api.test_hr_dashboard_employees`
  - `upande_hr.api.test_hr_dashboard_leave`
  - `upande_hr.api.test_leave_days`
  - `upande_hr.api.test_hr_dashboard_leave_balances`
- [ ] In the browser, check the Attendance tab:
  - on 14-10-2026, today, and a company filter;
  - the "No shift" filter;
  - the drawer;
  - with Employees, Leave Balances and Leave still loading.
