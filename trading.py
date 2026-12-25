"""Single-asset, long-only simulation. No broker or network access."""
import argparse
import csv
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean

D = Decimal
CENT = D("0.01")


def price(value):
    amount = D(value)
    if not amount.is_finite() or not 0 < amount <= 10**9 or amount != amount.quantize(CENT):
        raise ValueError("expected positive prices in cents up to 1 billion")
    return amount


@dataclass(frozen=True)
class Bar:
    day: date
    opening: Decimal
    close: Decimal


def read_bars(path):
    bars = []
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != ["date", "open", "close"]:
            raise ValueError("required header: date,open,close")
        for row in reader:
            try:
                day, opening, close = row
                bar = Bar(date.fromisoformat(day), price(opening), price(close))
                if bars and bar.day <= bars[-1].day:
                    raise ValueError("dates must increase strictly")
            except (ValueError, InvalidOperation) as error:
                raise ValueError(f"invalid CSV line {reader.line_num}: {error}") from error
            bars.append(bar)
    return bars


def simulate(bars, *, cash=D("10000"), fast=3, slow=5, allocation=25,
             fee=D("1"), slippage=5, max_loss=10):
    """Signals at the close become orders at the next available open."""
    if not 0 < fast < slow < len(bars):
        raise ValueError("require 0 < fast < slow < number of rows")
    if not 1 <= allocation <= 100 or not 1 <= max_loss <= 100:
        raise ValueError("allocation and max-loss must be 1..100 percent")
    if not 0 <= slippage < 10000:
        raise ValueError("slippage must be 0..9999 basis points")
    cash = price(cash)
    fee = D(fee)
    if fee != 0:
        fee = price(fee)
    initial = peak = cash
    worst = D(0)
    spread = D(slippage) / 10000
    shares = 0
    target = halted = False
    fills, curve, closes = [], [], []
    for bar in bars:
        if target and not shares:
            fill = bar.opening * (1 + spread)
            budget = cash * allocation / 100
            quantity = max(0, int((budget - fee) // fill))
        elif not target and shares:
            fill = bar.opening * (1 - spread)
            quantity = -shares
        else:
            quantity = 0

        if quantity:
            cash -= quantity * fill + fee
            shares += quantity
            fills.append(dict(date=bar.day, quantity=quantity, price=fill, fee=fee))

        equity = cash + shares * bar.close
        peak = max(peak, equity)
        drawdown = 100 * (peak - equity) / peak
        worst = max(worst, drawdown)
        halted = halted or drawdown >= max_loss
        closes.append(bar.close)
        if len(closes) >= slow:
            target = not halted and mean(closes[-fast:]) > mean(closes[-slow:])
        curve.append(dict(date=bar.day, cash=cash, shares=shares, equity=equity,
                          drawdown_pct=round(drawdown, 4), halted=halted))

    return dict(initial_cash=initial, final_equity=equity, cash=cash, shares=shares,
                return_pct=round(100 * (equity - initial) / initial, 4),
                max_drawdown_pct=round(worst, 4), halted=halted,
                next_target="long" if target else "flat", fills=fills, curve=curve)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv")
    for name, default in [("fast", 3), ("slow", 5), ("allocation", 25),
                          ("slippage", 5), ("max-loss", 10)]:
        parser.add_argument("--" + name, type=int, default=default)
    parser.add_argument("--cash", default="10000")
    parser.add_argument("--fee", default="1")
    args = vars(parser.parse_args())
    try:
        bars = read_bars(args.pop("csv"))
        result = simulate(bars, **args)
    except (OSError, ValueError, InvalidOperation, csv.Error) as error:
        parser.error(str(error))
    print(json.dumps(result, default=str, indent=2))


if __name__ == "__main__":
    main()
