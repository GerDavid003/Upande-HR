# HR Dashboard — Leave Section

Date: 2026-12-07
App: `upande_hr` (kaitet-bench, site `david.local`, base branch `upande-kaitet`)
Builds on: `2026-12-04-hr-dashboard-employees-design.md` (page shell, `window.HRDash`, company
scoping) and `2026-12-07-hr-dashboard-leave-balances-design.md` (date inputs, drawer, farm).

## Intent

HR wants a **Leave** tab that covers every Leave Application and where it sits in the
"Leave Approval" workflow. The tab answers four questions:

- Who is on leave today, or over a period?
- How many applications are there, and how many are stuck at each workflow step?
- Where is leave being taken (farm, department, designation, leave type)?
- What is coming up next?

Every application links back to ERPNext, but a click first shows a details panel.

The charts are built as a shared **chart toolkit**, which the Overview section will reuse later.
Audience: HR Managers only (same gate as the rest of `/hr-dashboard`).

## Goals

- **Number cards** for the filtered set and date range:
  - On Leave (distinct people)
  - Total Applications
  - Pending Verification
  - Verified
  - Pending Approval
  - Approved
  - Draft
  - Rejected
  - Cancelled
- **Charts**:
  - Leave days taken per Farm, Department, Designation and Leave Type.
  - Leave-days trend.
  - Workflow funnel.
  - Pending-application ageing.
  - Who is on leave over the next 7 days.
  - Sick-leave days by weekday.
- **Applications table**, with these extra details per application:
  - posting date
  - half day
  - reason
  - leave approver
  - days in current state
- **Details panel**: opens when an application ID is clicked, and links on to `/app/leave-application/<name>`.
- **Filters**:
  - date range (From–To)
  - Company
  - Farm
  - Department
  - Designation
  - Leave Type
  - Status (workflow state)
  - search (employee ID or name, or application ID)

## Non-goals

- Approving, verifying or editing applications from the dashboard.
- Leave balances (those live in the Leave Balances tab).
- A month-grid calendar view.
- An Excel export. It is not asked for; the user can add one later on the Leave Balances pattern.

## Anti-goals

- Cards that disagree with the table under the same filters.
- An "On Leave" or "leave taken" figure that counts unapproved leave.
- Charts that disagree with the cards (for example, the sum of the per-farm bars ≠ total approved leave days in range).
- Leaking applications from companies the user is restricted from.
- Charts that break the template look, or the dataviz rules: no dual axis, no rainbow, status colours not reused as series colours, no number printed on every bar.

## Data facts (david.local, 2026-12-07)

**Workflow** ("Leave Approval", field `workflow_state`):

| From | Action (role) | To |
|---|---|---|
| Draft | Submit for Verification (HR User) | Pending Verification |
| Pending Verification | Verify (Farm Manager) | Verified |
| Verified | Forward to HR Manager | Pending Approval |
| Pending Approval | Approve (HR Manager) | Approved (docstatus 1) |
| (any open state) | Reject | Rejected |
| Approved | Cancel | Cancelled |

**Counts** (5,820 applications in total, leave dated 2026-01-01..2026-12-21):

| workflow_state | status | docstatus | Count |
|---|---|---|---|
| Approved | Approved | 1 | 5,407 |
| Approved by HR (legacy) | Approved | 1 | 135 |
| Draft | Open | | 146 |
| Pending Verification | | | 83 |
| Cancelled | | | 19 |
| Verified | | | 8 |
| Draft | Rejected | | 7 |
| Rejected | | | 7 |
| Draft | Approved | | 4 |
| Pending Approval | | | 4 |

2 people are on approved leave today.

**Leave Application fields used:** `employee`, `employee_name`, `company`, `department`, `custom_farm`, `leave_type`, `from_date`, `to_date`, `total_leave_days`, `half_day`, `half_day_date`, `posting_date`, `description`, `leave_approver`, `leave_approver_name`, `status`, `workflow_state`, `docstatus`, `modified`. Designation comes from the Employee (join).

