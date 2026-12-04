from datetime import date

from frappe.tests import UnitTestCase

from rao_rental.rental.pricing import chargeable_days, rent_upto, set_events, unit_price

DAILY, WEEKLY = 100.0, 500.0
PER_SET = {"FRAME": 10, "PLANK": 18}


def d(day, month=6):
	return date(2026, month, day)


class TestUnitPrice(UnitTestCase):
	def test_days_are_nights_and_at_least_one(self):
		self.assertEqual(chargeable_days(d(1), d(1)), 1)
		self.assertEqual(chargeable_days(d(1), d(2)), 1)
		self.assertEqual(chargeable_days(d(1), d(8)), 7)

	def test_full_week_is_the_weekly_rate(self):
		self.assertEqual(unit_price(7, DAILY, WEEKLY), 500)

	def test_short_rental_is_daily(self):
		self.assertEqual(unit_price(3, DAILY, WEEKLY), 300)

	def test_six_days_never_cost_more_than_a_week(self):
		self.assertEqual(unit_price(6, DAILY, WEEKLY), 500)

	def test_week_plus_days(self):
		self.assertEqual(unit_price(10, DAILY, WEEKLY), 800)

	def test_no_weekly_price_means_no_discount(self):
		self.assertEqual(unit_price(7, DAILY, 0), 700)


class TestRentUpto(UnitTestCase):
	def test_monthly_bills_add_up_to_one_bill(self):
		events = [(d(10), 1), (d(5, 8), -1)]  # 10 Jun to 5 Aug = 56 days = 8 weeks
		june = rent_upto(events, d(30), DAILY, WEEKLY)
		july = rent_upto(events, d(31, 7), DAILY, WEEKLY) - june
		august = rent_upto(events, d(31, 8), DAILY, WEEKLY) - june - july
		self.assertEqual(june + july + august, 8 * WEEKLY)
		self.assertEqual(rent_upto(events, d(31, 8), DAILY, WEEKLY), 8 * WEEKLY)

	def test_still_out_is_billed_through_the_bill_date(self):
		self.assertEqual(rent_upto([(d(1), 1)], d(3), DAILY, WEEKLY), 300)  # 1st, 2nd, 3rd

	def test_bill_before_anything_went_out_is_zero(self):
		self.assertEqual(rent_upto([(d(10), 1)], d(5), DAILY, WEEKLY), 0)

	def test_partial_return_closes_oldest_units_first(self):
		# 1 out on the 1st, 1 more on the 4th, 1 back on the 8th (closes the 1st's unit: 7 days)
		events = [(d(1), 1), (d(4), 1), (d(8), -1), (d(9), -1)]
		self.assertEqual(rent_upto(events, d(30), DAILY, WEEKLY), WEEKLY + 5 * DAILY)

	def test_same_day_out_and_back(self):
		self.assertEqual(rent_upto([(d(1), 2), (d(1), -2)], d(30), DAILY, WEEKLY), 200)


class TestSets(UnitTestCase):
	def test_whole_sets(self):
		moves = [(d(1), "FRAME", 30), (d(1), "PLANK", 54), (d(20), "FRAME", -30), (d(20), "PLANK", -54)]
		self.assertEqual(set_events(moves, PER_SET), [(d(1), 3), (d(20), -3)])

	def test_missing_pieces_keep_a_fraction_of_a_set_out(self):
		moves = [(d(1), "FRAME", 30), (d(1), "PLANK", 54), (d(20), "FRAME", -30), (d(20), "PLANK", -52)]
		events = set_events(moves, PER_SET)
		self.assertEqual(events[1][0], d(20))
		self.assertAlmostEqual(events[1][1], -3 + 2 / 18)

	def test_set_is_out_while_its_most_outstanding_piece_is_out(self):
		# all planks back, frames not: the set is still fully out
		moves = [(d(1), "FRAME", 10), (d(1), "PLANK", 18), (d(5), "PLANK", -18)]
		self.assertEqual(set_events(moves, PER_SET), [(d(1), 1)])
