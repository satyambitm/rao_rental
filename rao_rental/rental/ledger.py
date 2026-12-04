"""Read what actually happened to an order from submitted ERPNext documents.

Nothing on a Rental Order is a counter. Qty out, qty back and serials out are recomputed from the
Stock Entries that link to the order, so cancelling any of them can never leave a stale number.
"""

from collections import defaultdict

import frappe

EPSILON = 1e-9

# What each movement does to the stock the customer has. Found is 0: the piece was already off
# the rental (written off as lost) and now goes from nowhere back into the Yard.
DIRECTION = {"Issue": 1, "Return": -1, "Lost": -1, "Found": 0}


def lock_order(order_name: str):
	"""Make everything that changes one rental take turns: two staff issuing, returning, billing
	or settling the same order. The second waits here until the first commits. Each of those
	requests ends by updating this row (refresh_state), so with MariaDB 11.8's snapshot isolation a
	request whose snapshot is older than that update fails here with a retryable error instead
	of working from stale numbers."""
	frappe.db.sql("select name from `tabRental Order` where name = %s for update", order_name)


def movements(
	order_name: str, exclude_stock_entry: str | None = None, exclude_rental_return: str | None = None
) -> list:
	"""Every submitted stock row of the order, oldest first.

	movement is Issue (Yard -> On Rent), Return (On Rent -> Yard/Repair), Lost (written off) or
	Found (a written-off piece back into the Yard). `signed` is the change in what the customer has.
	"""
	rows = frappe.db.sql(
		"""
		select se.name as stock_entry, se.posting_date, se.rental_movement as movement,
			sed.name as detail, sed.rental_order_item as line, sed.item_code, sed.transfer_qty as qty
		from `tabStock Entry` se
		join `tabStock Entry Detail` sed on sed.parent = se.name
		where se.rental_order = %s and se.docstatus = 1
			and se.name != %s and (se.rental_return is null or se.rental_return != %s)
		order by se.posting_date, se.posting_time, se.creation, sed.idx
		""",
		# "-" is never a document name: with nothing to exclude, nothing is excluded
		(order_name, exclude_stock_entry or "-", exclude_rental_return or "-"),
		as_dict=True,
	)
	for row in rows:
		row.signed = DIRECTION[row.movement] * row.qty
	return rows


def outstanding(moves) -> dict[tuple[str, str], float]:
	"""(order line, stock item) -> qty still with the customer."""
	out: dict[tuple[str, str], float] = defaultdict(float)
	for move in moves:
		out[(move.line, move.item_code)] += move.signed
	return out


def issued(moves) -> dict[tuple[str, str], float]:
	"""(order line, stock item) -> qty that has gone out so far, whatever came back."""
	gone: dict[tuple[str, str], float] = defaultdict(float)
	for move in moves:
		if move.movement == "Issue":
			gone[(move.line, move.item_code)] += move.qty
	return gone


def lost_open(moves) -> dict[tuple[str, str], float]:
	"""(order line, stock item) -> qty written off as lost and not found since."""
	lost: dict[tuple[str, str], float] = defaultdict(float)
	for move in moves:
		if move.movement in ("Lost", "Found"):
			lost[(move.line, move.item_code)] += move.qty if move.movement == "Lost" else -move.qty
	return lost


def outstanding_serials(moves) -> dict[tuple[str, str], set[str]]:
	"""(order line, stock item) -> serial numbers still with the customer."""
	return _serials(moves, add=("Issue",), remove=("Return", "Lost"))


def lost_serials(moves) -> dict[tuple[str, str], set[str]]:
	"""(order line, stock item) -> serial numbers written off as lost and not found since."""
	return _serials(moves, add=("Lost",), remove=("Found",))


def _serials(moves, add, remove):
	"""v16 keeps serials in a Serial and Batch Bundle per stock row, not in the row's text field,
	so read them from the bundle entries."""
	by_detail = defaultdict(set)
	details = [m.detail for m in moves]
	if details:
		for detail, serial in frappe.db.sql(
			"""
			select distinct sbb.voucher_detail_no, sbe.serial_no
			from `tabSerial and Batch Bundle` sbb
			join `tabSerial and Batch Entry` sbe on sbe.parent = sbb.name
			where sbb.voucher_type = 'Stock Entry' and sbb.voucher_detail_no in %s
				and sbb.docstatus = 1 and sbb.is_cancelled = 0 and ifnull(sbe.serial_no, '') != ''
			""",
			[details],
		):
			by_detail[detail].add(serial)

	serials: dict[tuple[str, str], set[str]] = defaultdict(set)
	for move in moves:
		key = (move.line, move.item_code)
		if move.movement in add:
			serials[key] |= by_detail[move.detail]
		elif move.movement in remove:
			serials[key] -= by_detail[move.detail]
	return serials


def has_anything_out(moves) -> bool:
	return any(qty > EPSILON for qty in outstanding(moves).values())
