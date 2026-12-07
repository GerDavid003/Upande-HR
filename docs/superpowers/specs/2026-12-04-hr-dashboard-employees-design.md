# HR Dashboard — Section Shell + Employees Section

Date: 2026-12-04
App: `upande_hr` (kaitet-bench, site `david.local`, branch `upande-kaitet`)

## Intent

HR wants one comprehensive HR dashboard web page with six sections:
Overview, Employees, Leave Management, Shift & Attendance, Recruitment, Tenure.
Sections are built one at a time. **Overview is built last**: it will summarise
and chart the other sections, so the other sections' data must be reusable by it.

This spec covers (1) the multi-section page shell and (2) the first section,
**Employees**: a detailed, filterable view of the employee record, where every
row is a soft link back to the Employee doc. Later sections get their own specs.

Audience: **HR Managers only** (decided by the user). Everyone else sees the
existing "Not permitted" panel; Guests are redirected to login.

## Goals

- Page frame with section navigation that the later sections plug into.
- Employees section showing, per employee: Company, Employee ID, Full Name,
  Gender, Date of Birth, Date of Joining, Status, Designation, Department,
  Employment Type, Employee Category, Unit/Division, Business Unit, Branch,
  Holiday List, Shift, Statutory Details, Relieving Date, Reason for Exit.
- Number cards: Total employees, Male, Female — reflecting the current filters
  (whole filtered set, not just the visible page).
- Filters: search (ID or name), Company, Status, Designation, Department,
  Employment Type, Unit/Division, Branch, Shift, Holiday List.
- ID and Name link to the Employee record.

## Non-goals

- Editing employee data from the dashboard.
- Export to Excel/CSV (user can ask for it later).
- The other five sections (placeholders only — see below).
- Access for anyone other than HR Managers.

## Anti-goals

- Counts in the cards that disagree with the rows in the table under the same filters.
- A Shift/Holiday List filter that disagrees with the Shift/Holiday List column.
- Leaking employees from companies the user is restricted from (existing
  Company User Permission scoping must keep working for every query, including
  filter option lists).
- Losing the Upande "modern" template look (`~/Downloads/Dashboard Designs-*/ufd-modern-*.html`).

## Current state (what exists)

A first version already exists and is the starting point:

- `upande_hr/www/hr-dashboard.html` + `hr_dashboard.py` — page at `/hr-dashboard`,
  Guest redirect, `is_hr_manager` gate, Upande topbar.
- `upande_hr/api/hr_dashboard.py` — `check_hr_manager()`, `_allowed_companies()`
  / `_company_conditions()` (Company User Permission scoping), `get_filter_options()`,
  `get_dashboard_data()` (paginated roster, KPIs, current shift + week-off lookup).
- `upande_hr/public/js/hr-dashboard.js`, `public/css/hr-dashboard.css` — vanilla JS,
  fetch to `/api/method/...`, pagination of 50, design tokens copied from the template.
- Tests: `api/test_hr_dashboard.py`, `www/test_hr_dashboard_context.py`.

Gaps vs. this spec: no section nav; missing DOB, Business Unit, Branch, Relieving
Date, Reason for Exit; Holiday column shows the list's *weekly_off*, not its name;
no Designation / Employment Type / Unit / Branch / Shift / Holiday List filters;
cards are Total/Active/Left-Inactive/gender instead of Total/Male/Female.

Data on david.local (3,378 employees): Status Active 2,293 / Inactive 1,068 / Left 17;
Male 1,701 / Female 1,677; every employee has `custom_farm` and
`custom_business_unit`; 2,361 have `branch`; 3,334 submitted Shift Assignments;
738 have `default_shift`; 3,153 have `holiday_list`.

## Approaches considered

- **A. Single page, client-side section tabs (chosen).** `/hr-dashboard` keeps
  one shell; nav switches sections without reload; URL hash (`#employees`)
  makes sections bookmarkable. Each section = its own API module + JS file.
  Shared chrome/permission written once; Overview can reuse section data.
- B. Separate www page per section — full reloads, shared chrome duplicated,
  Overview must refetch everything. Rejected.
- C. Frappe desk Page (`/app/hr-dashboard`) — loses the Upande template look. Rejected.

User picked A.

## Design

### Page shell

