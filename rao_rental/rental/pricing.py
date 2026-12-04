"""Rent arithmetic. Pure functions: no database, so every rule here is unit tested on its own.

Rules (the brief is vague on these; the calls are written down in DESIGN.md):
- Days out = back date - out date, at least 1. Out Monday, back Tuesday = 1 day. Same day = 1 day.
- A full week is charged at the weekly rate. The days left over are charged daily, but never more
  than one more week, so keeping a tool 6 days never costs more than keeping it 7.
- Units returned are taken from the oldest units out first (FIFO).
"""

from collections import deque
from datetime import date, timedelta
from itertools import groupby

EPSILON = 1e-9


def chargeable_days(out_date: date, back_date: date) -> int:
	return max(1, (back_date - out_date).days)


def unit_price(days: int, daily: float, weekly: float) -> float:
	"""Rent for one unit kept `days` days."""
	weekly = weekly or daily * 7  # no weekly price means no weekly discount
	weeks, rest = divmod(days, 7)
	return weeks * weekly + min(rest * daily, weekly)


def rent_upto(events: list[tuple[date, float]], upto: date, daily: float, weekly: float) -> float:
	"""Total rent earned by one order line from its first day up to and including `upto`.

	`events` are (date, change in units out), in date order: +2 when two drills go out, -1 when
	one comes back. Each unit is priced on its own days, because the weekly rate is not linear:
	two drills out for a week each cost 2 weekly rates, not one 14-day rate.

	This is *cumulative*: the bill for a period is rent_upto(period end) minus what was billed
	before. That is why monthly bills always add up to the price of the whole rental.
	"""
	lots: deque[list] = deque()  # [units, out_date], oldest first
	total = 0.0
	for when, change in sorted(events, key=lambda e: (e[0], e[1] < 0)):  # same day: out before back
		if when > upto:
			break
		if change > 0:
			lots.append([change, when])
			continue
		to_close = -change
		while to_close > EPSILON and lots:
			lot = lots[0]
			taken = min(lot[0], to_close)
			total += taken * unit_price(chargeable_days(lot[1], when), daily, weekly)
			lot[0] -= taken
			to_close -= taken
			if lot[0] <= EPSILON:
				lots.popleft()

	# Still out at the end of `upto`: price them as if they came back the next morning.
	next_morning = upto + timedelta(days=1)
	for units, out_date in lots:
		total += units * unit_price(chargeable_days(out_date, next_morning), daily, weekly)
	return round(total, 2)


def set_events(movements: list[tuple[date, str, float]], pieces_per_set: dict[str, float]):
	"""Turn piece movements of a scaffold set line into changes in *sets* out.

	`movements` are (date, item_code, +qty out / -qty back) in date order. A set is out as long
	as its most-outstanding piece is out: 3 sets out, everything back except 2 of 54 planks
	(18 per set) means 2/18 = 0.11 of a set is still out and still earning rent.
	"""
	outstanding = dict.fromkeys(pieces_per_set, 0.0)
	sets_out = 0.0
	events = []
	for when, day_moves in groupby(movements, key=lambda m: m[0]):
		for _when, item_code, qty in day_moves:
			outstanding[item_code] += qty
		now_out = max(outstanding[item] / per_set for item, per_set in pieces_per_set.items())
		if abs(now_out - sets_out) > EPSILON:
			events.append((when, now_out - sets_out))
			sets_out = now_out
	return events
