# Farm Staffing Plans with Budget Guide Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Staffing Plan, Job Opening and Job Offer optionally farm-scoped, and show a non-blocking budget warning based on full headcount cost.

**Architecture:** Use `override_doctype_class` subclasses of the HRMS `StaffingPlan`, `JobOpening` and `JobOffer`. They share one helper module for farm-aware counts and plan lookup. New fields are Custom Fields in `fixtures/custom_field.json` (module `Upande Hr`). Form behaviour comes from `doctype_js` files.

**Tech Stack:** Frappe/ERPNext/HRMS v16 (local 16.51, live 16.11), Python, Frappe form JS.

**Spec:** `docs/superpowers/specs/2026-12-17-farm-staffing-plan-design.md`

## Global Constraints

- Work in `/home/david/frappe/kaitet-bench/apps/upande_hr` on a new branch `feat/farm-staffing-plan` cut from `upande-kaitet`. Carry over the uncommitted `hooks.py` change (`required_apps = ["upande_stores", "upande_core"]`) and the spec.
- Every HRMS name that is imported or overridden must exist in HRMS v16.10.0. Check with `git -C ../hrms show v16.10.0:<path>`. Already confirmed: `StaffingPlan.set_total_estimated_budget`, `StaffingPlan.validate_overlap`, `get_designation_counts`, `JobOpening.validate_current_vacancies`, `JobOffer.validate_vacancies`.
- All new Custom Fields have `"module": "Upande Hr"`. The existing `Staffing Plan-custom_farm` record moves into that module through the fixture. The existing uninstall hooks then clean up the fields and their columns. Add no other uninstall code.
- With no farm, behaviour must equal stock HRMS, apart from the explicit rules in the spec (no plan may mix company-wide and farm scope, and a farm opening needs a farm plan).
- The budget check only warns (orange `msgprint`). It never raises.
- Tests: `HRMSTestSuite` style, as in `upande_hr/overrides/test_leave_application.py`. Run with `bench --site david.local run-tests --module <module>` from `/home/david/frappe/kaitet-bench`. Tests do NOT create companies or farms (company creation is too slow on this bench): use the existing company `Karen Roses` and farms `Kapkolia` (A) and `Simotwo` (B). Create only lightweight records (a unique test designation, employees, plans, budgets), and make sure everything rolls back.
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Do not push.

## Review Focus

1. **Stale counts in the browser.** HRMS's own JS designation handler also calls the company-wide count. Its reply must not overwrite the farm count. Queue our call with `frappe.after_ajax`. Verify in the browser (Task 4) that a farm row ends up showing the farm count.
2. **Unticking the checkbox on an existing farm plan.** `custom_farm` is cleared and counts go back to company-wide. Tested in Task 1.
3. **A Budget with `budget_amount` 0 or empty.** There's no warning, and the balance equals the committed amount minus the headcount cost, without errors. Tested in Task 3.
4. **A Job Opening with no farm when only farm plans exist** for the designation and dates. It must fail with a clear "set a farm" message, not link to an arbitrary farm. Tested in Task 5.
5. **Cancelled or amended plans.** Only `docstatus == 1` plans count, for overlap, budget committed amount and plan lookup. Tested in Tasks 2 and 3.

---

### Task 1: Fields, farm-aware counts, Staffing Plan override

**Files:**
- Modify: `upande_hr/fixtures/custom_field.json`. Add the records listed below, and the `Staffing Plan-custom_farm` record with `module: "Upande Hr"`, `depends_on` and `mandatory_depends_on` set to `eval:doc.custom_is_farm_plan`, `insert_after: custom_is_farm_plan`.
- Create: `upande_hr/staffing/__init__.py`, `upande_hr/staffing/counts.py`
- Create: `upande_hr/overrides/staffing_plan.py`
- Modify: `upande_hr/hooks.py` (`override_doctype_class`)
- Test: `upande_hr/overrides/test_staffing_plan.py`

