# HR Dashboard — Recruitment and Tenure Sections

Date: 2026-12-10
App: `upande_hr` (kaitet-bench, site `david.local`, base branch `upande-kaitet`)

Builds on:
- `2026-12-04-hr-dashboard-employees-design.md`: the page shell, `window.HRDash`, hash routing, and company scoping (`_company_conditions`).
- `2026-12-07-hr-dashboard-leave-design.md`: the visible-employee gate, the `HRDash.charts` toolkit, the drawer, and `HRDash.attachDatePicker`.
- `2026-12-08-hr-dashboard-attendance-design.md`: watch-list cards, paged lists, and the card → tab pattern.

## Intent

Two placeholder tabs ("Recruitment", "Tenure") on `/hr-dashboard` become full sections, built to the same depth as Shift & Attendance. The user asked for an investigation of both areas and a comprehensive, creative section for each, with charts. They accepted the content list below.

- **Recruitment** answers: *What are we hiring for? Where is each candidate stuck? What needs chasing today? Are we hiring to plan?*
- **Tenure** answers: *How long do people stay? Who is leaving, and when? Who has a milestone, contract end or retirement coming up? Which exit records need cleaning up?*

Audience: HR Managers only, with the same gate as the rest of `/hr-dashboard`.

## What the data looks like (investigated 2026-12-10)

**Recruitment.** The whole hiring chain is linked:

    Job Requisition → Job Opening → Job Applicant → Interview / Interview Feedback → Job Offer → Employee (Employee.job_applicant) → Employee Onboarding

Volumes are small and recent (Sep–Oct 2026):
- 5 requisitions, 3 Filled in 2–5 days.
- 6 openings, 3 still Open.
- 92 applicants. 79 are for one Grower opening. 44 (48%) have no source.
- 24 interviews, 15 still Pending.
- 26 feedback rows (16 Cleared, 10 Rejected).
- 14 offers (13 Accepted, 1 Awaiting Response).
- 13 onboardings, all Pending.
- 1 Staffing Plan (Kaitet Ltd., Q1 2027): Packer ×20 and Driver ×1.

The section must look sensible with this little data and scale as volumes grow.

**Tenure.**
- 2,293 Active employees, each with a date of joining (back to 1994) and a date of birth.
- 127 have a retirement date and 17 a contract end date. Two contracts have already ended (10-11-2026, 27-11-2018) but those people are still Active.
- 1,085 have left: 17 `Left` and 1,068 `Inactive`. **The user decided that Inactive means "has left; may return later or not".**
- Only 37 of those 1,085 have a `relieving_date`. ERPNext keeps no status-change history for Employee, so the date someone was set to Inactive is not recorded anywhere.
- Activity records begin in 2026: attendance from 01-01-2026, check-ins from 01-05-2026, salary slips from 21-07-2026. 308 of the undated leavers have some activity; about 740 have none.
- `reason_for_leaving` is almost always empty.
- Employee Promotion has 0 rows. Employee Transfer has 5,232 rows, almost all bulk Holiday List changes. Career moves cannot be shown reliably.
- No returners can be matched by national ID. A returning worker most likely has their old record set back to Active.

## Approaches

The build approach follows from the three existing sections. The user handed over the "how" ("go ahead"); this is my call:

- **Chosen: two new sections in the existing page.** Each has its own whitelisted API module and JS file, using the same filters, cards, `HRDash.charts`, drawer and watch-list patterns. Both are built on one branch, `feat/hr-dashboard-recruitment-tenure`.
- Rejected: one combined "People flow" tab. The user asked for the two tabs the page already has.
- Rejected: building on Frappe report or dashboard-chart doctypes. They would add fixtures and records that uninstall must clean up, and they would not match the dashboard's look.

For dating exits that have no `relieving_date`, the user chose **option C** from three:
- A: recorded dates only.
- B: estimate from last activity.
- C: B plus a clean-up list.

## Global rules (both sections)

- HR Managers only: every whitelisted method calls `check_hr_manager()`.
- **Employees** are read through the permission-aware visible-employee gate (`frappe.get_list("Employee", filters=_company_conditions(...))`). This applies to options, drawers and watch lists too.
- **Recruitment doctypes** (Job Requisition, Job Opening, Job Applicant, Interview, Interview Feedback, Job Offer, Employee Onboarding, Staffing Plan) are read with `frappe.get_list`, so the user's own permissions apply. The company filter applies where the doctype has `company`. An applicant's company is the company of their opening.
- No new DB fields, doctypes, fixtures, patches or indexes. Uninstall leaves nothing behind.
- Dates are dd-mm-yyyy (`HRDash.formatDate`). Numbers use thousands separators. Percentages use 1 decimal; years use 1 decimal ("3.1 y").
- Charts are single-series in `--signal`, with no legend, a tooltip, an empty state and "View as table". Status colours are never used for series.
- Each section's summary endpoint takes < 2 s and every other endpoint < 1 s, with all companies, measured on a date the tests have not already queried (lesson from the Shift & Attendance build). Activity look-ups for leavers query by employee (indexed). They must never scan all of Attendance.
- Applicant phone numbers and emails are never shown. Names link to the ERPNext record (`/app/job-applicant/<name>`, `/app/employee/<id>`, etc.) and open in a new tab.

