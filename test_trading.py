import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import localcontext
from random import Random
from pathlib import Path

from trading import Bar, D, read_bars, simulate


def run_series(values, **options):
    bars = [Bar(date(2025, 1, i), D(o), D(c))
            for i, (o, c) in enumerate(values, 1)]
    settings = dict(fast=1, slow=2, cash=D(100), fee=D(0), slippage=0,
                    allocation=100, max_loss=100)
    return simulate(bars, **(settings | options))


UP = [(9, 9), (9, 10), (12, 13)]


class SimulationTests(unittest.TestCase):
    def test_next_open_and_mark_to_market(self):
        report = run_series(UP)
        self.assertEqual(report["fills"], [dict(date=date(2025, 1, 3),
                                                quantity=8, price=12, fee=0)])
        self.assertEqual(report["final_equity"], 108)
        self.assertEqual(report["cash"], 4)

    def test_costs_and_exit(self):
        r = run_series([(9, 9), (9, 10), (10, 9), (10, 10)],
                       slippage=100, fee=D(1))
        self.assertEqual([f["quantity"] for f in r["fills"]], [9, -9])
        self.assertEqual(r["cash"], D("96.2"))
        self.assertEqual(r["shares"], 0)

    def test_drawdown_halts_and_never_reenters(self):
        r = run_series([(9, 9), (9, 10), (20, 15), (14, 16), (17, 18)],
                       max_loss=25)
        self.assertTrue(r["halted"])
        self.assertEqual(r["cash"], 70)
        self.assertEqual(r["max_drawdown_pct"], 30)
        self.assertEqual(len(r["fills"]), 2)
        self.assertEqual(r["next_target"], "flat")

    def test_allocation_includes_fee(self):
        self.assertEqual(run_series(UP, allocation=25, fee=D(2))["shares"], 1)
        self.assertFalse(run_series(UP, allocation=10)["fills"])

    def test_no_future_leakage(self):
        self.assertEqual(run_series(UP)["curve"],
                         run_series(UP + [(1, 1)])["curve"][:3])

    def test_invalid_configuration(self):
        for options in [dict(fast=2), dict(slow=3), dict(fee=-1), dict(cash=0),
                        dict(allocation=101), dict(max_loss=0), dict(slippage=10000)]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                run_series(UP, **options)

    def test_bad_data(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bars.csv"
            for row in ["2025-01-01,1,2", "2025-01-02,1,2", "bad,1,2",
                        "2025-01-03,NaN,2", "2025-01-03,0,2", "2025-01-03,1,2.001"]:
                path.write_text("date,open,close\n2025-01-02,1,2\n" + row)
                with self.subTest(row=row), self.assertRaises(ValueError):
                    read_bars(path)

    def test_direct_bars_reject_invalid_prices(self):
        for opening, close in [(0, 1), (1, -1), (1, "NaN"), ("1.001", 1)]:
            with self.subTest(opening=opening, close=close), self.assertRaises(ValueError):
                run_series(UP[:2] + [(opening, close)])

    def test_direct_bars_require_chronological_dates(self):
        bars = [Bar(date(2025, 1, day), D(9), D(10)) for day in range(1, 4)]
        for series in [bars[::-1], bars[:2] + bars[1:2]]:
            with self.assertRaises(ValueError):
                simulate(series, fast=1, slow=2)

    def test_configuration_rejects_non_integer_settings(self):
        for options in [dict(fast=True), dict(slow=2.0), dict(allocation=50.5),
                        dict(slippage=0.5), dict(max_loss=True), dict(fee="oops")]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                run_series(UP, **options)

    def test_final_drawdown_defers_exit(self):
        report = run_series(UP[:2] + [(20, 18)], max_loss=10)
        self.assertTrue(report["halted"])
        self.assertEqual(report["next_target"], "flat")
        self.assertEqual(report["shares"], 5)
        self.assertEqual(report["final_equity"], 90)
        self.assertEqual(len(report["fills"]), 1)

    def test_tied_means_exit_only_on_following_open(self):
        report = run_series(UP + [(13, 13), (11, 12)])
        self.assertEqual([f["price"] for f in report["fills"]], [12, 11])
        self.assertEqual(report["cash"], 92)

    def test_caller_precision_cannot_change_results(self):
        expected = run_series(UP, slippage=17)
        with localcontext(prec=5):
            self.assertEqual(run_series(UP, slippage=17), expected)

    def test_rolling_signals_match_full_windows(self):
        rng = Random(73)
        closes = [rng.randrange(95, 106) for _ in range(300)]
        bars = [Bar(date(2025, 1, 1) + timedelta(days=i), D(100), D(c))
                for i, c in enumerate(closes)]
        for fast, slow in [(1, 2), (3, 5), (9, 10), (12, 60)]:
            report = simulate(bars, fast=fast, slow=slow, fee=0, slippage=0,
                              max_loss=100)
            # Constant opens and zero costs keep every entry affordable.
            expected = [False] * slow
            for end in range(slow, len(bars)):
                short = sum(closes[end-fast:end]) / fast
                long = sum(closes[end-slow:end]) / slow
                expected.append(short > long)
            self.assertEqual([bool(row["shares"]) for row in report["curve"]], expected)

    def test_exit_fee_reserved_across_price_gap(self):
        report = run_series(UP[:2] + [(10, 9), ("0.01", 1)], fee=10)
        self.assertEqual(report["fills"][0]["quantity"], 8)
        self.assertEqual(report["cash"], D("0.08"))
        self.assertEqual(report["max_drawdown_pct"], D("99.92"))
        self.assertTrue(all(row["cash"] >= 0 for row in report["curve"]))

    def test_skip_then_retry_when_affordable(self):
        report = run_series(UP + [(10, 14)], cash=30, fee=10)
        self.assertEqual(report["skipped_entries"], [date(2025, 1, 3)])
        self.assertEqual(report["shares"], 1)
        self.assertEqual(report["cash"], 10)
        self.assertEqual(report["accounting"]["fees_paid"], 10)

    def test_no_trade_when_fees_exceed_cash(self):
        report = run_series(UP, fee=60)
        self.assertEqual(report["cash"], 100)
        self.assertEqual(report["accounting"]["net_pnl"], 0)
        self.assertEqual(report["accounting"]["fees_paid"], 0)
        self.assertEqual(report["accounting"]["closed_trades"], [])

    def test_malformed_monetary_strings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.csv"
            path.write_text("date,open,close\n2025-01-01,1__0,10\n")
            with self.assertRaisesRegex(ValueError, "line 2"):
                read_bars(path)
        for options in [dict(cash="_100"), dict(fee="1_")]:
            with self.assertRaises(ValueError):
                run_series(UP, **options)

    def test_round_trip_costs_are_counted_once(self):
        report = run_series(UP[:2] + [(10, 9), (10, 10)], fee=1, slippage=100)
        a = report["accounting"]
        self.assertEqual(a["fees_paid"], 2)
        self.assertEqual(a["slippage_cost"], D("1.80"))
        self.assertEqual(a["realized_pnl"], D("-3.80"))
        self.assertEqual(a["unrealized_pnl"], 0)
        self.assertEqual(a["closed_trades"][0]["exit_reason"], "signal")
        self.assertEqual(a["closed_trades"][0]["net_pnl"], a["net_pnl"])

    def test_halt_and_exit_on_separate_days(self):
        bars = UP[:2] + [(20, 18)]
        pending = run_series(bars, max_loss=10)
        self.assertEqual(pending["halt_date"], date(2025, 1, 3))
        self.assertEqual(pending["accounting"]["unrealized_pnl"], -10)
        self.assertFalse(pending["accounting"]["closed_trades"])
        report = run_series(bars + [(17, 20)], max_loss=10)
        trade = report["accounting"]["closed_trades"][0]
        self.assertEqual(trade["exit_date"], date(2025, 1, 4))
        self.assertEqual(trade["exit_reason"], "drawdown")
        self.assertEqual(trade["net_pnl"], -15)

    def test_reconcile_multiple_trades_and_open_position(self):
        rng = Random(19)
        bars = [Bar(date(2025, 1, 1) + timedelta(days=i), rng.randrange(80, 120),
                    rng.randrange(80, 120)) for i in range(250)]
        for allocation in (25, 100):
            r = simulate(bars, fee="1.25", slippage=17, allocation=allocation,
                         max_loss=100)
            a = r["accounting"]
            self.assertGreater(len(a["closed_trades"]), 2)
            self.assertEqual(sum(t["net_pnl"] for t in a["closed_trades"]),
                             a["realized_pnl"])
            self.assertEqual(a["realized_pnl"] + a["unrealized_pnl"],
                             r["final_equity"] - r["initial_cash"])
            self.assertEqual(r["settings"]["allocation"], allocation)
            opens = {bar.day: bar.opening for bar in bars}
            gross = r["shares"] * bars[-1].close - sum(
                fill["quantity"] * opens[fill["date"]] for fill in r["fills"])
            self.assertEqual(gross - a["fees_paid"] - a["slippage_cost"],
                             a["net_pnl"])

    def test_open_position_includes_only_incurred_costs(self):
        a = run_series(UP, fee=1, slippage=100)["accounting"]
        self.assertEqual(a["unrealized_pnl"], 8 * (13 - D("12.12")) - 1)
        self.assertEqual(a["realized_pnl"], 0)
        self.assertEqual(a["fees_paid"], 1)
        self.assertEqual(a["slippage_cost"], D("0.96"))

    def test_example_cli(self):
        output = subprocess.check_output([sys.executable, "trading.py", "example.csv"])
        report = json.loads(output)
        self.assertEqual(len(report["fills"]), 2)
        self.assertEqual(report["shares"], 0)
        self.assertEqual(D(report["cash"]), D("9811.677"))
        self.assertEqual(D(report["accounting"]["net_pnl"]), D("-188.323"))
