import frappe
from frappe import _
from frappe.utils import get_link_to_form, getdate, nowdate
from hrms.hr.doctype.job_opening.job_opening import JobOpening

from upande_hr.staffing import counts


class CustomJobOpening(JobOpening):
	def validate_current_vacancies(self):
		# Mirrors HRMS v16.10.0 validate_current_vacancies, with farm-scoped plans, except
		# that the Closed early return below follows upstream HRMS job_opening.py:75 (16.5x),
		# which departs from v16.10.0: closing an opening is never blocked by the vacancy check.
		if self.status == "Closed":
			return

		farm = self.get("custom_farm")
		today = getdate(nowdate())

		if not self.staffing_plan:
			# a farm with no plan of its own is governed by the company-wide plan
			plans = counts._get_active_plans(
				self.company, self.designation, farm, today, today, company_wide_fallback=True
			)
			if plans:
				self.staffing_plan = plans[0].name
				self.planned_vacancies = plans[0].vacancies
			elif not farm and counts._has_farm_plans(self.company, self.designation, today, today):
				frappe.throw(
					_("Designation {0} is planned per farm. Please set a Farm on this Job Opening.").format(
						frappe.bold(self.designation)
					)
				)
		else:
			self.validate_plan_scope(farm, today)
			if not self.planned_vacancies:
				self.planned_vacancies = frappe.db.get_value(
					"Staffing Plan Detail",
					{"parent": self.staffing_plan, "designation": self.designation},
					"vacancies",
				)

		if self.staffing_plan and self.planned_vacancies:
			# company-wide plans count the whole company, farm plans only their farm
			designation_counts = counts.get_designation_counts(
				self.designation, self.company, self.plan_farm(), self.name
			)
			current_count = designation_counts["employee_count"] + designation_counts["job_openings"]

			number_of_positions = frappe.db.get_value(
				"Staffing Plan Detail",
				{"parent": self.staffing_plan, "designation": self.designation},
				"number_of_positions",
			)

			if number_of_positions <= current_count:
				frappe.throw(
					_(
						"Job Openings for the designation {0} are already open or the hiring is complete as per the Staffing Plan {1}"
					).format(
						frappe.bold(self.designation), get_link_to_form("Staffing Plan", self.staffing_plan)
					),
					title=_("Vacancies fulfilled"),
				)

	def plan_farm(self):
		"""Farm of the linked plan, None for a company-wide plan."""
		is_farm, plan_farm = frappe.db.get_value(
			"Staffing Plan", self.staffing_plan, ["custom_is_farm_plan", "custom_farm"]
		) or (0, None)
		return plan_farm if is_farm else None

	def validate_plan_scope(self, farm, today):
		plan_farm = self.plan_farm()
		if farm and plan_farm != farm:
			# a company-wide plan governs a farm that has no plan of its own
			if plan_farm or counts._get_active_plans(
				self.company, self.designation, farm, today, today, parent_fallback=False, strict=False
			):
				frappe.throw(_("Staffing Plan {0} is not for farm {1}").format(self.staffing_plan, farm))
		if not farm and plan_farm:
			frappe.throw(
				_("Staffing Plan {0} is for farm {1}. Please set a Farm on this Job Opening.").format(
					self.staffing_plan, plan_farm
				)
			)
