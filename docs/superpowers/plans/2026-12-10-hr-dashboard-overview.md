# HR Dashboard — Overview Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the "Coming soon" Overview tab on `/hr-dashboard` with a comparison dashboard. It has headline tiles with previous-period arrows, a farm scorecard, gender-split workforce distribution, and cross-tab charts.

**Architecture:**
- One whitelisted module, `upande_hr/api/hr_dashboard_overview.py`, builds the whole page in one call from light grouped reads.
- It reuses `leaver_engine` (exit dating, `headcount_at`, `turnover`), Tenure's population loader and bands, the recruitment summary (funnel, vacancies), and the leave-day counting helpers.
- The shared chart toolkit gains three chart types: stacked hbar, waterfall and mirror column.
- One section script renders the page.

**Tech Stack:**
- Frappe/ERPNext + HRMS (kaitet-bench, site `david.local`)
- Python `IntegrationTestCase`
- Vanilla JS, inline SVG (`HRDash.charts`), CSS

**Spec:** `docs/superpowers/specs/2026-12-10-hr-dashboard-overview-design.md`

## Global Constraints

**Process**
- Work on branch `feat/hr-dashboard-overview`, created from `upande-kaitet` (HEAD `82a5ede`).
- Run tests with `bench --site david.local run-tests --module <module>` from `/home/david/frappe/kaitet-bench`.
- Every commit ends with the trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Tests run as `HR = "teddy@upande.com"`, with `RESTRICTED = "pkiarie@karenroses.com"` for company scoping. Non-HR denial follows `upande_hr/api/test_hr_dashboard_tenure.py`.
- Tests that create or change records use a savepoint and roll back in `finally`. Data-dependent tests `skipTest` with a reason when no qualifying row exists.
- Never read `site_config.json` or any credentials.

**Access and scope**
- HR Managers only: every whitelisted method calls `check_hr_manager()` (from `upande_hr.api.hr_dashboard`).
- Employees are read through `hr_dashboard_tenure._load` / `_filters`, which apply `_company_conditions`. All other reads are restricted to those employees, or go through `frappe.get_list`.
- All SQL is parameterised.
- No new DB fields, doctypes, fixtures, patches, indexes or scheduler jobs.

**Definitions** (from the spec)
- **Today** = `getdate()`. **To** is capped at today for every calculation.
- **Previous period** has the same number of days and ends the day before From.
- **State figures** describe today and ignore the period: headcount, % female, median tenure, on leave today, open vacancies, the distribution charts and tenure bands.
  - Headcount = Tenure's snapshot: `status='Active'` and `date_of_joining ≤ today`.
- **Flow figures** use the period: joiners, exits, turnover, leave days, the bridge and the monthly flow.
  - **Joiners** = employees of any status with `date_of_joining` in the period.
  - **Exits / turnover** = `leaver_engine.turnover(from, to, …)` (Recorded + Estimated).
- **Attendance window** = the 30 days ending on the capped To; the previous window is the 30 days before that.
  - **Attendance rate** = (Present + Work From Home + Half Day) ÷ (those + Absent), from submitted Attendance of employees Active today. On Leave is excluded. With no marked rows, the rate is `None`.
- **On leave today** = distinct employees with an approved (docstatus 1, status Approved) Leave Application covering today.
- **Leave days** = approved leave days inside the period, counted with `leave_balance_engine.days_in_range`, for employees Active today.
  - Per farm: days ÷ the farm's headcount today.
- **Farm** = `custom_farm`. Leavers count under their current farm.
  - Farm turnover = `turnover` restricted to that farm's active employees and leavers.
  - A "(No farm)" row appears only when an in-scope employee has no farm.
- **Open vacancies** = the recruitment summary card `vacancies` (vacancies on Open Job Openings).
  - A farm is credited with an opening's vacancies only when every Active employee in that opening's department is on that one farm. Otherwise the farm cell is `None` and the vacancies count only in the Total.
- **Bridge:**
  - start = `headcount_at(From − 1)` and end = `headcount_at(To)`;
  - adjustment = end − (start + joiners − exits).
