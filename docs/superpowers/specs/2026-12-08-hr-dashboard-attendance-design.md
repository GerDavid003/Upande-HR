# HR Dashboard — Shift & Attendance Section

Date: 2026-12-08
App: `upande_hr` (kaitet-bench, site `david.local`, base branch `upande-kaitet`)

Builds on:
- `2026-12-04-hr-dashboard-employees-design.md`: the page shell, `window.HRDash`, company scoping, and the effective shift / holiday-list rules.
- `2026-12-07-hr-dashboard-leave-design.md`: the visible-employee gate, the approved-leave definition, the `HRDash.charts` toolkit, the drawer, and the `HRDash.attachDatePicker` calendar.

## Intent

HR uses this tab for the **daily roll call**. Starting from all active employees, HR removes:
- those on leave;
- those on their week off or a public holiday.

What is left is the number of people **expected to clock in**. HR then accounts for everyone in that number:
- who clocked in and who clocked out;
- who did not clock in, and who clocked in but never clocked out;
- who ERPNext marked Present and who it marked Absent;
- which shift each person is on, and who has no shift at all.

Around this the user asked for anything else useful the shift and attendance data can show, with charts. They left the choice of extras to me; the user accepted the list below.

Audience: HR Managers only, with the same gate as the rest of `/hr-dashboard`.

## Goals

- One **chosen day**, defaulting to **today** (the user decided this). It has a calendar dropdown and quick chips for Today and Yesterday.
- **Roll-call cards** for that day:
  - Active, On leave, Week off, Public holiday, Expected
  - Clocked in, Clocked out, No clock-in, No clock-out
  - Present, Absent, Late, Left early, No shift assigned, Clocked in on a day off
- A **shift coverage table**: one row per shift, showing assigned, expected, clocked in, no clock-in, present, absent and late.
- An **exceptions list** with tabs. Each row shows the person's shift and farm, and opens a drawer with that day's punches.
- **Charts**:
  - arrival curve
  - 30-day attendance rate
  - absence rate by farm and by department
  - late arrivals by shift
  - early exits by shift
  - average hours worked by shift
  - punches per clocking device
- **Watch lists**:
  - frequent absentees
  - pending attendance requests
  - attendance marked with a special reason
- **Filters**: Company, Farm, Department, Designation, Shift, and search (employee ID or name).

## Non-goals

- Marking, editing or approving attendance, check-ins or requests from the dashboard.
- Payroll and overtime calculations. Overtime Slip has only 3 records, so it is left out.
- Gate, transport and number-plate fields. They are empty in the data: every row is "On Foot" or blank, and the gate field is never filled.
- Shift Schedules and Shift Locations as their own views. There are 8 and 9 of them; they are only covered indirectly, through shift assignments.
- A month-grid roster view.

## Anti-goals

- Cards that do not reconcile. These equations must hold for the filtered population:
  - **Active** = On leave + Week off + Public holiday + Expected
  - **Expected** = (Clocked in − Clocked in on a day off) + No clock-in
- A Present or Absent count that does not come from ERPNext's marked attendance. **The user decided this.** On today's morning, Present and Absent are 0 until the shifts end. The page must say so, not hide it.
- Exception lists that disagree with the card counts.
- Leaking employees outside the user's companies or outside their visible employees.
- Breaking the template look or the dataviz rules:
  - single-series charts in `--signal`
  - status colours never used for series
  - no dual axis

## Data facts (david.local, 2026-12-08)

**Attendance**
- 242,855 Attendance records, with dates from 2026-01-01 to 2026-12-21.
- Submitted records by status: Present 91,425; Absent 105,701; On Leave 33,886; Work From Home 608; Half Day 4.
- `late_entry` and `early_exit` flags are set by ERPNext using each shift's grace periods.
- `working_hours` averages 8.8 hours.
- Upande custom field `custom_marking_reason` takes the values Away Assignment (462), Pending Off (177) and Pending Holiday (6).
- The dev copy's data stops in mid-October: check-ins end on 2026-10-15. Today therefore shows mostly zeros on david.local. Use 14-10-2026 to see a full day; the live site has current data.

**A full day: 14-10-2026**
- 2,292 active employees had joined by D (one active employee joined after D).
- Under the shift-date rule: 1,622 people clocked in and 1,500 clocked out.
- Attendance marked: Present 1,610, On Leave 160, WFH 5.
- Builder check: about 38 people on a week off have Present attendance, and 6 people on approved leave clocked in, so Present can include people who were not Expected.
- 163 punches touching D have a `shift_start` on a different date (148 OUT, 15 IN); 125 punches on D have no `shift_start`.
- 89 active employees have no effective shift on D, and 62 of them clocked in. Another 90 rely on `default_shift`.
- 16 active employees have no Holiday List Assignment; HRMS falls back to the Employee's or Company's holiday list.
- 0 people have a public holiday and 0 have "On Leave" attendance without an application on D, so tests for those rules use synthetic rows inside a rolled-back test.
- The week-off count must come from the HRMS helper (the earlier figure of 80 was a rough count).

