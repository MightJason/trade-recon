"""Write the reconciliation results: breaks.csv, summary.json and a one-page HTML report."""

from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path

from .engine import ReconResult

LABELS = {
    "missing_at_custodian": "Missing at custodian",
    "missing_internally": "Not booked internally",
    "quantity_mismatch": "Quantity mismatch",
    "price_mismatch": "Price mismatch",
    "settle_date_mismatch": "Settlement date mismatch",
    "side_mismatch": "Buy/sell mismatch",
    "duplicate_at_custodian": "Duplicate confirmation",
}


def write_reports(result: ReconResult, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = result.summary()
    result.breaks_frame().to_csv(out_dir / "breaks.csv", index=False)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    (out_dir / "report.html").write_text(render_html(result, summary), encoding="utf-8")
    return summary


def render_html(result: ReconResult, summary: dict) -> str:
    e = html.escape
    by_type = sorted(summary["breaks_by_type"].items(), key=lambda kv: -kv[1])
    max_count = max((c for _, c in by_type), default=1)
    bars = "".join(
        f'<div class="bar-row"><span>{e(LABELS.get(k, k))}</span>'
        f'<div class="bar"><div style="width:{100 * c / max_count:.0f}%"></div></div><b>{c}</b></div>'
        for k, c in by_type
    )
    rows = "".join(
        f'<tr><td><span class="sev {b.severity}">{b.severity}</span></td><td>{e(LABELS.get(b.break_type, b.break_type))}</td>'
        f"<td><code>{e(b.trade_id)}</code></td><td><code>{e(b.isin)}</code></td>"
        f"<td>{e(b.internal_value)}</td><td>{e(b.custodian_value)}</td>"
        f'<td class="num">${b.notional_impact:,.0f}</td></tr>'
        for b in result.breaks
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Reconciliation report</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
 body {{ font: 14px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; margin: 0; background: #f5f6f8; color: #1b1f24; }}
 .wrap {{ max-width: 1100px; margin: 0 auto; padding: 28px 24px; }}
 h1 {{ margin: 0; font-size: 24px; }} .sub {{ color: #5d6673; margin: 2px 0 22px; }}
 .tiles {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 18px; }}
 .tile {{ background: #fff; border: 1px solid #e3e6ea; border-radius: 10px; padding: 14px 16px; }}
 .tile .v {{ font-size: 24px; font-weight: 700; font-variant-numeric: tabular-nums; }} .tile .k {{ color: #5d6673; font-size: 12.5px; }}
 .card {{ background: #fff; border: 1px solid #e3e6ea; border-radius: 10px; padding: 16px 18px; margin-bottom: 18px; }}
 h2 {{ font-size: 15px; margin: 0 0 12px; }}
 .bar-row {{ display: grid; grid-template-columns: 200px 1fr 40px; gap: 10px; align-items: center; margin: 6px 0; }}
 .bar {{ background: #eef0f3; border-radius: 4px; height: 12px; }} .bar div {{ background: #3b6fd4; height: 100%; border-radius: 4px; }}
 table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
 th {{ text-align: left; color: #5d6673; font-weight: 600; border-bottom: 1px solid #e3e6ea; padding: 6px 8px; position: sticky; top: 0; background: #fff; }}
 td {{ border-bottom: 1px solid #f0f1f3; padding: 6px 8px; }} td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
 code {{ font: 12px ui-monospace, Consolas, monospace; }}
 .sev {{ font-size: 11px; font-weight: 700; text-transform: uppercase; padding: 1px 8px; border-radius: 999px; }}
 .sev.high {{ background: #fdecec; color: #b42318; }} .sev.medium {{ background: #fff4e5; color: #a35a00; }}
 .scroll {{ max-height: 520px; overflow: auto; }}
 @media (max-width: 720px) {{ .tiles {{ grid-template-columns: repeat(2, 1fr); }} .bar-row {{ grid-template-columns: 130px 1fr 32px; }} }}
</style></head><body><div class="wrap">
<h1>Trade reconciliation report</h1>
<div class="sub">Internal booking system vs. custodian confirmations · generated {datetime.now():%Y-%m-%d %H:%M}</div>
<div class="tiles">
 <div class="tile"><div class="v">{summary['internal_trades']:,}</div><div class="k">Internal trades</div></div>
 <div class="tile"><div class="v">{summary['clean_match_rate']:.1%}</div><div class="k">Clean match rate</div></div>
 <div class="tile"><div class="v">{summary['total_breaks']:,}</div><div class="k">Breaks to investigate</div></div>
 <div class="tile"><div class="v">${summary['notional_at_risk']:,.0f}</div><div class="k">Notional at risk</div></div>
</div>
<div class="card"><h2>Breaks by type</h2>{bars or "<p>No breaks. Everything reconciles.</p>"}
<p style="color:#5d6673;font-size:12.5px;margin:10px 0 0">{summary['matched_by_reference']:,} matched by reference ·
{summary['matched_by_economics']:,} matched on economics (ISIN, side, quantity, trade date) because the confirmation had no reference.</p></div>
<div class="card"><h2>Break detail (highest severity and exposure first)</h2><div class="scroll"><table>
<thead><tr><th>Severity</th><th>Type</th><th>Trade</th><th>ISIN</th><th>Ours</th><th>Theirs</th><th>Exposure</th></tr></thead>
<tbody>{rows}</tbody></table></div></div>
</div></body></html>"""