- **Farm filter:** it narrows every figure except the recruitment funnel and, at Total level, the open vacancies. With a farm set, the vacancies tile shows that farm's attributable vacancies, or `None`.

**Display**
- Dates are dd-mm-yyyy (`HRDash.formatDate`). Numbers use thousands separators. Percentages and years use 1 decimal ("3.1 y"). Changes are signed ("+12", "−0.4 pts").
- Charts have a tooltip, an empty state and "View as table". Single-series charts use `--signal`. Status red and green are never used as series fills.
- **The gender charts are the one approved two-series exception:**
  - two `--signal` tints;
  - a legend "Female / Male";
  - "Not recorded" as a third segment only if present.
- Arrow colours: green/red only where better or worse is clear (exits and turnover up = red; attendance up = green). Otherwise grey.
- Tables fit 1216 px at a ~1300 px viewport without horizontal scroll. `overflow-x:auto` is only the narrow-screen fallback.

**Speed**
- `get_overview` (all companies, Last 12 months) < 1.0 s warm, enforced by a test.
- No full scan of `tabAttendance` or `tabEmployee Checkin`. Attendance reads are one grouped query per window on the `attendance_date` range index; verify with EXPLAIN in the report.
- `exit_info` is called once per request.

## Review Focus

1. **Future To / This year.** A To after today must give the same figures as To = today. Test in Task 1.
2. **Invalid period with `state_only`.** A blank or reversed period with `state_only=1` returns the state parts and no error. Without `state_only` it raises `frappe.ValidationError`. Test in Task 2.
3. **Totals reconcile across farms:**
   - farm rows sum to Total for headcount, joiners, exits and on leave today;
   - the Total row equals the tiles;
   - the gender segments sum to each group's total;
   - the designation top-15 + Other equals the headcount.

   Tests in Tasks 1–2.
4. **A restricted user** sees only Karen Roses figures; no Kaitet farm appears in their scorecard. Test in Task 2.
5. **Empty farm or company scope** (a farm filter with no employees) returns zeros, `None` rates and empty chart lists, with no crash. Test in Task 2.

---

### Task 1: Overview workforce engine (tiles, scorecard, distribution, bridge, flow)

**Files**
- Create: `upande_hr/api/hr_dashboard_overview.py`
- Test: `upande_hr/api/test_hr_dashboard_overview.py`

**Interfaces**
- Consumes:
  - `hr_dashboard_tenure._filters(company, farm, department, designation, employment_type, search) -> dict`
  - `_load(filters, statuses=STATUSES) -> [employee dict]` (fields include `name, status, gender, custom_farm, department, designation, date_of_joining, relieving_date`; check `EMPLOYEE_FIELDS` and add `gender` there if missing)
  - `_period(from_date, to_date) -> (date, date)` (raises ValidationError)
  - `_months`, `_month_label`, `TENURE_BANDS`, `_band_points`, `_tenure`, `LEAVER_STATUSES`
  - `leaver_engine.exit_info`, `records_start`, `headcount_at`, `turnover`, `tenure_years`
- Produces (internal, used by Task 2):
  - `_context(from_date, to_date, company, farm, today) -> ctx`: a dict with `today, from, to, prev_from, prev_to, everyone, snapshot, active_all, leavers, info, start`
  - `_workforce(ctx) -> {"tiles": {...}, "scorecard_rows": {farm: {...}}, "distribution": {...}, "bridge": {...}, "flow_by_month": [...], "tenure_bands": [...]}`

  Keys:
  - tiles: `headcount{value, previous}`, `pct_female{value}`, `joiners{value, previous}`, `exits{value, previous, recorded, estimated}`, `turnover{value, previous}`, `median_tenure{value}`
  - scorecard row: `farm, headcount, pct_female, joiners, exits, turnover, median_tenure`
  - distribution: `farm | department | designation: [{label, total, segments: [{key: "female"|"male"|"not_recorded", label, value}]}]`, sorted by total desc. Designation is the top 15 + `{label: "Other (N designations)"}`.
  - bridge: `{start, joiners, exits, adjustment, end}`
  - flow_by_month: `[{label, month, joiners, exits}]`, using the Tenure month helpers
  - tenure_bands: as Tenure's chart