**Employee Checkin** (532k rows)
- Fields used: `employee`, `log_type` (IN/OUT), `time`, `shift`, `shift_start`, `shift_end`, `device_id`, `attendance`, `skip_auto_attendance`, `latitude`/`longitude`.
- 493k rows have a shift set.
- `device_id` takes about 10 values, plus empty.

**Shifts**
- 43 Shift Types, including overnight shifts that end the next day (e.g. LOE/ECE SECURITY NIGHT SHIFT 17:00–06:30).
- 2,468 active submitted Shift Assignments.
- Employees may also have a `default_shift`.

**Holidays and week offs**
- Each employee's week off lives in their own Holiday List, e.g. "201519 Tuesday Week Off 22-09-2026 to 31-12-2026", assigned through Holiday List Assignment (6,134 submitted).
- A Holiday row with `weekly_off = 1` is a week off. Any other Holiday row is a public holiday.

**Attendance Request** (701 rows)
- Reasons: On Duty or Work From Home.
- Has a `workflow_state`.
- Drafts and pending ones: 26.

**Active employees:** 2,293.

## Approaches considered

- **A. Same architecture as the other tabs (chosen; my call, and the user left the "how" to me).**
  - One section API module, one section script, and the existing `HRDash.charts` toolkit, drawer, date picker and scoping helpers.
- **B. A Frappe report or Desk page.** Rejected: it loses the template look and the shared shell.
- **C. Precomputed daily snapshot tables.** Rejected: they add DB tables, which breaks the uninstall rule. The per-day volume is small (about 3k check-ins and 2.3k employees), so live queries are fast enough.

## Design

### Shell
- Section key `attendance`. It is already in the router `KEYS`, and `hr-dashboard.html` has a "Coming soon" placeholder `<section data-section="attendance">` whose contents get replaced.

### Population and definitions (for chosen day D, after filters and scoping)

**Population**
- **Active**: Employees with `status = 'Active'` and `date_of_joining <= D`.
- **Scoping**:
  - read through the permission-aware visible-employee gate, as in the Leave section: `frappe.get_list("Employee", filters=_company_conditions(...), ...)`;
  - the Company, Farm (`custom_farm`), Department and Designation filters apply to the Employee;
  - the Shift filter applies to the effective shift on D;
  - search matches ID or name.
  - My call: use current status, matching the user's words "all active employees".

**Effective shift and holiday list on D**
- **Effective shift on D**: the rule from the Employees section, evaluated for date D instead of today.
  - The latest-created submitted Active Shift Assignment with `start_date <= D` and (`end_date` empty or `>= D`) wins.
  - Otherwise the Employee's `default_shift` applies, flagged as default.
  - Otherwise none: "No shift assigned". The Shift filter has a "No shift" option so these people can be filtered (my call: most of them do work).
  - Refactor `effective_shifts(employees, on_date=None)` in `hr_dashboard_employees.py` to take an optional date, keeping today as the default. The same applies to `effective_holiday_lists`, if used.
- **Holiday on D**: HRMS's own fallback (Employee holiday list, then Company default) applies when there is no Holiday List Assignment. Resolve each person's holiday list for D with HRMS's batched helpers, as `leave_days.py` already does: `hrms.utils.holiday_list.get_holiday_list_ranges_for_employees` and `get_holidays_in_ranges_map`.
  - A holiday on D with `weekly_off = 1` means **Week off**.
  - Any other holiday on D means **Public holiday**.

