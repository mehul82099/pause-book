#!/usr/bin/env python3
"""pause-book: offline subscription pause ledger for small businesses.

Track customers on monthly plans (tiffin, gym, milk, newspaper), record the
days they pause, and produce prorated bills that only charge for unpaused
days.

Zero-dependency. Python 3.9+. Single JSON store written with atomic replace.

Data model
----------
subscriber: id, name (unique), rate (monthly, rupees), since (start date)
pause:      id, subscriber id, start, end (inclusive)

Bill for a month = rate * billable_days / days_in_month, where billable days
are the days of the month on or after the subscription start that are not
covered by any pause. Amounts are rounded to paise (0.01, ROUND_HALF_UP).
"""

import argparse
import calendar
import csv
import datetime
import json
import os
import sys
import tempfile
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

DB_VERSION = 1


class PauseError(Exception):
    """User-facing error: printed with exit code 2."""


def parse_money(value, field):
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError):
        raise PauseError("invalid %s amount %r" % (field, value))
    return amount.quantize(Decimal("0.01"))


def parse_date(value, field):
    try:
        return datetime.date.fromisoformat(str(value).strip())
    except (ValueError, AttributeError):
        raise PauseError("invalid %s date %r (want YYYY-MM-DD)" % (field, value))


def parse_month(value):
    try:
        year, month = str(value).strip().split("-")
        return datetime.date(int(year), int(month), 1)
    except (ValueError, AttributeError):
        raise PauseError("invalid month %r (want YYYY-MM)" % value)


def month_bounds(month_start):
    days = calendar.monthrange(month_start.year, month_start.month)[1]
    return month_start, month_start + datetime.timedelta(days=days - 1), days


def today_iso():
    return datetime.date.today().isoformat()


def empty_db():
    return {"version": DB_VERSION, "subscribers": [], "pauses": [],
            "counters": {"subscriber": 0, "pause": 0}}


def load_db(path):
    if not os.path.exists(path):
        return empty_db()
    with open(path, "r", encoding="utf-8") as handle:
        try:
            data = json.load(handle)
        except json.JSONDecodeError as exc:
            raise PauseError("store %s is not valid JSON: %s" % (path, exc))
    if data.get("version") != DB_VERSION:
        raise PauseError("store %s has unsupported version %r" % (path, data.get("version")))
    return data


