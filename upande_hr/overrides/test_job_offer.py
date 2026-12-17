import unittest

import frappe
from frappe.utils import add_days, nowdate

COMPANY = "Karen Roses"
FARM_A = "Kapkolia"
FARM_B = "Simotwo"
DESIGNATION = "_Test Farm Picker"


class TestJobOfferFarm(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.savepoint("test_job_offer")
		self.addCleanup(frappe.db.rollback, save_point="test_job_offer")
		original = frappe.db.get_single_value("HR Settings", "check_vacancies")
		self.addCleanup(frappe.db.set_single_value, "HR Settings", "check_vacancies", original)
		frappe.db.set_single_value("HR Settings", "check_vacancies", 1)
		if not frappe.db.exists("Designation", DESIGNATION):
			frappe.get_doc({"doctype": "Designation", "designation_name": DESIGNATION}).insert()
		self.n = 0
		self.openings = {}  # one opening per farm; more would hit the plan's opening limit

	def make_plan(self, farm=None, vacancies=2):
		plan = frappe.get_doc(
			{
				"doctype": "Staffing Plan",
				"__newname": f"_Test JOf SP {frappe.generate_hash(length=6)}",
				"company": COMPANY,
				"from_date": add_days(nowdate(), -1),
				"to_date": add_days(nowdate(), 90),
				"custom_is_farm_plan": 1 if farm else 0,
				"custom_farm": farm,
				"staffing_details": [
					{"designation": DESIGNATION, "vacancies": vacancies, "estimated_cost_per_position": 1000}
				],
			}
		)
		plan.insert()
		plan.submit()
		return plan

	def make_applicant(self, farm=None):
		self.n += 1
		job_title = None
		if farm and farm in self.openings:
			job_title = self.openings[farm]
		elif farm:
			job_title = frappe.get_doc(
				{
					"doctype": "Job Opening",
					"job_title": f"{DESIGNATION} {frappe.generate_hash(length=6)}",
					"designation": DESIGNATION,
					"company": COMPANY,
					"status": "Open",
					"custom_farm": farm,
				}
			).insert(ignore_permissions=True).name
			self.openings[farm] = job_title
		return frappe.get_doc(
			{
				"doctype": "Job Applicant",
				"applicant_name": f"JOfTest {self.n}",
				"email_id": f"jofer{self.n}_{frappe.generate_hash(length=5)}@example.com",
				"status": "Open",
				"job_title": job_title,
			}
		).insert(ignore_permissions=True, ignore_mandatory=True)

	def make_offer(self, applicant, submit=True):
		offer = frappe.get_doc(
			{
				"doctype": "Job Offer",
				"job_applicant": applicant.name,
				"applicant_name": applicant.applicant_name,
				"applicant_email": applicant.email_id,
				"designation": DESIGNATION,
				"company": COMPANY,
				"offer_date": nowdate(),
				"status": "Awaiting Response",
				# other installed apps (cova_clinic_integration) make these mandatory for this company
				"national_id": "12345678",
				"phone_number": "0700000000",
			}
		)
		offer.insert()
		if submit:
			offer.submit()
		return offer

	def test_offers_counted_per_farm(self):
		self.make_plan(FARM_A)
		self.make_plan(FARM_B)
		for _ in range(2):
			self.make_offer(self.make_applicant(FARM_A))
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_offer(self.make_applicant(FARM_A), submit=False)
		self.assertIn("no vacancies", str(ctx.exception))
		self.make_offer(self.make_applicant(FARM_B))  # B plan still has room

	def test_offer_without_opening_uses_company_plan(self):
		self.make_plan(None, vacancies=1)
		self.make_offer(self.make_applicant())
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_offer(self.make_applicant(), submit=False)
		self.assertIn("no vacancies", str(ctx.exception))

	def test_farmless_offer_with_only_farm_plans_throws(self):
		self.make_plan(FARM_A)
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_offer(self.make_applicant(), submit=False)
		self.assertIn("planned per farm", str(ctx.exception))

	def test_applicant_edit_after_submit_does_not_move_offer(self):
		self.make_plan(FARM_A, vacancies=1)
		self.make_plan(FARM_B, vacancies=1)
		app_a = self.make_applicant(FARM_A)
		offer = self.make_offer(app_a)
		self.assertEqual(offer.custom_farm, FARM_A)
		app_b = self.make_applicant(FARM_B)
		frappe.db.set_value("Job Applicant", app_a.name, "job_title", app_b.job_title)
		# the submitted offer still counts against A, so another A offer is blocked
		app_a2 = self.make_applicant(FARM_A)
		with self.assertRaises(frappe.ValidationError):
			self.make_offer(app_a2, submit=False)
		# and B is not consumed by it
		self.make_offer(app_b)

	def test_company_plan_counts_all_offers(self):
		app_a, app_b, app_none = self.make_applicant(FARM_A), self.make_applicant(FARM_B), self.make_applicant()
		self.make_offer(app_a)  # no plan yet: unchecked, but counted later
		self.make_plan(None, vacancies=2)
		self.make_offer(app_b)  # farm offer under company plan counts
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_offer(app_none, submit=False)
		self.assertIn("no vacancies", str(ctx.exception))

	def test_farm_offer_under_company_plan_counts_against_it(self):
		# openings first: with a plan in place they would hit its opening limit
		app_a, app_b = self.make_applicant(FARM_A), self.make_applicant(FARM_B)
		self.make_plan(None, vacancies=1)
		self.make_offer(app_a)
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_offer(app_b, submit=False)
		self.assertIn("no vacancies", str(ctx.exception))

	def test_check_vacancies_off_skips_check(self):
		self.make_plan(None, vacancies=1)
		self.make_offer(self.make_applicant())
		frappe.db.set_single_value("HR Settings", "check_vacancies", 0)
		self.make_offer(self.make_applicant())

	def test_applicant_opening_without_farm_uses_company_plan(self):
		self.make_plan(None, vacancies=1)
		app = self.make_applicant()
		app.db_set("job_title", self.make_opening_no_farm())
		self.make_offer(app)
		with self.assertRaises(frappe.ValidationError):
			self.make_offer(self.make_applicant(), submit=False)

	def make_opening_no_farm(self):
		return frappe.get_doc(
			{
				"doctype": "Job Opening",
				"job_title": f"{DESIGNATION} {frappe.generate_hash(length=6)}",
				"designation": DESIGNATION,
				"company": COMPANY,
				"status": "Open",
			}
		).insert(ignore_permissions=True).name

	def test_submit_recomputes_forged_farm(self):
		plan_a = self.make_plan(FARM_A, vacancies=1)
		self.make_plan(FARM_B, vacancies=1)
		offer = self.make_offer(self.make_applicant(FARM_A), submit=False)
		offer.custom_farm = FARM_B  # forged
		offer.submit()
		self.assertEqual(frappe.db.get_value("Job Offer", offer.name, "custom_farm"), FARM_A)
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_offer(self.make_applicant(FARM_A), submit=False)
		self.assertIn(plan_a.name, str(ctx.exception))
