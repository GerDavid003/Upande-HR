import frappe
from frappe import _
from frappe.utils import cint, get_link_to_form
from hrms.hr.doctype.job_offer.job_offer import JobOffer

from upande_hr.staffing import counts


class CustomJobOffer(JobOffer):
	def validate(self):
		# The farm is stored on the offer so later edits to the applicant or opening
		# cannot move a submitted offer between farms.
		# Recompute unless the offer is already submitted in the DB: a submit request
		# arrives with docstatus 1, so never trust a client-supplied value there.
		if not frappe.db.get_value("Job Offer", self.name, "docstatus"):
			self.custom_farm = self.get_applicant_farm()
		super().validate()

	def validate_vacancies(self):
		# Mirrors HRMS v16.10.0 validate_vacancies, with farm-scoped plans and offer counts.
		# Uses the permission-free helpers: stock does not check Staffing Plan
		# permissions here, so validation must not newly fail for HR users.
		if not frappe.get_single("HR Settings").check_vacancies:
			return

		farm = self.get("custom_farm") or None
		args = (self.company, self.designation, farm, self.offer_date, self.offer_date)
		# stock has no parent-company fallback for offers
		plans = counts._get_active_plans(
			*args, parent_fallback=False, strict=False, company_wide_fallback=True
		)

		if not plans:
			if (
				not farm
				and self.company
				and self.designation
				and counts._has_farm_plans(self.company, self.designation, self.offer_date, self.offer_date)
			):
				frappe.throw(
					_(
						"Designation {0} is planned per farm. Link the Job Applicant to a Job Opening with a Farm before making an offer."
					).format(frappe.bold(self.designation))
				)
			return

		plan = plans[0]
		job_offers = self.get_job_offer(plan.from_date, plan.to_date, farm if plan.custom_is_farm_plan else None)
		if not plan.get("vacancies") or cint(plan.vacancies) - len(job_offers) <= 0:
			frappe.throw(
				_("There are no vacancies under staffing plan {0}").format(
					frappe.bold(get_link_to_form("Staffing Plan", plan.name))
				)
			)

	def get_applicant_farm(self):
		if not self.job_applicant:
			return None
		job_title = frappe.db.get_value("Job Applicant", self.job_applicant, "job_title")
		if not job_title:
			return None
		return frappe.db.get_value("Job Opening", job_title, "custom_farm") or None

	def get_job_offer(self, from_date, to_date, farm=None):
		"""Submitted offers in the period for the farm; all offers when farm is None (company-wide plan)."""
		filters = {
			"offer_date": ["between", (from_date, to_date)],
			"designation": self.designation,
			"company": self.company,
			"docstatus": 1,
		}
		if farm:
			filters["custom_farm"] = farm
		return frappe.get_all("Job Offer", filters=filters, fields=["name"])
