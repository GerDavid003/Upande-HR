# Farm Staffing Plans with Budget Guide: Design

Date: 2026-12-17 · App: upande_hr (kaitet-bench, branch `upande-kaitet`)

## Why

Karen Roses plans labour per farm, but the HRMS Staffing Plan counts current
employees per designation across the whole company. Planners need the farm's own
headcount and positions, and they need to see the plan against the labour budget
that finance has set. Other companies still plan company-wide, so the farm mode
has to be optional.

## Goals

- A **Farm Staffing Plan** checkbox on Staffing Plan. When it is ticked, Farm is
  required and every detail row's `current_count` is the number of active
  employees whose `custom_farm` matches the plan's farm. `number_of_positions` is
  then the farm count plus the vacancies.
- When it is not ticked, the farm field is hidden and the plan behaves exactly as
  stock HRMS does.
- Overlap rule: for one company, designation and overlapping period, there can be
  either one company-wide plan or any number of farm plans with different farms,
  never both. Two plans for the same farm also conflict.
- Budget guide: an optional **Budget** link on the plan. On save, the plan
  compares the full headcount cost against the budget and shows a warning when it
  is over. The warning never blocks saving or submitting.

## Non-goals

- Blocking a plan for being over budget.
- Changing the Budget doctype, or creating budgets from plans.
- Changing how HRMS costs vacancies (`total_estimated_cost` and
  `total_estimated_budget` stay as they are).

## Constraints

- The count is set both in the browser (`get_designation_counts` when a
  designation is picked) and on the server in `set_total_estimated_budget` on
  every save. Both have to become farm-aware, so the server side needs an
  `override_doctype_class` for Staffing Plan, alongside the existing Leave
  Application override.
- Live runs HRMS 16.11 and local runs 16.51. Any HRMS method that is overridden
  or imported must exist in v16.10.0 (see the existing `fix/hrms-16-11-compat`).
- Farm comes from upande_core. `required_apps` on kaitet-bench now includes
  `upande_core` (done). On my-bench it is deliberately left out.
- Uninstall must leave nothing behind. All new fields are Custom Fields with
  `module = "Upande Hr"`, so the existing `before_uninstall` / `after_uninstall`
  removes their records and columns. The hand-made `Staffing Plan.custom_farm`
  is moved into the module so that it is exported in fixtures and reaches live.
  As a result, uninstalling the app also drops that column.

## Approach

There was only one sensible way to build this: override the Staffing Plan
document class, add Custom Fields through fixtures, and add a doctype JS file for
the form. Two alternatives were rejected. A client-script-only version would be
overwritten by the server's recount on save. Forking HRMS would break upgrades.

## Design

**Fields (Custom Field, module Upande Hr)**

Staffing Plan:
- `custom_is_farm_plan`: Check, "Farm Staffing Plan".
- `custom_farm`: the existing field. Add `depends_on` and
  `mandatory_depends_on: eval:doc.custom_is_farm_plan`.
- `custom_budget`: Link to Budget, optional.
- `custom_total_headcount_cost`: Currency, read-only.
- `custom_budget_amount`: Currency, read-only.
- `custom_budget_committed`: Currency, read-only. This is the headcount cost of
  other submitted plans that link the same budget.
- `custom_budget_balance`: Currency, read-only. It equals budget amount minus
  committed minus this plan's headcount cost, and is negative when over budget.

Staffing Plan Detail:
- `custom_headcount_cost`: Currency, read-only. It equals
  `number_of_positions × estimated_cost_per_position`.

**Server (`upande_hr/overrides/staffing_plan.py`, subclass of `StaffingPlan`)**
- Farm-aware count helper. With a farm, count active employees with
  `designation`, `company` (including descendants, as HRMS does) and
  `custom_farm = farm`. Without a farm, call the stock `get_designation_counts`.
  A whitelisted wrapper takes an optional `farm` for the form.
- Override `set_total_estimated_budget` to use the helper, then compute the
  headcount cost per row and in total.
- Override `validate_overlap` to apply the rule in Goals.
- Clear `custom_farm` when the checkbox is unticked.
- Budget check: read the budget amount, sum the committed cost of the other
  plans, set the read-only fields, and show an orange `msgprint` when the
  balance is below 0 (for example, "Plan headcount cost KES X exceeds the
  remaining budget of KES Y by KES Z").

**Form (`public/js/staffing_plan.js`, through `doctype_js`)**
- Pass the farm when fetching counts. Recount every row when the farm or the
  checkbox changes.
- Limit the Budget field to submitted budgets of the same company. For a farm
  plan, also limit it to `budget_against = Farm` with the same farm.
- Show a red or green indicator in the dashboard area with the budget balance.

## Left to the builder

- How the budget amount is read across ERPNext versions (v16 has a single
  `budget_amount` on Budget). Verify this on live's ERPNext version.
- Whether budgets are also filtered by fiscal year overlapping the plan dates.
  Do it if the fields allow it cleanly.
- Tests in the style of the existing upande_hr tests.

## Recruitment is farm-aware too (decided 2026-12-17)

Stock HRMS links a new Job Opening to `get_active_staffing_plan_details(...)[0]`
and compares that plan's positions with the **company-wide** count. With farm
plans, it would pick an arbitrary farm's plan and could wrongly block openings
with "Vacancies fulfilled".

**Job Opening**
- Add a Custom Field `custom_farm` (Link to Farm, optional).
- Override the class's `validate_current_vacancies`:
  - When the opening has a farm, link it only to the submitted plan for that
    farm (company, designation and dates). Count that farm's active employees
    plus the farm's other open Job Openings.
  - When it has no farm, link it only to a company-wide plan.
  - When the matching plans are all farm plans and the opening has no farm, ask
    the user to set a farm instead of picking one arbitrarily.
- Form: limit the staffing plan selection to plans of the chosen farm.

**Job Offer** (my call: it has the same problem)
- `validate_vacancies` uses `get_staffing_plan_detail`, which takes the first
  plan for the designation and counts the company's job offers.
- The farm is derived from Job Applicant → `job_title` (Job Opening) →
  `custom_farm`. No new field is added to Job Offer.
- Override it to use that farm's plan and count only offers whose applicant's
  opening is in the same farm. Without a farm, keep stock behaviour, restricted
  to company-wide plans. It only runs when HR Settings has `check_vacancies` on,
  as in stock HRMS.
