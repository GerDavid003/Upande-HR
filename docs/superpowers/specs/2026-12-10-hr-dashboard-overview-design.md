# HR Dashboard — Overview Section

Date: 2026-12-10
App: `upande_hr` (kaitet-bench, site `david.local`, base branch `upande-kaitet`)

Builds on:
- `2026-12-04-hr-dashboard-employees-design.md`: the page shell, `window.HRDash`, hash routing, and company scoping (`_company_conditions`, `_allowed_companies`).
- `2026-12-07-hr-dashboard-leave-design.md`: the `HRDash.charts` toolkit, the drawer, and `HRDash.attachDatePicker`.
- `2026-12-08-hr-dashboard-attendance-design.md`: attendance statuses and rates.
- `2026-12-10-hr-dashboard-recruitment-tenure-design.md`: `leaver_engine` (exit dating, `headcount_at`, `turnover`), the recruitment pipeline, and the period / invalid-period pattern.

## Intent

The "Overview" tab is still a "Coming soon" placeholder. It becomes the dashboard's front page: a visual summary of every other tab, built for **comparison**. It answers two questions at a glance:

- *Are things getting better or worse?* Headline figures with an arrow against the previous period.
- *Where do I need to look?* Farms side by side, so a struggling farm stands out.

The user asked for "more of visual representations in comparison and summary" and for "something brilliant based on what we've built". They chose option 3 (both comparisons) from three:
1. farm against farm;
2. this period against the last;
3. both.

They also asked for headcount distribution by farm, department and designation, split by gender. They approved the content below ("thats good").

Audience: HR Managers only, with the same gate as the rest of `/hr-dashboard`.

## Non-goals

- **No Contracts tab.** The user decided the Tenure tab's contract-end list is enough.
- No record-level lists or watch lists of its own. The Overview links into the other tabs for detail.
- No exports.
- No new targets or benchmarks. Farms are compared with each other, not with set goals.

## Anti-goals

- **It must not be slow.**
  - The Overview is the landing tab, so it must load fast.
  - It must not call every tab's summary.
  - It must not scan `tabAttendance` or `tabEmployee Checkin` in full. The MariaDB buffer pool is 128 MB, and the Attendance tab's 30-day queries already exceed their speed budget under memory pressure.
- **Its numbers must not contradict the tabs they summarise.** Where a figure is defined differently from a tab's figure, its subtitle says so.
- **Uninstall must leave nothing behind.** No new DB fields, indexes, fixtures or records.

## What the data looks like (investigated 2026-12-10)

**Headcount and gender.**
- There are 2,293 Active employees: 1,157 female and 1,136 male. Every one has a gender.
- Every Active employee has a farm (`custom_farm`). There are 11 farms:

  | Farm | Active | Female |
  |---|---|---|
  | Endebess | 474 | 170 |
  | Simotwo | 289 | 188 |
  | Torongo | 277 | 184 |
  | Kapkolia | 265 | 125 |
  | Post Harvest | 223 | 124 |
  | Lokitela | 211 | 87 |
  | Chepsito | 172 | 100 |
  | Kaptumbo | 126 | 86 |
  | Vale | 100 | 21 |
  | Karen | 94 | 54 |
  | Saboti | 62 | 18 |

- There are 33 departments and 131 designations. The largest designations are Grower (634), Task Worker (412) and Security Guard (155).
- The companies are Kaitet Ltd. and Karen Roses. One employee each sits under Kaitet Group and Westwood Dairies Limited.

**Activity.**
- Attendance runs from 01-01-2026. `tabAttendance` has single-column indexes on `attendance_date`, `employee` and `status`.
- A 30-day window grouped by employee and status uses the `attendance_date` range index.
- Leave Application has an `(employee, from_date, to_date)` index.

**Leavers.** 1,085 leavers, with exit dating per the Tenure design: Recorded, Estimated, or Before records.

**Recruitment.** Volumes are small: 6 openings (3 Open, 1 vacancy left), 92 applicants and 13 hires.

## Approach

The user's choice (option 3) fixes the content. The build approach is my call:

- **Chosen:** one new section in the existing page.
  - A new whitelisted module `upande_hr/api/hr_dashboard_overview.py`, which returns the whole page in one call: `get_overview(from_date, to_date, company)` plus `get_overview_filter_options(company)`.
  - A new `public/js/hr-dashboard-overview.js`.
  - The module computes with its own light, grouped queries. It reuses `leaver_engine` for exits, headcount and turnover. It reuses the recruitment and leave helpers only where they are cheap.
- **Rejected: calling each tab's summary endpoint from the browser.** That means six heavy requests per visit, including the slow attendance summary, and different filter semantics per tab.
- **Rejected: caching a nightly snapshot.** Figures would be stale. It also needs a scheduler job and stored records, which uninstall would have to remove.

## Filters

- **Period.** From and To, using `HRDash.attachDatePicker`, with the chips Last 12 months (the default), This year, Last year and Last 30 days.
  - A blank or reversed period shows the same inline message as Tenure. The parts that do not depend on the period stay visible: today's headcount, on leave today, open vacancies and the distribution charts. The parts that depend on it clear.
- **Company.** Allowed companies only.
- **Farm.** Clicking a farm row in the scorecard, or a farm bar, sets a farm filter for the whole page. A chip "Farm: Endebess ×" shows above the tiles, and Clear resets it.
- **Previous period.** This is the period of the same length ending the day before From. For Last 12 months that is the 12 months before.

## Content

### 1. Headline tiles (with an arrow against the previous period)

Each tile shows its value, the previous period's value, and a change arrow. The arrow is green or red only where better or worse is unambiguous; otherwise it is neutral grey. It is ▲ or ▼ with the absolute change, using percentage points for rates.

| Tile | Value | Compared with | Arrow colour |
|---|---|---|---|
| Active headcount | Active employees **today** | Headcount at the start of the period (`headcount_at(From − 1 day)`) | neutral |
| % female | Female share of today's headcount | none (cannot be reconstructed for past dates) | — |
| Joiners | `date_of_joining` in the period | Previous period | neutral |
| Exits | Dated exits in the period (Recorded + Estimated) | Previous period | up = red |
| Turnover rate | `leaver_engine.turnover` for the period | Previous period | up = red |
| Attendance rate | 30 days ending on min(To, today) (see "Attendance rate") | The 30 days before that | up = green |
| On leave today | Approved leave covering today | none | — |
| Open vacancies | Sum of vacancies on Open Job Openings | none | — |
| Median tenure | Active employees today | none | — |

**State and flow (my call, from the builder check).**
- *State* figures always describe **today** and do not move with the period: headcount, % female, median tenure, on leave today, open vacancies, the farm scorecard's state columns (headcount, % female, on leave today, median tenure, vacancies), the distribution charts and tenure bands. This keeps them equal to the Tenure tab, which is also as of today.
- *Flow* figures use the period: joiners, exits, turnover, leave days, the bridge, joiners/leavers per month. The attendance window is the 30 days ending on min(To, today).
- The previous-period arrow applies only to flows, plus headcount (today against the start of the period). State figures that cannot be reconstructed for past dates (% female, median tenure) carry no arrow.
- A To date in the future is capped at today for every calculation ("This year" already ends today, as on Tenure).
- The scorecard Total row equals the tiles for every column.

Tiles carry the farm filter when one is set. With a farm selected, Open vacancies shows only that farm's attributable vacancies (see "Vacancies by farm"), "–" if none can be attributed, with the subtitle "attributable to this farm". The recruitment funnel ignores the farm filter and says so. Every other tile is strictly farm-scoped. Tiles have no click action. That follows the final-review ruling that cards must not link to lists that count something else.

### 2. Farm scorecard

A table with one row per farm in scope, sorted by headcount descending, plus a **Total** row at the bottom.

| Column | Definition |
|---|---|
| Farm | `custom_farm` (rows with no farm grouped as "(No farm)", shown only if any exist) |
| Headcount | Active today |
| % female | of that headcount |
| Attendance rate | last 30 days ending on To, as tile |
| On leave today | as tile |
| Joiners | in period |
| Exits | dated exits in period |
| Turnover | farm turnover for the period (exits ÷ average farm headcount) |
| Median tenure | Active on To |
| Open vacancies | Open Job Openings whose department belongs to that farm, else "–" (see below) |

