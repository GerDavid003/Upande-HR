# HR Dashboard — Leave Section Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the "Coming soon" Leave tab on `/hr-dashboard` with:
- workflow-state cards
- nine hand-drawn SVG charts
- a filterable applications table, with a details drawer

**Architecture:**
- A per-day leave expansion helper (batched HRMS holiday resolution) feeds the day-level charts.
- One section API module computes the following, all from the same scoped SQL conditions:
  - bucketed workflow counts
  - approved days in range
  - chart data
  - table rows
  - application detail
- A reusable, leave-agnostic `HRDash.charts` toolkit draws the charts.
- A section script wires the filters, cards, charts, table and drawer into the existing shell.

**Tech Stack:**
- Frappe/ERPNext + HRMS on kaitet-bench, site `david.local`
- Python `IntegrationTestCase`
- Vanilla JS, inline SVG and CSS. No chart library, no build step.

**Spec:** `docs/superpowers/specs/2026-12-07-hr-dashboard-leave-design.md`

## Global Constraints

**Process and repository:**
- Work on branch `feat/hr-dashboard-leave`, created off `upande-kaitet`.
- Run tests with `bench --site david.local run-tests --module <module>`, from `/home/david/frappe/kaitet-bench`.
- Commit trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

**Access and scope:**
- HR Managers only: every whitelisted method calls `check_hr_manager()` from `upande_hr.api.hr_dashboard`.
- Company scoping goes through `_company_conditions([], company)` and is applied to the application's `company`. It covers every endpoint, including options and detail.
- Applications from employees of every employee status are included.
- No new DB fields or doctypes.

**Definitions:**
- **Approved** = `docstatus = 1 AND status = 'Approved'`. This includes `workflow_state = 'Approved by HR'`.
- **Bucket precedence** (first match wins):
  1. approved
  2. cancelled (`docstatus = 2 OR workflow_state = 'Cancelled'`)
  3. rejected (`status = 'Rejected' OR workflow_state = 'Rejected'`)
  4. pending_verification
  5. verified
  6. pending_approval (by `workflow_state`)
  7. else draft
- **Bucket keys**, exact: `approved`, `pending_verification`, `verified`, `pending_approval`, `draft`, `rejected`, `cancelled`.
- **Overlap** = `from_date <= To AND to_date >= From`.
- **Days in range**: `upande_hr.api.leave_balance_engine.days_in_range(rows, from_date, to_date)` → `{name: days}`. This is the only source of per-application days. The day-level charts are reconciled to it.
- **Leave period start**: `upande_hr.api.hr_dashboard_leave_balances._default_from_date(today)`.
- Date validation goes through `_resolve_dates`, imported from the same module. Here a missing From or To defaults to **today**, not to the leave-period start.
- From > To → `frappe.ValidationError`.

**Display:**
- Dates are dd-mm-yyyy in the UI (`HRDash.formatDate`). Numbers show at most 2 decimals.
- Empty values show "–".

**Charts:**
- Every chart is single-series, in `--signal #228883`, with no legend.
- Status colours (`--danger`, `--warn`, `--good`) are never used for series.
- No dual axis.
- Each chart has a hover/focus tooltip, an empty state and a "View as table" toggle.

**Speed:** `get_leave_summary` and the first page of `get_leave_applications` each take < 2 s in-process, for From = leave-period start and To = today, across all companies.

## Review Focus

1. A date range of a single day (today) must give On Leave = the number of distinct employees with approved leave covering today. Test in Task 2.
2. With Status = All, the buckets must sum to Total for any filter combination (e.g. a Farm plus a Leave Type). Test in Task 2.
3. A company-restricted HR Manager must not open another company's application through the detail endpoint. Test in Task 2.
4. An application straddling From or To must contribute the same days to the charts as to Days in Range. Tests in Tasks 1 and 3.
5. An open application with no department must still show and count, labelled "(None)" in the department chart. Test in Task 3.

---

### Task 1: Per-day leave expansion helper

**Files:**
- Create: `upande_hr/api/leave_days.py`
- Test: `upande_hr/api/test_leave_days.py`

