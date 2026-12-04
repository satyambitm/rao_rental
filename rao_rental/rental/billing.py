"""Billing: rent and charges go on ERPNext Sales Invoices as service items.

Every invoice is cumulative: what is owed up to the bill date, minus what submitted invoices
already billed. Monthly bills therefore add up to the one-bill price, a cancelled invoice is simply
billed again, and a backdated return that shrinks the total produces a credit note.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, get_first_day, get_last_day, getdate, today

from rao_rental.rao_rental.doctype.rental_settings.rental_settings import get_settings
from rao_rental.rental import ledger
from rao_rental.rental.items import row_pieces
from rao_rental.rental.pricing import rent_upto, set_events

MIN_AMOUNT = 0.005  # half a paisa: smaller differences are rounding, not money


class NothingToBill(frappe.ValidationError):
	pass


def rent_earned(order, upto) -> dict[str, float]:
	"""Order line -> rent earned from the first day up to and including `upto`."""
	moves = ledger.movements(order.name)
	earned = {}
	for line in order.items:
		line_moves = [m for m in moves if m.line == line.name]
		if line.is_set:
			events = set_events(
				[(m.posting_date, m.item_code, m.signed) for m in line_moves], row_pieces(line)
			)
		else:
			events = [(m.posting_date, m.signed) for m in line_moves]
		earned[line.name] = rent_upto(events, getdate(upto), line.daily_rate, line.weekly_rate)
	return earned


def charges_raised(order_name) -> dict[str, float]:
	"""Rental Return -> damage and loss charges on it."""
	return dict(
		frappe.get_all(
			"Rental Return",
			filters={"rental_order": order_name, "docstatus": 1, "total_charges": ["!=", 0]},
			fields=["name", "total_charges"],
			as_list=True,
		)
	)


def billed(order_name) -> tuple[dict, dict]:
	"""What submitted invoices and credit notes have billed: (rent per line, charges per return)."""
	rent: dict[str, float] = defaultdict(float)
	charges: dict[str, float] = defaultdict(float)
	for row in frappe.db.sql(
		"""
		select sii.rental_order_item, sii.rental_return, sii.amount
		from `tabSales Invoice Item` sii
		join `tabSales Invoice` si on si.name = sii.parent
		where si.rental_order = %s and si.docstatus = 1
		""",
		order_name,
		as_dict=True,
	):
		if row.rental_return:
			charges[row.rental_return] += row.amount
		elif row.rental_order_item:
			rent[row.rental_order_item] += row.amount
	return rent, charges


def amounts_due(order, upto) -> list[dict]:
	"""Rows still to bill up to `upto`. Negative amounts are over-billed and need a credit note."""
	rent_billed, charges_billed = billed(order.name)
	earned = rent_earned(order, upto)
	due = []
	for line in order.items:
		amount = round(earned[line.name] - rent_billed[line.name], 2)
		if abs(amount) >= MIN_AMOUNT:
			due.append(
				{
					"rental_order_item": line.name,
					"amount": amount,
					"description": _("Rent: {0} x {1}, up to {2}").format(line.qty, line.item_code, upto),
				}
			)
	for rental_return, total in charges_raised(order.name).items():
		amount = round(total - charges_billed[rental_return], 2)
		if abs(amount) >= MIN_AMOUNT:
			due.append(
				{
					"rental_return": rental_return,
					"amount": amount,
					"description": _("Damage and loss charges, {0}").format(rental_return),
				}
			)
	return due


@frappe.whitelist()
def make_invoice(rental_order: str, upto: str | None = None) -> list[str]:
	"""Draft Sales Invoice for what is owed up to `upto` (default: today), and a draft credit note
	if something was over-billed. Returns their names. Staff check and submit them."""
	ledger.lock_order(rental_order)  # two staff billing at once must not bill the same days twice
	order = frappe.get_doc("Rental Order", rental_order)
	order.check_permission("read")
	upto = getdate(upto or today())
	if order.docstatus != 1:
		frappe.throw(_("Rental Order {0} is not submitted.").format(order.name))
	if upto > getdate(today()):
		frappe.throw(_("Rent is billed in arrears: {0} is in the future.").format(upto))
	draft = frappe.db.get_value("Sales Invoice", {"rental_order": order.name, "docstatus": 0})
	if draft:
		# A draft is not counted as billed, so a second one would bill the same days twice.
		frappe.throw(_("Draft invoice {0} is open for this rental. Submit or delete it first.").format(draft))

	due = amounts_due(order, upto)
	if not due:
		frappe.throw(_("Nothing to bill on {0} up to {1}.").format(order.name, upto), NothingToBill)

	names = []
	for rows, is_return in (
		([r for r in due if r["amount"] > 0], 0),
		([r for r in due if r["amount"] < 0], 1),
	):
		if rows:
			names.append(_make_sales_invoice(order, upto, rows, is_return))
	return names


def _make_sales_invoice(order, upto, rows, is_return):
	settings = get_settings()
	invoice = frappe.new_doc("Sales Invoice")
	invoice.customer = order.customer
	invoice.company = order.company
	invoice.posting_date = upto  # the bill for June belongs to June
	invoice.set_posting_time = 1
	invoice.due_date = upto
	invoice.is_return = is_return  # a standalone credit note: rent billed for days that did not happen
	invoice.ignore_pricing_rule = 1
	invoice.rental_order = order.name
	invoice.rental_billed_upto = upto
	for row in rows:
		invoice.append(
			"items",
			{
				"item_code": settings.charge_item if row.get("rental_return") else settings.rent_item,
				"description": row["description"],
				"qty": -1 if is_return else 1,
				"rate": abs(row["amount"]),
				"rental_order_item": row.get("rental_order_item"),
				"rental_return": row.get("rental_return"),
			},
		)
	invoice.insert()
	return invoice.name


def unbilled(order) -> float:
	"""Owed but not billed, once nothing is out (rent cannot grow any more)."""
	moves = ledger.movements(order.name)
	last_day = max((getdate(m.posting_date) for m in moves), default=getdate(order.start_date))
	return round(sum(row["amount"] for row in amounts_due(order, last_day)), 2)


def bill_monthly(on_date=None):
	"""Scheduler, 1st of the month: draft invoices up to the end of last month for every open rental
	of an account customer. Safe to run twice: an order already billed to that date, or with an
	open draft, is skipped."""
	upto = get_last_day(add_days(get_first_day(on_date or today()), -1))
	made = []
	for name in frappe.get_all(
		"Rental Order",
		filters={
			"docstatus": 1,
			"account_customer": 1,
			"status": ["in", ["Out", "Partly Returned", "Returned"]],
		},
		pluck="name",
	):
		order = frappe.get_doc("Rental Order", name)
		if order.billed_upto and getdate(order.billed_upto) >= upto:
			continue
		if frappe.db.exists("Sales Invoice", {"rental_order": name, "docstatus": 0}):
			continue
		try:
			frappe.db.savepoint("bill_monthly")
			made += make_invoice(name, str(upto))  # whitelisted: Frappe enforces the str hint
		except NothingToBill:
			frappe.db.rollback(save_point="bill_monthly")
		except Exception:
			frappe.db.rollback(save_point="bill_monthly")
			frappe.log_error(title=f"Monthly rental bill failed for {name}")
	return made


def on_invoice_change(doc, method=None):
	if doc.rental_order:
		frappe.get_doc("Rental Order", doc.rental_order).refresh_state()


def validate_invoice(doc, method=None):
	if doc.rental_order and doc.customer != frappe.db.get_value("Rental Order", doc.rental_order, "customer"):
		frappe.throw(_("Invoice customer must be the customer of {0}.").format(doc.rental_order))