Custom Fields (dt · fieldname · type · options · insert_after · flags):
- Staffing Plan · `custom_is_farm_plan` · Check · · `department` · label "Farm Staffing Plan"
- Staffing Plan · `custom_budget` · Link · Budget · `total_estimated_budget` · label "Budget"
- Staffing Plan · `custom_total_headcount_cost` · Currency · `Company:company:default_currency` · `custom_budget` · read_only
- Staffing Plan · `custom_budget_amount` · Currency · same · `custom_total_headcount_cost` · read_only
- Staffing Plan · `custom_budget_committed` · Currency · same · `custom_budget_amount` · read_only, label "Committed by Other Plans"
- Staffing Plan · `custom_budget_balance` · Currency · same · `custom_budget_committed` · read_only
- Staffing Plan Detail · `custom_headcount_cost` · Currency · same · `total_estimated_cost` · read_only, in_list_view 0
- Job Opening · `custom_farm` · Link · Farm · `designation` · label "Farm"

Note: Staffing Plan has a `field_order` Property Setter that lists `custom_farm`. After migrating, check the form layout. If new fields land at the end, add them to that Property Setter's value in a patch and record the patch in `patches.txt`.

**Interfaces:**
- Produces: `upande_hr.staffing.counts.get_designation_counts(designation: str, company: str, farm: str | None = None, job_opening: str | None = None) -> dict | bool`. It is whitelisted and returns `{"employee_count": int, "job_openings": int}`. With no farm it delegates to the HRMS function. With a farm it uses the same company + descendants set and adds `custom_farm = farm` to both the Employee and Job Opening counts.
- Produces: `upande_hr.overrides.staffing_plan.CustomStaffingPlan(StaffingPlan)`, which provides `plan_farm(self) -> str | None`: it returns `custom_farm` when `custom_is_farm_plan` is set and `None` otherwise.

- [ ] **Step 1: Branch.** `git checkout -b feat/farm-staffing-plan`. Expected: the hooks.py change and the spec are still uncommitted on the new branch.
- [ ] **Step 2: Write failing tests** in `test_staffing_plan.py`. Fixture: farms `_Test Farm A` and `_Test Farm B`, designation `_Test Farm Picker`, and 3 active employees on farm A, 2 on farm B, 1 with no farm, all in `_Test Karen Roses`.
  - `test_farm_plan_counts_only_farm_employees`: farm plan for A with vacancies 4 and cost 1000. After `insert()`: `current_count == 3`, `number_of_positions == 7`, `custom_headcount_cost == 7000`, `custom_total_headcount_cost == 7000`, `total_estimated_budget == 4000` (stock cost unchanged).
  - `test_company_plan_counts_whole_company`: no checkbox. `current_count == 6`.
  - `test_unticking_clears_farm`: save a farm plan, untick the checkbox and save again. `custom_farm` is None and `current_count == 6`.
  - `test_farm_required_when_ticked`: checkbox set with no farm. `insert()` raises `frappe.MandatoryError`.
- [ ] **Step 3: Run and confirm failure.** `bench --site david.local run-tests --module upande_hr.overrides.test_staffing_plan`. Expected: FAIL (counts are company-wide, and the fields are missing until migrate).
- [ ] **Step 4: Implement.** Add the fixture entries and run `bench --site david.local migrate`. Write `counts.get_designation_counts`. Write `CustomStaffingPlan`: `validate()` clears `custom_farm` when unticked, then calls `super().validate()`. Override `set_total_estimated_budget()` so it is the same as stock but uses `counts.get_designation_counts(detail.designation, self.company, self.plan_farm())`, then sets `custom_headcount_cost = number_of_positions × estimated_cost_per_position` per row and their sum as `custom_total_headcount_cost`. Register it in `override_doctype_class`.
- [ ] **Step 5: Run the tests.** Expected: PASS.
- [ ] **Step 6: Commit.** `feat(staffing): farm-scoped staffing plan counts and headcount cost`

