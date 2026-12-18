"""Command line:

    python -m recon generate --trades 5000          # writes data/internal.csv, custodian.csv, truth.json
    python -m recon run                             # reconciles them, writes reports/
    python -m recon run --score                     # also scores the result against truth.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import pandas as pd

from .engine import reconcile, score
from .generate import generate, write
from .report import write_reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="recon", description="Trade reconciliation pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="create synthetic trade files with known breaks")
    g.add_argument("--trades", type=int, default=5000)
    g.add_argument("--break-rate", type=float, default=0.03)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--out", type=Path, default=Path("data"))

    r = sub.add_parser("run", help="reconcile internal trades against custodian confirmations")
    r.add_argument("--internal", type=Path, default=Path("data/internal.csv"))
    r.add_argument("--custodian", type=Path, default=Path("data/custodian.csv"))
    r.add_argument("--out", type=Path, default=Path("reports"))
    r.add_argument("--score", action="store_true", help="compare with data/truth.json")

    args = parser.parse_args(argv)

    if args.command == "generate":
        data = generate(args.trades, args.break_rate, args.seed)
        write(data, args.out)
        print(f"Wrote {len(data.internal):,} internal trades, {len(data.custodian):,} confirmations "
              f"and {len(data.truth)} injected breaks to {args.out}/")
        return 0

    start = time.perf_counter()
    result = reconcile(pd.read_csv(args.internal), pd.read_csv(args.custodian, dtype={"ext_ref": str}))
    summary = write_reports(result, args.out)
    elapsed = time.perf_counter() - start

    print(f"Reconciled {summary['internal_trades']:,} trades in {elapsed:.2f}s")
    print(f"  clean match rate  {summary['clean_match_rate']:.2%}")
    print(f"  breaks            {summary['total_breaks']}  " + ", ".join(f"{k}={v}" for k, v in summary["breaks_by_type"].items()))
    print(f"  notional at risk  ${summary['notional_at_risk']:,.0f}")
    print(f"  report            {args.out / 'report.html'}")

    if args.score:
        truth = json.loads((args.internal.parent / "truth.json").read_text())
        s = score(result, truth)
        print(f"  vs. injected      precision {s['precision']:.1%}, recall {s['recall']:.1%} "
              f"({s['true_positives']}/{s['expected']} found, {len(s['false_alarms'])} false alarms)")
        return 0 if s["precision"] == 1 and s["recall"] == 1 else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