- Topbar as today, plus a nav row of pills (template's `.topbar__nav` style):
  Overview · Employees · Leave · Shift & Attendance · Recruitment · Tenure.
- Hash routing: `#overview`, `#employees`, `#leave`, `#attendance`,
  `#recruitment`, `#tenure`. No hash / unknown hash → `#employees` for now
  (switch default to `#overview` when Overview is built).
- Each section is a container `<section data-section="employees">`; only the
  active one is visible. A section's JS is initialised lazily the first time it
  is shown and keeps its state (filters, page) when the user switches away and back.
- Sections not yet built show a simple "Coming soon" placeholder card.
- Code layout (per section, so later sections don't touch Employees):
  - `api/hr_dashboard.py` keeps shared helpers (`check_hr_manager`,
    `_allowed_companies`, `_company_conditions`). Employees endpoints move to
    `api/hr_dashboard_employees.py` (or stay in place — builder's call, but
    shared helpers must be importable by later section modules).
  - `public/js/hr-dashboard.js` becomes the shell (router, shared helpers:
    `esc`, `apiCall`, date formatting, select population) exposed on a single
    namespace, e.g. `window.HRDash`. `public/js/hr-dashboard-employees.js`
    registers the Employees section.
- Access: unchanged — every whitelisted method calls `check_hr_manager()`;
  page context keeps the `is_hr_manager` gate.

### Employees section

**Cards** (top): Total, Male, Female. Male/Female show count and % of Total.
All three computed server-side over the full filtered set (same conditions as
the table, **including Status** — so first load shows Active staff, ~2,293 on
david.local; Clear shows all, ~3,378). Total = filtered row count; genders other
than Male/Female count toward Total only.

**Filters** (filter bar, template pill/select style):

| Filter | Field / source |
|---|---|
| Search | `name`, `employee_number`, `employee_name`, `national_id` (LIKE, OR'd; national_id kept from v1 — builder's call) |
| Company | `company` (options scoped by allowed companies) |
| Status | `status` (Active, Inactive, Suspended, Left) — **defaults to Active** |
| Designation | `designation` |
| Department | `department` |
| Employment Type | `employment_type` |
| Unit/Division | `custom_farm` |
| Branch | `branch` |
| Shift | effective shift (see below) |
| Holiday List | effective holiday list (see below) |

- The v1 Employee Category *filter* is removed (not in the user's list);
  Employee Category stays as a column.
- Shift and Holiday List dropdowns include a "Not assigned" option matching
  employees with no effective value (builder's call).
- Scoping is by Company User Permission only — no Department/Branch User
  Permission scoping (builder's call; audience is HR Managers).
- "Clear" resets all filters to empty — including Status (shows everyone).
- Filter changes reset to page 1. Search is debounced.
- Option lists for each dropdown come from values actually used by employees in
  the user's allowed companies (so no empty choices and no cross-company leakage).

**Table columns** (in order): Company, Employee ID, Full Name, Gender, Date of
Birth, Date of Joining, Status, Designation, Department, Employment Type,
Employee Category, Unit/Division, Business Unit, Branch, Holiday List, Shift,
National ID, KRA PIN (`tax_id`), SHA No (`sha_no`), NSSF No (`nssf_no`),
Relieving Date (`relieving_date`), Reason for Exit (`reason_for_exit`, the
upande_hr custom Link to Employee Separation Type — not ERPNext's
`reason_for_leaving`).

- "Statutory Details" = exactly National ID, KRA PIN, SHA No, NSSF No.
- "Today" for shift/holiday effectiveness = site date (`frappe.utils.nowdate()`/`getdate()`).
- Employees with no effective Shift / Holiday List show "–".
- Employee ID shown = `name` (the Employee doc ID).
- ID and Full Name are links to `/app/employee/<name>`, opening in a new tab.
- ID and Full Name columns are sticky on horizontal scroll.
- Status as a coloured pill (existing style). Empty values show "–".
- Sorted by employee name; pagination 50 per page with "1–50 of N".

**Effective Shift** (column and filter must use the same definition):
the `shift_type` of the employee's Shift Assignment with `docstatus=1`,
`status="Active"`, `start_date <= today`, and (`end_date` empty or `>= today`);
if several, the most recently created. If none: the Employee's `default_shift`,
displayed with a "(default)" marker.

**Effective Holiday List** (column and filter, same definition):
the `holiday_list` of the employee's most recently created submitted Holiday
List Assignment (`applicable_for="Employee"`, `assigned_to=<employee>`) whose
Holiday List covers today (`from_date <= today`, `to_date` empty or `>= today`).
Note: `holiday_list_start/end` on the assignment are virtual fields — use the
Holiday List's real `from_date`/`to_date`. If none: the Employee's `holiday_list`.
Show the Holiday List **name**.

**Filtering by Shift / Holiday List** must happen before pagination and counting,
so it has to be expressed server-side for the whole filtered set (e.g. resolve the
effective value for the candidate employees, or a SQL subquery/join) — the approach
is the builder's call, provided cards, table and pagination agree and performance
is acceptable at ~3.4k employees. Shift/Holiday List filter options = distinct
effective values across allowed employees.

## Constraints

- Frappe/ERPNext + HRMS on kaitet-bench; vanilla JS + www page (no build step),
  matching the existing implementation.
- `frappe.get_list` aggregates need dict syntax (`{"COUNT": "name", "as": "count"}`).
- `bench run-tests` currently can't collect tests on this site (pre-existing
  erpnext bootstrap issue). Keep/extend the real test files, and verify with a
  temporary `bench execute` script using savepoints/rollback.
- Uninstall must leave nothing behind (this feature adds no DB fields; keep it that way).

## Left to the builder

- Whether Employees endpoints move to a new module or stay in `hr_dashboard.py`.
- SQL vs Python strategy for effective shift/holiday filtering.
- Exact debounce timing, placeholder copy, responsive tweaks.