**Interfaces:**
- Consumes: `days_in_range` from `leave_balance_engine`; `hrms.utils.holiday_list.get_holiday_list_ranges_for_employees(employee_company_map, start_date, end_date, raise_exception=False)` and `get_holidays_in_ranges_map(ranges_map)`.
- Produces: `expand_leave_days(rows, from_date, to_date) -> dict[str, dict[datetime.date, float]]`.
  - It is keyed by application name, then by date. Only dates inside From–To with a value > 0 appear.
  - `rows` are dicts with `name, employee, company, leave_type, from_date, to_date, total_leave_days, half_day_date`.

- [ ] **Step 1: Write failing tests**, using real approved applications on `david.local`, run as `teddy@upande.com` (HR Manager):
  - `test_sums_equal_days_in_range_leave_period`: every approved application overlapping 2026-01-01 → today satisfies `abs(sum(expand[name].values()) - days_in_range[name]) <= 0.01`.
  - `test_sums_equal_days_in_range_straddlers`: the same, for range 2026-06-01 → 2026-06-30. Assert that at least one row straddles the range.
  - `test_dates_inside_range_only`: every date key satisfies From <= d <= To.
  - `test_skips_holidays_when_not_included`: for an application of a leave type with `include_holiday = 0` that spans a holiday of that employee, the holiday date is absent.
  - `test_half_day_counts_half`: for an application where `total_leave_days % 1 == 0.5` and the `half_day_date` is inside the range, that date has value 0.5.
  - `test_speed_leave_period`: expanding all approved applications for the leave period takes < 1.5 s, excluding the `days_in_range` call.
