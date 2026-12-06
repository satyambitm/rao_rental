# Rao Rental

> Drafted with Claude Code (the session is in [LLM_SESSION.md](LLM_SESSION.md); a readable summary is in [SESSION_SUMMARY.md](SESSION_SUMMARY.md)).

Rental of power tools, generators and scaffolding for Rao Tool Hire, on ERPNext v16.
The design, and why it is shaped this way, is in [DESIGN.md](DESIGN.md).

## Setup

You need a Frappe/ERPNext **version-16** bench (Python 3.14, Node 24, MariaDB 11.8, Redis).

```bash
cd frappe-bench
bench get-app <url-or-path-of-this-repo>
bench new-site rental.localhost --install-app erpnext --install-app rao_rental
```

Complete the ERPNext setup wizard (or use a site that has a company already). Then create the
warehouses, accounts, service items and price lists the app needs, and fill in Rental Settings:

```bash
bench --site rental.localhost execute rao_rental.setup.setup_defaults --kwargs "{'company': 'Rao Tool Hire'}"
```

This creates:

| What | Name |
|---|---|
| Warehouses | `Yard`, `On Rent`, `Repair` |
| Liability account | `Customer Security Deposits` (deposits held) |
| Expense account | `Rental Fleet Loss` (pieces written off as lost) |
| Income accounts | `Rental Income`, `Damage Recovery` |
| Service items | `RENTAL-CHARGES`, `RENTAL-DAMAGE` |
| Price lists | `Rental Daily`, `Rental Weekly` |

It also switches on serial numbers in Stock Settings, which ERPNext v16 ships switched off.

Then, for each rentable item, add an Item Price in `Rental Daily` (required) and `Rental Weekly`
(optional; without it there is no weekly discount). A scaffold set is a Product Bundle of its pieces.
Mark contractors with an account with **Rental Account Customer** on the Customer.

## Using it

On a submitted **Rental Order**, the buttons follow the rental:

1. **Money → Receive Deposit** (walk-ins only; stock cannot go out without it).
2. **Issue Stock**: a Material Transfer from Yard to On Rent, with serials pre-filled from the yard.
3. **Extend**: a Rental Extension, when the customer calls.
4. **Receive Back**: a Rental Return. Count each piece as back good, back damaged, or lost; anything not
   counted stays out as missing. Pieces written off earlier are listed too: count one as **found** to put
   it back in the Yard and reverse the write-off (a negative charge refunds the loss charge).
5. **Money → Bill**: a draft Sales Invoice up to a date (and a credit note if something was over-billed).
   Account customers also get drafts from a monthly job on the 1st.
6. **Money → Settle Deposit**: pays the rental's open bills from the deposit and refunds the rest.

**Reconciliation** opens the Rental Reconciliation report. All its differences should be 0.

## Tests

```bash
bench --site <site> set-config allow_tests true
bench --site <site> run-tests --app rao_rental
```

They pass on a fresh site with only ERPNext and this app installed: the app's `before_tests` hook
completes the setup wizard and runs `setup_defaults`. The test fleet (2 generators, 3 drills, and
4 scaffold sets' worth of frames, braces and planks) is created once and committed. Each test rolls
back to it.

| File | What it checks |
|---|---|
| `tests/test_pricing.py` | Rent arithmetic, no database: weekly rate, FIFO, a set with missing pieces |
| `tests/test_booking.py` | Rates from price lists, deposits required, no double booking |
| `tests/test_issue.py` | Yard → On Rent, the books unchanged, cancel rules |
| `tests/test_return.py` | Counting back good / damaged / lost / missing, cancel rules |
| `tests/test_billing.py` | Monthly bills add up, cancel and re-bill, credit notes, charges, the monthly job |
| `tests/test_deposit.py` | Deposit as a liability, settlement, cancelling it, no-shows |
| `tests/test_extension.py` | Extensions, and overdue rentals blocking the fleet |
| `tests/test_found.py` | A lost piece found later: the write-off reversed, the charge refunded |
| `tests/test_concurrency.py` | Two real database connections: a booking waits for the other, and a stale snapshot cannot double-book |
| `tests/test_books_agree.py` | A whole rental, every cancel included: the yard and the books agree after each step |

CI (`.github/workflows/ci.yml`) runs ruff and the whole suite on a fresh ERPNext v16 site on every push.

Lint and format with ruff (config in `pyproject.toml`):

```bash
ruff check . && ruff format --check .
```

## Where things are

| Path | What |
|---|---|
| `rao_rental/rental/pricing.py` | Rent arithmetic (pure functions) |
| `rao_rental/rental/ledger.py` | What happened to an order, read from submitted Stock Entries |
| `rao_rental/rental/availability.py` | The double-booking check |
| `rao_rental/rental/stock_entry.py` | Hooks on ERPNext's Stock Entry |
| `rao_rental/rental/billing.py` | Invoices, credit notes, the monthly job |
| `rao_rental/rental/deposit.py` | Deposit in, deposit settled |
| `rao_rental/rental/reconcile.py` | The yard-vs-books checks behind the report |
| `rao_rental/rao_rental/doctype/` | Rental Order, Rental Return, Rental Extension, Rental Settings |
| `rao_rental/setup.py` | Custom fields on ERPNext doctypes, defaults, test bootstrap |

## License

MIT