---

## Tenure section

### Filters

Company, Farm (`custom_farm`), Department, Designation, Employment type, and search (ID or name). A **Period** with From/To calendar pickers (default: the last 12 months to today) drives the flow measures: exits, joiners and turnover.

Snapshot measures (tenure, age, anniversaries, contracts, retirements) are always **as of today**. My call: an "as of" past date would need status history that ERPNext does not keep.

### Definitions

- **Active population:** `status = 'Active'` and `date_of_joining ≤ today`, matching the filters. My call: someone who hasn't started yet has no tenure. They still count as a joiner when their start date falls in the period.
- **Tenure:** today − `date_of_joining`, in years (days ÷ 365.25).
- **Leaver:** `status IN ('Left', 'Inactive')`, matching the filters.
- **Exit date and its basis**, first match wins:
  1. `relieving_date` → basis **Recorded**.
  2. Otherwise the latest of:
     - the last Employee Checkin (`date(time)`);
     - the last submitted Attendance with status Present / Half Day / Work From Home;
     - the last submitted Salary Slip `end_date`.

     → basis **Estimated**, naming which source gave the date.
  3. Otherwise → basis **Before records**. These people left before ERPNext held any activity for them. Records start on the earliest date across the three sources (01-01-2026 today).
- **Dated exit:** basis Recorded or Estimated. Only dated exits appear in time-based charts. Before-records leavers are counted in the cards, but never placed on a month.
- **Turnover rate (period):** dated exits in the period ÷ average headcount × 100.
  - Average headcount = (headcount at period start + headcount at period end) ÷ 2.
  - Headcount at a date X = everyone with `date_of_joining ≤ X` who is Active, or a dated leaver whose exit date is after X.
  - Before-records leavers count at X only when X is before records start.
- **Tenure at exit:** exit date − `date_of_joining`, for dated exits.

### Cards (row 1: snapshot; row 2: period)

1. **Active**: headcount.
2. **Median tenure**, with the average as subtitle.
3. **Under 1 year**: count, and % of Active.
4. **10+ years**: count, and % of Active.
5. **Exits in period**: dated exits. Subtitle: "x recorded · y estimated".
6. **Turnover rate**: for the period.
7. **Joiners in period**: Active or leavers with `date_of_joining` in the period.
8. **Exits without a leaving date**: Estimated + Before records, all time. Clicking it opens the clean-up list.
9. **Contracts ending ≤ 60 days**: includes overdue ones.

### Charts (2-column grid, like Attendance)

1. **Tenure bands** (hbar), Active: < 6 months, 6–12 months, 1–2 y, 2–5 y, 5–10 y, 10–20 y, 20+ y.
2. **Joiners per month** (column), over the period.
3. **Leavers per month** (column), dated exits over the period. The tooltip and table split Recorded and Estimated. The subtitle notes how many before-records leavers are not shown.
4. **Median tenure by department** (hbar). Clicking a bar sets Department.
5. **Median tenure by employment type** (hbar). Clicking a bar sets Employment type.
6. **Age bands** (column), Active: < 20, 20–29, 30–39, 40–49, 50–59, 60+.
7. **How long leavers stayed** (column), tenure at exit for dated exits: < 3 months, 3–6 months, 6–12 months, 1–2 y, 2–5 y, 5+ y.
8. **Still with us, by month joined** (column): for each of the last 18 join months, the % of that month's joiners who are Active today. My call: this replaces cohort-at-3/6/12-months retention, which needs exit dates that 740 leavers do not have.

### Watch lists (cards below the charts, each paged 50 at a time and showing a total)

1. **Work anniversaries, next 30 days**: 5, 10, 15, 20, 25, 30 and 35-year milestones. Shows employee, farm, department, date and years.
2. **Contracts ending or overdue**: Active, `contract_end_date ≤ today + 60`, sorted by date. Overdue ones are flagged "Overdue".
3. **Retirements, next 24 months**: Active, by `date_of_retirement`. The subtitle shows how many Active employees have no retirement date.
4. **Leavers without a leaving date (clean-up)**: employee, status, joined, estimated exit date, basis (source or "Before records"), last farm and department. Each links to the Employee record so HR can set `relieving_date`. Once set, the date becomes Recorded on the next load.

### Employee list and drawer

Tabs for **Active by tenure** (sortable by tenure) and **Leavers** (with exit date and basis), paged 50 at a time. Clicking a row opens a drawer with:
- joining date and tenure;
- employment type;
- contract end and retirement dates;
- internal work history rows (`Employee Internal Work History`);
- for leavers, the exit date, its basis, and each activity source's last date.

---

## Recruitment section

### Filters

Company, Department, Designation, Opening, and a **Period** with From/To pickers (default: the last 12 months to today).