### Task 2: Overlap rule

**Files:** Modify `upande_hr/overrides/staffing_plan.py`. Test: `upande_hr/overrides/test_staffing_plan.py`.

**Interfaces:** Consumes `CustomStaffingPlan.plan_farm()`.

- [ ] **Step 1: Write failing tests.** All plans cover 2027-01-01 to 2027-12-31 for `_Test Farm Picker`. "Submitted" means `docstatus 1`.
  - `test_two_farms_do_not_clash`: submitted plan for A, then a plan for B. Inserting B succeeds.
  - `test_same_farm_clashes`: submitted plan for A, then another for A. Raises `frappe.ValidationError` with a message that names the existing plan.
  - `test_company_plan_blocks_farm_plan` and `test_farm_plan_blocks_company_plan`: both directions raise.
  - `test_cancelled_plan_does_not_block`: submit plan A, cancel it, then another plan for A inserts fine.
- [ ] **Step 2: Run.** Expected: `test_two_farms_do_not_clash` FAILS (stock blocks it).
- [ ] **Step 3: Implement `validate_overlap(self, staffing_plan_detail)`.** Use the stock query (same designation, `docstatus == 1`, overlapping dates, same company, `sp.name != self.name`) with an added scope condition. A farm plan conflicts with a company-wide plan (`ifnull(custom_is_farm_plan,0)=0`) or a plan for the same farm. A company-wide plan conflicts with any plan. Messages:
  - Farm conflict: `_("Staffing Plan {0} already exists for designation {1} on farm {2}")`
  - Mixed scope: `_("Staffing Plan {0} already covers designation {1} for the whole company. Use either one company-wide plan or farm plans for the same period, not both.")`, with the matching farm-side wording when a company plan meets an existing farm plan.
  - Otherwise, the stock message.
- [ ] **Step 4: Run the tests.** Expected: PASS, and Task 1 tests still pass.
- [ ] **Step 5: Commit.** `feat(staffing): farm-aware staffing plan overlap rule`

### Task 3: Budget guide (server)

**Files:** Create `upande_hr/staffing/budget.py`. Modify `upande_hr/overrides/staffing_plan.py`. Test: `upande_hr/staffing/test_budget.py`.

**Interfaces:**
- Produces: `budget.get_budget_position(budget: str, exclude_plan: str | None) -> dict`, which returns `{"amount": float, "committed": float}`. `amount` is `Budget.budget_amount` (0 if empty). `committed` is the sum of `custom_total_headcount_cost` over submitted Staffing Plans with `custom_budget = budget` and `name != exclude_plan`.
- Produces: `budget.budget_query(doctype, txt, searchfield, start, page_len, filters) -> list`, a whitelisted `set_query` function. `filters` has `company`, an optional `farm`, `from_date` and `to_date`. It returns submitted Budgets for the company whose fiscal range (`from_fiscal_year.year_start_date` to `to_fiscal_year.year_end_date`) overlaps the plan dates. When `farm` is given, it also requires `budget_against = "Farm"` and `farm = farm`. Matching on `txt` covers name, farm and account.

- [ ] **Step 1: Write failing tests.** Create a submitted Budget for `_Test Karen Roses` against Farm A, amount 10000, FY2027. Create the fiscal year and an expense account if they are missing.
  - `test_within_budget_no_warning`: farm plan A with headcount cost 7000 and `custom_budget` set. Afterwards `custom_budget_amount == 10000`, `custom_budget_committed == 0`, `custom_budget_balance == 3000`, and `frappe.message_log` contains no budget message.
  - `test_over_budget_warns_but_saves`: a submitted plan already commits 7000. A second plan (another designation, same farm and budget) costs 5000. It saves, `custom_budget_balance == -2000`, and `message_log` contains "exceeds".
  - `test_cancelled_plans_not_committed`: cancel the first plan. The second plan's `custom_budget_committed == 0`.
  - `test_zero_budget_amount`: a budget with amount 0 doesn't fail. The balance is `-(headcount cost)` and a warning is shown.
  - `test_budget_query_filters_farm_and_year`: a Farm B budget and an FY2026 budget are not returned for a Farm A plan in 2027.
