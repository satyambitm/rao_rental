# Rao Tool Hire on ERPNext: design

> Drafted with Claude Code (the session is in [LLM_SESSION.md](LLM_SESSION.md)); reviewed by the author.

## Part 1: the design

### The idea the model hangs on

Rao never sells a tool. A rental moves Rao's own stock from one of its warehouses to another, and
bills a *service* for the time the stock was away.

- The equipment stays on Rao's balance sheet the whole rental. Only its warehouse changes:
  `Yard` → `On Rent` → back to `Yard` (or `Repair` if damaged, or written off if lost).
- Rent is a non-stock service item on a Sales Invoice. It never touches stock.
- A deposit is the customer's money that Rao is holding. It is a liability, never income, and never an
  advance against rent.

A second rule makes cancels safe: **every number on a rental (qty out, billed so far, deposit held,
status) is recomputed from submitted ERPNext documents. Nothing is incremented.** Cancel any
document and the rental is right again on the next read.

### The model

```
Customer (ERPNext) ── custom Check: rental_account_customer (contractor: no deposit, billed monthly)
   │
   ▼
Rental Order (new, submittable)   = the booking and the contract
   ├─ Rental Order Item (child)    item or scaffold set, qty, daily + weekly rate frozen at submit
   │      rates come from Item Price in two price lists, "Rental Daily" and "Rental Weekly"
   │      a set is an ERPNext Product Bundle (frames + braces + planks)
   │
   ├─► Stock Entry (ERPNext), Material Transfer Yard → On Rent       goes out
   │      custom: rental_order, rental_movement = Issue, row.rental_order_item
   ├─► Rental Extension (new, submittable)                          customer called to extend
   ├─► Rental Return (new, submittable)                             counter check-in, piece by piece
   │      └─ makes Stock Entry On Rent → Yard / Repair (Return) and Material Issue (Lost)
   ├─► Sales Invoice (ERPNext)                                      rent, damage and loss charges
   │      custom: rental_order, rental_billed_upto, row.rental_order_item, row.rental_return
   └─► Journal Entry (ERPNext)                                      deposit taken, deposit settled
          custom: rental_order

Rental Settings (new, single): warehouses, deposit and loss accounts, the two service items, price lists
```

Why each new DocType exists:

- **Rental Order.** It is the promise (who, what, from when to when, at what rate, what deposit), and
  it is what blocks double booking. Sales Order is a promise to *sell and deliver*: its delivery and
  billing logic assumes the goods leave Rao for good.
- **Rental Extension.** "Customer called to extend and nobody wrote it down" becomes a record: who, when,
  the new date, and an availability check for the extra days. It's its own submittable document, so the
  order is never edited after submit, and undoing an extension is a cancel.
- **Rental Return.** The fix for "sets come back with pieces missing and we find out weeks later". At the
  counter, staff count each piece against what went out: good, damaged, lost. Whatever is not counted
  stays visibly missing on the order. A Stock Entry cannot hold "expected 18, got 16", and one Stock
  Entry cannot both transfer and write off.

What I made a field rather than a DocType: account customer (a Check on Customer), rates (ERPNext Item
Price, which gives customer-specific prices and valid-from dates for free), the scaffold set (Product
Bundle), and everything computed (qty out, billed, deposit held, status).

### Lifecycle

```
Draft ─submit→ Booked ─issue→ Out ─some back→ Partly Returned ─all back→ Returned ─billed + deposit settled→ Closed
```

| Step | Document | Stock | Money |
|---|---|---|---|
| Book | Rental Order | – | – |
| Deposit (walk-in) | Journal Entry | – | Dr Cash / Cr Customer Security Deposits |
| Out | Stock Entry, Material Transfer | Yard → On Rent | – (same stock account both sides) |
| Extend | Rental Extension | – | – |
| Back | Rental Return → Stock Entry | On Rent → Yard or Repair | – |
| Lost | Rental Return → Stock Entry, Material Issue | leaves On Rent | Dr Rental Fleet Loss / Cr Stock |
| Bill (monthly or final) | Sales Invoice | – | Dr Debtors / Cr Rental Income |
| Damage / loss charge | Sales Invoice | – | Dr Debtors / Cr Damage Recovery |
| Deposit settled | Journal Entry | – | Dr Deposits / Cr Debtors (against open invoices) / Cr Cash (refund) |

### The money

| Event | Document | Accounts |
|---|---|---|
| Rent | Sales Invoice, service item `Rental Charges` | Dr Debtors, Cr Rental Income |
| Monthly bill | the same, one per order per month, cumulative (below) | the same |
| Deposit taken | Journal Entry linked to the order | Dr Cash, Cr Customer Security Deposits (current liability) |
| Deposit returned | Journal Entry | Dr Customer Security Deposits, Cr Cash |
| Damage charge | Sales Invoice, service item `Damage and Loss Charges` | Dr Debtors, Cr Damage Recovery |
| Damage taken from deposit | the settlement Journal Entry | Dr Customer Security Deposits, Cr Debtors with reference to the invoice |