- **Current-state** measures ignore the period: open requisitions and openings, pending interviews, offers awaiting a reply, pending onboarding.
- **Flow** measures use it. Each flow measure is tied to a date field:

| Flow measure | Date field |
|---|---|
| Applicants | `creation` |
| Requisitions | `posting_date` |
| Openings | `posted_on` |
| Interviews | `scheduled_on` |
| Offers | `offer_date` |
| Hires | Employee `date_of_joining` |

### Definitions

- **Funnel stages** per applicant in the period. Counts are cumulative: "reached at least this stage".
  1. **Applied**: every applicant.
  2. **Shortlisted**: status Shortlisted or Accepted, or has an Interview.
  3. **Interviewed**: has Interview Feedback, or an Interview with status Cleared, Rejected or Under Review.
  4. **Offered**: has a Job Offer (any status except Cancelled).
  5. **Accepted**: has a Job Offer with status Accepted.
  6. **Joined**: an Employee exists with `job_applicant` = this applicant.
- **Hire:** an Employee with `job_applicant` set and `date_of_joining` in the period.
- **Time to fill (requisition):** `completed_on − posting_date`, in days, for Filled requisitions.
- **Time to hire (applicant):** Employee `date_of_joining − applicant creation`, in days.
- **Stale interview:** `scheduled_on` < today and status Pending.
- **Offer waiting too long:** status Awaiting Response, more than 7 days after `offer_date`. My call on 7 days.
- **Overdue opening:** status Open and `closes_on` < today.
- **Overdue requisition:** status Pending or Open & Approved, and `expected_by` < today.
- **Pending onboarding:** `boarding_status` Pending or In Process (submitted). Days waiting = today − `date_of_joining`.

### Cards

Current state:
1. **Open requisitions**, with positions requested.
2. **Open openings**, with vacancies.
3. **In pipeline**: applicants with status Open or Shortlisted.
4. **Interviews awaiting feedback**: Pending or Under Review.
5. **Offers awaiting reply.**

Flow (period):

6. **Applicants.**
7. **Hires.**
8. **Average time to fill** (days).
9. **Average time to hire** (days).

Each card is clickable where a list exists.

### Charts

1. **Pipeline funnel** (`HRDash.charts.funnel`): Applied → Shortlisted → Interviewed → Offered → Accepted → Joined, with stage-to-stage conversion %.
2. **Applicant sources** (hbar), with "Not recorded" as its own bar.
3. **Applicants per week** (column), over the period.
4. **Interview results by opening** (hbar): % Cleared of feedback given. The tooltip shows "x of y".
5. **Days to fill, by requisition** (hbar), for Filled requisitions in the period.
6. **Applicants by status** (hbar): Open, Shortlisted, Accepted, Rejected.

### Openings table

One row per Job Opening that is Open, or was posted in the period:
- title, company and department;
- posted and closing dates;
- days open;
- vacancies;
- applicants, shortlisted, interviewed, offered and joined counts;
- status, with "Overdue" when past its closing date.

Clicking a row opens a drawer with:
- the linked requisition (positions, requested by, expected by);
- the applicants grouped by furthest stage (name linked, source, applied date, rating);
- the **rehire pool** for that opening (see below).

### Staffing plan vs actual

One row per Staffing Plan Detail whose plan period overlaps the selected period or is current or upcoming. Columns:
- plan name, company and plan period;
- designation;
- planned positions (`number_of_positions`);
- **live** Active headcount for that designation in the plan's company, computed now rather than the stored `current_count`;
- gap (planned − live);
- open vacancies from linked openings;
- estimated cost.

### Watch lists (paged 50, with a total)

1. **Openings past their closing date and still Open.**
2. **Stale interviews**: applicant, opening, scheduled date, days overdue.
3. **Offers awaiting reply > 7 days.**
4. **Pending onboarding**: employee, designation, joined, days waiting, status.
5. **Overdue requisitions**: designation, positions, expected by, days overdue.
6. **Rehire pool**: for each Open opening, leavers (Left or Inactive, via the Tenure definitions) whose last `designation` matches the opening's designation. It shows tenure, exit date and basis, and last farm. This follows the user's note that people who left "might return".

---

## Non-goals

- Creating or editing requisitions, openings, applicants, interviews, offers or employees from the dashboard.
- Career-progression analytics (promotions, transfers). The data is empty or is bulk Holiday List noise.
- Exit-interview and separation analysis: 0 rows.
- Detecting returners automatically. National IDs never match across records, and name + date of birth is unreliable.
- Salary or compensation analytics.

## Anti-goals

- Turnover numbers that silently mix recorded and guessed dates. Every estimated figure is labelled, and before-records leavers never land on a month.
- Showing applicants' personal contact details.
- Cards that disagree with their own lists. Each card total equals its list total for the same filters.
- A slow tab. Never scan the whole Attendance or Checkin tables to find leavers' last activity.

## Left to the builder

- Exact layout within the existing design language, and empty states.
- Query shapes, provided the speed rules and the definitions above hold.
- Test data: tests use savepoint + rollback for any synthetic records, and skip with a reason when the data a test needs does not exist.
