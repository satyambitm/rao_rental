import frappe
from frappe.utils import add_days, today

from rao_rental.tests.utils import (
	CONTRACTOR,
	WALK_IN,
	RentalTestCase,
	extend,
	issue,
	make_order,
	return_items,
)


def due(order):
	return str(frappe.db.get_value("Rental Order", order.name, "current_end_date"))


class TestExtension(RentalTestCase):
	def test_extension_moves_the_due_date_and_cancel_moves_it_back(self):
		order = make_order(CONTRACTOR, start="2026-06-05", end="2026-06-08")
		first = extend(order, "2026-06-12")
		extend(order, "2026-06-15")
		self.assertEqual(due(order), "2026-06-15")
		first.cancel()
		self.assertEqual(due(order), "2026-06-15")  # the later one still stands
		frappe.get_doc("Rental Extension", {"rental_order": order.name, "docstatus": 1}).cancel()
		self.assertEqual(due(order), "2026-06-08")

	def test_cannot_extend_into_someone_elses_booking(self):
		order = make_order(CONTRACTOR, items=(("GEN-5KVA", 2),), start="2026-06-05", end="2026-06-08")
		make_order(WALK_IN, items=(("GEN-5KVA", 1),), start="2026-06-10", end="2026-06-12")
		extend(order, "2026-06-10")  # free until the 10th
		with self.assertRaisesRegex(frappe.ValidationError, "Not enough"):
			extend(order, "2026-06-11")

	def test_extension_must_move_the_date_out(self):
		order = make_order(CONTRACTOR, start="2026-06-05", end="2026-06-08")
		with self.assertRaisesRegex(frappe.ValidationError, "must be after"):
			extend(order, "2026-06-07")

	def test_extension_does_not_change_the_rent(self):
		from rao_rental.rental.billing import rent_earned

		order = make_order(CONTRACTOR, items=(("DRILL", 1),), start="2026-06-05", end="2026-06-08")
		issue(order)
		before = rent_earned(order, "2026-06-30")
		extend(order, "2026-06-20")
		self.assertEqual(rent_earned(frappe.get_doc("Rental Order", order.name), "2026-06-30"), before)


class TestOverdue(RentalTestCase):
	def test_overdue_generator_blocks_new_bookings_until_it_is_back(self):
		order = make_order(CONTRACTOR, items=(("GEN-5KVA", 2),), start="2026-06-05", end="2026-06-08")
		issue(order)  # due back on the 8th of June, still out today
		tomorrow = add_days(today(), 1)
		with self.assertRaisesRegex(frappe.ValidationError, "Not enough"):
			make_order(CONTRACTOR, items=(("GEN-5KVA", 1),), start=tomorrow, end=add_days(tomorrow, 2))
		return_items(order, "2026-06-09", all_back=True)
		make_order(CONTRACTOR, items=(("GEN-5KVA", 2),), start=tomorrow, end=add_days(tomorrow, 2))
