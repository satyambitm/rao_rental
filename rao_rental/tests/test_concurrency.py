"""Two staff booking the same generator at the same moment, simulated with two real database
connections (no threads: the second connection simply holds its transaction open).

Every step names its connection. Frappe's `secondary_connection()` opens the new connection before
remembering the current one, so on first use it "restores" the new one; without
`primary_connection()` both users would silently be the same session."""

import frappe

from rao_rental.tests.utils import CONTRACTOR, WALK_IN, RentalTestCase, make_order

DATES = {"start": "2026-06-05", "end": "2026-06-08"}


def connection_id():
	return frappe.db.sql("select connection_id()")[0][0]


class TestConcurrentBooking(RentalTestCase):
	def test_a_submit_waits_for_the_other_booking(self):
		with self.secondary_connection():
			# The other member of staff is half-way through submitting a generator booking.
			frappe.db.sql("select name from `tabItem` where name = 'GEN-5KVA' for update")
			theirs = connection_id()

		with self.primary_connection():
			self.assertNotEqual(connection_id(), theirs)
			order = make_order(CONTRACTOR, items=(("GEN-5KVA", 1),), submit=False, **DATES)
			frappe.db.sql("set session innodb_lock_wait_timeout = 1")
			try:
				with self.assertRaises(frappe.QueryTimeoutError):
					order.submit()  # waits on their lock instead of booking alongside them
			finally:
				frappe.db.sql("set session innodb_lock_wait_timeout = 50")
				frappe.db.rollback()

	def test_a_booking_committed_while_we_waited_is_seen(self):
		with self.primary_connection():
			mine = make_order(CONTRACTOR, items=(("GEN-5KVA", 1),), submit=False, **DATES)
			frappe.db.commit()  # nosemgrep: the other connection must see the same fleet
		theirs = None
		try:
			with self.primary_connection():
				frappe.db.sql("select name from `tabRental Order` limit 1")  # my snapshot starts now
			with self.secondary_connection():
				theirs = make_order(WALK_IN, items=(("GEN-5KVA", 2),), **DATES).name
				frappe.db.commit()  # nosemgrep: they finish first

			with self.primary_connection():
				# My snapshot predates their booking: a plain SELECT would not see it, and I would
				# book a third generator out of two. The locking read either sees it (refused) or,
				# under MariaDB's snapshot isolation, fails with an error Frappe treats as a deadlock.
				with self.assertRaises((frappe.ValidationError, frappe.QueryDeadlockError)):
					frappe.get_doc("Rental Order", mine.name).submit()
		finally:
			with self.secondary_connection():
				frappe.db.rollback()
				if theirs:
					frappe.get_doc("Rental Order", theirs).cancel()
					frappe.delete_doc("Rental Order", theirs, force=True)
				frappe.db.commit()  # nosemgrep: remove what this test committed
			with self.primary_connection():
				frappe.db.rollback()
				frappe.delete_doc("Rental Order", mine.name, force=True)
				frappe.db.commit()  # nosemgrep
