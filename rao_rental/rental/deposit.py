"""The walk-in deposit: the customer's money that Rao holds until the tool comes back.

It lives in a liability account (Customer Security Deposits), moved only by Journal Entries linked
to the order. It is never income, and never an advance that ERPNext would offer against rent.
"""

import frappe
from frappe import _
from frappe.utils import flt, today

from rao_rental.rao_rental.doctype.rental_settings.rental_settings import get_settings
from rao_rental.rental import billing, ledger


def deposit_held(order_name: str) -> float:
	"""Credit minus debit on the deposit account, over submitted Journal Entries of this order."""
	return flt(
		frappe.db.sql(
			"""
			select sum(jea.credit_in_account_currency - jea.debit_in_account_currency)
			from `tabJournal Entry Account` jea
			join `tabJournal Entry` je on je.name = jea.parent
			where je.rental_order = %s and je.docstatus = 1 and jea.account = %s
			""",
			(order_name, get_settings().deposit_account),
		)[0][0],
		2,
	)


def cash_account(mode_of_payment: str, company: str) -> str:
	return frappe.db.get_value(
		"Mode of Payment Account", {"parent": mode_of_payment, "company": company}, "default_account"
	) or frappe.get_cached_value("Company", company, "default_cash_account")


@frappe.whitelist()
def receive_deposit(
	rental_order: str,
	amount: float | None = None,
	mode_of_payment: str = "Cash",
	posting_date: str | None = None,
) -> str:
	"""Dr Cash, Cr Customer Security Deposits. Defaults to what is still owed of the deposit."""
	ledger.lock_order(rental_order)
	order = frappe.get_doc("Rental Order", rental_order)
	if order.docstatus != 1:
		frappe.throw(_("Submit Rental Order {0} first.").format(order.name))
	amount = flt(amount or order.deposit_amount - deposit_held(order.name), 2)
	if amount <= 0:
		frappe.throw(_("The deposit for {0} is already paid.").format(order.name))
	return _journal_entry(
		order,
		posting_date,
		_("Deposit received for {0}").format(order.name),
		[
			{"account": cash_account(mode_of_payment, order.company), "debit_in_account_currency": amount},
			{"account": get_settings().deposit_account, "credit_in_account_currency": amount},
		],
	)


@frappe.whitelist()
def settle_deposit(rental_order: str, posting_date: str | None = None) -> str:
	"""Close out the deposit when everything is back and billed, in one Journal Entry:

	Dr Customer Security Deposits   (all of it)
	Dr Debtors, against each credit note of the order   (what Rao owes back for over-billing)
	Cr Debtors, against each open invoice of the order   (rent, damage, loss: paid from the deposit)
	Cr Cash                                               (the rest, handed back)

	If the bills are more than the deposit, the invoices keep the difference outstanding.
	Cancelling this entry puts the deposit and the open invoices back as they were.
	"""
	ledger.lock_order(rental_order)
	order = frappe.get_doc("Rental Order", rental_order)
	settings = get_settings()
	held = deposit_held(order.name)
	if held <= 0:
		frappe.throw(_("No deposit is held for {0}.").format(order.name))
	if ledger.has_anything_out(ledger.movements(order.name)):
		frappe.throw(
			_("Stock is still out on {0}. Settle when everything is back or written off.").format(order.name)
		)
	if frappe.db.exists("Sales Invoice", {"rental_order": order.name, "docstatus": 0}):
		frappe.throw(_("Submit or delete the draft invoice of {0} first.").format(order.name))
	if abs(billing.unbilled(order)) >= billing.MIN_AMOUNT:
		frappe.throw(_("Bill {0} first: rent or charges are not invoiced yet.").format(order.name))

	open_invoices = frappe.get_all(
		"Sales Invoice",
		filters={"rental_order": order.name, "docstatus": 1, "outstanding_amount": ["!=", 0]},
		fields=["name", "outstanding_amount", "debit_to"],
		order_by="posting_date, name",
	)
	rows = [{"account": settings.deposit_account, "debit_in_account_currency": held}]
	available = held
	for invoice in [i for i in open_invoices if i.outstanding_amount < 0]:  # credit notes first
		rows.append(_debtor_row(order, invoice, debit=-invoice.outstanding_amount))
		available += -invoice.outstanding_amount
	for invoice in [i for i in open_invoices if i.outstanding_amount > 0]:
		paid = min(invoice.outstanding_amount, available)
		if paid > 0:
			rows.append(_debtor_row(order, invoice, credit=paid))
			available -= paid
	if available > 0:
		rows.append({"account": cash_account("Cash", order.company), "credit_in_account_currency": available})
	return _journal_entry(order, posting_date, _("Deposit settled for {0}").format(order.name), rows)


def _debtor_row(order, invoice, debit=0, credit=0):
	return {
		"account": invoice.debit_to,
		"party_type": "Customer",
		"party": order.customer,
		"reference_type": "Sales Invoice",
		"reference_name": invoice.name,
		"debit_in_account_currency": flt(debit, 2),
		"credit_in_account_currency": flt(credit, 2),
	}


def _journal_entry(order, posting_date, remark, rows):
	entry = frappe.new_doc("Journal Entry")
	entry.voucher_type = "Journal Entry"
	entry.company = order.company
	entry.posting_date = posting_date or today()
	entry.rental_order = order.name
	entry.user_remark = remark
	for row in rows:
		entry.append("accounts", row)
	entry.insert()
	entry.submit()
	return entry.name


def on_journal_entry_change(doc, method=None):
	if doc.rental_order:
		frappe.get_doc("Rental Order", doc.rental_order).refresh_state()
