"""A piece written off as lost turns up later: it goes back into the yard at the value it was written
off at, the write-off is reversed, and the loss charge can be refunded."""

import frappe

from rao_rental.rental.reconcile import reconcile
from rao_rental.tests.utils import (
	CONTRACTOR,
	VALUATION,
	RentalTestCase,
	bill,
	gl_balance,
	issue,
	make_order,
	return_items,
	status,
	stock_account,
	stock_qty,
)


class TestFound(RentalTestCase):
	def lose_a_plank(self):
		self.stock_value = gl_balance(stock_account())
		order = make_order(CONTRACTOR, items=(("PLANK", 5),), start="2026-06-01", end="2026-06-08")
		issue(order)
		lost = return_items(order, "2026-06-08", {"PLANK": {"returned": 4, "lost": 1, "charge": 700}})
		bill(order, "2026-06-08")
		return order, lost

	def test_found_reverses_the_write_off(self):
		order, _lost = self.lose_a_plank()
		self.assertEqual(status(order), "Closed")
		self.assertEqual(gl_balance(self.settings.fleet_loss_account), VALUATION["PLANK"])

		return_items(order, "2026-06-20", {"PLANK": {"found": 1, "charge": -700}})

		self.assertEqual(stock_qty("PLANK", self.settings.yard_warehouse), 72)
		self.assertEqual(gl_balance(self.settings.fleet_loss_account), 0)
		self.assertEqual(gl_balance(stock_account()), self.stock_value)
		self.assertEqual(status(order), "Returned")  # the refund is not billed yet

		[credit_note] = bill(order, "2026-06-20")
		self.assertEqual(credit_note.grand_total, -700)
		self.assertEqual(status(order), "Closed")
		result = reconcile()
		self.assertEqual((result.stock_value_difference, result.deposit_difference), (0, 0))

	def test_found_serial(self):
		order = make_order(CONTRACTOR, items=(("DRILL", 1),), start="2026-06-01", end="2026-06-08")
		issue(order, serials={"DRILL": ["DRILL-002"]})
		return_items(order, "2026-06-08", {"DRILL-002": {"lost": 1}})
		self.assertNotEqual(frappe.db.get_value("Serial No", "DRILL-002", "status"), "Active")
		return_items(order, "2026-06-15", {"DRILL-002": {"found": 1}})
		self.assertEqual(
			frappe.db.get_value("Serial No", "DRILL-002", ["status", "warehouse"]),
			("Active", self.settings.yard_warehouse),
		)

	def test_cannot_find_more_than_was_lost(self):
		order, _lost = self.lose_a_plank()
		with self.assertRaisesRegex(frappe.ValidationError, "only 1"):
			return_items(order, "2026-06-20", {"PLANK": {"found": 2}})

	def test_write_off_cannot_be_cancelled_once_found(self):
		order, lost = self.lose_a_plank()
		return_items(order, "2026-06-20", {"PLANK": {"found": 1}})
		with self.assertRaisesRegex(frappe.ValidationError, "found pieces"):
			frappe.get_doc("Rental Return", lost.name).cancel()

	def test_negative_charge_only_for_found_pieces(self):
		order = make_order(CONTRACTOR, items=(("PLANK", 5),))
		issue(order)
		with self.assertRaisesRegex(frappe.ValidationError, "negative charge"):
			return_items(order, "2026-06-08", {"PLANK": {"returned": 5, "charge": -100}})