## Approaches considered

**Counting rule.** Option A was chosen by the user: approved-only counting. "On Leave", "leave taken" and every leave-days chart count only applications whose `docstatus = 1` and `status = Approved`. That includes the legacy `workflow_state = "Approved by HR"`. Pending states get their own cards instead.

**Charts.** Option A was chosen by the user: hand-drawn SVG in vanilla JS, styled to the Upande template. It lives in a shared `HRDash.charts` toolkit with no new library and no build step. Rejected:
- Frappe Charts: its look differs from the template.
- Chart.js from a CDN: an external dependency, and a canvas is hard to theme to the template.

## Design

### Shell
- The "Leave" tab, key `leave`, gets a real section.
- `leave` is already in the router `KEYS` (`hr-dashboard.js:6`), and the nav link `data-nav="leave"` already exists.
- `hr-dashboard.html` has a `<section data-section="leave">` with a "Coming soon" card; the builder replaces its contents.
- The section is registered with `HRDash.registerSection("leave", …)`.

### Definitions
- **Range overlap**: an application overlaps From–To when `from_date <= To` and `to_date >= From`.
- **Approved**: `docstatus = 1` and `status = "Approved"`. This includes `workflow_state` "Approved" and "Approved by HR".
- **State bucket** of an application. This drives the cards, the Status filter and the funnel. Rules are evaluated **in table order; the first match wins**:

  | Bucket | Rule |
  |---|---|
  | Approved | the Approved definition above |
  | Cancelled | `docstatus = 2`, or `workflow_state = "Cancelled"` |
  | Rejected | `status = "Rejected"`, or `workflow_state = "Rejected"` (Drafts with status Rejected count here) |
  | Pending Verification / Verified / Pending Approval | `workflow_state` equals that value, and the application is not Approved, Cancelled or Rejected |
  | Draft | everything else (a docstatus 1 row with a non-Approved status, which does not occur today, also lands here). This includes the 4 Drafts whose status is Approved: they are not submitted, so they are not approved leave. My call. |

  Every application falls into exactly one bucket. The real data's 10 combinations were checked and each lands in exactly one bucket. With Status = All, the buckets sum to Total Applications.
- **Days in range** for an approved application is the number of its leave days that fall inside From–To:
  - Compute it with the existing `leave_balance_engine.days_in_range` (HRMS holiday-aware pro-rating, half-day rule), so the Leave and Leave Balances tabs agree.
  - Every "leave days" chart sums days in range.
- **On Leave**: the number of distinct employees with at least one approved application overlapping From–To. With From = To it is "on leave that day".

