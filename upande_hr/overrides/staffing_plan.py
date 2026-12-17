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
		# Mirrors HRMS v16.10.0's body, plus headcount cost.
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

	def validate_overlap(self, staffing_plan_detail):
		# Same query as stock HRMS, plus farm scope: a farm plan only clashes with
		# a company-wide plan or a plan for the same farm; a company-wide plan
		# clashes with any plan.
		farm = self.plan_farm()
		scope = ""
		values = {
			"designation": staffing_plan_detail.designation,
			"from_date": self.from_date,
			"to_date": self.to_date,
			"company": self.company,
			"name": self.name or "",
		}
		if farm:
			scope = "and (ifnull(sp.custom_is_farm_plan, 0) = 0 or sp.custom_farm = %(farm)s)"
			values["farm"] = farm

		overlap = frappe.db.sql(
			f"""select spd.parent, sp.custom_is_farm_plan, sp.custom_farm
			from `tabStaffing Plan Detail` spd join `tabStaffing Plan` sp on spd.parent=sp.name
			where spd.designation=%(designation)s and sp.docstatus=1
			and sp.to_date >= %(from_date)s and sp.from_date <= %(to_date)s
			and sp.company = %(company)s and sp.name != %(name)s
			{scope}
			limit 1""",
			values,
		)
		if not overlap:
			return

		existing, existing_is_farm, existing_farm = overlap[0]
		designation = staffing_plan_detail.designation
		if farm and existing_is_farm:
			frappe.throw(
				_("Staffing Plan {0} already exists for designation {1} on farm {2}").format(
					existing, designation, farm
				)
			)
		elif farm:
			frappe.throw(
				_(
					"Staffing Plan {0} already covers designation {1} for the whole company. Use either one company-wide plan or farm plans for the same period, not both."
				).format(existing, designation)
			)
		elif existing_is_farm:
			frappe.throw(
				_(
					"Staffing Plan {0} already covers designation {1} for farm {2}. Use either one company-wide plan or farm plans for the same period, not both."
				).format(existing, designation, existing_farm)
			)
		else:
			frappe.throw(
				_("Staffing Plan {0} already exist for designation {1}").format(existing, designation)
			)
