import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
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

    def test_example_cli(self):
        output = subprocess.check_output([sys.executable, "trading.py", "example.csv"])
        report = json.loads(output)
        self.assertEqual(len(report["fills"]), 2)
        self.assertEqual(report["shares"], 0)
        self.assertEqual(D(report["cash"]), D("9811.677"))
