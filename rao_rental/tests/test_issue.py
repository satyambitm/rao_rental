import frappe

from rao_rental.tests.utils import (
	CONTRACTOR,
	SET,
	RentalTestCase,
	gl_balance,
	issue,
	make_order,
	stock_account,
	stock_qty,
)


class TestIssue(RentalTestCase):
	def test_issue_moves_stock_to_on_rent_and_leaves_the_books_alone(self):
		yard, on_rent = self.settings.yard_warehouse, self.settings.on_rent_warehouse
		stock_value = gl_balance(stock_account())
		order = make_order(CONTRACTOR, items=(("GEN-5KVA", 1), (SET, 2)))

		issue(order)

		self.assertEqual(stock_qty("GEN-5KVA", yard), 1)
		self.assertEqual(stock_qty("GEN-5KVA", on_rent), 1)
		self.assertEqual(stock_qty("PLANK", on_rent), 36)
		self.assertEqual(gl_balance(stock_account()), stock_value)  # still Rao's stock: no P&L
		self.assertEqual(frappe.db.get_value("Rental Order", order.name, "status"), "Out")

	def test_cancel_issue_puts_everything_back(self):
		order = make_order(CONTRACTOR, items=((SET, 1),))
		entry = issue(order)
		entry.cancel()
		self.assertEqual(stock_qty("FRAME", self.settings.yard_warehouse), 40)
		self.assertEqual(stock_qty("FRAME", self.settings.on_rent_warehouse), 0)
		self.assertEqual(frappe.db.get_value("Rental Order", order.name, "status"), "Booked")

	def test_serial_goes_with_the_unit(self):
		order = make_order(CONTRACTOR)
		issue(order, serials={"GEN-5KVA": ["GEN-5KVA-002"]})
		self.assertEqual(
			frappe.db.get_value("Serial No", "GEN-5KVA-002", "warehouse"), self.settings.on_rent_warehouse
		)

	def test_cannot_issue_a_serial_that_is_already_out(self):
		issue(
			make_order(CONTRACTOR, start="2026-06-01", end="2026-06-03"),
			serials={"GEN-5KVA": ["GEN-5KVA-001"]},
		)
		order = make_order(CONTRACTOR, start="2026-06-02", end="2026-06-03")
		with self.assertRaises(frappe.ValidationError):
			issue(order, serials={"GEN-5KVA": ["GEN-5KVA-001"]})

	def test_cannot_issue_more_than_booked(self):
		order = make_order(CONTRACTOR, items=(("DRILL", 1),))
		issue(order)
		from rao_rental.rao_rental.doctype.rental_order.rental_order import make_issue

		with self.assertRaisesRegex(frappe.ValidationError, "already gone out"):
			make_issue(order.name)

	def test_cannot_issue_before_the_start(self):
		order = make_order(CONTRACTOR, start="2026-06-05")
		with self.assertRaisesRegex(frappe.ValidationError, "cannot go out before"):
			issue(order, posting_date="2026-06-04")

	def test_plain_stock_entry_cannot_touch_on_rent(self):
		entry = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": "Material Transfer",
				"company": self.settings.company,
				"items": [
					{
						"item_code": "PLANK",
						"qty": 1,
						"s_warehouse": self.settings.yard_warehouse,
						"t_warehouse": self.settings.on_rent_warehouse,
					}
				],
			}
		)
		with self.assertRaisesRegex(frappe.ValidationError, "Only rental documents"):
			entry.insert()

	def test_stock_reconciliation_cannot_touch_on_rent(self):
		reconciliation = frappe.get_doc(
			{
				"doctype": "Stock Reconciliation",
				"company": self.settings.company,
				"purpose": "Stock Reconciliation",
				"posting_date": "2026-06-01",
				"set_posting_time": 1,
				"expense_account": "Stock Adjustment - RTH",
				"items": [
					{
						"item_code": "PLANK",
						"warehouse": self.settings.on_rent_warehouse,
						"qty": 3,
						"valuation_rate": 500,
					}
				],
			}
		)
		reconciliation.insert()
		with self.assertRaisesRegex(frappe.ValidationError, "Only rental documents"):
			reconciliation.submit()

	def test_order_cannot_be_cancelled_while_stock_is_out(self):
		order = make_order(CONTRACTOR)
		issue(order)
		with self.assertRaises(frappe.LinkExistsError):
			frappe.get_doc("Rental Order", order.name).cancel()
