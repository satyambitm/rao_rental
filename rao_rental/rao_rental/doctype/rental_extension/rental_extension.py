# Copyright (c) 2026, satyam kumar and contributors
# For license information, please see license.txt

""" "The customer called to extend" as a record: who asked, how, and the new date.

An extension moves the promise (the due date, and so what the order holds in the booking calendar).
It does not move money: rent follows the stock, whatever date was promised. Undoing one is a cancel.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from rao_rental.rental.availability import check_availability


class RentalExtension(Document):
	def validate(self):
		order = frappe.get_doc("Rental Order", self.rental_order)
		if order.docstatus != 1 or order.status in ("Returned", "Closed"):
			frappe.throw(_("Rental Order {0} is not open; there is nothing to extend.").format(order.name))
		self.previous_end_date = due_date(order, exclude_extension=self.name)
		if getdate(self.new_end_date) <= getdate(self.previous_end_date):
			frappe.throw(_("The new return date must be after {0}.").format(self.previous_end_date))

	def before_submit(self):
		order = frappe.get_doc("Rental Order", self.rental_order)
		# Only the extra days need checking; the order already holds its original dates.
		check_availability(order, window_start=self.previous_end_date, window_end=self.new_end_date)

	def on_submit(self):
		frappe.get_doc("Rental Order", self.rental_order).refresh_state()

	def on_cancel(self):
		frappe.get_doc("Rental Order", self.rental_order).refresh_state()


def due_date(order, exclude_extension=None):
	"""The order's end date, pushed out by its latest submitted extension."""
	latest = frappe.db.sql(
		"select max(new_end_date) from `tabRental Extension` where rental_order = %s and docstatus = 1 and name != %s",
		(order.name, exclude_extension or ""),
	)[0][0]
	return max(getdate(order.end_date), getdate(latest)) if latest else getdate(order.end_date)
