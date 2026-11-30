# Contract & Leave Setup Prompt — Design

Status: approved 2026-11-30. Applies to upande_hr on my-bench (main) and kaitet-bench (upande-kaitet).

## Intent
When HR creates an employee (from a Job Offer or the Employee list) they should be prompted, right
away, to create the Employee Contract and to assign a Leave Policy, so new hires are not left
without either. The same leave prompt should follow a contract renewal and a confirmation as
permanent, because those change the dates the employee's leave should cover.

## Approaches
- **A. One setup dialog (chosen by the user).** A single dialog creates and submits the contract
  and the Leave Policy Assignment (LPA) in one step.
- B. Step through the real forms (contract form, then LPA form), HR submitting each. More clicks;
  rejected in favour of speed.

## Behaviour

### When the dialog appears
1. **First save of a new Employee** (both creation routes end in saving a new Employee form), if
   the employee is Active. No prompt for Data Import / API inserts (non-goal).
2. **Button "Set up Contract & Leave"** on the Employee form (saved, Active) while the employee:
   - has no submitted contract and no Final Confirmation Date *(call: a permanent-from-day-one
     hire with a confirmation date does not keep seeing the button)*, or
   - has no submitted LPA ending today or later (never assigned, expired, or cancelled).
3. **After a renewal contract is submitted** (Employee Contract with Previous Contract):
   leave-only dialog.
4. **After Confirm as Permanent** succeeds: leave-only dialog.
For 3 and 4 the dialog is not shown when the current LPA already covers the proposed period.

### Dialog
- Contract section (hidden in leave-only mode), with "Create employee contract" ticked when the
  employee has no submitted contract: Employment Type, Start Date (default: date of joining),
  Duration (months), End Date (start + N months − 1 day, as on the contract form).
- Leave section, "Assign leave policy" ticked when the employee has no LPA ending today or later
  (always ticked in leave-only mode): Leave Policy (submitted policies only), "Dates based on",
  Leave Period (only for that option; filtered to the employee's company; preselects the period
  covering the From date), Effective From, Effective To.
- "Dates based on" options:
  - **Contract dates** (first save / renewal): From/To = the contract in the dialog, or the
    latest submitted contract when none is being created. Default when a contract is involved.
  - **From confirmation date** (confirmation only, replaces Contract dates): From = confirmation
    date; To = end of the leave period covering it, else From + 12 months − 1 day. Editable.
  - **Joining date** (HRMS): From = date of joining, To = HRMS default (last day of the month
    12 months later), editable.
  - **Leave period** (HRMS): dates come from the chosen period (read-only). Default when no
    contract is involved and for confirmation (Kaitet assigns by leave period).
- **Gap rule** (all modes except Leave period / Joining date, whose dates are fixed by HRMS):
  From = later of (the event date) and (day after the latest submitted LPA that ends on/after it).
  If that makes From later than To, there is nothing to assign → no prompt (renewal/confirmation)
  or the leave box starts unticked. The dialog shows a note naming the current LPA and its end.
- Buttons: Skip, Create.

### Create
One server call creates and submits the contract (if ticked) then the LPA (if ticked), in one
transaction: any failure (overlap, permission, missing period) rolls back both and shows the
error. "Contract dates"/"From confirmation date" → LPA with blank Assignment Based On and explicit
dates; "Joining date" / "Leave period" → HRMS's own options. Normal doctype permissions apply; no
new roles.

### Reassignment
HRMS already permits a new LPA once the previous one is cancelled/deleted or has expired (it only
rejects overlapping submitted LPAs). Nothing extra to build.

## Leave amounts (decided 2026-11-30)
Allocation amounts follow HRMS unchanged: every submitted LPA grants each non-earned leave type's
full annual allocation, whatever the assignment's length, including each renewal's LPA. Earned
leave types (e.g. Kaitet's Annual Leave, monthly) accrue as HRMS schedules them. The user chose
this over pro-rating by assignment length.

## Non-goals / limitations
- Switching policy mid-assignment (e.g. probation → permanent policy while the old LPA still runs)
  is manual; cancelling an LPA also removes its leave allocations.
- No prompt for employees created by Data Import or API.

## Uninstall
Adds only form scripts (doctype_js) and whitelisted functions. Contracts and LPAs created through
the dialog are ordinary business records and stay, like hand-entered ones. Nothing else to clean.

## Left to the builder
File layout, exact field names, test helpers.
