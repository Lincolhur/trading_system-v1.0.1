"""Single-asset, long-only simulation. No broker or network access."""
import argparse
import csv
import json
from dataclasses import dataclass
from datetime import date
from decimal import Context, Decimal, DecimalException, InvalidOperation, localcontext
from pathlib import Path

D = Decimal
CENT = D("0.01")


def price(value, *, allow_zero=False):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError("use an integer, decimal string or Decimal for money")
    if isinstance(value, str) and "_" in value:
        raise ValueError("underscores are not allowed in monetary values")
    try:
        amount = D(value)
    except InvalidOperation as error:
        raise ValueError("invalid decimal amount") from error
    if allow_zero and amount.is_zero():
        return D(0)
    if not amount.is_finite() or not 0 < amount <= 10**9:
        raise ValueError("expected a positive amount up to 1 billion")
    cents = amount.quantize(CENT, context=Context(prec=16))
    if amount != cents:
        raise ValueError("amount must be a multiple of 0.01")
    return cents


@dataclass(frozen=True)
class Bar:
    day: date
    opening: Decimal
    close: Decimal

    def __post_init__(self):
        if type(self.day) is not date:
            raise ValueError("expected a calendar date")
        object.__setattr__(self, "opening", price(self.opening))
        object.__setattr__(self, "close", price(self.close))


def read_bars(path):
    bars = []
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != ["date", "open", "close"]:
            raise ValueError("required header: date,open,close")
        for row in reader:
            try:
                day, opening, close = row
                bar = Bar(date.fromisoformat(day), opening, close)
                if bars and bar.day <= bars[-1].day:
                    raise ValueError("dates must increase strictly")
            except ValueError as error:
                raise ValueError(f"invalid CSV line {reader.line_num}: {error}") from error
            bars.append(bar)
    return bars


def simulate(bars, *, cash=D("10000"), fast=3, slow=5, allocation=25,
             fee=D("1"), slippage=5, max_loss=10):
    """Signals at the close become orders at the next available open."""
    if any(type(v) is not int for v in (fast, slow, allocation, slippage, max_loss)):
        raise ValueError("windows, percentages and basis points must be integers")
    if not 0 < fast < slow < len(bars):
        raise ValueError("require 0 < fast < slow < number of rows")
    if not 1 <= allocation <= 100 or not 1 <= max_loss <= 100:
        raise ValueError("allocation and max-loss must be 1..100 percent")
    if not 0 <= slippage < 10000:
        raise ValueError("slippage must be 0..9999 basis points")
    for i, bar in enumerate(bars):
        if not isinstance(bar, Bar):
            raise ValueError("expected a sequence of Bar objects")
        if i and bar.day <= bars[i - 1].day:
            raise ValueError("dates must increase strictly")

    # Isolate accounting from the caller's decimal precision and rounding mode.
    with localcontext(Context(prec=50)):
        try:
            return _simulate(bars, price(cash), fast, slow, allocation,
                             price(fee, allow_zero=True), slippage, max_loss)
        except DecimalException as error:
            raise ValueError("simulation exceeds supported numeric limits") from error


def _simulate(bars, cash, fast, slow, allocation, fee, slippage, max_loss):
    initial = peak = cash
    worst = D(0)
    spread = D(slippage) / 10000
    shares = 0
    target = halted = False
    fills, curve, skipped_entries = [], [], []
    halt_date = None
    slippage_cost = D(0)
    fast_sum = slow_sum = D(0)
    for i, bar in enumerate(bars):
        if target and not shares:
            fill = bar.opening * (1 + spread)
            # The allocation covers the entry fee. Keep the exit fee liquid
            # even if the next opening price falls to nearly zero.
            budget = min(cash * allocation / 100, cash - fee)
            quantity = int(max(D(0), budget - fee) // fill)
            if not quantity:
                skipped_entries.append(bar.day)
        elif not target and shares:
            fill = bar.opening * (1 - spread)
            quantity = -shares
        else:
            quantity = 0

        if quantity:
            cash -= quantity * fill + fee
            shares += quantity
            slippage_cost += abs(quantity) * abs(fill - bar.opening)
            fills.append(dict(date=bar.day, quantity=quantity, price=fill, fee=fee))

        equity = cash + shares * bar.close
        peak = max(peak, equity)
        drawdown = 100 * (peak - equity) / peak
        worst = max(worst, drawdown)
        if not halted and 100 * (peak - equity) >= max_loss * peak:
            halted = True
            halt_date = bar.day

        # Cross-multiply the rolling sums to avoid rounding at a crossover.
        fast_sum += bar.close
        slow_sum += bar.close
        if i >= fast:
            fast_sum -= bars[i - fast].close
        if i >= slow:
            slow_sum -= bars[i - slow].close
        if i + 1 >= slow:
            target = not halted and fast_sum * slow > slow_sum * fast
        curve.append(dict(date=bar.day, cash=cash, shares=shares, equity=equity,
                          drawdown_pct=round(drawdown, 4), halted=halted))

    accounting = trade_summary(fills, bar.close, halt_date, slippage_cost)
    return dict(initial_cash=initial, final_equity=equity, cash=cash, shares=shares,
                return_pct=round(100 * (equity - initial) / initial, 4),
                max_drawdown_pct=round(worst, 4), halted=halted,
                halt_date=halt_date, skipped_entries=skipped_entries,
                accounting=accounting,
                settings=dict(fast=fast, slow=slow, allocation=allocation,
                              fee=fee, slippage=slippage, max_loss=max_loss),
                next_target="long" if target else "flat", fills=fills, curve=curve)


def trade_summary(fills, last_close, halt_date, slippage_cost):
    """Pair alternating full entries and exits. Slippage is in fill prices."""
    trades = []
    realized = unrealized = D(0)
    for i in range(0, len(fills), 2):
        entry = fills[i]
        units = entry["quantity"]
        cost = units * entry["price"] + entry["fee"]
        if i + 1 == len(fills):
            unrealized = units * last_close - cost
            break
        exit_fill = fills[i + 1]
        pnl = units * exit_fill["price"] - exit_fill["fee"] - cost
        realized += pnl
        risk_exit = halt_date is not None and halt_date < exit_fill["date"]
        trades.append(dict(entry_date=entry["date"], exit_date=exit_fill["date"],
                           quantity=units, net_pnl=pnl,
                           exit_reason="drawdown" if risk_exit else "signal"))

    return dict(closed_trades=trades, realized_pnl=realized,
                unrealized_pnl=unrealized, net_pnl=realized + unrealized,
                fees_paid=sum((fill["fee"] for fill in fills), D(0)),
                slippage_cost=slippage_cost)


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
