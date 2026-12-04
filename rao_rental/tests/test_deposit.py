import frappe

from rao_rental.rental.deposit import receive_deposit, settle_deposit
from rao_rental.tests.utils import (
	WALK_IN,
	RentalTestCase,
	bill,
	gl_balance,
	issue,
	make_order,
	return_items,
	status,
)

CASH = "Cash - RTH"


def outstanding(invoice):
	return frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount")


class TestDeposit(RentalTestCase):
	def setUp(self):
		self.deposits = self.settings.deposit_account

	def test_no_deposit_no_stock(self):
		order = make_order(WALK_IN, deposit=5000)
		with self.assertRaisesRegex(frappe.ValidationError, "Collect the deposit"):
			issue(order)
		receive_deposit(order.name, 3000, posting_date="2026-06-05")
		with self.assertRaisesRegex(frappe.ValidationError, "Collect the deposit"):
			issue(order)
		receive_deposit(order.name, posting_date="2026-06-05")  # the remaining 2000
		issue(order)

	def test_deposit_is_a_liability_not_income(self):
		order = make_order(WALK_IN, deposit=5000)
		receive_deposit(order.name, posting_date="2026-06-05")
		self.assertEqual(gl_balance(self.deposits), -5000)  # a credit balance: Rao owes it
		self.assertEqual(gl_balance(CASH), 5000)
		self.assertEqual(frappe.db.get_value("Rental Order", order.name, "deposit_held"), 5000)

	def test_damage_comes_out_of_the_deposit_and_the_rest_goes_back(self):
		order = make_order(WALK_IN, items=(("DRILL", 1),), start="2026-06-05", end="2026-06-08", deposit=5000)
		receive_deposit(order.name, posting_date="2026-06-05")
		issue(order, serials={"DRILL": ["DRILL-001"]})
		return_items(order, "2026-06-08", {"DRILL-001": {"damaged": 1, "charge": 1200}})
		[invoice] = bill(order, "2026-06-08")  # 3 days rent 300 + damage 1200
		self.assertEqual(status(order), "Returned")  # deposit still held

		settle_deposit(order.name, "2026-06-08")

		self.assertEqual(outstanding(invoice), 0)
		self.assertEqual(gl_balance(self.deposits), 0)
		self.assertEqual(gl_balance(CASH), 1500)  # took 5000, gave back 3500
		self.assertEqual(status(order), "Closed")

	def test_bills_bigger_than_the_deposit_stay_outstanding(self):
		order = make_order(
			WALK_IN, items=(("GEN-5KVA", 1),), start="2026-06-05", end="2026-06-08", deposit=2000
		)
		receive_deposit(order.name, posting_date="2026-06-05")
		issue(order)
		return_items(order, "2026-06-08", all_back=True)
		[invoice] = bill(order, "2026-06-08")  # 3000
		settle_deposit(order.name, "2026-06-08")
		self.assertEqual(outstanding(invoice), 1000)
		self.assertEqual(gl_balance(CASH), 2000)  # nothing refunded

	def test_cancel_settlement_restores_deposit_and_invoice(self):
		order = make_order(WALK_IN, items=(("DRILL", 1),), start="2026-06-05", end="2026-06-08", deposit=5000)
		receive_deposit(order.name, posting_date="2026-06-05")
		issue(order)
		return_items(order, "2026-06-08", all_back=True)
		[invoice] = bill(order, "2026-06-08")
		settlement = settle_deposit(order.name, "2026-06-08")

		frappe.get_doc("Journal Entry", settlement).cancel()

		self.assertEqual(gl_balance(self.deposits), -5000)
		self.assertEqual(outstanding(invoice), 300)
		self.assertEqual(status(order), "Returned")

	def test_credit_note_is_refunded_with_the_deposit(self):
		order = make_order(WALK_IN, items=(("DRILL", 1),), start="2026-06-01", end="2026-06-30", deposit=1000)
		receive_deposit(order.name, posting_date="2026-06-01")
		issue(order)
		[invoice] = bill(order, "2026-06-30")  # 2200, paid at the counter
		invoice.reload()
		self._pay(invoice)
		return_items(order, "2026-06-15", all_back=True)  # actually back on the 15th: 1000
		bill(order, "2026-06-30")  # credit note -1200

		settle_deposit(order.name, "2026-06-30")
		self.assertEqual(gl_balance(CASH), 2200 - 1200)  # 1000 deposit + 2200 paid - 2200 handed back
		self.assertEqual(status(order), "Closed")

	def test_cannot_settle_while_stock_is_out_or_unbilled(self):
		order = make_order(WALK_IN, items=(("DRILL", 1),), start="2026-06-05", end="2026-06-08", deposit=5000)
		receive_deposit(order.name, posting_date="2026-06-05")
		issue(order)
		with self.assertRaisesRegex(frappe.ValidationError, "still out"):
			settle_deposit(order.name, "2026-06-08")
		return_items(order, "2026-06-08", all_back=True)
		with self.assertRaisesRegex(frappe.ValidationError, "Bill"):
			settle_deposit(order.name, "2026-06-08")

	def test_no_show_gets_the_whole_deposit_back(self):
		order = make_order(WALK_IN, deposit=5000)
		receive_deposit(order.name, posting_date="2026-06-05")
		settle_deposit(order.name, "2026-06-06")
		self.assertEqual(gl_balance(CASH), 0)
		self.assertEqual(status(order), "Closed")
		make_order(WALK_IN, items=(("GEN-5KVA", 2),))  # and the generator is free again

	def _pay(self, invoice):
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		payment = get_payment_entry("Sales Invoice", invoice.name)
		payment.posting_date = invoice.posting_date
		payment.reference_no = "counter"
		payment.reference_date = invoice.posting_date
		payment.insert()
		payment.submit()