The deposit. If it were income, Rao would show revenue (and owe tax) on money it gives back. If it were
an unallocated Payment Entry (a customer advance), ERPNext would offer it against the next rent invoice;
once applied, there is nothing left to refund damage from. It would also hide inside Debtors. As a
liability with its own account, the balance of that account *is* "the deposit cash we are holding", and
it can be checked against the deposits held per order. A refundable deposit is not a supply for GST; the
damage invoice is, and it carries tax through the normal tax template.

### Rent

- Days out: `max(1, back_date − out_date)`. A same-day return is 1 day.
- Price for one unit: `(days // 7) × weekly + min((days % 7) × daily, weekly)`. A full week is the weekly
  rate. The cap is my call: 6 days never costs more than 7.
- Billing is **cumulative**: this invoice = price of everything up to the bill date − everything already
  billed on submitted invoices. Monthly bills therefore always sum to the one-shot price. Cancelling a bill
  and billing again gives the same amount. A backdated return that makes the total smaller gives a credit note.
- Partial returns close the oldest units first.
- A scaffold set counts as out while its most-outstanding piece is out, as a fraction:
  2 of 18 planks missing = 0.11 of a set still earning rent until they come back or are charged as lost.

### Double booking

A submitted order books a *quantity of a model* over `[start, end)`; the serial is picked at issue
(like a hotel books a room type). At submit and at extension, for every stock item (sets expanded to
pieces), peak overlapping bookings + this order must fit the fleet (Yard + On Rent). An order still out
past its due date holds its stock with no end date until it is returned or extended (changed during the
build, see part 2). Two staff submitting at the same moment: lock the Item rows (`SELECT … FOR UPDATE`,
sorted) and read bookings with a locking read, so the second waits for the first and then sees it. The
check runs in `before_submit`, before Frappe writes `docstatus = 1`.

### Reuse

Taken from ERPNext as is: Stock Entry (valuation, serial checks, negative-stock block, reposting on
backdate, GL), Sales Invoice (tax, receivables, credit notes), Journal Entry, Item Price, Product Bundle,
Serial No, Customer, and Frappe's rule that a document cannot be cancelled while submitted documents
link to it. Built: the three DocTypes and the settings, the price function, the availability check, the
billing calculator, a monthly job that makes *draft* invoices, and a reconciliation report.

### The two hardest decisions

**1. How a rented tool shows up in the books.**
- Stock item moved by Material Transfer to an `On Rent` warehouse. *Chosen.* Cost: ERPNext depreciates
  Assets, not stock, so fleet depreciation needs a periodic Journal Entry.
- Fixed Asset + Asset Movement. Right depreciation, but no stock ledger, no quantities (a plank is an
  asset?), and no serial checks. The yard and the books drift apart, which is today's complaint.
- Delivery Note + Sales Return. Posts cost of goods sold as if the tool were sold. Wrong for the whole rental.
- A status field only. Exactly what they have now.

**2. The deposit.**
- Liability account, Journal Entry. *Chosen.* Cost: no Payment Entry receipt print, and per-customer
  tracking is through the order link, not the party ledger.
- Payment Entry, unallocated (customer advance). Gets used as rent; hides in Debtors.
- Payment Entry with "advances in a separate account". Closer, but still an advance by design.
- Income, refund as expense. Wrong P&L and tax.

### Scope

Build: booking with double-booking protection, deposit in, issue, extend, return with piece count
(good / damaged / lost / still missing), monthly and final billing, damage and loss charges, deposit
settlement, a reconciliation report, and correct stock and books after every cancel.

Leave out: fleet depreciation, the repair process after `Repair`, delivery and transport, GST beyond the
tax template, hourly rates, several yards or companies, "written off as lost and then found", a portal
and reminders. The rule: build what makes the stock and the money right; leave what only makes it nicer.

## Part 2: after the build

### What changed from the first design

- **Overdue rentals.** The first design said an overdue rental "ends no earlier than today". The test for
  it failed: a booking starting *tomorrow* went through, because the overdue generator's hold ran out at
  midnight. Nobody knows when an overdue tool comes back, so it now blocks its stock with no end date
  until it is returned or extended.
- **Where the availability check runs.** It moved from `on_submit` to `before_submit`. Frappe writes
  `docstatus = 1` before `on_submit`, so a refused booking briefly existed as submitted. In a web request
  that rolls back, but in tests and scripts it counted as a booking.
- **A lock per rental, not only per item.** Issue, return, billing, deposit and settlement now lock the
  Rental Order row first. Two staff billing the same order at once could otherwise both pass the
  "no open draft" check and bill the same days twice. The idea came from reviewing my own code, not from a test.