- [ ] **Step 2: Run** `bench --site david.local run-tests --module upande_hr.api.test_leave_days`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement `expand_leave_days`.**
  - Load holidays in a single batch: build `{employee: company}`, then call the two HRMS helpers once for the whole range. Weekly offs count as holidays, as HRMS does.
  - Cache `Leave Type.include_holiday` for all types in one query.
  - For each row, walk the dates clipped to From–To:
    - drop holidays unless `include_holiday` is set;
    - give the `half_day_date` 0.5 when `total_leave_days % 1` is non-zero;
    - for a single-day application, give that day 0.5.
  - Then reconcile with `days_in_range` (call it for the rows):
    - if the expansion sum ≠ the target (more than 0.01 apart) and the sum > 0, scale every value by target/sum;
    - if the sum is 0 and the target > 0, spread the target evenly over the clipped calendar days.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(hr-dashboard): per-day leave expansion helper`.

### Task 2: Leave API — conditions, options, applications, detail

**Files:**
- Create: `upande_hr/api/hr_dashboard_leave.py`
- Test: `upande_hr/api/test_hr_dashboard_leave.py`

**Interfaces:**
- Consumes:
  - `check_hr_manager`, `_company_conditions` (from `hr_dashboard`)
  - `_like_term` (from `hr_dashboard_employees`)
  - `_resolve_dates`, `_default_from_date` (from `hr_dashboard_leave_balances`)
  - `days_in_range`
- Produces:
  - `BUCKETS` — the ordered tuple of the 7 bucket keys, with labels: `{"approved": "Approved", "pending_verification": "Pending Verification", "verified": "Verified", "pending_approval": "Pending Approval", "draft": "Draft", "rejected": "Rejected", "cancelled": "Cancelled"}`.
  - `BUCKET_SQL` — a SQL `CASE` expression over alias `la`, producing the bucket key.
  - `_where(from_date, to_date, company, farm, department, designation, leave_type, status, search, include_dates=True, include_status=True) -> (sql: str, params: dict)`.
    - It is over `` `tabLeave Application` la JOIN `tabEmployee` e ON e.name = la.employee ``.
    - Designation filters on `e.designation`; Farm on `la.custom_farm`; search uses LIKE on `la.employee`, `la.employee_name` and `la.name`.
    - Company comes from `_company_conditions`, mapped to `la.company`. A restricted user who requests a company outside their scope matches nothing.
  - `get_leave_filter_options(company=None) -> {companies, farms, departments, designations, leave_types, statuses}`.
    - `statuses` = `[{value, label}]` in `BUCKETS` order.
    - The dependent lists are distinct non-empty values from scoped applications (designation comes from the joined Employee). `companies` comes from scoped applications.
  - `get_leave_applications(from_date=None, to_date=None, company=None, farm=None, department=None, designation=None, leave_type=None, status=None, search=None, start=0, page_length=50, sort_by="from_date", sort_order="desc") -> {rows, total}`.
    - `sort_by` must be one of `name | employee_name | from_date | bucket`; anything else → `from_date`.
    - The second sort key is `la.name`.
    - `start` is clamped to ≥ 0, and `page_length` to 0..500.
    - Each row has: `name, employee, employee_name, company, farm, department, designation, leave_type, from_date, to_date, total_leave_days, days_in_range (approved only, else None), half_day, half_day_date, bucket, workflow_state, legacy (workflow_state == "Approved by HR"), days_in_state (today − date(modified)), posting_date, leave_approver, leave_approver_name, description`.
  - `get_leave_application_detail(name) -> dict`. It returns:
    - the row fields above;
    - `employee_block {name, employee_name, company, farm, department, designation}`;
    - `balance` — the closing balance as a float, or None for LWP types or when there is no ledger entry.
      - It comes from `compute_balances({(employee, leave_type)}, _default_from_date(today), today)`.
    - `modified`.
    - An application outside the user's scope → `frappe.PermissionError`.
    - A missing application → `frappe.DoesNotExistError`.

- [ ] **Step 1: Write failing tests** (users `HR = "teddy@upande.com"`, `RESTRICTED = "pkiarie@karenroses.com"`, as in `test_hr_dashboard_leave_balances.py`). In each test, compare against an independent `frappe.db.sql` count written in the test itself.

  **Buckets:**
  - `test_bucket_precedence`: across all applications (range 2025-01-01 → 2027-12-31), every row's `bucket` equals an independent Python classification. The test must cover:
    - an "Approved by HR" row → approved, with `legacy` true;
    - a Draft row with status Rejected → rejected;
    - a Draft row with status Approved → draft.
  - `test_status_filter_matches_bucket`: for each bucket key, `total` with that Status equals the independent count.
  - `test_all_buckets_sum_to_total_with_filters`: with Status = All, the sum over buckets of the per-bucket totals equals the All total. Run it with no filters, and again with farm = the most common farm plus leave type "Annual Leave".

  **Range and search:**
  - `test_overlap_today`: From = To = today returns exactly the applications with from_date <= today <= to_date.
  - `test_search_by_application_id`: searching for an application's name returns it.

  **Paging and sorting:**
  - `test_days_in_range_only_for_approved`: non-approved rows have `days_in_range is None`.
  - `test_pagination_clamp_and_sort_whitelist`: `page_length=10000` returns ≤ 500 rows; `sort_by="x; drop"` does not error.

  **Options:**
  - `test_options_follow_company`: farms for one company ⊆ that company's application farms.

  **Detail:**
  - `test_detail_fields_and_balance`: the detail of an approved Annual Leave application has a float `balance`, and its link fields match.

  **Scoping and access:**
  - `test_restricted_user_scoping`: as RESTRICTED, every row's company is in their allowed companies. `get_leave_application_detail` on an application from another company raises `frappe.PermissionError`.
  - `test_non_hr_manager_denied`: as a user without HR Manager, all four endpoints raise `frappe.PermissionError`.
  - `test_from_after_to_rejected`: raises `frappe.ValidationError`.
- [ ] **Step 2: Run** `bench --site david.local run-tests --module upande_hr.api.test_hr_dashboard_leave`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Use `frappe.db.sql` with named params. Never interpolate user values.
  - Map `sort_by` to SQL through a dict. `bucket` sorts by `BUCKETS` order.
  - Compute `days_in_range` only for the page's approved rows.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(hr-dashboard): leave applications API`.

### Task 3: Leave summary — cards and chart data

**Files:**
- Modify: `upande_hr/api/hr_dashboard_leave.py`
- Test: `upande_hr/api/test_hr_dashboard_leave.py`