def save_db(path, data):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(prefix=".pause-book-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def find_subscriber(data, name_or_id):
    for sub in data["subscribers"]:
        if sub["id"] == name_or_id or sub["name"] == name_or_id:
            return sub
    raise PauseError("unknown subscriber %r" % name_or_id)


def subscriber_pauses(data, sub_id):
    rows = [p for p in data["pauses"] if p["subscriber_id"] == sub_id]
    rows.sort(key=lambda p: (p["start"], int(p["id"][1:])))
    return rows


def paused_days_in_range(pauses, range_start, range_end):
    """Count distinct paused days inside [range_start, range_end]."""
    days = set()
    for pause in pauses:
        start = max(datetime.date.fromisoformat(pause["start"]), range_start)
        end = min(datetime.date.fromisoformat(pause["end"]), range_end)
        while start <= end:
            days.add(start)
            start += datetime.timedelta(days=1)
    return len(days)


def bill_line(data, sub, month_value):
    month_start, month_end, days_in_month = month_bounds(parse_month(month_value))
    since = datetime.date.fromisoformat(sub["since"])
    period_start = max(month_start, since)
    if period_start > month_end:
        raise PauseError("%r was not subscribed in %s (since %s)"
                         % (sub["name"], month_value, sub["since"]))
    active_days = (month_end - period_start).days + 1
    pauses = subscriber_pauses(data, sub["id"])
    paused = paused_days_in_range(pauses, period_start, month_end)
    billable = active_days - paused
    rate = Decimal(sub["rate"])
    amount = (rate * billable / days_in_month).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {
        "billable": billable,
        "paused": paused,
        "active": active_days,
        "days_in_month": days_in_month,
        "rate": rate,
        "amount": amount,
    }


def cmd_add(args):
    data = load_db(args.db)
    rate = parse_money(args.rate, "rate")
    if rate <= 0:
        raise PauseError("rate must be positive")
    since = parse_date(args.since, "start")
    name = args.name.strip()
    if not name:
        raise PauseError("subscriber name is empty")
    if any(s["name"] == name for s in data["subscribers"]):
        raise PauseError("a subscriber named %r already exists" % name)
    data["counters"]["subscriber"] += 1
    sub_id = "S%d" % data["counters"]["subscriber"]
    data["subscribers"].append({
        "id": sub_id, "name": name, "rate": str(rate),
        "since": since.isoformat(),
    })
    save_db(args.db, data)
    print("added subscriber %s %r (%.2f/month since %s)"
          % (sub_id, name, rate, since.isoformat()))


def cmd_pause(args):
    data = load_db(args.db)
    sub = find_subscriber(data, args.subscriber)
    start = parse_date(args.start, "pause start")
    end = parse_date(args.end, "pause end")
    if start > end:
        raise PauseError("pause start %s is after pause end %s"
                         % (start.isoformat(), end.isoformat()))
    for pause in subscriber_pauses(data, sub["id"]):
        p_start = datetime.date.fromisoformat(pause["start"])
        p_end = datetime.date.fromisoformat(pause["end"])
        if start <= p_end and end >= p_start:
            raise PauseError(
                "overlaps existing pause %s (%s to %s)"
                % (pause["id"], pause["start"], pause["end"]))
    data["counters"]["pause"] += 1
    pause_id = "P%d" % data["counters"]["pause"]
    data["pauses"].append({
        "id": pause_id, "subscriber_id": sub["id"],
        "start": start.isoformat(), "end": end.isoformat(),
    })
    save_db(args.db, data)
    days = (end - start).days + 1
    print("added pause %s for %s %r: %s to %s (%d day(s))"
          % (pause_id, sub["id"], sub["name"], start.isoformat(),
             end.isoformat(), days))


def cmd_cancel_pause(args):
    data = load_db(args.db)
    before = len(data["pauses"])
    data["pauses"] = [p for p in data["pauses"] if p["id"] != args.pause_id]
    if len(data["pauses"]) == before:
        raise PauseError("unknown pause id %s" % args.pause_id)
    save_db(args.db, data)
    print("removed pause %s" % args.pause_id)


def cmd_status(args):
    data = load_db(args.db)
    as_of = parse_date(args.as_of, "as-of") if args.as_of else \
        datetime.date.fromisoformat(today_iso())
    if not data["subscribers"]:
        print("no subscribers yet")
        return
    for sub in data["subscribers"]:
        pauses = subscriber_pauses(data, sub["id"])
        active = [p for p in pauses
                  if datetime.date.fromisoformat(p["start"]) <= as_of
                  <= datetime.date.fromisoformat(p["end"])]
        state = ("PAUSED (%s %s to %s)" % (active[0]["id"], active[0]["start"],
                                           active[0]["end"])) if active else "active"
        print("%s %r: %.2f/month since %s, %d pause(s), %s on %s"
              % (sub["id"], sub["name"], Decimal(sub["rate"]), sub["since"],
                 len(pauses), state, as_of.isoformat()))


def cmd_bill(args):
    data = load_db(args.db)
    sub = find_subscriber(data, args.subscriber)
    line = bill_line(data, sub, args.month)
    print("%s %r bill for %s: %d billable day(s) of %d (%d paused), %.2f of %.2f"
          % (sub["id"], sub["name"], args.month, line["billable"],
             line["days_in_month"], line["paused"], line["amount"], line["rate"]))


def cmd_report(args):
    data = load_db(args.db)
    month_start, month_end, _ = month_bounds(parse_month(args.month))
    print("pause-book report for %s" % args.month)
    total = Decimal("0")
    billed = 0
    for sub in sorted(data["subscribers"], key=lambda s: int(s["id"][1:])):
        since = datetime.date.fromisoformat(sub["since"])
        if since > month_end:
            print("%s %r: not subscribed in %s (since %s)"
                  % (sub["id"], sub["name"], args.month, sub["since"]))
            continue
        line = bill_line(data, sub, args.month)
        total += line["amount"]
        billed += 1
        print("%s %r: %d/%d billable day(s) (%d paused): %.2f"
              % (sub["id"], sub["name"], line["billable"],
                 line["days_in_month"], line["paused"], line["amount"]))
    print("total billed to %d subscriber(s): %.2f" % (billed, total))


def cmd_export(args):
    data = load_db(args.db)
    with open(args.out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["subscriber_id", "name", "rate", "since",
                         "pause_id", "pause_start", "pause_end"])
        for sub in sorted(data["subscribers"], key=lambda s: int(s["id"][1:])):
            pauses = subscriber_pauses(data, sub["id"])
            if not pauses:
                writer.writerow([sub["id"], sub["name"], sub["rate"],
                                 sub["since"], "", "", ""])
            for pause in pauses:
                writer.writerow([sub["id"], sub["name"], sub["rate"],
                                 sub["since"], pause["id"], pause["start"],
                                 pause["end"]])
    print("wrote %s" % args.out)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="pause-book",
        description="Offline subscription pause ledger with prorated billing "
                    "(zero-dependency).")
    parser.add_argument("--db", default="pause-book.json",
                        help="path to the JSON store (default: pause-book.json)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("add", help="add a subscriber on a monthly plan")
    p.add_argument("name", help="unique subscriber name")
    p.add_argument("--rate", required=True, help="monthly rate in rupees")
    p.add_argument("--since", required=True, help="subscription start YYYY-MM-DD")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("pause", help="record a pause (inclusive dates)")
    p.add_argument("subscriber", help="subscriber id or name")
    p.add_argument("--from", dest="start", required=True, help="first paused day YYYY-MM-DD")
    p.add_argument("--to", dest="end", required=True, help="last paused day YYYY-MM-DD")
    p.set_defaults(func=cmd_pause)

    p = sub.add_parser("cancel-pause", help="remove a pause by id")
    p.add_argument("pause_id")
    p.set_defaults(func=cmd_cancel_pause)

    p = sub.add_parser("status", help="subscribers and their pause state")
    p.add_argument("--as-of", dest="as_of",
                   help="reference date YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("bill", help="prorated bill for one subscriber and month")
    p.add_argument("subscriber", help="subscriber id or name")
    p.add_argument("--month", required=True, help="YYYY-MM")
    p.set_defaults(func=cmd_bill)

    p = sub.add_parser("report", help="bills for every subscriber for a month")
    p.add_argument("--month", required=True, help="YYYY-MM")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("export", help="write subscribers and pauses to a CSV")
    p.add_argument("out", help="output CSV path")
    p.set_defaults(func=cmd_export)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except PauseError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
