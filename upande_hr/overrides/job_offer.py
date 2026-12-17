import frappe
from frappe import _
from frappe.utils import cint, get_link_to_form
from hrms.hr.doctype.job_offer.job_offer import JobOffer

from upande_hr.staffing import counts


class CustomJobOffer(JobOffer):
	def validate_vacancies(self):
		# Mirrors HRMS v16.10.0 validate_vacancies, with farm-scoped plans and offer counts.
		# Uses the permission-free plan lookup: stock does not check Staffing Plan
		# permissions here, so validation must not newly fail for HR users.
		farm = self.get_farm()
		plans = counts._get_active_plans(self.company, self.designation, farm, self.offer_date, self.offer_date)
		check_vacancies = frappe.get_single("HR Settings").check_vacancies
		if not plans or not check_vacancies:
			return

		plan = plans[0]
		job_offers = self.get_job_offer(plan.from_date, plan.to_date)
		if not plan.get("vacancies") or cint(plan.vacancies) - len(job_offers) <= 0:
			frappe.throw(
				_("There are no vacancies under staffing plan {0}").format(
					frappe.bold(get_link_to_form("Staffing Plan", plan.name))
				)
			)

	def get_farm(self):
		if not self.job_applicant:
			return None
		job_title = frappe.db.get_value("Job Applicant", self.job_applicant, "job_title")
		if not job_title:
			return None
		return frappe.db.get_value("Job Opening", job_title, "custom_farm") or None

	def get_job_offer(self, from_date, to_date):
		"""Submitted offers in the period for the same farm (or no farm, for company-wide plans)."""
		farm = self.get_farm()
		farm_cond = "jo2.custom_farm = %(farm)s" if farm else "ifnull(jo2.custom_farm, '') = ''"
		return frappe.db.sql(
			f"""select jo.name from `tabJob Offer` jo
			left join `tabJob Applicant` ja on ja.name = jo.job_applicant
			left join `tabJob Opening` jo2 on jo2.name = ja.job_title
			where jo.offer_date between %(from_date)s and %(to_date)s
			and jo.designation = %(designation)s and jo.company = %(company)s
			and jo.docstatus = 1 and {farm_cond}""",
			{
				"from_date": from_date,
				"to_date": to_date,
				"designation": self.designation,
				"company": self.company,
				"farm": farm,
			},
			as_dict=True,
		)
