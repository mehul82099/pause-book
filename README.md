# pause-book

Offline subscription pause ledger for small businesses that bill monthly.
Track customers on monthly plans (tiffin, gym, milk, newspaper, coaching),
record the days they pause, and produce prorated bills that only charge for
unpaused days. The answer to "Ravi was out of town for 8 days in November, so
what is his tiffin bill actually" without a spreadsheet argument.

Zero dependencies. Python 3.9+. Single file. Data lives in one JSON store
written with atomic replace.

## Why this exists

Razorpay's [Fix My Itch](https://razorpay.com/m/fix-my-itch/) list includes
the problem "Why isn't subscription pause logic built into auto-debit
infrastructure?" (Payment Issues, itch score 76.2, entry re-verified live on
the itch page on 2026-11-30). The list is AI-curated from crowdsourced
problems; inclusion is not proof of market demand. This tool does not change
auto-debit infrastructure - it gives the small business on the other side a
clean record of who paused when and what to bill, so the amount they
collect matches the days they served.

## Landscape (checked 2026-11-30)

A web search on 2026-11-30 for subscription pause and proration software
surfaced platform billing products: Stripe (pause/resume APIs, prorations),
Zoho Billing, Recurly-style suites, and newer billing platforms. Pause logic
inside payment infrastructure is covered by paid platforms aimed at online
businesses; this repo makes no uniqueness claim. It differs only in scope:
free, offline, single file, no payment gateway, no auto-debit - a ledger for
businesses that collect by UPI or cash and just need the number to be right.

## Install

```sh
curl -O https://raw.githubusercontent.com/mehul82099/pause-book/main/pause_book.py
python3 pause_book.py --help
```

No pip install, no dependencies. Python 3.9 or newer.

## Usage

The demo below was run verbatim. Add subscribers, record pauses (inclusive
dates), then bill:

```console
$ python3 pause_book.py --db demo.json add "Ravi Tiffin" --rate 3000.00 --since 2026-10-01
added subscriber S1 'Ravi Tiffin' (3000.00/month since 2026-10-01)
$ python3 pause_book.py --db demo.json add "Meena Gym" --rate 1500.00 --since 2026-11-01
added subscriber S2 'Meena Gym' (1500.00/month since 2026-11-01)
$ python3 pause_book.py --db demo.json pause "Ravi Tiffin" --from 2026-11-10 --to 2026-11-14
added pause P1 for S1 'Ravi Tiffin': 2026-11-10 to 2026-11-14 (5 day(s))
$ python3 pause_book.py --db demo.json pause "Ravi Tiffin" --from 2026-11-28 --to 2026-12-02
added pause P2 for S1 'Ravi Tiffin': 2026-11-28 to 2026-12-02 (5 day(s))
```

Who is paused right now, and the prorated bills:

```console
$ python3 pause_book.py --db demo.json status --as-of 2026-11-12
S1 'Ravi Tiffin': 3000.00/month since 2026-10-01, 2 pause(s), PAUSED (P1 2026-11-10 to 2026-11-14) on 2026-11-12
S2 'Meena Gym': 1500.00/month since 2026-11-01, 0 pause(s), active on 2026-11-12
$ python3 pause_book.py --db demo.json bill "Ravi Tiffin" --month 2026-11
S1 'Ravi Tiffin' bill for 2026-11: 22 billable day(s) of 30 (8 paused), 2200.00 of 3000.00
$ python3 pause_book.py --db demo.json report --month 2026-11
pause-book report for 2026-11
S1 'Ravi Tiffin': 22/30 billable day(s) (8 paused): 2200.00
S2 'Meena Gym': 30/30 billable day(s) (0 paused): 1500.00
total billed to 2 subscriber(s): 3700.00
```

Export the ledger for a spreadsheet:

```console
$ python3 pause_book.py --db demo.json export ledger.csv
wrote ledger.csv
```

A pause entered by mistake goes away with `cancel-pause P1`.

## How billing works

Bill for a month = rate x billable days / days in that month, rounded to
paise (0.01, ROUND_HALF_UP). Billable days are the days of the month on or
after the subscription start that no pause covers. Pause dates are inclusive
on both ends, overlapping pauses for the same subscriber are rejected, and a
pause spanning two months counts only its overlap with each month. `status`
and `report --as-of` take explicit dates, so the same data always gives the
same output on the same date.

## Limits

- A ledger, not a payment tool: it does not pause, start or stop any
  auto-debit, UPI mandate or card charge. You collect the right amount
  yourself.
- One flat monthly rate per subscriber; no weekly plans, per-meal pricing,
  discounts or taxes.
- Proration is strictly by calendar day; no half-day pauses.
- Not accounting, tax or GST advice.
- Durability is limited to the tested behavior: the JSON store is written by
  atomic replace, so a failed write does not truncate the previous store.
  Keep your own backups; nothing else is guaranteed.

## Tests

```sh
python3 -m unittest -v
```

32 tests cover add/pause validation, inclusive single-day pauses, overlap
rejection and adjacency, cancel-pause, proration including mid-month starts,
month-spanning pauses, fully paused months, ROUND_HALF_UP paise rounding,
deterministic --as-of/--month handling (no local-clock dependence), report
totals, CSV export, persistence, corrupt and wrong-version stores, and
atomic-write behavior. CI runs the same suite on Ubuntu and Windows with
Python 3.9 and 3.13.

## License

MIT. Copyright (c) 2026 Mehul Jhabak. See [LICENSE](LICENSE).
