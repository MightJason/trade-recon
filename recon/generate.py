"""Generate a realistic pair of trade files with known breaks.

Two systems record the same trades:
  * internal.csv  - our booking system
  * custodian.csv - the custodian's confirmations, in their own format
                    (different column names, B/S instead of BUY/SELL,
                    YYYYMMDD dates, lowercase references...)

A known set of breaks is injected and written to truth.json, so the
reconciliation engine can be scored on exactly what it should find.
All data is synthetic.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

# Real ISINs of large US stocks (public identifiers) with rough price levels
SECURITIES = {
    "US0378331005": 190.0,  # Apple
    "US5949181045": 420.0,  # Microsoft
    "US0231351067": 180.0,  # Amazon
    "US02079K3059": 170.0,  # Alphabet
    "US67066G1040": 130.0,  # NVIDIA
    "US88160R1014": 250.0,  # Tesla
    "US46625H1005": 200.0,  # JPMorgan
    "US30303M1027": 500.0,  # Meta
    "US4781601046": 155.0,  # Johnson & Johnson
    "US9311421039": 70.0,   # Walmart
}
COUNTERPARTIES = ["NORTHBRIDGE SEC", "ATLAS MARKETS", "HARBORPOINT CAP", "KESTREL BROKERAGE"]
ACCOUNTS = ["FUND-ALPHA", "FUND-BETA", "FUND-GAMMA"]

BREAK_TYPES = [
    "missing_at_custodian",
    "missing_internally",
    "quantity_mismatch",
    "price_mismatch",
    "settle_date_mismatch",
    "side_mismatch",
    "duplicate_at_custodian",
]


@dataclass
class GeneratedData:
    internal: pd.DataFrame
    custodian: pd.DataFrame
    truth: list[dict]


def _business_days(start: date, n: int) -> list[date]:
    days, d = [], start
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def _next_business_day(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def generate(n_trades: int = 5000, break_rate: float = 0.03, seed: int = 7) -> GeneratedData:
    rng = random.Random(seed)
    days = _business_days(date(2026, 11, 2), 20)

    trades = []
    for i in range(1, n_trades + 1):
        isin = rng.choice(list(SECURITIES))
        trade_date = rng.choice(days)
        trades.append({
            "trade_id": f"TRD-{i:06d}",
            "trade_date": trade_date,
            "settle_date": _next_business_day(trade_date),  # US equities settle T+1
            "isin": isin,
            "side": rng.choice(["BUY", "SELL"]),
            "quantity": rng.choice([100, 200, 500, 1000, 2500, 5000]) * rng.randint(1, 4),
            "price": round(SECURITIES[isin] * rng.uniform(0.95, 1.05), 4),
            "counterparty": rng.choice(COUNTERPARTIES),
            "account": rng.choice(ACCOUNTS),
        })
    internal = pd.DataFrame(trades)

    custodian_rows = [dict(t) for t in trades]
    truth: list[dict] = []

    # Pick distinct trades to break, so each trade has at most one problem
    n_breaks = max(len(BREAK_TYPES), int(n_trades * break_rate))
    victims = rng.sample(range(n_trades), n_breaks)
    to_drop: set[int] = set()
    extras: list[dict] = []

    for k, idx in enumerate(victims):
        kind = BREAK_TYPES[k % len(BREAK_TYPES)]
        row = custodian_rows[idx]
        tid = row["trade_id"]
        if kind == "missing_at_custodian":
            to_drop.add(idx)
        elif kind == "missing_internally":
            # The custodian has a trade we never booked
            ghost = dict(row, trade_id=f"TRD-9{idx:05d}", quantity=row["quantity"] + 100)
            extras.append(ghost)
            tid = ghost["trade_id"]
        elif kind == "quantity_mismatch":
            row["quantity"] += rng.choice([-100, 100, 1000])
        elif kind == "price_mismatch":
            row["price"] = round(row["price"] * rng.choice([0.99, 1.01, 1.1]), 4)
        elif kind == "settle_date_mismatch":
            row["settle_date"] = _next_business_day(row["settle_date"])
        elif kind == "side_mismatch":
            row["side"] = "SELL" if row["side"] == "BUY" else "BUY"
        elif kind == "duplicate_at_custodian":
            extras.append(dict(row))
        truth.append({"break_type": kind, "trade_id": tid})

    # Noise that must NOT be reported as breaks:
    # 1) tiny price differences from rounding (inside tolerance)
    for idx in rng.sample([i for i in range(n_trades) if i not in victims], n_trades // 20):
        custodian_rows[idx]["price"] = round(custodian_rows[idx]["price"] + rng.choice([-0.0001, 0.0001]), 4)
    # 2) some confirmations arrive with no reference at all; they have to be matched on economics
    for idx in rng.sample([i for i in range(n_trades) if i not in victims], n_trades // 50):
        custodian_rows[idx]["blank_ref"] = True

    rows = [r for i, r in enumerate(custodian_rows) if i not in to_drop] + extras
    rng.shuffle(rows)
    custodian = pd.DataFrame({
        "ext_ref": ["" if r.get("blank_ref") else r["trade_id"].lower().replace("-", "") for r in rows],
        "sec_id": [r["isin"] for r in rows],
        "bs": [r["side"][0] for r in rows],
        "qty": [r["quantity"] for r in rows],
        "px": [f"{r['price']:.4f}" for r in rows],
        "trd_dt": [r["trade_date"].strftime("%Y%m%d") for r in rows],
        "stl_dt": [r["settle_date"].strftime("%Y%m%d") for r in rows],
        "cpty": [r["counterparty"].title() for r in rows],
    })
    return GeneratedData(internal, custodian, truth)


def write(data: GeneratedData, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    data.internal.to_csv(out_dir / "internal.csv", index=False)
    data.custodian.to_csv(out_dir / "custodian.csv", index=False)
    (out_dir / "truth.json").write_text(json.dumps(data.truth, indent=2))
