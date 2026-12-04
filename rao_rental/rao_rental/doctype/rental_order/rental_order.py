# Copyright (c) 2026, satyam kumar and contributors
# For license information, please see license.txt

import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from rao_rental.rao_rental.doctype.rental_settings.rental_settings import get_settings
from rao_rental.rental.availability import check_availability
from rao_rental.rental.items import check_rentable, get_pieces, get_rate


class RentalOrder(Document):
	def validate(self):
		settings = get_settings()
		self.company = settings.company
		if getdate(self.end_date) < getdate(self.start_date):
			frappe.throw(_("Expected return cannot be before the start date."))
		self.current_end_date = self.end_date
		self.status = "Draft"
		if not self.account_customer and not self.deposit_amount:
			frappe.throw(_("A walk-in customer pays a deposit. Set Deposit Required."))
		for row in self.items:
			self.set_line(row, settings)

	def set_line(self, row, settings):
		if row.qty <= 0 or row.qty != int(row.qty):
			frappe.throw(_("Row {0}: rent whole units or sets.").format(row.idx))
		pieces = get_pieces(row.item_code)
		for piece in pieces:
			check_rentable(piece)
		row.is_set = pieces != {row.item_code: 1.0}
		row.pieces = json.dumps(pieces)
		# Rates are copied now so a price change never changes a running rental.
		row.daily_rate = get_rate(settings.daily_price_list, row.item_code, self.customer, self.start_date)
		row.weekly_rate = get_rate(settings.weekly_price_list, row.item_code, self.customer, self.start_date)
		if not row.daily_rate:
			frappe.throw(
				_("No {0} price for {1} on {2}.").format(
					settings.daily_price_list, row.item_code, self.start_date
				)
			)

	def on_submit(self):
		check_availability(self)
		self.db_set("status", "Booked")

	def on_cancel(self):
		# Frappe refuses this cancel while any submitted Stock Entry, Invoice, Journal Entry,
		# Return or Extension still links to the order, so there is nothing to undo here.
		self.db_set("status", "Cancelled")