**Who is away**
- **On leave**: an approved Leave Application (`docstatus = 1`, `status = 'Approved'`, the Leave section's definition) covering D.
  - Exception: when D is that application's `half_day_date`, the person is still **expected**. My call: they work half the day. They can therefore appear under No clock-in; their row carries a "half-day leave" tag.
  - An Attendance marked "On Leave" with no approved application also counts as on leave. My call: it catches leave entered directly as attendance.
  - An "On Leave" Attendance on an approved application's `half_day_date` is ignored, so the person stays expected (they may appear under No clock-in).
- **Precedence**: each active person lands in exactly one bucket, checked in this order:
  1. On leave
  2. Week off
  3. Public holiday
  4. Expected

**Clock-ins**
- **Shift date of a punch**: `date(shift_start)` when `shift_start` is set; otherwise `date(time)` (this also covers punches with no shift). This keeps night-shift clock-outs after midnight on the day their shift began.
- **Clocked in**: active people with at least one `IN` punch whose shift date is D.
- **Clocked out**: active people with at least one `OUT` punch whose shift date is D.
- **No clock-in**: Expected people with no `IN` on D.
- **No clock-out**: people who clocked in but have no `OUT` on D.
  - For today this grows during the day; the card's subtitle says "so far" when D is today.
- **Clocked in on a day off**: people who clocked in on D while their bucket is On leave, Week off or Public holiday.

**Marked attendance** (submitted Attendance with `attendance_date = D`)
- **Present** = every marked attendance with status Present, Work From Home or Half Day, for active people in scope. WFH, Half Day and "on a day off" counts are shown in the card's subtitle. My call: the card shows what ERPNext marked, even for people who came in on a day off.
- **Absent** = every marked attendance with status Absent, for active people in scope.
- **Rates use Expected people only** (my call, so a rate never exceeds 100%):
  - Attendance % = Present among Expected ÷ Expected.
  - Absence % = Absent among Expected ÷ Expected.
- **Late** = `late_entry = 1`.
- **Left early** = `early_exit = 1`.
- When D is today and no attendance has been marked yet, the Present and Absent cards show 0 with the note "Marked after each shift ends".

**Reconciliation and display**
- The reconciliation identities under Anti-goals must hold. Tests prove them.
- The cards render as three rows with arrows, reading left to right as the roll call:
  - Active → On leave → Week off → Public holiday → **Expected**
  - Clocked in → Clocked out → No clock-in → No clock-out → Clocked in on a day off
  - Present → Absent → Late → Left early → No shift assigned
- Clicking a card opens the matching exceptions tab where one exists. My call.

### Shift coverage table
- One row per effective shift on D, plus a "No shift" row, for the filtered population.
- Columns:
  - Shift, Start–End
  - Assigned (active people with this shift)
  - On leave / Week off / Holiday (one combined "Away" column with a breakdown tooltip)
  - Expected, Clocked in, No clock-in, Present, Absent, Late
  - Attendance %, defined as Present among Expected ÷ Expected. Shown as "–" when nothing has been marked or Expected is 0.
- Sorted by Assigned, descending. Clicking a shift sets the Shift filter.

### Exceptions list
- Tabs, each showing its count:
  - No clock-in
  - No clock-out
  - Late
  - Left early
  - Absent
  - No shift assigned
  - Clocked in on a day off
  - On week off
  - On leave
- Columns: Employee ID (link to `/app/employee/<id>`, new tab), Name, Shift (with "(default)" marker), Shift start–end, Farm, Department, Designation, First IN, Last OUT, Attendance status.
- **First IN** and **Last OUT** are taken from punches with shift date D and shown as HH:MM. If the punch falls on a different calendar date from D, it gets a "+1" or "−1" marker.
- Pagination is 50 rows; the default sort is Name.
- Clicking a row opens a right-hand drawer (reusing the `hrd-drawer*` classes). It shows:
  - every punch for that person on D (time, IN/OUT, device, shift, whether it is linked to attendance);
  - the Attendance record, with a link to `/app/attendance/<name>`, if marked;
  - their shift (start, end, grace periods);
  - their bucket.

### Charts
All charts use `HRDash.charts`. Each is single-series, with an empty state, a hover/focus tooltip and "View as table".

| # | Chart | Form | Measure (day D unless stated) |
|---|---|---|---|
| 1 | Arrival curve | column; 30-minute buckets from the first to the last IN on D | people whose first IN falls in the bucket |
| 2 | Attendance rate, 30 days | line; one point per day from D−29 to D | Present among Expected ÷ Expected per day, in %; days with no marked attendance are skipped and the subtitle says so |
| 3 | Absence rate by farm | horizontal bar, descending | Absent among Expected ÷ Expected, in %, per farm; empty-state text "Attendance not yet marked for this day" when nothing is marked |
| 4 | Absence rate by department | horizontal bar, top 15 + "Other" | as chart 3 |
| 5 | Late arrivals by shift | horizontal bar, descending | count of `late_entry` |
| 6 | Early exits by shift | horizontal bar, descending | count of `early_exit` |
| 7 | Average hours worked by shift | horizontal bar, descending | mean `working_hours` over Present records with hours > 0 |
| 8 | Punches by clocking device | horizontal bar, descending | punches on D per `device_id`; empty → "(No device)" |

- **Chart 1, shift-start markers.** Extend `HRDash.charts.column` with an optional, leave-agnostic `opts.markers: [{at: <bucket label>, label}]`. Each marker draws a thin dashed vertical rule in `--ink-mute` with a small text label, placed at the shift start times of the 3 largest shifts in the filtered population.
- **Chart 2, 30-day window.** Expected per day uses the same population and bucket rules for every day in the window: one batched holiday resolution and one approved-leave query for the whole window. The Present count follows the Present definition above.

### Watch lists
These are three compact tables under the charts.

- **Frequent absentees.** People with **3 or more** Absent records in the 30 days ending on D, with the count and the date of their last absence. Sorted by count, descending; shows the top 50 with a "View all" pager.
- **Pending attendance requests.**
  - Includes Attendance Requests with `docstatus = 0` that are in the filtered population and whose dates overlap D−29 → D+7.
  - Columns: ID (link to `/app/attendance-request/<name>`), employee, reason, from–to, workflow state, approver (`custom_approver_name`), and days waiting (today − `creation`).
- **Special marking reasons.** Attendance on D, or else on the 30-day window (my call: the window, so the list is not usually empty), with a `custom_marking_reason`. Columns: employee, date, status, reason.

### Filters
- Date: one dd-mm-yyyy input with `HRDash.attachDatePicker`, chips Today and Yesterday, defaulting to today. A future date is allowed (expected / leave / week off are still meaningful) and shows "No punches yet".
- Company, Farm, Department, Designation and Shift options follow Company, as in the other sections.
- Clear resets everything to the defaults.

### API (`upande_hr/api/hr_dashboard_attendance.py`)
Every method is whitelisted, calls `check_hr_manager()`, and applies company scoping and the visible-employee gate.

| Method | Returns |
|---|---|
| `get_attendance_filter_options(company=None)` | companies, farms, departments, designations, shifts (Shift Types used by assignments or defaults in scope) |
| `get_attendance_summary(date, company, farm, department, designation, shift, search)` | `{date, is_today, marked: bool, cards: {...}, coverage: [...], charts: {...}}` |
| `get_attendance_exceptions(kind, date, …filters, start, page_length)` | `{rows, total}`. `kind` is one of `no_clock_in, no_clock_out, late, left_early, absent, no_shift, day_off_clock_in, week_off, on_leave` |
| `get_attendance_watchlists(date, …filters)` | `{absentees, requests, reasons}` |
| `get_employee_day(employee, date)` | drawer data; scope-checked: an employee outside scope → `frappe.PermissionError` |

- Dates are parsed and validated: a missing date means today.
- `page_length` is clamped to 0..500 and `start` to ≥ 0.
- `kind` comes from a whitelist.

### Code layout
- New files:
  - `upande_hr/api/hr_dashboard_attendance.py`
  - `public/js/hr-dashboard-attendance.js`
- The markup goes in `www/hr-dashboard.html` and the CSS in `public/css/hr-dashboard.css`, as `hra-*` or section-prefixed classes.
- Add the JS to `ASSET_FILES`.
- Optional date parameter on `effective_shifts` (and on `effective_holiday_lists`, if used) in `hr_dashboard_employees.py`; the Employees tests must still pass.
- `opts.markers` on `HRDash.charts.column`.
- Tests: `upande_hr/api/test_hr_dashboard_attendance.py`.

## Constraints

- No new DB fields or doctypes; uninstall leaves nothing behind.
- Vanilla JS, no build step, no new libraries.
- Speed: `get_attendance_summary` takes < 2 s in-process for a full day (14-10-2026) across all companies, including the 30-day trend. Every other endpoint takes < 1 s.
- Dates are dd-mm-yyyy; times are HH:MM. Numbers have thousands separators and at most 2 decimals; percentages have 1 decimal.

## Tests must prove (run against 14-10-2026 on david.local)

- Both reconciliation identities hold, both unfiltered and with a Farm filter.
- Each bucket rule:
  - leave before week off;
  - the half-day leave date counts as expected;
  - Attendance "On Leave" with no application counts as on leave.
- The night-shift rule: a punch after midnight with a `shift_start` on D counts for D.
- Present and Absent equal independent counts of Attendance on D.
- Every exceptions-tab total equals its card count.
- The shift coverage rows sum to the cards (Assigned → Active, Expected, Clocked in, Present).
- Today with no marked attendance gives `marked = false`, with Present = Absent = 0.
- Company scoping and the visible-employee gate apply on every endpoint, and `get_employee_day` denies an out-of-scope employee.
- Every endpoint is denied to a non-HR-Manager.
- Speed under the targets.

## Left to the builder

- Query shapes and batching.
- Chart dimensions.
- The responsive layout of the three card rows and arrows.
- Tab styling.