**Interfaces:**
- Consumes: `_where`, `BUCKET_SQL` (Task 2); `expand_leave_days` (Task 1); `days_in_range`.
- Produces `get_leave_summary(from_date=None, to_date=None, company=None, farm=None, department=None, designation=None, leave_type=None, status=None, search=None)`, which returns:

  ```
  {
    range: {from, to},
    cards: {on_leave, total, approved, pending_verification, verified, pending_approval, draft, rejected, cancelled},
    charts: {
      by_farm, by_department, by_designation, by_leave_type: [{label, value}],
      trend: {granularity: "day"|"month", from, to, note, points: [{label, value}]},
      funnel: {steps: [{label, value, pct}], rejected, cancelled},
      ageing: [{label, value}] x3,
      next_7_days: {days: [{label, date, value}], people: [{date, employee, employee_name, leave_type}]},
      sick_by_weekday: {from, to, note, points: [{label, value}] x7}
    }
  }
  ```

- **Cards:**
  - `total` and the bucket counts honour every filter, including Status, and use the date overlap.
  - `on_leave` = distinct employees with an approved application overlapping the range. It ignores Status.
- **Charts 1–4** sum `days_in_range` over approved applications overlapping the range, and ignore Status.
  - They are sorted descending by value.
  - Department and designation keep the top 15 and fold the rest into one `"Other"`.
  - An empty value gets the label `"(None)"`.
  - Values are rounded to 2 decimals.
- **Trend:**
  - Range ≤ 62 days → daily; otherwise monthly (label `MMM YYYY`).
  - A 1-day range uses To−29 → To, with `note = "Last 30 days"`.
  - Values come from `expand_leave_days` over that trend window.
- **Funnel** (range overlap, all filters except Status):
  - Submitted = total − draft.
  - Verified = verified + pending_approval + approved.
  - Approved = approved.
  - `pct` is relative to Submitted, with 1 decimal; 0 when Submitted is 0.
- **Ageing:**
  - Counts pending_verification, verified and pending_approval applications. It ignores the dates and Status but honours the other filters.
  - Labels are exactly `"0–3 days"`, `"4–7 days"`, `"8+ days"`, based on today − date(modified).
- **Next 7 days:**
  - Covers today … today+6. It ignores the dates and Status.
  - `value` = distinct approved employees on leave that day.
  - `people` lists each (date, employee) once.
  - Day labels use the `Mon 07-12` form.
- **Sick by weekday:**
  - Leave types are those with `name LIKE '%Sick%'`, approved only, expanded with `expand_leave_days`.
  - Labels run Mon…Sun.
  - A 1-day range uses leave-period start → To, with `note = "Leave period"`.

- [ ] **Step 1: Write failing tests**, appended to the Task 2 test file.

  **Cards:**
  - `test_cards_match_table`: for Status = All and for Status = `pending_verification`, `cards.total` equals `get_leave_applications(...)["total"]`.
  - `test_cards_sum`: with Status = All, the 7 bucket cards sum to `total`.
  - `test_on_leave_today`: on_leave equals an independent count of DISTINCT employees, approved, covering today.

  **Charts 1–4 and trend:**
  - `test_dimension_charts_sum_to_approved_days`: for range 2026-06-01 → 2026-06-30, the bars of each of charts 1–4 sum to Σ `days_in_range` over approved overlapping applications, within 0.05. The "Other" bar counts toward the sum.
  - `test_none_department_label`: a pending application with no department appears as "(None)" in an independent query, and its count is included in `total`.
  - `test_trend_granularity`: a 30-day range gives "day" with 30 points; the leave period gives "month"; a 1-day range gives 30 daily points and the note "Last 30 days".
  - `test_trend_sums_match`: for a 30-day range, the trend points sum to the approved days in range, within 0.05.

  **Workflow views:**
  - `test_funnel_math` and `test_ageing_only_open_states`: check against independent counts.

  **Next 7 days and sick leave:**
  - `test_next_7_days_shape`: 7 days, the first is today, and each value equals the number of distinct employees in `people` for that date.
  - `test_sick_by_weekday_labels_and_sum`: the labels are Mon…Sun, and the sum equals Σ days_in_range over approved Sick applications (within 0.05).

  **Speed:**
  - `test_summary_speed`: From = leave-period start, To = today, all companies; elapsed < 2 s.
  - The first page of `get_leave_applications` is also < 2 s.
