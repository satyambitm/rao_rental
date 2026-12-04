import frappe

from rao_rental.tests.utils import (
	CONTRACTOR,
	SET,
	VALUATION,
	RentalTestCase,
	gl_balance,
	issue,
	make_order,
	return_items,
	status,
	stock_account,
	stock_qty,
)


class TestReturn(RentalTestCase):
	def setUp(self):
		self.yard = self.settings.yard_warehouse
		self.on_rent = self.settings.on_rent_warehouse
		self.repair = self.settings.repair_warehouse

	def test_everything_back(self):
		order = make_order(CONTRACTOR, items=(("GEN-5KVA", 1),))
		issue(order)
		return_items(order, "2026-06-08", all_back=True)
		self.assertEqual(stock_qty("GEN-5KVA", self.yard), 2)
		self.assertEqual(stock_qty("GEN-5KVA", self.on_rent), 0)
		self.assertEqual(status(order), "Returned")

	def test_set_back_with_planks_missing(self):
		order = make_order(CONTRACTOR, items=((SET, 3),), start="2026-06-01", end="2026-06-30")
		issue(order)
		first = return_items(
			order,
			"2026-06-30",
			{"FRAME": {"returned": 30}, "BRACE": {"returned": 36}, "PLANK": {"returned": 52}},
		)

		plank = next(row for row in first.items if row.item_code == "PLANK")
		self.assertEqual(plank.qty_missing, 2)  # known at the counter, not weeks later
		self.assertEqual(stock_qty("PLANK", self.on_rent), 2)  # still the customer's to bring back
		self.assertEqual(status(order), "Partly Returned")

		return_items(order, "2026-07-10", {"PLANK": {"returned": 2}})
		self.assertEqual(status(order), "Returned")

	def test_damaged_goes_to_repair(self):
		order = make_order(CONTRACTOR, items=(("DRILL", 2),))
		issue(order, serials={"DRILL": ["DRILL-001", "DRILL-002"]})
		return_items(
			order, "2026-06-08", {"DRILL-001": {"returned": 1}, "DRILL-002": {"damaged": 1, "charge": 800}}
		)
		self.assertEqual(frappe.db.get_value("Serial No", "DRILL-002", "warehouse"), self.repair)
		self.assertEqual(stock_qty("DRILL", self.yard), 2)

	def test_lost_is_written_off_to_fleet_loss(self):
		stock_value = gl_balance(stock_account())
		order = make_order(CONTRACTOR, items=(("PLANK", 5),))
		issue(order)
		return_items(order, "2026-06-08", {"PLANK": {"returned": 4, "lost": 1, "charge": 700}})

		self.assertEqual(stock_qty("PLANK", self.yard) + stock_qty("PLANK", self.on_rent), 71)
		self.assertEqual(gl_balance(stock_account()), stock_value - VALUATION["PLANK"])
		self.assertEqual(gl_balance(self.settings.fleet_loss_account), VALUATION["PLANK"])
		self.assertEqual(status(order), "Returned")

	def test_cannot_return_more_than_went_out(self):
		order = make_order(CONTRACTOR, items=(("PLANK", 5),))
		issue(order)
		with self.assertRaisesRegex(frappe.ValidationError, "only 5"):
			return_items(order, "2026-06-08", {"PLANK": {"returned": 6}})

	def test_backdated_return_cannot_count_pieces_a_later_return_counted(self):
		order = make_order(CONTRACTOR, items=(("PLANK", 5),), start="2026-06-01", end="2026-06-30")
		issue(order)
		from rao_rental.rao_rental.doctype.rental_return.rental_return import make_return

		stale = make_return(order.name, "2026-06-05")  # drafted while the planks were still out
		return_items(order, "2026-06-10", all_back=True)
		stale.items[0].qty_returned = 5
		with self.assertRaisesRegex(frappe.ValidationError, "only 0"):
			stale.insert()

	def test_cannot_return_before_it_went_out(self):
		order = make_order(CONTRACTOR, items=(("PLANK", 5),), start="2026-06-05")
		issue(order)
		with self.assertRaisesRegex(frappe.ValidationError, "only 0"):
			return_items(order, "2026-06-04", {"PLANK": {"returned": 5}})

	def test_cancel_return_sends_it_back_on_rent(self):
		stock_value = gl_balance(stock_account())
		order = make_order(CONTRACTOR, items=(("PLANK", 5),))
		issue(order)
		back = return_items(order, "2026-06-08", {"PLANK": {"returned": 3, "lost": 2}})
		back.cancel()
		self.assertEqual(stock_qty("PLANK", self.on_rent), 5)
		self.assertEqual(gl_balance(stock_account()), stock_value)
		self.assertEqual(gl_balance(self.settings.fleet_loss_account), 0)
		self.assertEqual(status(order), "Out")

	def test_its_stock_entries_cancel_only_through_the_return(self):
		order = make_order(CONTRACTOR, items=(("PLANK", 5),))
		issue(order)
		back = return_items(order, "2026-06-08", all_back=True)
		entry = frappe.get_doc("Stock Entry", {"rental_return": back.name})
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel Rental Return"):
			entry.cancel()

	def test_issue_cannot_be_cancelled_after_a_return(self):
		order = make_order(CONTRACTOR, items=(("PLANK", 5),))
		out = issue(order)
		return_items(order, "2026-06-08", {"PLANK": {"returned": 2}})
		with self.assertRaisesRegex(frappe.ValidationError, "already come back"):
			frappe.get_doc("Stock Entry", out.name).cancel()
