import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
CLI = os.path.join(REPO_ROOT, "pause_book.py")


def run_cli(db, *args):
    cmd = [sys.executable, CLI, "--db", db] + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, cwd=REPO_ROOT)


class PauseBookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "store.json")

    def tearDown(self):
        self.tmp.cleanup()

    def load_db(self):
        with open(self.db, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def add(self, name="Ravi Tiffin", rate="3000.00", since="2026-10-01"):
        result = run_cli(self.db, "add", name, "--rate", rate, "--since", since)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def pause(self, sub, start, end, expect=0):
        result = run_cli(self.db, "pause", sub, "--from", start, "--to", end)
        self.assertEqual(result.returncode, expect, result.stderr or result.stdout)
        return result

    def test_add(self):
        result = self.add()
        self.assertIn("added subscriber S1", result.stdout)
        sub = self.load_db()["subscribers"][0]
        self.assertEqual(sub["rate"], "3000.00")
        self.assertEqual(sub["since"], "2026-10-01")

    def test_add_duplicate_name(self):
        self.add()
        result = run_cli(self.db, "add", "Ravi Tiffin", "--rate", "100", "--since", "2026-10-01")
        self.assertEqual(result.returncode, 2)
        self.assertIn("already exists", result.stderr)

    def test_add_bad_rate(self):
        result = run_cli(self.db, "add", "X", "--rate", "abc", "--since", "2026-10-01")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid", result.stderr)

    def test_add_nonpositive_rate(self):
        result = run_cli(self.db, "add", "X", "--rate", "0", "--since", "2026-10-01")
        self.assertEqual(result.returncode, 2)
        self.assertIn("positive", result.stderr)

    def test_add_bad_since(self):
        result = run_cli(self.db, "add", "X", "--rate", "100", "--since", "01-10-2026")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid", result.stderr)

    def test_pause_recorded(self):
        self.add()
        result = self.pause("S1", "2026-11-10", "2026-11-14")
        self.assertIn("added pause P1", result.stdout)
        self.assertIn("5 day(s)", result.stdout)

    def test_pause_inclusive_single_day(self):
        self.add()
        result = self.pause("S1", "2026-11-10", "2026-11-10")
        self.assertIn("1 day(s)", result.stdout)

    def test_pause_start_after_end(self):
        self.add()
        result = self.pause("S1", "2026-11-14", "2026-11-10", expect=2)
        self.assertIn("after pause end", result.stderr)

    def test_pause_overlap_rejected(self):
        self.add()
        self.pause("S1", "2026-11-10", "2026-11-14")
        result = self.pause("S1", "2026-11-14", "2026-11-20", expect=2)
        self.assertIn("overlaps existing pause P1", result.stderr)
        result = self.pause("S1", "2026-11-01", "2026-11-30", expect=2)
        self.assertIn("overlaps", result.stderr)

    def test_pause_adjacent_allowed(self):
        self.add()
        self.pause("S1", "2026-11-10", "2026-11-14")
        self.pause("S1", "2026-11-15", "2026-11-20")
        self.assertEqual(len(self.load_db()["pauses"]), 2)

    def test_pause_unknown_subscriber(self):
        result = run_cli(self.db, "pause", "nobody", "--from", "2026-11-10", "--to", "2026-11-14")
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown subscriber", result.stderr)

    def test_cancel_pause(self):
        self.add()
        self.pause("S1", "2026-11-10", "2026-11-14")
        result = run_cli(self.db, "cancel-pause", "P1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.load_db()["pauses"], [])

    def test_cancel_pause_unknown(self):
        self.add()
        result = run_cli(self.db, "cancel-pause", "P9")
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown pause id", result.stderr)

    def test_bill_full_month_no_pause(self):
        self.add()
        result = run_cli(self.db, "bill", "S1", "--month", "2026-11")
        self.assertIn("30 billable day(s) of 30 (0 paused), 3000.00 of 3000.00",
                      result.stdout)

    def test_bill_with_pause_prorated(self):
        self.add()
        self.pause("S1", "2026-11-10", "2026-11-14")  # 5 days
        result = run_cli(self.db, "bill", "S1", "--month", "2026-11")
        # 25/30 * 3000 = 2500.00
        self.assertIn("25 billable day(s) of 30 (5 paused), 2500.00 of 3000.00",
                      result.stdout)

    def test_bill_pause_spanning_months_counts_only_overlap(self):
        self.add()
        self.pause("S1", "2026-11-28", "2026-12-03")  # 3 days in Nov, 3 in Dec
        nov = run_cli(self.db, "bill", "S1", "--month", "2026-11")
        self.assertIn("27 billable day(s) of 30 (3 paused)", nov.stdout)
        dec = run_cli(self.db, "bill", "S1", "--month", "2026-12")
        self.assertIn("28 billable day(s) of 31 (3 paused)", dec.stdout)

    def test_bill_mid_month_start(self):
        self.add(rate="3100.00", since="2026-11-16")
        result = run_cli(self.db, "bill", "S1", "--month", "2026-11")
        # active 15 days of 30: 3100 * 15/30 = 1550.00
        self.assertIn("15 billable day(s) of 30 (0 paused), 1550.00 of 3100.00",
                      result.stdout)

    def test_bill_before_subscription_rejected(self):
        self.add(since="2026-11-16")
        result = run_cli(self.db, "bill", "S1", "--month", "2026-10")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not subscribed", result.stderr)

    def test_bill_bad_month(self):
        self.add()
        result = run_cli(self.db, "bill", "S1", "--month", "Nov-2026")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid month", result.stderr)

    def test_bill_rounding_half_up(self):
        self.add(rate="1000.00", since="2026-11-01")
        self.pause("S1", "2026-11-01", "2026-11-01")  # 1 paused, 29 billable
        result = run_cli(self.db, "bill", "S1", "--month", "2026-11")
        # 1000 * 29/30 = 966.666... -> 966.67
        self.assertIn("966.67", result.stdout)

    def test_bill_fully_paused_month(self):
        self.add()
        self.pause("S1", "2026-11-01", "2026-11-30")
        result = run_cli(self.db, "bill", "S1", "--month", "2026-11")
        self.assertIn("0 billable day(s) of 30 (30 paused), 0.00 of 3000.00",
                      result.stdout)

    def test_status_active_and_paused(self):
        self.add()
        self.pause("S1", "2026-11-10", "2026-11-14")
        result = run_cli(self.db, "status", "--as-of", "2026-11-12")
        self.assertIn("PAUSED (P1 2026-11-10 to 2026-11-14)", result.stdout)
        result = run_cli(self.db, "status", "--as-of", "2026-11-20")
        self.assertIn("active on 2026-11-20", result.stdout)

    def test_status_no_subscribers(self):
        result = run_cli(self.db, "status")
        self.assertIn("no subscribers yet", result.stdout)

    def test_report_totals_and_skips_future_subscriber(self):
        self.add(name="Ravi Tiffin", rate="3000.00", since="2026-10-01")
        self.add(name="Meena Gym", rate="1500.00", since="2026-12-01")
        self.pause("Ravi Tiffin", "2026-11-10", "2026-11-14")
        result = run_cli(self.db, "report", "--month", "2026-11")
        self.assertIn("'Ravi Tiffin': 25/30 billable day(s) (5 paused): 2500.00",
                      result.stdout)
        self.assertIn("not subscribed in 2026-11 (since 2026-12-01)", result.stdout)
        self.assertIn("total billed to 1 subscriber(s): 2500.00", result.stdout)

    def test_report_bad_month(self):
        result = run_cli(self.db, "report", "--month", "2026-13")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid month", result.stderr)

    def test_export_csv(self):
        self.add()
        self.pause("S1", "2026-11-10", "2026-11-14")
        out = os.path.join(self.tmp.name, "out.csv")
        result = run_cli(self.db, "export", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(out, newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["pause_id"], "P1")
        self.assertEqual(rows[0]["pause_start"], "2026-11-10")

    def test_export_subscriber_without_pauses(self):
        self.add()
        out = os.path.join(self.tmp.name, "out.csv")
        run_cli(self.db, "export", out)
        with open(out, newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["pause_id"], "")

    def test_persistence_across_invocations(self):
        self.add()
        result = run_cli(self.db, "status", "--as-of", "2026-11-01")
        self.assertIn("S1", result.stdout)

    def test_store_file_valid_json_no_temp_leftovers(self):
        self.add()
        self.pause("S1", "2026-11-10", "2026-11-14")
        with open(self.db, "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["version"], 1)
        leftovers = [n for n in os.listdir(self.tmp.name)
                     if n.startswith(".pause-book-")]
        self.assertEqual(leftovers, [])

    def test_corrupt_store_rejected(self):
        with open(self.db, "w", encoding="utf-8") as handle:
            handle.write("{bad")
        result = run_cli(self.db, "status")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not valid JSON", result.stderr)

    def test_unsupported_version_rejected(self):
        with open(self.db, "w", encoding="utf-8") as handle:
            json.dump({"version": 99}, handle)
        result = run_cli(self.db, "status")
        self.assertEqual(result.returncode, 2)
        self.assertIn("unsupported version", result.stderr)

    def test_lookup_by_name_or_id(self):
        self.add()
        by_name = run_cli(self.db, "bill", "Ravi Tiffin", "--month", "2026-11")
        by_id = run_cli(self.db, "bill", "S1", "--month", "2026-11")
        self.assertEqual(by_name.returncode, 0)
        self.assertEqual(by_id.returncode, 0)


if __name__ == "__main__":
    unittest.main()
