# HR Dashboard — Section Shell + Employees Section Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn `/hr-dashboard` into a multi-section page (hash-routed tabs) and rebuild its first section, Employees, to the approved spec.

**Architecture:** One www page with section containers; a shell script (`hr-dashboard.js`) owns routing and shared helpers on `window.HRDash`, and each section registers itself from its own script. Employees data comes from a new API module that resolves each employee's *effective* Shift and Holiday List in Python over the whole filtered set, so cards, filters, table and pagination always agree.

**Tech Stack:** Frappe/ERPNext + HRMS (kaitet-bench, site `david.local`, branch `upande-kaitet`), Python `IntegrationTestCase`, vanilla JS + CSS (no build step).

**Spec:** `docs/superpowers/specs/2026-12-04-hr-dashboard-employees-design.md`

## Global Constraints

- HR Managers only: every whitelisted method calls `check_hr_manager()`; page keeps the `is_hr_manager` gate and Guest redirect.
- Company scoping through `_allowed_companies()` / `_company_conditions()` applies to every row query **and** every option list.
- Effective Shift = active (`docstatus=1`, `status="Active"`, `start_date <= today`, `end_date` empty or `>= today`) Shift Assignment, latest `creation`; else Employee `default_shift` flagged `shift_is_default`.
- Effective Holiday List = latest-`creation` submitted (`docstatus=1`) Holiday List Assignment with `applicable_for="Employee"` whose Holiday List `from_date <= today` and `to_date` empty or `>= today`; else Employee `holiday_list`. (`holiday_list_start/end` are virtual — don't filter on them.)
- "Today" = `frappe.utils.getdate()` (site date).
- Status filter defaults to `Active` in the UI; Clear empties every filter including Status.
- Cards (Total/Male/Female) are computed over the full filtered set; Total includes other genders.
- Reason for Exit = `reason_for_exit` (custom Link), not `reason_for_leaving`.
- Not-assigned sentinel value: `"__not_assigned__"`.
- Page size 50; sort by `employee_name` then `name`.
- No new DB fields/doctypes (uninstall must leave nothing).
- Tests run with `bench --site david.local run-tests --module <module>` (works as of 2026-12-04). The pre-existing `test_employee_with_active_holiday_list_assignment_resolves_week_off` failure is in the old file being retired in Task 2.

## Review Focus

1. Cancelled (`docstatus=2`, 2,344 on site) or expired/future-dated assignments must be ignored, falling back to the Employee field — test in Task 1.
2. "Not assigned" Shift/Holiday List filter must return exactly the rows whose column shows "–", and cards must count them — test in Task 2.
3. A company-restricted HR Manager's option lists (shifts, holiday lists, designations, branches…) must not reveal values used only in other companies — test in Task 2.
4. Search text containing `%`, `_` or `'` must not error — test in Task 2.
5. `start` beyond total returns `employees == []` with the correct `total` and cards — test in Task 2.

---

### Task 1: Effective Shift / Holiday List resolvers

**Files:**
- Create: `upande_hr/api/hr_dashboard_employees.py`
- Test: `upande_hr/api/test_hr_dashboard_employees.py`

**Interfaces:**
- Consumes: `upande_hr.api.hr_dashboard.check_hr_manager`, `_allowed_companies`, `_company_conditions` (unchanged).
- Produces:
  - `NOT_ASSIGNED = "__not_assigned__"`
  - `effective_shifts(employees: list[dict]) -> dict[str, tuple[str | None, bool]]` — input rows have `name`, `default_shift`; output `{employee: (shift_type_or_None, is_default)}` for every input row.
  - `effective_holiday_lists(employees: list[dict]) -> dict[str, str | None]` — input rows have `name`, `holiday_list`; output for every input row.

- [ ] **Step 1: Write failing tests** in class `IntegrationTestEffectiveResolvers` (derive fixtures from live data with `frappe.get_all`, skip if none found; use `frappe.db.savepoint`/`rollback` only if you insert anything):
  - `test_active_assignment_wins_over_default_shift`: pick an employee with an active Shift Assignment per the Global Constraints definition; assert `effective_shifts([row])[name] == (that_shift_type, False)`.
  - `test_no_active_assignment_falls_back_to_default_shift`: employee with `default_shift` set and no active assignment → `(default_shift, True)`.
  - `test_no_assignment_and_no_default_is_none`: → `(None, False)`.
  - `test_cancelled_holiday_assignment_is_ignored`: employee whose only HLAs are `docstatus=2` → returns Employee `holiday_list`.
  - `test_current_holiday_assignment_returns_list_name`: employee with a current submitted HLA → returns that HLA's `holiday_list` (the **name**, not weekly_off).
  - `test_expired_holiday_list_falls_back`: employee whose submitted HLA's Holiday List `to_date < today` and no current one → Employee `holiday_list`.

- [ ] **Step 2: Run, expect ImportError/fail**
  Run: `cd /home/david/frappe/kaitet-bench && bench --site david.local run-tests --module upande_hr.api.test_hr_dashboard_employees`
  Expected: FAIL (module/functions missing).

- [ ] **Step 3: Implement `effective_shifts` and `effective_holiday_lists`** in `hr_dashboard_employees.py`. Fetch assignments in one `frappe.get_all` per doctype for the given employee names (`order_by="creation desc"`, keep first per employee), Holiday List dates via one `frappe.get_all("Holiday List")`. Use `get_all` (server-side, rows already scoped by the caller). Port the logic from `hr_dashboard._current_shifts` / `_current_week_offs`, returning the list name instead of `weekly_off`.

- [ ] **Step 4: Run, expect PASS** (same command).

- [ ] **Step 5: Commit**
```bash
git add upande_hr/api/hr_dashboard_employees.py upande_hr/api/test_hr_dashboard_employees.py
git commit -m "feat(hr-dashboard): resolve effective shift and holiday list per employee"
```

### Task 2: Employees endpoints (data + filter options); retire v1 endpoints

**Files:**
- Modify: `upande_hr/api/hr_dashboard_employees.py`
- Modify: `upande_hr/api/hr_dashboard.py` — keep only `STATUS_OPTIONS`, `check_hr_manager`, `_allowed_companies`, `_company_conditions`; delete `get_filter_options`, `get_dashboard_data`, `EMPLOYEE_FIELDS` and the private helpers moved/ported in Task 1.
- Delete: `upande_hr/api/test_hr_dashboard.py` (its permission, company-scoping, search, status, pagination cases are re-written against the new endpoints below).
- Test: `upande_hr/api/test_hr_dashboard_employees.py`

**Interfaces:**
- Consumes: Task 1 functions.
- Produces (both `@frappe.whitelist()`, both call `check_hr_manager()` first):
  - `get_employees(company=None, status=None, designation=None, department=None, employment_type=None, unit=None, branch=None, shift=None, holiday_list=None, search=None, start=0, page_length=50) -> dict`
    returns `{"employees": [row...], "total": int, "cards": {"total": int, "male": int, "female": int}}`;
    each row has keys: `name, company, employee_name, gender, date_of_birth, date_of_joining, status, designation, department, employment_type, employee_category, custom_farm, custom_business_unit, branch, holiday_list` (effective), `shift, shift_is_default, national_id, tax_id, sha_no, nssf_no, relieving_date, reason_for_exit`.
    `unit` filters `custom_farm`. `shift`/`holiday_list` equal to `NOT_ASSIGNED` match rows whose effective value is None.
  - `get_employee_filter_options() -> dict` with keys `companies, statuses, designations, departments, employment_types, units, branches, shifts, holiday_lists` (sorted lists of distinct non-empty strings, from employees in allowed companies; shifts/holiday_lists are distinct **effective** values) and `not_assigned: "__not_assigned__"`.

- [ ] **Step 1: Write failing tests** (user `teddy@upande.com` = unrestricted HR Manager; `pkiarie@karenroses.com` = HR Manager restricted to Karen Roses — both used by the v1 tests):
  - Permissions: `test_non_hr_manager_denied_on_both_endpoints` (new User without roles → `frappe.PermissionError` on each).
  - `test_total_and_cards_match_db`: no filters → `total == cards["total"] == frappe.db.count("Employee")`; `cards["male"] == count(gender="Male")`, `cards["female"] == count(gender="Female")`; `len(employees) == 50`.
  - `test_status_filter`: `status="Active"` → total == `count(status="Active")`, every row Active.
  - `test_each_simple_filter_narrows`: for each of `designation, department, employment_type, unit→custom_farm, branch`, take a value from options, assert total == db count for that field and every row matches.
  - `test_search_matches_id_and_name`: search by an employee's `name` and by `employee_name` both return that employee.
  - `test_search_special_characters_do_not_error`: `search="%'_"` returns a dict (Review Focus 4).
  - `test_shift_filter_agrees_with_column`: pick a value from `options["shifts"]`; every returned row's `shift` equals it and `total == cards["total"]`.
  - `test_not_assigned_shift_and_holiday_filters`: `shift=NOT_ASSIGNED` → every row `shift is None`; same for `holiday_list`; total equals count of such rows computed with Task 1 resolvers over all employees (Review Focus 2).
  - `test_start_beyond_total`: `start=total+10` → `employees == []`, `total` unchanged (Review Focus 5).
  - `test_rows_have_all_spec_keys`: first row's keys ⊇ the key list above.
  - Company scoping: `test_restricted_user_sees_only_their_company` (total == `count(company="Karen Roses")`), `test_restricted_user_requesting_other_company_gets_nothing` (`company="Kaitet Ltd."` → total 0), `test_restricted_user_options_scoped`: `options["companies"] == ["Karen Roses"]` and every value in `options["branches"]`, `["designations"]`, `["shifts"]` is used by at least one Karen Roses employee (Review Focus 3).

- [ ] **Step 2: Run, expect FAIL** (command from Task 1).

- [ ] **Step 3: Implement.** Approach: one `frappe.get_list("Employee", filters=…, or_filters=search, fields=[all row fields + default_shift], limit=0)` for the scoped/simple-filtered set; annotate with Task 1 resolvers; apply shift/holiday filters in Python; compute cards from the filtered list; sort by `(employee_name or "").casefold(), name`; slice `[start:start+page_length]`; set row `holiday_list` to the effective value and drop `default_shift` from output. Search `or_filters` on `name, employee_number, employee_name, national_id`.

- [ ] **Step 4: Run, expect PASS.** Also time it: `bench --site david.local execute upande_hr.api.hr_dashboard_employees.get_employees` as Administrator should return in under ~2s; if not, note it in the task report.

- [ ] **Step 5: Commit**
```bash
git add -A upande_hr/api
git commit -m "feat(hr-dashboard): employees endpoints with effective shift/holiday filters; retire v1 endpoints"
```

### Task 3: Section shell (nav, routing, shared helpers)

**Files:**
- Modify: `upande_hr/www/hr-dashboard.html`
- Modify: `upande_hr/public/js/hr-dashboard.js` (becomes the shell)
- Modify: `upande_hr/public/css/hr-dashboard.css`
- Test: `upande_hr/www/test_hr_dashboard_context.py` (existing; must stay green)

**Interfaces:**
- Produces `window.HRDash` with: `esc(v)`, `dash(v)`, `formatDate(v)`, `statusPill(status)`, `debounce(fn, ms)`, `apiCall(method, params) -> Promise` where `method` is relative to `upande_hr.api.` (e.g. `"hr_dashboard_employees.get_employees"`), `populateSelect(selectEl, options, placeholder, notAssignedValue?)` (adds a "Not assigned" option when `notAssignedValue` given), `registerSection(key, {init(rootEl)})`.
- DOM contract: nav links `<a data-nav="KEY" href="#KEY">`; sections `<section class="dash-section" data-section="KEY" hidden>`. Keys: `overview, employees, leave, attendance, recruitment, tenure`; labels: Overview, Employees, Leave, Shift & Attendance, Recruitment, Tenure.

- [ ] **Step 1: Markup.** Under the topbar add a nav row (template `.topbar__nav` pill style, active = `.on`). Replace the v1 page body with six `<section>`s; non-Employees sections contain a "Coming soon" card. Load `hr-dashboard.js` then `hr-dashboard-employees.js` (created in Task 4) — only inside the `is_hr_manager` branch.
- [ ] **Step 2: Shell JS.** Router on `DOMContentLoaded` and `hashchange`: unknown/empty hash → `employees`; show one section, set `.on`, call that section's `init(rootEl)` only the first time. Keep the avatar-initials code.
- [ ] **Step 3: Verify.** `bench --site david.local run-tests --module upande_hr.www.test_hr_dashboard_context` → PASS. `bench build --app upande_hr` not required (plain assets), but run `bench --site david.local clear-cache`. In the browser (`http://david.local:8000/hr-dashboard` or the bench's port) as an HR Manager: clicking each tab changes the hash and section; reloading `#tenure` opens Tenure; no console errors.
- [ ] **Step 4: Commit**
```bash
git add upande_hr/www upande_hr/public
git commit -m "feat(hr-dashboard): multi-section shell with hash routing"
```

### Task 4: Employees section UI

**Files:**
- Create: `upande_hr/public/js/hr-dashboard-employees.js`
- Modify: `upande_hr/www/hr-dashboard.html` (Employees section markup)
- Modify: `upande_hr/public/css/hr-dashboard.css`

**Interfaces:**
- Consumes: `window.HRDash` (Task 3); `get_employee_filter_options`, `get_employees` (Task 2).

- [ ] **Step 1: Markup** inside `data-section="employees"`: heading + subtitle, three cards (Total / Male / Female, Male & Female show `% of total`, `0%` when total is 0), filter bar (search input; selects for Company, Status, Designation, Department, Employment Type, Unit/Division, Branch, Shift; Holiday List as `<input list>` + `<datalist>` because the site has ~375 distinct lists; a Clear button), table with the 22 columns in spec order, empty state, pagination.
- [ ] **Step 2: JS.** `HRDash.registerSection("employees", {init})`: load options, set Status to `Active`, load data. Any filter change → `start=0` and reload; search debounced 300 ms; Holiday List input applies on `change` when value is empty or in the option list. Clear empties all filters (incl. Status) and reloads. Shift/Holiday List selects include "Not assigned" (`options.not_assigned`). Rows: ID and Full Name link to `/app/employee/<encodeURIComponent(name)>`, `target="_blank" rel="noopener"`; shift shows `"<shift> (default)"` when `shift_is_default`; dates via `formatDate`; all values escaped via `HRDash.esc`/`dash`. On fetch failure show an error message in the subtitle.
- [ ] **Step 3: CSS.** Sticky first two columns (ID, Full Name) on horizontal scroll with opaque background and correct `left` offsets, header cells above body cells (`z-index`); Holiday List input styled like the selects; Clear button in pill style.
- [ ] **Step 4: Verify in browser** as an HR Manager (`teddy@upande.com` or Administrator): first load shows Status=Active and Total ≈ 2,293 with Male+Female ≤ Total; Clear → ≈ 3,378; Shift "Not assigned" shows only "–" shift rows; Company filter updates cards; ID link opens the Employee in a new tab; scrolling sideways keeps ID/Name visible; Prev/Next paginate; no console errors. As `pkiarie@karenroses.com` only Karen Roses appears. As a user without HR Manager the Not-permitted panel shows.
- [ ] **Step 5: Commit**
```bash
git add upande_hr/public upande_hr/www
git commit -m "feat(hr-dashboard): Employees section with cards, filters and full roster"
```

### Task 5: Final verification

- [ ] **Step 1:** `bench --site david.local run-tests --module upande_hr.api.test_hr_dashboard_employees` and `--module upande_hr.www.test_hr_dashboard_context` → all PASS.
- [ ] **Step 2:** `grep -rn "get_dashboard_data\|get_filter_options\|week_off" upande_hr/` → no remaining references (except unrelated code outside the dashboard, if any).
- [ ] **Step 3:** Commit any fixes; report results with output.