- [ ] **Step 2: Run.** `bench --site david.local run-tests --module upande_hr.staffing.test_budget`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `CustomStaffingPlan.validate()`, after `super().validate()`, call `self.set_budget_position()`. With no `custom_budget`, it zeroes the three fields. Otherwise it sets amount, committed and `balance = amount − committed − custom_total_headcount_cost`. When balance < 0, it calls `frappe.msgprint(_("Headcount cost {0} exceeds the remaining budget {1} on {2} by {3}"), indicator="orange", title=_("Over Budget"))`, with amounts formatted by `fmt_money(..., currency=company currency)`.
- [ ] **Step 4: Run the tests.** Expected: PASS, and Task 1 and 2 tests still pass.
- [ ] **Step 5: Commit.** `feat(staffing): budget guide on staffing plan`

### Task 4: Staffing Plan form

**Files:** Create `upande_hr/public/js/staffing_plan.js`. Modify `hooks.py` `doctype_js` (`"Staffing Plan": "public/js/staffing_plan.js"`).

**Interfaces:** Consumes `upande_hr.staffing.counts.get_designation_counts` and `upande_hr.staffing.budget.budget_query`.

- [ ] **Step 1: Implement.**
  - `custom_budget` query: `query: "upande_hr.staffing.budget.budget_query"` with filters company, farm (only when ticked), from_date and to_date.
  - Child `designation` handler: `frappe.after_ajax(() => fetch(row))`. `fetch` calls our counts method with farm = `doc.custom_is_farm_plan ? doc.custom_farm : null`, then sets `current_count` and `current_openings`. Stock's `current_count` handler recomputes `number_of_positions`.
  - `custom_is_farm_plan` / `custom_farm` change: clear the farm when unticked and refetch every row.
  - `refresh`: when `custom_budget` is set, run `frm.dashboard.set_headline_alert` with the balance, red if negative and green otherwise.
- [ ] **Step 2: Verify in the browser** after `bench build --app upande_hr`, on david.local. In a new Karen Roses plan with farm Kapkolia ticked, the General Worker row shows the Kapkolia count (compare with `select count(*) from tabEmployee where status='Active' and custom_farm='Kapkolia' and designation=…`). After a farm change, the row recounts. Unticked, it shows the company count. The Budget dropdown lists only Kapkolia budgets for the year. The over-budget headline is red. Record a GIF named `farm_staffing_plan.gif`.
- [ ] **Step 3: Commit.** `feat(staffing): farm and budget behaviour on staffing plan form`

### Task 5: Farm-aware plan lookup and Job Opening

**Files:** Modify `upande_hr/staffing/counts.py`. Create `upande_hr/overrides/job_opening.py` and `upande_hr/public/js/job_opening.js`. Modify `hooks.py` (`override_doctype_class`, `doctype_js`). Test: `upande_hr/overrides/test_job_opening.py`.

**Interfaces:**
- Produces: `counts.get_active_plans(company: str, designation: str, farm: str | None, from_date, to_date) -> list[dict]`, which is whitelisted. Each dict has `name`, `vacancies`, `number_of_positions`, `from_date` and `to_date`. It returns submitted plans overlapping the dates for that designation. With a farm, only plans for that farm. Without, only company-wide plans, falling back to the parent company as stock does.
- Produces: `counts.has_farm_plans(company: str, designation: str, from_date, to_date) -> bool`.
- Produces: `CustomJobOpening(JobOpening)`, which overrides `validate_current_vacancies`.