- [ ] **Step 1: Write failing tests**
  - `test_headcount_matches_tenure`: `_workforce(_context(...))["tiles"]["headcount"]["value"] == get_tenure_summary(f, t)["cards"]["active"]`, for all companies and for `company="Karen Roses"`.
  - `test_exits_turnover_match_tenure`: exits and turnover equal the Tenure summary's for the same period and company.
  - `test_farm_rows_sum_to_tiles`: the sums over scorecard rows of headcount, joiners and exits equal the tiles.
  - `test_gender_segments_sum`: in every distribution group, sum(segments) == total; for farm, sum(totals) == headcount.
  - `test_designation_top15_other`: at most 16 rows; the last label starts with "Other (" when there are more than 15; totals sum to headcount.
  - `test_bridge_reconciles`: start + joiners − exits + adjustment == end, and end == `headcount_at(to)`.
  - `test_previous_period_same_length`: for 01-03-2026..31-05-2026, the previous period is 29-11-2025..28-02-2026.
  - `test_future_to_capped`: To = today + 20 gives the same tiles as To = today.
  - `test_farm_filter_narrows`: with farm = the largest farm, headcount equals that farm's scorecard row and the scorecard has one row.
- [ ] **Step 2: Run** `bench --site david.local run-tests --module upande_hr.api.test_hr_dashboard_overview`. Expect failures (ImportError).
- [ ] **Step 3: Implement** `_context` and `_workforce`.
  - Load everyone once with `_load(_filters(company, farm, None, None, None, None))`.
  - Call `exit_info(leavers)` once.
  - Group by farm in Python.
  - Farm turnover calls `turnover` on that farm's subsets.
  - Median tenure uses `tenure_years` over the snapshot.
- [ ] **Step 4: Run tests.** All pass.
- [ ] **Step 5: Commit** `feat(hr-dashboard): Overview workforce engine`.

### Task 2: Overview activity, recruitment and endpoints

**Files**
- Modify: `upande_hr/api/hr_dashboard_overview.py`
- Test: `upande_hr/api/test_hr_dashboard_overview.py`

**Interfaces**
- Consumes:
  - Task 1's `_context` and `_workforce`.
  - `hr_dashboard_recruitment._summary(from_date, to_date, today, _filters(company, None, None, None))`, from which it takes `cards.vacancies` and `charts.funnel`.
  - `hr_dashboard_recruitment._openings_in_scope` for opening department/vacancy rows (read it to pick the cheapest source).
  - `leave_balance_engine.days_in_range(rows, from, to)`.
- Produces (whitelisted):
  - `get_overview_filter_options(company=None) -> {"companies": [...], "farms": [...]}`
  - `get_overview(from_date=None, to_date=None, company=None, farm=None, state_only=0) -> payload`:
    ```
    {
      "period": {from, to, prev_from, prev_to, att_from, att_to, att_prev_from, att_prev_to, today} | null when state_only,
      "tiles": {headcount, pct_female, joiners, exits, turnover, attendance_rate{value, previous}, on_leave_today{value}, open_vacancies{value, attributable}, median_tenure},
      "scorecard": {"rows": [{farm, headcount, pct_female, attendance_rate, on_leave_today, joiners, exits, turnover, median_tenure, open_vacancies}], "total": {... farm: "Total"}},
      "distribution": {...},
      "charts": {bridge, flow_by_month, attendance_by_farm: [{label, value, present, marked}], leave_by_farm: [{label, value, days, headcount}], funnel, tenure_bands}
    }
    ```
    - All dates are ISO strings.
    - With `state_only=1`, the period-dependent keys are `None` or absent: tiles joiners/exits/turnover/attendance_rate; scorecard joiners/exits/turnover/attendance_rate; charts bridge/flow_by_month/attendance_by_farm/leave_by_farm/funnel.
    - Scorecard rows are sorted by headcount desc.
    - `attendance_by_farm` is sorted ascending by rate, with `None` rates last.