- [ ] **Step 2: Run the module.** Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - Query the approved overlapping applications **once**, and compute `days_in_range` once.
  - Derive charts 1–4 and On Leave from that list in Python.
  - Use one grouped bucket-count query for the cards.
  - Expansion (trend and sick) only runs over the rows it needs.
- [ ] **Step 4: Run the module.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(hr-dashboard): leave summary cards and chart data`.

### Task 4: Chart toolkit (`HRDash.charts`)

**Files:**
- Create: `upande_hr/public/js/hr-dashboard-charts.js`
- Modify: `upande_hr/public/css/hr-dashboard.css` (`hrd-chart*` classes only)

**Interfaces:**
- Consumes: `window.HRDash`, i.e. `esc` and `debounce`.
- Produces: `HRDash.charts.hbar(el, rows, opts)`, `.column(el, rows, opts)`, `.line(el, points, opts)`, `.funnel(el, steps, opts)`.
  - `rows`/`points` are `[{label, value}]`; `steps` are `[{label, value, pct}]`.
  - `opts = {valueFormat?: (n)=>string, emptyText?: string, onClick?: (row)=>void, tableCaption?: string}`.
  - Each function clears `el`, renders into it, and returns nothing.
  - Leave-agnostic: no leave words or field names.

**Spec to implement (dataviz rules):**
- **Structure:**
  - Inline `<svg viewBox>`, `width: 100%`.
  - Re-render on container resize (`ResizeObserver` + `HRDash.debounce`).
- **Marks:**
  - Bars are thin (hbar bar height ≤ 18px), with a 4px radius on the data end only, anchored to the baseline. Build the path with square baseline corners.
  - 2px gap between adjacent bars.
  - Fill `var(--signal)`; hovered bar at full opacity, others at 0.85.
  - Line: 2px stroke; ≥ 8px point marker on the hovered point only.
- **Axes and labels:**
  - Recessive grid in `--hairline`; axis text 11px in `--ink-3`.
  - Text never uses the series colour.
  - hbar: category labels on the left, truncated with an ellipsis and a full `<title>`. The value label is shown only on the top bar and on the hovered one.
  - line: a value label on the last point only; the x-axis thins ticks to ≤ 8 labels.
  - funnel: centred bars whose width ∝ value, each step labelled with its value and pct.
- **Interaction:**
  - Each mark has a hit target ≥ the full row or column band, carries `tabindex="0"` and an `aria-label`, and shows the HTML tooltip (`.hrd-chart__tip`, positioned in the chart box) on hover and focus.
  - Enter or click calls `opts.onClick` when it is given; the cursor is a pointer only then.
- **Empty state and table view:**
  - All values 0 or no rows → `.empty-state` with `emptyText` (default "No data for this selection").
  - A "View as table" text button toggles a `<table class="roster">` with label/value rows, and swaps its label to "View as chart".

- [ ] **Step 1: Write `hr-dashboard-charts.js` and the CSS.**
- [ ] **Step 2: Verify** `node --check upande_hr/public/js/hr-dashboard-charts.js` passes.
- [ ] **Step 3: Run the browser check** (Task 5 wires it into the page).
  - Make a scratch harness under the scratchpad that loads `hr-dashboard.js`, `hr-dashboard-charts.js` and the CSS. It renders each chart type with sample rows (include one 0-value row, one 40-character label, and an empty dataset).
  - Open it in a browser via `file://`, or report that one is unavailable.
  - Screenshot it and check: no label collisions or overflow, the tooltip appears on hover, the table toggle works.
  - Do not commit the harness.
- [ ] **Step 4: Commit** `feat(hr-dashboard): SVG chart toolkit`.

### Task 5: Leave section UI

**Files:**
- Modify: `upande_hr/www/hr-dashboard.html` (replace the contents of `<section data-section="leave">`; add `<script>` tags for `hr-dashboard-charts.js` then `hr-dashboard-leave.js`, after the existing scripts, with `?v={{ asset_version }}`)
- Modify: `upande_hr/www/hr_dashboard.py` (`ASSET_FILES` += `("js", "hr-dashboard-charts.js")`, `("js", "hr-dashboard-leave.js")`)
- Create: `upande_hr/public/js/hr-dashboard-leave.js`
- Modify: `upande_hr/public/css/hr-dashboard.css`
- Test: `upande_hr/www/test_hr_dashboard_context.py`. Assert the two new files affect `get_asset_version()` and that the rendered HTML contains both script tags.