**Shading.**
- Each numeric column (except Headcount) gets a heat tint relative to the other farms in the table, using one sequential palette in `--signal` tints.
- Where better or worse is clear (attendance rate, turnover, exits), the tint is stronger for the farm that needs attention. Elsewhere the tint only shows magnitude.
- A small legend explains "darker = needs attention" and "darker = higher".
- Status red and green are never used as fills.

**Click.** Clicking a farm row sets the farm filter. Rows are keyboard-focusable buttons.

**Vacancies by farm.** Job Opening has a company and a department but no farm. A farm is credited with an opening's vacancies only when every Active employee in that opening's department belongs to one farm. Otherwise the opening counts only in the Total row. My call: farm-level vacancies are often "–" today; the Total row always matches the tile.

### 3. Workforce distribution, split by gender

Three charts, each with a toggle between **Counts** and **% of group**:

- **Headcount by farm.** All farms.
- **Headcount by department.** All departments, in a full-width panel, tall as needed (as in Tenure).
- **Headcount by designation.** The top 15 by headcount, then "Other (N designations)".

Each is a horizontal bar per group, split into two segments, Female then Male, sorted by total descending.
- In **% of group** mode each bar is 100% wide, which shows the gender balance.
- The tooltip and "View as table" give female, male, total and % female.
- A third segment, "Not recorded", appears only if any Active employee has no gender. There are none today.
- Clicking a farm bar sets the farm filter. Department and designation bars are not clickable; there is no such page filter.
- These show Active headcount **today**, so they do not depend on the period.

**Exception to the single-series chart rule.** All charts so far show one series in `--signal` with no legend. The gender charts are deliberately two-series:
- two neutral shades (a dark and a light `--signal` tint), never status colours;
- a small legend "■ Female ■ Male" in the panel header;
- patterns are not needed, because the order is fixed and the table view exists.

This is the user-approved exception; no other chart uses it.

`HRDash.charts` gains a `stackedHbar(el, rows, opts)` for this. Each row is `{label, segments:[{key, label, value}], total}`. The opts are `mode: "count" | "share"`, `onClick`, `tableCaption` and `emptyText`.

### 4. Cross-tab charts

Each chart is single-series unless stated, with a tooltip, an empty state and "View as table".

1. **Headcount bridge** (full width): a waterfall with Start (headcount on the day before From), + Joiners, − Exits, End (headcount on To).
   - The bars must reconcile: Start + Joiners − Exits = End.
   - The leavers who left before records began never land on a date, so they cannot be placed in the period. The reconciling difference is shown as a separate thin bar labelled "Adjustment (undated exits, status changes)" with its value. It is only shown if it is not zero.
   - New chart type `HRDash.charts.waterfall`.
2. **Joiners and leavers per month.** Two series by design: joiners as bars above the axis and exits as bars below it, in the same `--signal` colour family. Exits are a lighter tint and labelled. This uses the same months as Tenure.
3. **Attendance rate by farm** (last 30 days). Horizontal bars, sorted ascending so the weakest farm is on top. Click sets the farm filter.
4. **Leave days taken by farm** (in the period). Approved leave days in the period, divided by the farm's headcount ("days per employee"), so farms of different size compare fairly. The tooltip gives the total days. Leave days are counted as on the Leave tab.
5. **Recruitment funnel, small.** The same stages and numbers as the Recruitment tab's funnel for the period and company. The farm filter does not apply; the subtitle says so.
6. **Tenure bands.** The same bands and numbers as the Tenure tab's tenure bands chart, with Active employees on To.

Each panel header has a quiet "Open <Tab> →" link to the matching tab (Tenure, Shift & Attendance, Leave or Recruitment). It only switches tab: the router reads only the section key, so the company is not carried over (my call; adding that would change every tab).

## Definitions shared across the page