### Rows included
- Applications from employees in allowed companies (`_company_conditions` on the application's `company`).
- All employee statuses are included. My call: a person who has since left still took that leave.
- **Total Applications** = applications overlapping From–To that match the filters, including the Status filter. With Status = All it counts every state.
- Applications are scoped by leave dates, not by posting date.
- Search matches employee ID, employee name and application ID.

### Filters
- **Date range**: dd-mm-yyyy text inputs, as in Leave Balances.
  - Default From = To = today (the user asked for "that day").
  - From > To is rejected with a message, and nothing reloads.
  - Quick chips: Today · This week · This month · Leave period (start of the leave period containing today → today, via Leave Balances' `_default_from_date`). My call. "Leave period" means this everywhere in this spec.
- **Company, Farm, Department, Designation, Leave Type**: dropdowns. Farm, Department and Designation follow Company, as in the other sections. Option lists come from values used by applications or employees in allowed companies.
- **Status**: one of the buckets above, or All. The default is All.
  - The Status filter affects the table and the cards. Picking a status narrows Total Applications to that bucket.
  - The approved-only charts and the On Leave card ignore the Status filter, since they are approved by definition. Their subtitles say "approved leave".
  - Ageing and the funnel are workflow views. They also ignore the Status filter.
- Clear resets everything to the defaults.

### Cards (top row)
- **On Leave**: the headline card.
- **Total Applications**.
- **The four workflow cards**: Pending Verification, Verified, Pending Approval, Approved.
- **A muted row**: Draft, Rejected, Cancelled.
- Clicking a workflow card sets the Status filter. My call.
- Card numbers come from the same server conditions as the table.

### Charts
Charts sit below the cards and above the table, in a two-column responsive grid. Each chart has:
- a title and a one-line subtitle (what is counted and over which range);
- an empty state;
- a hover tooltip;
- a "View as table" toggle (for accessibility);
- a light skeleton while it loads.

| # | Chart | Form | Measure |
|---|---|---|---|
| 1 | Leave days by Farm | horizontal bar, sorted descending | approved days in range |
| 2 | Leave days by Department | horizontal bar, top 15 + "Other" | approved days in range |
| 3 | Leave days by Designation | horizontal bar, top 15 + "Other" | approved days in range |
| 4 | Leave days by Leave Type | horizontal bar, sorted descending | approved days in range |
| 5 | Leave days trend | line. Daily buckets if the range is ≤ 62 days, otherwise monthly. A range of 1 day shows the last 30 days ending on To, and the subtitle says so. | approved days per bucket |
| 6 | Workflow funnel | horizontal funnel bars: Submitted → Verified → Approved | applications overlapping the range |
| 7 | Pending ageing | column chart, 3 buckets: 0–3 / 4–7 / 8+ days | days in current state |
| 8 | Next 7 days | column chart, one column per day (today … today+6), plus a list of names under it | approved people on leave that day |
| 9 | Sick leave by weekday | column chart, Mon–Sun | approved days in range, for leave types whose name matches `LIKE '%Sick%'` (no hard-coded list) |

Notes on the charts:
- **Chart 6 (funnel).** Its counts are derived from current states:
  - Submitted = every application except Draft.
  - Verified = Verified + Pending Approval + Approved.
  - Approved = Approved.
  - Each step shows its conversion %. Rejected and Cancelled are listed under the chart. Ignores the Status filter.
  - Rejected and Cancelled applications are not in any step. The legacy "Approved by HR" rows count as Verified even though they skipped verification; the subtitle notes this.
- **Chart 7 (ageing).**
  - Counts applications in Pending Verification, Verified or Pending Approval.
  - Ageing is measured as today − `modified` date. This is a proxy for "time in this state". My call: there is no state-timestamp field.
  - It ignores the date range but honours Company, Farm, Department, Designation and Leave Type. The subtitle says "all open applications".
- **Chart 8 (next 7 days).** Fixed to the 7 days starting today. It honours every filter except the date range and Status.
- **Chart 9 (sick leave by weekday).** Day-level, so it needs the expansion described under Implementation guidance.
  - Holidays from the employee's holiday list are excluded, using the same holiday rule as `days_in_range`.
  - A half day counts 0.5 on its `half_day_date`. Half-day detection follows the engine (`total_leave_days % 1`), not the `half_day` flag.
  - A range of 1 day shows the leave period instead, and the subtitle says so.

### Chart toolkit (`HRDash.charts`)
New file: `public/js/hr-dashboard-charts.js`.

**API:**
- `hbar(el, rows, opts)`
- `column(el, rows, opts)`
- `line(el, points, opts)`
- `funnel(el, steps, opts)`
- `rows` is `[{label, value, hint?}]`.
- `opts` is `{valueFormat, emptyText, maxBars, onClick?}`.
- Each function renders an inline SVG plus an HTML tooltip and a hidden `<table>` (for "View as table").

**Marks** (dataviz skill):
- Bars are thin, with a 4px radius on the data end only, anchored to the baseline.
- 2px gaps between adjacent bars.
- Lines are 2px, with ≥ 8px point markers shown on hover.
- Grid and axes are recessive (`--hairline`, `--ink-3`).
- Value labels only on the hovered bar and on the top bar or the last point (selective direct labels).
- Text uses text inks, never the series colour.

**Colour.** Every chart is **single-series**, so no categorical palette is needed and there is no legend; the title names the series.
- The series colour is the template accent `--signal #228883`. Validator result for it on a white surface:
  - lightness: pass
  - contrast: pass
  - categorical chroma floor: fail (0.089)
- That floor applies only to categorical palettes, so it does not apply to a lone single-series colour.
- Anything that later needs more than one series, for example in Overview, must first validate a categorical palette with `validate_palette.js`.
- Status colours (`--danger`, `--warn`, `--good`) are not used for series. The 8+ ageing bucket gets a text label ("needs attention") rather than red.

**Interaction:**
- A per-mark tooltip on hover or focus, with hit targets larger than the mark.
- Keyboard focusable marks.
- Bars in charts 1–4 are clickable: a click sets the matching filter (Farm, Department, Designation, Leave Type). My call.

**Responsive:** the SVG uses a `viewBox` and re-renders on container resize (debounced).

**Reuse:** the toolkit has no knowledge of leave, so Overview can reuse it.

### Applications table
Columns, in order:

| Column | Notes |
|---|---|
| Application ID | link that opens the details panel |
| Employee ID | link to `/app/employee/<id>`, new tab |
| Employee Name | |
| Company | |
| Farm | |
| Department | "–" when empty (1 application has none; charts label it "(None)") |
| Designation | |
| Leave Type | |
| From | dd-mm-yyyy |
| To | dd-mm-yyyy |
| Total Days | |
| Days in Range | approved applications only; "–" for the others |
| Half Day | Yes/–, with the half-day date |
| Status | workflow-state pill |
| Days in State | |
| Posting Date | dd-mm-yyyy |
| Leave Approver | "–" when empty (about 4,200 applications have none; no link) |
| Reason | truncated; full text in a tooltip |

- Default sort: From descending, then Application ID.
- The Application ID, Employee Name, From and Status columns are sortable both ways, using the Employees sort pattern.
- Pagination: 50 rows per page.
- The Status pill shows the bucket name. "Approved by HR" shows as Approved with a small "legacy" hint.

### Details panel
- Clicking an Application ID opens a right-hand drawer, reusing the `hrd-drawer*` classes from Leave Balances. It does not navigate away.
- **The drawer shows:**
  - The employee block: name, ID (linked), company, farm, department, designation.
  - The leave block: leave type, from, to, total days, half day (and its date), posting date, reason in full.
  - The workflow block: the current state pill, days in state, leave approver, and the last-modified date.
  - That employee's **closing balance** for this leave type as at today: `leave_balance_engine.compute_balances` for that one pair, with From = start of the leave period and To = today. My call: it is useful context when approving. LWP types (`Leave Type.is_lwp`) show "–".
- **Its actions:**
  - "Open in ERPNext ↗" → `/app/leave-application/<name>`, in a new tab.
  - "Open employee ↗".
- It closes with a button, Esc or a click on the backdrop. Focus returns to the link.
- The data comes from one endpoint, `get_leave_application_detail(name)`, which checks the HR-Manager role and company scope.

### API (`upande_hr/api/hr_dashboard_leave.py`)
Every method is whitelisted and calls `check_hr_manager()`. Every method applies company scoping.

| Method | Returns |
|---|---|
| `get_leave_filter_options(company=None)` | `{companies, farms, departments, designations, leave_types, statuses}`. The dependent lists are scoped to the company. |
| `get_leave_summary(from_date, to_date, company, farm, department, designation, leave_type, status, search)` | `{cards: {on_leave, total, pending_verification, verified, pending_approval, approved, draft, rejected, cancelled}, charts: {by_farm, by_department, by_designation, by_leave_type, trend: {granularity, points}, funnel, ageing, next_7_days: {days, people}, sick_by_weekday}}` |
| `get_leave_applications(…same filters…, start, page_length, sort_by, sort_order)` | `{rows, total}` |
| `get_leave_application_detail(name)` | the details-panel data |

- Dates are parsed and validated as in Leave Balances (`_resolve_dates`).
- `page_length` is clamped to 0..500, and `start` to ≥ 0.
- `sort_by` comes from a whitelist.

### Code layout
- New files:
  - `upande_hr/api/hr_dashboard_leave.py`
  - `public/js/hr-dashboard-charts.js`
  - `public/js/hr-dashboard-leave.js`
- The markup goes in `www/hr-dashboard.html`, and the CSS in `public/css/hr-dashboard.css`, with `hrd-chart*` namespaced classes.
- Add both JS files to `ASSET_FILES` in `www/hr_dashboard.py`. Load `hr-dashboard-charts.js` before the section scripts.
- Tests: `upande_hr/api/test_hr_dashboard_leave.py`.

## Constraints

- No new DB fields or doctypes; uninstall leaves nothing behind.
- Vanilla JS and a www page, with no build step and no chart library.
- Speed target: the summary (cards plus all charts) and the first page of the table each load in < 2 s for a full leave-period range across all companies.
- Numbers are shown with at most 2 decimals. Dates are dd-mm-yyyy everywhere.
- Tests run with `bench --site david.local run-tests --module upande_hr.api.test_hr_dashboard_leave`.

## Tests must prove

- Each bucket rule, including "Approved by HR" and Drafts with status Approved or Rejected. The bucket counts sum to Total.
- Cards and table totals agree under the same filters, for every Status value. With Status = All the buckets sum to Total.
- On Leave counts distinct employees and approved applications only.
- For the per-farm, per-department, per-designation and per-leave-type charts, the sum of the bars equals the sum of Days in Range over approved applications.
- For a sample straddling the range edges, Days in Range equals `leave_balance_engine.days_in_range`.
- Company scoping applies to every endpoint, including options and detail.
- Every endpoint is denied to a non-HR-Manager.
- From > To raises a ValidationError.
- Ageing buckets include only the open workflow states.

## Implementation guidance

- Days in range: compute once per request for the approved applications that overlap the range, and reuse it within that request for the cards and charts. The table is a separate call and computes it only for its page's rows.
- `days_in_range(rows, from_date, to_date)` returns `{name: days}`. Fully-inside applications use `total_leave_days`; straddlers call HRMS `get_number_of_leave_days` once each (Leave Type lookup, holidays query and `validate_leave_access` per call). Tests must run as an HR Manager.
- **New helper needed: per-day expansion** for charts 5 and 9. The engine has **no** reusable holiday loader. The helper:
  - bulk-loads holidays with HRMS's batched helpers `hrms.utils.holiday_list.get_holiday_list_ranges_for_employees` and `get_holidays_in_ranges_map` (the same holiday-list resolution HRMS uses, including Holiday List Assignments). Calling HRMS per employee takes 8.5 s for a year range on this site, so it is not an option;
  - caches Leave Type `include_holiday`;
  - expands each approved application to dates, skipping holidays unless `include_holiday` is set; the half-day date counts 0.5.
  - **Rule:** for each application, the sum of its expanded days within From–To equals `days_in_range`, so the charts agree with the cards. A test proves this.
  - Where holiday lists changed after an application was approved, the expansion can disagree with the recorded days. The helper then scales that application's daily values so they sum to `days_in_range`; if the expansion is empty, it spreads the days evenly over the clipped calendar days.
- Keep within the speed target on a leave-period range: the bulk helper may also be used to compute straddlers, provided it matches `days_in_range`.

## Left to the builder

- Query shapes, and how the summary and table share computed days in range.
- Exact chart dimensions, tick counts and skeleton styling, within the template.
- Chip styling and the responsive breakpoints for the chart grid.