- **Backdated returns.** A return dated before an existing return used to be checked only against what was
  out on its date, so it could count the same planks twice. It now must fit both what was out on its date
  and what is out now.
- **Set pieces are frozen on the order line.** The design froze rates at submit; it should have frozen the
  set's pieces as well. Otherwise, editing the Product Bundle mid-rental would change how much of a set
  counts as out, and so the rent.
- **A refunded no-show is Closed.** The lifecycle had no exit for a customer who paid a deposit and never
  came. Its order cannot be cancelled (the deposit Journal Entries link to it), so settling a deposit
  with nothing issued now closes it and frees the stock.
- **On Rent is guarded.** The reconciliation report would *detect* a plain Stock Entry into or out of
  On Rent. Now such an entry is refused. A second check on Stock Ledger Entry (read only) refuses it
  from any other ERPNext document too: Stock Reconciliation, Delivery Note, Purchase Receipt.
- **Lost, then found.** This was in the scope cut. It came back because it was the one way the yard
  and the books could still disagree. A Rental Return row can count a written-off piece as found: a
  Material Receipt into the Yard at the value the Lost entry took off, against Rental Fleet Loss, so
  both accounts return exactly to where they were. A negative charge on that row refunds the loss
  charge through a credit note. A write-off cannot be cancelled once a later return has found its pieces.
- **Partly returned rentals release stock.** A rental with stock out now holds what it booked, less
  what came back or was written off. It used to hold the whole booking until it closed.

### Where the app can still put wrong numbers in the books

- **A found piece nobody records.** If a lost piece turns up and staff put it on the shelf without a
  Rental Return, the yard has it and the books do not. The app can only make recording it easy.
- **Yard and Repair are not guarded.** Only On Rent is. A Stock Reconciliation in the Yard can still
  "fix" a count without saying which rental it belongs to.
- **Damage and loss charges are typed by staff.** Nothing checks them against the piece's value.
- **Tax.** Rent invoices take whatever tax template the company defaults to; the app sets no GST rules.
- **Depreciation.** The fleet stays on the books at purchase value. Damaged stock in Repair is at full
  value until someone writes it down.
- **A credit note lands on the bill date it corrects.** If that period is closed, ERPNext refuses it and
  someone has to post it in the open period by hand.
- **Missing pieces never resolved** keep earning a fraction of a set's rent and keep blocking the fleet.
  This is deliberate, but it is only right if someone eventually marks them returned or lost.
- **Hand-edited invoices.** If someone changes the amount on a drafted invoice before submitting, the next
  bill corrects it (cumulative billing). But a deposit can be settled against the wrong total before that
  correction happens, unless "Bill" is run again first. `settle_deposit` does refuse while anything is unbilled.

### What surprised me

- ERPNext v16 no longer completes the setup wizard for other apps' tests (there is no ERPNext
  `before_tests` any more), and `before_tests` hooks only run for the app being tested. On a fresh site,
  `bench run-tests --app rao_rental` would find no company at all. The app's own `before_tests` runs the
  wizard (`rao_rental/setup.py`).
- Serial numbers ship **switched off** in v16 Stock Settings. Creating a serialized item fails until
  `enable_serial_and_batch_no_for_item` is set.
- `Item Price.valid_from` defaults to today, so a price created today is invisible to a rental that
  started last week.
- Frappe enforces the type hints of `@frappe.whitelist()` functions even on calls from Python. The monthly
  job passed a `date` to a parameter hinted `str` and failed, quietly, inside its try/except. Only the
  error log showed why.
- Frappe's test helper `secondary_connection()` opens the new connection before remembering the current
  one, so on first use it hands back the *new* one as "primary". My first two-connection test ran both
  "users" on one session and passed for the wrong reason. Removing `for update` from the booking query
  did not make it fail, which is how I found out. Every step in that test now names its connection,
  and with `for update` removed it fails as it should.
- The browser form checks UOM fields that the server would have filled in, so a Stock Entry built by
  `make_issue` saved fine in tests and failed in the desk. Clicking through the flow found it; the tests could not.

### Where an AI tool was wrong about Frappe

The AI wrote `frappe.db.get_value("Sales Invoice", filters, "max(rental_billed_upto)")`, a pattern that is
all over older Frappe code and forum answers. v16 refuses it: *"SQL functions are not allowed as strings
in SELECT"*. Its next guess, `{"MAX": "rental_billed_upto"}`, came from the error message itself, but
`get_value` does not accept that form either (*"Fields must be a string, list, tuple, pypika Field, or
pypika Function"*). The billing tests caught both. Reading the error and the call site showed that the
simplest correct thing was one plain parameterised SQL query, which is what `refresh_state` uses now.

The AI also assumed ERPNext would set up a company before our tests, as older versions did. Reading
`frappe/testing/environment.py` (hooks run per app) and `erpnext/hooks.py` (no `before_tests`) showed
it does not.