- [ ] **Step 1: Write failing tests**
  - `test_requires_hr_manager`: a non-HR user gets `frappe.PermissionError` on both endpoints.
  - `test_restricted_user_scope`: RESTRICTED sees only farms of Karen Roses employees, and headcount equals the Karen Roses headcount.
  - `test_total_equals_tiles`: for every scorecard column, Total equals the matching tile. Vacancies Total equals the recruitment summary `cards.vacancies`.
  - `test_on_leave_farm_sum`: the farm `on_leave_today` sum equals the tile.
  - `test_attendance_rate_definition`: compute the rate by direct SQL for the window over Active employees and compare (round to 1 decimal). If the window has no marked rows, assert `None`.
  - `test_leave_days_per_employee`: each farm's value == round(days ÷ headcount, 1).
  - `test_vacancy_attribution`: farm cells are `None` or ints, and the sum of the int cells is ≤ the Total.
  - `test_invalid_period`: a reversed period raises `ValidationError`; the same with `state_only=1` returns headcount and distribution, and `period` is `None`.
  - `test_empty_scope`: a farm name with no employees gives headcount 0, `None` rates, an empty scorecard and empty charts, with no exception.
  - `test_attendance_uses_index`: EXPLAIN of the attendance window query has a `type` other than `ALL`.
  - `test_speed`: `get_overview(LAST_12_FROM, TODAY)` < 1.0 s on the second call. If `free -m` shows available memory < 1 GB, `skipTest` with that reason.
- [ ] **Step 2: Run tests.** New tests fail.
- [ ] **Step 3: Implement** the activity readers:
  - **Attendance:** one `SELECT employee, status, COUNT(*) … WHERE docstatus=1 AND attendance_date BETWEEN … GROUP BY employee, status` per window, kept only for employees in the snapshot.
  - **Leave:** approved applications overlapping the period for snapshot employees, plus those covering today. Use `employee IN` chunks of 1000 so the `(employee, from_date, to_date)` index is used.
  - **Vacancy attribution.**
  - **The two endpoints.**
- [ ] **Step 4: Run** the overview tests plus `upande_hr.api.test_hr_dashboard_tenure` and `upande_hr.api.test_hr_dashboard_recruitment`. All pass. Put the EXPLAIN output in the report.
- [ ] **Step 5: Commit** `feat(hr-dashboard): Overview endpoints`.

### Task 3: Chart toolkit — stacked hbar, waterfall, mirror column

**Files**
- Modify: `upande_hr/public/js/hr-dashboard-charts.js`, `upande_hr/public/css/hr-dashboard.css`

**Interfaces**
- Produces:
  - `HRDash.charts.stackedHbar(el, rows, opts)`
    - rows: `[{label, total, segments: [{key, label, value}]}]`
    - opts: `mode: "count" | "share"`, `onClick(row)`, `tableCaption`, `emptyText`, `legend: true`
    - Segment colours: `female` → dark `--signal` tint, `male` → light tint, `not_recorded` → neutral grey.
    - Share mode: each bar is 100% with % labels.
    - The table view lists the label, each segment, the total and % of the first segment.
  - `HRDash.charts.waterfall(el, steps, opts)`
    - steps: `[{label, value, kind: "total" | "up" | "down" | "adjust"}]`
    - Totals are drawn from 0, up/down float from the running sum, and adjust is a thin hatched bar.
    - Values are labelled.
  - `HRDash.charts.mirror(el, rows, opts)`
    - rows: `[{label, up, down}]`
    - Bars above the axis for `up` (`--signal`), below for `down` (lighter tint).
    - opts: `upLabel`, `downLabel`, `tableCaption`, `emptyText`.
  - All three use the existing `mount` (tooltip, "View as table", empty state, resize) and keep the existing chart APIs unchanged.

