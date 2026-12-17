import frappe
from frappe import _
from frappe.utils import get_link_to_form, getdate, nowdate
from hrms.hr.doctype.job_opening.job_opening import JobOpening

from upande_hr.staffing import counts


class CustomJobOpening(JobOpening):
	def validate_current_vacancies(self):
		# Mirrors HRMS v16.10.0 validate_current_vacancies, with farm-scoped plans.
		# Mirrors upstream HRMS >=16.5x: closing an opening is never blocked by the vacancy check.
		if self.status == "Closed":
			return

		farm = self.get("custom_farm")
		today = getdate(nowdate())

		if not self.staffing_plan:
			plans = counts.get_active_plans(self.company, self.designation, farm, today, today)
			if plans:
				self.staffing_plan = plans[0].name
				self.planned_vacancies = plans[0].vacancies
			elif not farm and counts.has_farm_plans(self.company, self.designation, today, today):
				frappe.throw(
					_("Designation {0} is planned per farm. Please set a Farm on this Job Opening.").format(
						frappe.bold(self.designation)
					)
				)
		else:
			self.validate_plan_scope(farm)
			if not self.planned_vacancies:
				self.planned_vacancies = frappe.db.get_value(
					"Staffing Plan Detail",
					{"parent": self.staffing_plan, "designation": self.designation},
					"vacancies",
				)

		if self.staffing_plan and self.planned_vacancies:
			designation_counts = counts.get_designation_counts(
				self.designation, self.company, farm, self.name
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

	def validate_plan_scope(self, farm):
		plan_is_farm, plan_farm = frappe.db.get_value(
			"Staffing Plan", self.staffing_plan, ["custom_is_farm_plan", "custom_farm"]
		) or (0, None)
		plan_farm = plan_farm if plan_is_farm else None
		if farm and plan_farm != farm:
			frappe.throw(_("Staffing Plan {0} is not for farm {1}").format(self.staffing_plan, farm))
		if not farm and plan_farm:
			frappe.throw(
				_("Staffing Plan {0} is for farm {1}. Please set a Farm on this Job Opening.").format(
					self.staffing_plan, plan_farm
				)
			)
