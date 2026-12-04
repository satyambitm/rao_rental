import frappe

from rao_rental.tests.utils import CONTRACTOR, SET, WALK_IN, RentalTestCase, make_order


class TestBooking(RentalTestCase):
	def test_rates_are_frozen_from_the_price_lists(self):
		order = make_order(items=(("GEN-5KVA", 1), (SET, 2)))
		self.assertEqual((order.items[0].daily_rate, order.items[0].weekly_rate), (1000, 5000))
		self.assertTrue(order.items[1].is_set)
		self.assertEqual(frappe.parse_json(order.items[1].pieces), {"FRAME": 10, "BRACE": 12, "PLANK": 18})

	def test_customer_price_beats_the_general_price(self):
		frappe.get_doc(
			{
				"doctype": "Item Price",
				"price_list": self.settings.daily_price_list,
				"item_code": "DRILL",
				"customer": CONTRACTOR,
				"price_list_rate": 80,
				"valid_from": "2026-01-01",
			}
		).insert()
		self.assertEqual(make_order(CONTRACTOR, (("DRILL", 1),)).items[0].daily_rate, 80)
		self.assertEqual(make_order(WALK_IN, (("DRILL", 1),)).items[0].daily_rate, 100)

	def test_walk_in_must_pay_a_deposit_contractor_need_not(self):
		with self.assertRaises(frappe.ValidationError):
			make_order(WALK_IN, deposit=0)
		self.assertEqual(make_order(CONTRACTOR).status, "Booked")

	def test_same_generators_same_weekend_is_refused(self):
		make_order(items=(("GEN-5KVA", 2),), start="2026-06-05", end="2026-06-08")
		with self.assertRaisesRegex(frappe.ValidationError, "Not enough"):
			make_order(CONTRACTOR, items=(("GEN-5KVA", 1),), start="2026-06-07", end="2026-06-09")

	def test_back_to_back_is_fine(self):
		make_order(items=(("GEN-5KVA", 2),), start="2026-06-05", end="2026-06-08")
		make_order(CONTRACTOR, items=(("GEN-5KVA", 2),), start="2026-06-08", end="2026-06-10")

	def test_a_draft_does_not_hold_stock(self):
		make_order(items=(("GEN-5KVA", 2),), submit=False)
		make_order(CONTRACTOR, items=(("GEN-5KVA", 2),))

	def test_cancelled_booking_frees_the_stock(self):
		make_order(items=(("GEN-5KVA", 2),)).cancel()
		make_order(CONTRACTOR, items=(("GEN-5KVA", 2),))

	def test_pieces_back_from_a_running_rental_can_be_booked_again(self):
		from rao_rental.tests.utils import issue, return_items

		order = make_order(CONTRACTOR, items=((SET, 4),), start="2026-06-01", end="2026-12-31")
		issue(order)
		with self.assertRaisesRegex(frappe.ValidationError, "Not enough"):
			make_order(WALK_IN, items=((SET, 1),), start="2026-12-10", end="2026-12-12")
		# one set's worth comes back early; the rest stays out to December
		return_items(
			order,
			"2026-06-15",
			{"FRAME": {"returned": 10}, "BRACE": {"returned": 12}, "PLANK": {"returned": 18}},
		)
		make_order(WALK_IN, items=((SET, 1),), start="2026-12-10", end="2026-12-12")

	def test_sets_book_their_pieces(self):
		# 4 sets worth of planks: 3 + 1 fit, 3 + 2 do not
		make_order(CONTRACTOR, items=((SET, 3),), start="2026-06-01", end="2026-09-30")
		make_order(WALK_IN, items=((SET, 1),), start="2026-07-01", end="2026-07-05")
		with self.assertRaisesRegex(frappe.ValidationError, "Not enough"):
			make_order(WALK_IN, items=(("PLANK", 1),), start="2026-07-02", end="2026-07-03")