- **Leavers' farm.** All 1,085 leavers have `custom_farm`, so farm exits and farm turnover use it. Farm turnover = farm exits ÷ average farm headcount, where farm headcount on a date is `headcount_at` restricted to that farm's employees (by their current `custom_farm`; farm moves are not tracked). A "(No farm)" row appears only if some in-scope employee has no farm.
- **Population for attendance and leave.** Employees who are Active today (as the Attendance tab). Leave days per employee = approved leave days in the period taken by those employees ÷ the farm's headcount today.
- **Bridge adjustment** = End − (Start + Joiners − Exits), shown only when non-zero. Joiners include people who joined and left in the period, and exits include them too. The adjustment absorbs undated exits ("Before records"), status changes and employees without a joining date. Its tooltip says so.

- **Attendance rate.**
  - The formula is (Present + Work From Home + Half Day) ÷ (Present + Work From Home + Half Day + Absent), over submitted Attendance records in the 30 days ending on To.
  - It covers only employees in scope, and On Leave is excluded.
  - This is the rate **of marked attendance**. It is not the Attendance tab's "of expected" rate, which needs per-employee shift and holiday buckets and is too heavy for 11 farms × 30 days.
  - The tile and chart subtitles say "of marked attendance, last 30 days".
  - If the window has no marked records, show "–", not 0%.
- **Leave days and on leave today** follow the Leave tab's definitions: approved Leave Applications (status Approved, docstatus 1), with half days counted as 0.5.
- **Exits, turnover and median tenure** follow the Tenure design, through `leaver_engine`.

## Performance

- **Time budget.** One `get_overview` call stays under 1.0 s warm and under 2.5 s on a cold cache, for all companies and Last 12 months. A speed test enforces the warm budget, skipping with a reason when `free -m` shows memory pressure, to follow the existing pattern.
- **Attendance.** A single grouped query over the 30-day window on the `attendance_date` range index, grouped by employee and status. It is then joined in Python to the in-scope employee → farm map. The previous 30 days use one more such query.
- **Indexes.** No full scan of `tabAttendance` or `tabEmployee Checkin`. Verify with EXPLAIN in the task report.
- **Exit dating.** `leaver_engine.exit_info` already fetches activity only for leavers without a `relieving_date`. It is called once per request.

## Security and scope

- `check_hr_manager()` on both endpoints.
- Every read is restricted to the user's allowed companies, through `_company_conditions` / `_allowed_companies`.
- All SQL is parameterised.

## Display rules (as the rest of the dashboard)

- Dates dd-mm-yyyy. Thousands separators.
- Percentages and years use 1 decimal ("3.1 y").
- Changes show their sign: "+12", "−0.4 pts".
- Tables fit the 1216 px content width at a ~1300 px viewport without horizontal scrolling.
- The scorecard's 10 columns use fixed widths.
- Every chart has an empty state and "View as table".
- The tab keeps working at narrow widths through `overflow-x:auto` as a fallback.

## Testing

**API tests** (`upande_hr/api/test_hr_dashboard_overview.py`), using a savepoint and rollback for any writes, with data-dependent tests that skip with a reason when the data is missing:
- The HR gate and company scoping, including the restricted user `pkiarie@karenroses.com`.
- Today's headcount equals the Tenure Active card. Exits and turnover equal the Tenure summary for the same period and company.
- The scorecard Total row equals the tiles.
- The sum of the farm rows equals the Total for headcount, joiners, exits and on leave today.
- The bridge reconciles: start + joiners − exits + adjustment = end.
- Gender distribution: female + male (+ not recorded) per group equals the group's headcount, and the groups sum to the tile.
- The designation top-15 plus "Other" sums to the headcount.
- The previous period has the same length and ends the day before From.
- An invalid period raises a clear error.
- The farm filter narrows every figure except the recruitment funnel.
- A future To is capped at today; state figures do not change with the period.
- The speed test.

**Context test.** `www/test_hr_dashboard_context` includes the new asset file.

**Browser check.** Done by the controller.

## Left to the builder

- Exact column widths and chart heights.
- The palette steps for the heat tint and the two gender shades, within `--signal` tints.
- Whether `waterfall` and `stackedHbar` live in `hr-dashboard-charts.js` (preferred, alongside the others) or in the overview file.
- The order of the cross-tab panels within the grid, provided the bridge is first and full width.