- [ ] **Step 1: Write failing tests.** Use the Task 1 fixture plus a submitted 2027 farm plan for A with vacancies 2 (positions 5), and a submitted plan for B. Freeze the date in 2027, or pass the dates explicitly.
  - `test_farm_opening_links_farm_plan`: opening for `_Test Farm Picker` with farm A has `staffing_plan` equal to the A plan and `planned_vacancies == 2`.
  - `test_farm_opening_counts_farm_only`: 2 open openings on farm A can be created and a 3rd is refused with "Vacancies fulfilled". Openings on farm B don't count against A.
  - `test_no_farm_with_only_farm_plans_asks_for_farm`: an opening without a farm raises a `frappe.ValidationError` containing "set a Farm".
  - `test_mismatched_plan_rejected`: farm A with `staffing_plan` set to the B plan raises.
  - `test_company_plan_unchanged`: for a designation with only a company-wide plan, an opening with no farm behaves as stock (links the plan).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement `CustomJobOpening.validate_current_vacancies()`.**
  - Return early when Closed.
  - Resolve the plan with `get_active_plans(company, designation, custom_farm, today, today)`.
  - With no farm, no result, and `has_farm_plans(...)`, throw `_("Designation {0} is planned per farm. Please set a Farm on this Job Opening.")`.
  - When `staffing_plan` is set and its scope doesn't match the opening's farm, throw `_("Staffing Plan {0} is not for farm {1}")`.
  - Then apply the stock vacancy check using `counts.get_designation_counts(designation, company, custom_farm, self.name)`.
  - Form JS: run `set_query` on `staffing_plan` with `custom_farm`. On a designation or farm change, `after_ajax`, call `get_active_plans` and set `staffing_plan` and `planned_vacancies`.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit.** `feat(recruitment): farm-aware job openings`

### Task 6: Job Offer

**Files:** Create `upande_hr/overrides/job_offer.py`. Modify `hooks.py`. Test: `upande_hr/overrides/test_job_offer.py`.

**Interfaces:** Consumes `counts.get_active_plans`. Produces `CustomJobOffer(JobOffer)`, which overrides `validate_vacancies`.

- [ ] **Step 1: Write failing tests.** Set HR Settings `check_vacancies = 1` in setUp and restore it in tearDown. Use the farm A plan with vacancies 2. Applicants link (via `job_title`) to openings on farm A or B.
  - `test_offers_counted_per_farm`: 2 submitted offers for farm A applicants are allowed and a 3rd raises "no vacancies". An offer for a farm B applicant is still allowed under the B plan.
  - `test_offer_without_opening_uses_company_plan`: an applicant with no job opening and a company-wide plan behaves as stock.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Derive the farm as Job Applicant `job_title` → Job Opening `custom_farm`. The plan is `get_active_plans(company, designation, farm, offer_date, offer_date)[0]`, or none. Count submitted offers in the plan dates for the designation and company whose applicant's opening has the same farm (or no farm, for company-wide). Error text is the stock text.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit.** `feat(recruitment): farm-aware job offer vacancy check`

### Task 7: Whole-feature check

- [ ] **Step 1:** Run all upande_hr tests: `bench --site david.local run-tests --app upande_hr`. Expected: no new failures compared with `upande-kaitet`. List any failures that were already there.
- [ ] **Step 2:** For each overridden or imported HRMS name, run `git -C ../hrms show v16.10.0:<file> | grep -n "<name>"`. Expected: all present.
- [ ] **Step 3:** Fixture round trip. Run `bench --site david.local export-fixtures --app upande_hr` and `git diff --stat upande_hr/fixtures`. Expected: only timestamp noise on the new records.
- [ ] **Step 4:** Uninstall dry run. `bench --site david.local uninstall-app upande_hr --dry-run`. Expected: the new Custom Fields are listed and nothing is deleted.
- [ ] **Step 5:** Commit any fixture normalisation. Report to the user: the branch, the commits, and a manual check on Test Plan 2027 (Kapkolia, BUDGET-00002766-1).
