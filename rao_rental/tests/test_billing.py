import frappe

from rao_rental.rental.billing import NothingToBill, bill_monthly
from rao_rental.tests.utils import (
	CONTRACTOR,
	SET,
	RentalTestCase,
	bill,
	gl_balance,
	issue,
	make_order,
	return_items,
	status,
)


def rental_income():
	return -gl_balance(frappe.get_cached_value("Company", "Rao Tool Hire", "abbr") and "Rental Income - RTH")


class TestBilling(RentalTestCase):
	def test_three_days_generator(self):
		order = make_order(CONTRACTOR, start="2026-06-05", end="2026-06-08")
		issue(order)
		return_items(order, "2026-06-08", all_back=True)
		self.assertEqual(status(order), "Returned")  # back, not billed yet

		[invoice] = bill(order, "2026-06-08")
		self.assertEqual(invoice.grand_total, 3000)
		self.assertEqual(rental_income(), 3000)
		self.assertEqual(status(order), "Closed")

	def test_monthly_bills_add_up_to_one_bill(self):
		# one set out 10 Jun, back 5 Aug: 56 days = 8 weeks at 1500
		order = make_order(CONTRACTOR, items=((SET, 1),), start="2026-06-10", end="2026-08-05")
		issue(order)
		june = bill(order, "2026-06-30")[0].grand_total
		july = bill(order, "2026-07-31")[0].grand_total
		return_items(order, "2026-08-05", all_back=True)
		august = bill(order, "2026-08-31")[0].grand_total

		self.assertEqual(june, 3 * 1500)  # 21 days
		self.assertEqual(june + july + august, 8 * 1500)
		self.assertEqual(rental_income(), 8 * 1500)
		self.assertEqual(status(order), "Closed")

	def test_cancel_and_rebill_gives_the_same_amount(self):
		order = make_order(CONTRACTOR, items=((SET, 1),), start="2026-06-10", end="2026-08-05")
		issue(order)
		[june] = bill(order, "2026-06-30")
		june.cancel()
		self.assertEqual(rental_income(), 0)
		self.assertEqual(bill(order, "2026-06-30")[0].grand_total, june.grand_total)
		with self.assertRaises(NothingToBill):
			bill(order, "2026-06-30")

	def test_backdated_return_after_billing_gives_a_credit_note(self):
		order = make_order(CONTRACTOR, items=(("DRILL", 1),), start="2026-06-01", end="2026-06-30")
		issue(order)
		bill(order, "2026-06-30")  # 29 days... billed as if still out: 4 weeks + 2 days = 2200
		self.assertEqual(rental_income(), 2200)
		return_items(order, "2026-06-15", all_back=True)  # it was actually back on the 15th: 2 weeks

		[credit_note] = bill(order, "2026-06-30")
		self.assertTrue(credit_note.is_return)
		self.assertEqual(credit_note.grand_total, -1200)
		self.assertEqual(rental_income(), 1000)

	def test_missing_planks_keep_earning_a_fraction_of_the_set(self):
		order = make_order(CONTRACTOR, items=((SET, 1),), start="2026-06-01", end="2026-06-15")
		issue(order)
		return_items(
			order,
			"2026-06-15",
			{"FRAME": {"returned": 10}, "BRACE": {"returned": 12}, "PLANK": {"returned": 16}},
		)
		return_items(order, "2026-06-29", {"PLANK": {"returned": 2}})
		[invoice] = bill(order, "2026-06-30")
		# 16/18 of a set for 2 weeks, 2/18 of a set for 4 weeks
		self.assertAlmostEqual(invoice.grand_total, round(3000 * 16 / 18 + 6000 * 2 / 18, 2), places=2)

	def test_damage_charge_is_billed_once(self):
		order = make_order(CONTRACTOR, items=(("DRILL", 1),), start="2026-06-01", end="2026-06-03")
		issue(order, serials={"DRILL": ["DRILL-003"]})
		return_items(order, "2026-06-03", {"DRILL-003": {"damaged": 1, "charge": 800}})
		[invoice] = bill(order, "2026-06-03")
		self.assertEqual(invoice.grand_total, 200 + 800)
		self.assertEqual(gl_balance("Damage Recovery - RTH"), -800)
		with self.assertRaises(NothingToBill):
			bill(order, "2026-06-03")

	def test_open_draft_blocks_a_second_invoice(self):
		order = make_order(CONTRACTOR, start="2026-06-05", end="2026-06-08")
		issue(order)
		bill(order, "2026-06-06", submit=False)
		with self.assertRaisesRegex(frappe.ValidationError, "Draft invoice"):
			bill(order, "2026-06-07")

	def test_return_with_a_billed_charge_cannot_be_cancelled(self):
		order = make_order(CONTRACTOR, items=(("PLANK", 1),), start="2026-06-01", end="2026-06-03")
		issue(order)
		back = return_items(order, "2026-06-03", {"PLANK": {"lost": 1, "charge": 700}})
		bill(order, "2026-06-03")
		with self.assertRaises(frappe.LinkExistsError):
			frappe.get_doc("Rental Return", back.name).cancel()

	def test_monthly_job_drafts_once(self):
		order = make_order(CONTRACTOR, items=((SET, 1),), start="2026-06-10", end="2026-08-05")
		issue(order)
		made = bill_monthly("2026-07-01")
		self.assertEqual(len(made), 1)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", made[0], "rental_billed_upto").isoformat(), "2026-06-30"
		)
		self.assertEqual(bill_monthly("2026-07-01"), [])  # the draft is still open

		frappe.get_doc("Sales Invoice", made[0]).submit()
		self.assertEqual(bill_monthly("2026-07-01"), [])  # already billed to 30 June
