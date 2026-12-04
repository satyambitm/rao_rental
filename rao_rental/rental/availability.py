"""Double booking: can the fleet serve this order on these dates?

A submitted Rental Order books a *quantity of a model* (or of a set's pieces) for [start, due back).
The actual serial number is chosen when the stock goes out, like a hotel books a room type.
"""

from collections import defaultdict
from datetime import date, timedelta

import frappe
from frappe import _
from frappe.utils import add_days, getdate, today

from rao_rental.rao_rental.doctype.rental_settings.rental_settings import get_settings
from rao_rental.rental.items import row_pieces

EPSILON = 1e-9
NOT_BACK_YET = date(9999, 12, 31)


def booking_window(start_date, due_date):
	"""[start, end) with end exclusive: a unit due back on the 10th can go out again on the 10th.
	A same-day rental still holds its day."""
	start = getdate(start_date)
	return start, max(getdate(due_date), start + timedelta(days=1))


def check_availability(order, window_start=None, window_end=None):
	"""Throw if, on any day in the window, bookings that overlap plus this order exceed the fleet.

	The window defaults to the whole order; an extension checks only its extra days.
	"""
	start, end = booking_window(window_start or order.start_date, window_end or order.current_end_date)

	needed: dict[str, float] = defaultdict(float)
	for row in order.items:
		for piece, per_unit in row_pieces(row).items():
			needed[piece] += row.qty * per_unit
	pieces = sorted(needed)

	# Two staff booking the same generator at the same moment: lock the Item rows first (sorted,
	# so two orders never wait on each other in opposite order). The second submit waits here
	# until the first commits.
	frappe.db.sql(
		"select name from `tabItem` where name in %(pieces)s order by name for update", {"pieces": pieces}
	)
	bookings = _other_bookings(order.name)

	for piece in pieces:
		usage = [(s, e, qty * per[piece]) for s, e, qty, per in bookings if piece in per]
		peak = _peak(usage, start, end)
		fleet = fleet_qty(piece)
		if peak + needed[piece] > fleet + EPSILON:
			frappe.throw(
				_(
					"Not enough {0} between {1} and {2}: the fleet has {3}, {4} are already booked, and this order needs {5}."
				).format(
					frappe.bold(piece),
					frappe.utils.formatdate(start),
					frappe.utils.formatdate(add_days(end, -1)),
					fleet,
					peak,
					needed[piece],
				),
				title=_("Already Booked"),
			)


def _other_bookings(exclude_order):
	"""Every live booking except this order, as (start, end, qty, pieces).

	`for update` matters: MariaDB runs at REPEATABLE READ, so a plain select would read the snapshot
	taken when this request started and miss a booking committed while we waited for the lock.
	A locking read sees the latest committed rows (or, with snapshot isolation, fails with an error
	Frappe treats as a deadlock: the user retries; nothing is double booked).
	"""
	rows = frappe.db.sql(
		"""
		select ro.start_date, ro.current_end_date, ro.status, roi.qty, roi.pieces, roi.item_code
		from `tabRental Order` ro
		join `tabRental Order Item` roi on roi.parent = ro.name and roi.parenttype = 'Rental Order'
		where ro.docstatus = 1 and ro.status not in ('Returned', 'Closed') and ro.name != %s
		for update
		""",
		exclude_order,
		as_dict=True,
	)
	bookings = []
	for row in rows:
		due = getdate(row.current_end_date)
		if row.status in ("Out", "Partly Returned") and due <= getdate(today()):
			# Overdue: it is not back and nobody knows when it will be, so it cannot be promised
			# to anyone, on any date, until it is returned or extended.
			due = NOT_BACK_YET
		start, end = booking_window(row.start_date, due)
		bookings.append((start, end, row.qty, row_pieces(row)))
	return bookings


def _peak(usage, start, end):
	"""Highest total qty in use on any day of [start, end)."""
	changes: dict = defaultdict(float)
	for s, e, qty in usage:
		s, e = max(s, start), min(e, end)
		if s < e:
			changes[s] += qty
			changes[e] -= qty
	peak = running = 0.0
	for day in sorted(changes):
		running += changes[day]
		peak = max(peak, running)
	return peak


def fleet_qty(item_code):
	"""Units Rao owns that can be rented: in the yard plus out on rent. Repair is not counted."""
	settings = get_settings()
	return (
		frappe.db.sql(
			"select sum(actual_qty) from `tabBin` where item_code = %s and warehouse in (%s, %s)",
			(item_code, settings.yard_warehouse, settings.on_rent_warehouse),
		)[0][0]
		or 0.0
	)