- [ ] **Step 1:** Implement the three functions, following `hbar` and `column` for layout, ticks and tooltips. Export them on `HRDash.charts`.
- [ ] **Step 2:** `node --check upande_hr/public/js/hr-dashboard-charts.js`.
- [ ] **Step 3:** Run `bench --site david.local run-tests --module upande_hr.www.test_hr_dashboard_context`; it passes. The controller checks that the Leave, Attendance, Recruitment and Tenure charts are unchanged in the browser.
- [ ] **Step 4: Commit** `feat(hr-dashboard): stacked, waterfall and mirror charts`.

### Task 4: Overview UI

**Files**
- Create: `upande_hr/public/js/hr-dashboard-overview.js`
- Modify:
  - `upande_hr/www/hr-dashboard.html`: replace the Overview placeholder section and add the script tag after recruitment.
  - `upande_hr/www/hr_dashboard.py`: add `("js", "hr-dashboard-overview.js")` to `ASSET_FILES`.
  - `upande_hr/public/css/hr-dashboard.css`: `hro-*` classes.
  - `upande_hr/www/test_hr_dashboard_context.py`: expect the new asset.

**Interfaces**
- Consumes Task 2's endpoints and Task 3's charts. The pattern reference for the period, chips, invalid period, request-id guards, error flags and the chart grid is `upande_hr/public/js/hr-dashboard-tenure.js`.

**Layout**, top to bottom:
1. **Filters:** From/To with the chips Last 12 months (default), This year, Last year and Last 30 days. Company. A farm chip "Farm: X ×" when set. Clear.
2. **Tiles**, 9 of them in the spec order.
   - Each shows the value, then "vs N" (the previous value) and a signed change with a ▲/▼ arrow, coloured per Display.
   - Tiles are not clickable.
   - Open vacancies shows "attributable to this farm" when a farm is set and `attributable`.
3. **Farm scorecard** table: the spec's 10 columns plus a Total row.
   - Heat tint per numeric column except Headcount. Stronger tint means "needs attention" for attendance (low), exits and turnover (high). It means magnitude elsewhere.
   - A legend line explains the tint.
   - Rows are buttons that set the farm filter (Enter/Space too).
4. **Distribution:** the farm, department (full width) and designation charts via `stackedHbar`, with one Counts/% toggle for all three and the legend. Farm bars set the farm filter.
5. **Cross-tab grid:**
   - bridge (full width, `waterfall`);
   - joiners and leavers per month (`mirror`);
   - attendance rate by farm (`hbar`, click → farm);
   - leave days per employee by farm (`hbar`);
   - recruitment funnel (`funnel`, subtitle "All farms" when a farm is set);
   - tenure bands (`hbar`).

   Each panel header has an "Open <Tab> →" link (`#tenure`, `#attendance`, `#leave`, `#recruitment`). The attendance subtitles say "of marked attendance, last 30 days to <date>".

**Behaviour**
- An invalid or blank period shows the inline message and calls `get_overview(..., state_only=1)`. State tiles, state scorecard columns, distribution and tenure bands stay. Flow tiles show "–", flow columns show "–", and flow charts clear.
- `None` values show "–".

**Steps**
- [ ] **Step 1:** Update the context test to expect `hr-dashboard-overview.js`. Run it and see it fail.
- [ ] **Step 2:** Implement the HTML, JS, CSS and `ASSET_FILES`.
- [ ] **Step 3:** `node --check` the new JS. Run the context test; it passes.
- [ ] **Step 4: Commit** `feat(hr-dashboard): Overview section UI`. The controller does the browser check at a 1311 px viewport.

### Task 5: Final verification

- [ ] Run each module and record the pass counts:
  - `upande_hr.api.test_hr_dashboard_overview`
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

  If a speed test fails, check `free -m` first.
- [ ] Time `get_overview` cold and warm, for all companies and Karen Roses.
- [ ] Browser:
  - the Overview with all companies, a company, a farm (via a scorecard row and via a bar), Last year, and a reversed period;
  - the Counts/% toggle;
  - the "Open <Tab>" links;
  - that every other tab still loads and its charts look unchanged.
