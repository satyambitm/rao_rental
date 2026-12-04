# Copyright (c) 2026, satyam kumar and contributors
# For license information, please see license.txt

import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from rao_rental.rao_rental.doctype.rental_settings.rental_settings import get_settings
from rao_rental.rental import ledger
from rao_rental.rental.availability import check_availability
from rao_rental.rental.items import check_rentable, get_pieces, get_rate, row_pieces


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

	def before_submit(self):
		# Before Frappe writes docstatus = 1, so a refused booking never exists as submitted.
		check_availability(self)

	def on_submit(self):
		self.refresh_state()

	def on_cancel(self):
		# Frappe refuses this cancel while any submitted Stock Entry, Invoice, Journal Entry,
		# Return or Extension still links to the order, so there is nothing to undo here.
		self.db_set("status", "Cancelled")

	def refresh_state(self):
		"""Recompute everything derived on the order from the submitted documents that link to it."""
		if self.docstatus != 1:
			return
		from rao_rental.rao_rental.doctype.rental_extension.rental_extension import due_date
		from rao_rental.rental import billing
		from rao_rental.rental.deposit import deposit_held

		moves = ledger.movements(self.name)
		held = deposit_held(self.name)
		if not any(m.movement == "Issue" for m in moves):
			# A no-show whose deposit was paid back is done, and must stop holding the stock.
			refunded = not held and frappe.db.exists(
				"Journal Entry", {"rental_order": self.name, "docstatus": 1}
			)
			status = "Closed" if refunded else "Booked"
		elif ledger.has_anything_out(moves):
			status = "Partly Returned" if any(m.movement != "Issue" for m in moves) else "Out"
		elif abs(billing.unbilled(self)) >= billing.MIN_AMOUNT or held:
			status = "Returned"  # back, but not fully billed or the deposit not settled
		else:
			status = "Closed"

		rent, charges = billing.billed(self.name)
		self.db_set(
			{
				"status": status,
				"current_end_date": due_date(self),
				"deposit_held": held,
				"billed_amount": sum(rent.values()) + sum(charges.values()),
				"billed_upto": frappe.db.sql(
					"select max(rental_billed_upto) from `tabSales Invoice` where rental_order = %s and docstatus = 1",
					self.name,
				)[0][0],
			}
		)


@frappe.whitelist()
def make_issue(rental_order: str, posting_date: str | None = None):
	"""A draft Stock Entry sending everything booked and not yet out from the Yard to On Rent.

	Serial numbers are pre-filled with units that are in the yard; staff change them to the units
	they actually hand over. ERPNext refuses a serial that is not in the yard.
	"""
	order = frappe.get_doc("Rental Order", rental_order)
	order.check_permission("read")
	settings = get_settings()
	already = ledger.issued(ledger.movements(order.name))

	entry = frappe.new_doc("Stock Entry")
	entry.stock_entry_type = "Material Transfer"
	entry.company = order.company
	entry.rental_order = order.name
	entry.rental_movement = "Issue"
	if posting_date:
		entry.posting_date = posting_date
		entry.set_posting_time = 1
	for line in order.items:
		for piece, per_unit in row_pieces(line).items():
			qty = line.qty * per_unit - already.get((line.name, piece), 0)
			if qty <= ledger.EPSILON:
				continue
			stock_uom = frappe.get_cached_value("Item", piece, "stock_uom")
			row = entry.append(
				"items",
				{
					"item_code": piece,
					"qty": qty,
					# the desk form checks these before the server would fill them in
					"uom": stock_uom,
					"stock_uom": stock_uom,
					"conversion_factor": 1,
					"transfer_qty": qty,
					"s_warehouse": settings.yard_warehouse,
					"t_warehouse": settings.on_rent_warehouse,
					"rental_order_item": line.name,
				},
			)
			if frappe.get_cached_value("Item", piece, "has_serial_no"):
				row.use_serial_batch_fields = 1
				row.serial_no = "\n".join(
					frappe.get_all(
						"Serial No",
						filters={
							"item_code": piece,
							"warehouse": settings.yard_warehouse,
							"status": "Active",
						},
						order_by="name",
						limit=int(qty),
						pluck="name",
					)
				)
	if not entry.items:
		frappe.throw(_("Everything on {0} has already gone out.").format(order.name))
	return entry
