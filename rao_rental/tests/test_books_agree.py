"""The accountant's complaint, as a test: one rental with everything that goes wrong in real life,
and after every step (including every cancel) the yard and the books agree."""

import frappe

from rao_rental.rental.deposit import receive_deposit, settle_deposit
from rao_rental.rental.reconcile import reconcile
from rao_rental.tests.utils import (
	CONTRACTOR,
	SET,
	WALK_IN,
	RentalTestCase,
	bill,
	extend,
	issue,
	make_order,
	return_items,
	stock_qty,
)


class TestBooksAgree(RentalTestCase):
	def assert_books_agree(self, step):
		result = reconcile()
		for row in result.stock_rows:
			self.assertEqual(
				row.difference,
				0,
				f"{step}: {row.item_code} on rent {row.on_rent}, orders {row.out_per_orders}",
			)
		self.assertEqual(result.deposit_difference, 0, f"{step}: deposits")
		self.assertEqual(result.stock_value_difference, 0, f"{step}: stock value")

	def test_walk_in_with_everything_going_wrong(self):
		order = make_order(
			WALK_IN, items=(("DRILL", 2), ("PLANK", 10)), start="2026-06-01", end="2026-06-07", deposit=5000
		)
		self.assert_books_agree("booked")
		receive_deposit(order.name, posting_date="2026-06-01")
		self.assert_books_agree("deposit")
		out = issue(order, serials={"DRILL": ["DRILL-001", "DRILL-002"]})
		self.assert_books_agree("issued")
		extend(order, "2026-06-20")
		self.assert_books_agree("extended")

		back = return_items(
			order,
			"2026-06-10",
			{
				"DRILL-001": {"returned": 1},
				"DRILL-002": {"damaged": 1, "charge": 900},
				"PLANK": {"returned": 7, "lost": 1, "charge": 600},
			},
		)
		self.assert_books_agree("partly back, 2 planks missing")
		[invoice] = bill(order, "2026-06-15")
		self.assert_books_agree("billed")
		invoice.cancel()
		self.assert_books_agree("bill cancelled")
		back.cancel()
		self.assertEqual(stock_qty("PLANK", self.settings.on_rent_warehouse), 10)
		self.assert_books_agree("return cancelled")

		return_items(
			order,
			"2026-06-10",
			{
				"DRILL-001": {"returned": 1},
				"DRILL-002": {"damaged": 1, "charge": 900},
				"PLANK": {"returned": 7, "lost": 1, "charge": 600},
			},
		)
		return_items(order, "2026-06-12", {"PLANK": {"returned": 2}})
		self.assert_books_agree("all back or lost")
		bill(order, "2026-06-15")
		settlement = settle_deposit(order.name, "2026-06-15")
		self.assert_books_agree("settled")
		frappe.get_doc("Journal Entry", settlement).cancel()
		self.assert_books_agree("settlement cancelled")
		settle_deposit(order.name, "2026-06-15")
		self.assertEqual(frappe.db.get_value("Rental Order", order.name, "status"), "Closed")
		self.assert_books_agree("closed")
		self.assertTrue(out.docstatus == 1)

	def test_contractor_scaffolding_over_months(self):
		order = make_order(CONTRACTOR, items=((SET, 2),), start="2026-06-10", end="2026-08-31")
		out = issue(order)
		self.assert_books_agree("sets out")
		bill(order, "2026-06-30")
		bill(order, "2026-07-31")
		return_items(order, "2026-08-05", all_back=True)
		self.assert_books_agree("sets back")
		bill(order, "2026-08-31")
		self.assert_books_agree("billed")
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc("Stock Entry", out.name).cancel()  # it came back; the return depends on it
		self.assert_books_agree("refused cancel changes nothing")
