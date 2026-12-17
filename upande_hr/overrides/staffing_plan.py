import frappe
from frappe import _
from frappe.utils import cint, flt
from hrms.hr.doctype.staffing_plan.staffing_plan import StaffingPlan

from upande_hr.staffing import counts


class CustomStaffingPlan(StaffingPlan):
	def plan_farm(self) -> str | None:
		return self.get("custom_farm") if self.get("custom_is_farm_plan") else None

	def validate(self):
		if not self.get("custom_is_farm_plan"):
			self.custom_farm = None
		elif not self.get("custom_farm"):
			# mandatory_depends_on is client-side only, so enforce it here too
			frappe.throw(_("Farm is required for a Farm Staffing Plan"), frappe.MandatoryError)
		super().validate()

	def set_total_estimated_budget(self):
		self.total_estimated_budget = 0
		self.custom_total_headcount_cost = 0

		for detail in self.get("staffing_details"):
			designation_counts = counts.get_designation_counts(detail.designation, self.company, self.plan_farm())
			detail.current_count = designation_counts["employee_count"]
			detail.current_openings = designation_counts["job_openings"]
			self.set_number_of_positions(detail)
			detail.total_estimated_cost = 0
			if detail.number_of_positions > 0:
				if detail.vacancies and detail.estimated_cost_per_position:
					detail.total_estimated_cost = cint(detail.vacancies) * flt(
						detail.estimated_cost_per_position
					)

			self.total_estimated_budget += detail.total_estimated_cost

			detail.custom_headcount_cost = cint(detail.number_of_positions) * flt(
				detail.estimated_cost_per_position
			)
			self.custom_total_headcount_cost += detail.custom_headcount_cost