**Interfaces:**
- Consumes: the Task 2 and Task 3 endpoints under `upande_hr.api.hr_dashboard_leave.*`; `HRDash.charts` (Task 4); `HRDash.esc, formatDate, parseDate, debounce, apiCall, populateSelect, registerSection`; the drawer markup and classes `hrd-drawer*` from the Leave Balances section.
- Produces: `HRDash.registerSection("leave", {init})`.

**Behaviour** (follow `hr-dashboard-leave-balances.js` patterns: request-id stale guards, company-dependent option refresh, optionsFailed subtitle, Clear, pagination):
- **Filter bar:**
  - From/To dd-mm-yyyy inputs, defaulting to today/today. Invalid input or From > To → inline message, and nothing reloads.
  - Chips:
    - Today
    - This week (Mon → today)
    - This month (1st → today)
    - Leave period (`range.from` of a summary fetched for the leave-period chip; or compute from 01-01 if unavailable — builder's call)
  - Company, Farm, Department, Designation, Leave Type, Status, search (debounced).
  - Clear resets everything to the defaults.
- **Every filter change** refetches the summary and table page 1 in parallel.
- **Cards:**
  - Headline: On Leave ("on leave" subtitle showing the range); then Total Applications; Pending Verification, Verified, Pending Approval, Approved.
  - Muted row: Draft, Rejected, Cancelled.
  - Clicking a bucket card sets Status to that bucket (clicking it again clears it).
- **Charts:**
  - A grid of 9 `.card` panels, 2 columns ≥ 1100px, 1 column below.
  - Each panel has a title and a subtitle stating what is counted and the range, including the `note` when present.
  - Approved-days charts say "approved leave days".
  - Ageing says "all open applications".
  - Next 7 days shows a name list under the chart (name · leave type, grouped by day).
  - Clicking a bar in charts 1–4 sets Farm / Department / Designation / Leave Type. "Other" and "(None)" are not clickable.
- **Table:**
  - The columns, in the spec's order.
  - Sortable headers: Application ID, Employee Name, From, Status.
  - The Status pill shows the bucket label, plus a small "legacy" tag when `legacy`.
  - Reason is truncated to 40 characters, with the full text in a `title`.
  - Pagination: 50 rows, shown as "1–50 of N".
- **Drawer:**
  - Clicking an Application ID fetches the detail and opens the right-hand drawer.
  - It shows the employee, leave and workflow blocks, and Balance ("–" when null).
  - It has buttons "Open in ERPNext ↗" (`/app/leave-application/<name>`, new tab) and "Open employee ↗".
  - It closes with the button, Esc or the backdrop, and focus returns to the link.

- [ ] **Step 1: Update the context test** for the new assets; run `--module upande_hr.www.test_hr_dashboard_context`. Expected: FAIL.
- [ ] **Step 2: Implement** the markup, the JS, `ASSET_FILES` and the CSS.
- [ ] **Step 3: Run the context test** (PASS) and `node --check` on the new JS (PASS).
- [ ] **Step 4: Browser smoke check** (the user is already logged in at http://localhost:8002).
  - Open `/hr-dashboard#leave` and use `location.reload()` after asset changes.
  - Check:
    - the cards and table load with no console errors;
    - a chip changes the range;
    - a chart bar click sets its filter;
    - the drawer opens and closes;
    - the sort toggles.
  - Do not enter credentials. If logged out, report that and stop the browser step.
- [ ] **Step 5: Commit** `feat(hr-dashboard): Leave section UI`.

### Task 6: Final verification

- [ ] Run each module and record the pass counts:
  - `upande_hr.api.test_leave_days`
  - `upande_hr.api.test_hr_dashboard_leave`
  - `upande_hr.www.test_hr_dashboard_context`
  - `upande_hr.api.test_hr_dashboard_leave_balances`
  - `upande_hr.api.test_hr_dashboard_employees`
- [ ] In the browser, check the Leave tab with:
  - today's range;
  - the leave-period range;
  - a restricted company filter;
  - the Status card click;
  - the drawer.
- [ ] Check the other tabs (Employees, Leave Balances) still load.
