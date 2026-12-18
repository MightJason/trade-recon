"""The reconciliation engine.

Pipeline:
  1. normalize  - map the custodian's format onto ours (column names, B/S,
                  YYYYMMDD dates, 'trd000123' -> 'TRD-000123', text prices)
  2. match      - pass 1: by trade reference
                  pass 2: confirmations with no usable reference are matched on
                          economics (ISIN + side + quantity + trade date)
  3. compare    - every matched pair is checked field by field, with a price
                  tolerance so rounding noise isn't reported as a break
  4. report     - anything left unmatched on either side is a break too
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

import pandas as pd

PRICE_TOLERANCE = 0.001  # a tenth of a cent: rounding differences below this are ignored

SEVERITY = {
    "missing_at_custodian": "high",
    "missing_internally": "high",
    "side_mismatch": "high",
    "quantity_mismatch": "high",
    "duplicate_at_custodian": "medium",
    "price_mismatch": "medium",
    "settle_date_mismatch": "medium",
}


@dataclass
class Break:
    break_type: str
    severity: str
    trade_id: str
    isin: str
    field: str = ""
    internal_value: str = ""
    custodian_value: str = ""
    notional_impact: float = 0.0  # $ exposure this break represents


@dataclass
class ReconResult:
    breaks: list[Break]
    internal_count: int
    custodian_count: int
    matched_by_ref: int
    matched_by_economics: int

    @property
    def matched(self) -> int:
        return self.matched_by_ref + self.matched_by_economics

    @property
    def clean_matches(self) -> int:
        broken = {b.trade_id for b in self.breaks if b.break_type not in ("missing_at_custodian", "missing_internally")}
        return self.matched - len(broken)

    def breaks_frame(self) -> pd.DataFrame:
        cols = list(Break.__dataclass_fields__)
        return pd.DataFrame([asdict(b) for b in self.breaks], columns=cols)

    def summary(self) -> dict:
        df = self.breaks_frame()
        return {
            "internal_trades": self.internal_count,
            "custodian_confirmations": self.custodian_count,
            "matched_by_reference": self.matched_by_ref,
            "matched_by_economics": self.matched_by_economics,
            "clean_match_rate": round(self.clean_matches / self.internal_count, 4) if self.internal_count else 0,
            "total_breaks": len(df),
            "breaks_by_type": df["break_type"].value_counts().to_dict() if len(df) else {},
            "notional_at_risk": round(float(df["notional_impact"].sum()), 2) if len(df) else 0.0,
        }


# ------------------------------------------------------------------ 1. normalize
_REF = re.compile(r"^\s*trd-?(\d+)\s*$", re.IGNORECASE)


def normalize_ref(ref) -> str | None:
    if not isinstance(ref, str):
        return None
    m = _REF.match(ref)
    return f"TRD-{int(m.group(1)):06d}" if m else None


def normalize_internal(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["trade_date"] = pd.to_datetime(out["trade_date"]).dt.date
    out["settle_date"] = pd.to_datetime(out["settle_date"]).dt.date
    out["side"] = out["side"].str.upper().str.strip()
    out["isin"] = out["isin"].str.upper().str.strip()
    out["price"] = out["price"].astype(float)
    out["quantity"] = out["quantity"].astype(int)
    return out


def normalize_custodian(df: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({
        "trade_id": df["ext_ref"].map(normalize_ref),
        "isin": df["sec_id"].str.upper().str.strip(),
        "side": df["bs"].str.upper().str.strip().map({"B": "BUY", "S": "SELL"}),
        "quantity": df["qty"].astype(int),
        "price": pd.to_numeric(df["px"], errors="coerce"),
        "trade_date": pd.to_datetime(df["trd_dt"].astype(str), format="%Y%m%d").dt.date,
        "settle_date": pd.to_datetime(df["stl_dt"].astype(str), format="%Y%m%d").dt.date,
        "counterparty": df["cpty"].str.upper().str.strip(),
    })


# ------------------------------------------------------------------ 2-4. reconcile
ECON_KEY = ["isin", "side", "quantity", "trade_date"]


def _assign_one_to_one(candidates: pd.DataFrame) -> pd.DataFrame:
    """Pick one-to-one pairs from economic-match candidates.

    Several trades can share the same ISIN, side, quantity and date (e.g. two
    1,000-share Apple buys on the same day). Taking the first candidate can pair
    a confirmation with the wrong trade. Instead, rank candidates by how close
    the prices are, then accept pairs best-first, skipping any trade or
    confirmation that's already taken.
    """
    if candidates.empty:
        return candidates
    ranked = candidates.assign(price_gap=(candidates["price_int"] - candidates["price_cust"]).abs())
    ranked = ranked.sort_values(["price_gap", "trade_id", "cust_row"])
    used_trades, used_rows, keep = set(), set(), []
    for idx, trade_id, cust_row in zip(ranked.index, ranked["trade_id"], ranked["cust_row"]):
        if trade_id not in used_trades and cust_row not in used_rows:
            used_trades.add(trade_id)
            used_rows.add(cust_row)
            keep.append(idx)
    return ranked.loc[keep].drop(columns="price_gap")


def reconcile(internal_raw: pd.DataFrame, custodian_raw: pd.DataFrame) -> ReconResult:
    internal = normalize_internal(internal_raw)
    custodian = normalize_custodian(custodian_raw).reset_index(drop=True)
    custodian["cust_row"] = custodian.index
    breaks: list[Break] = []

    # Duplicates on the custodian side: keep the first, flag the rest
    with_ref = custodian[custodian["trade_id"].notna()]
    dup_mask = with_ref.duplicated("trade_id", keep="first")
    for _, row in with_ref[dup_mask].iterrows():
        breaks.append(Break("duplicate_at_custodian", SEVERITY["duplicate_at_custodian"], row["trade_id"], row["isin"],
                            notional_impact=round(row["quantity"] * row["price"], 2)))
    custodian = custodian.drop(index=with_ref[dup_mask].index)

    # Pass 1: match on reference
    known_ids = set(internal["trade_id"])
    by_ref = custodian[custodian["trade_id"].isin(known_ids)]
    pairs = internal.merge(by_ref, on="trade_id", suffixes=("_int", "_cust"))
    matched_by_ref = len(pairs)

    # Pass 2: confirmations without a usable reference -> match on economics
    unmatched_int = internal[~internal["trade_id"].isin(by_ref["trade_id"])]
    no_ref = custodian[custodian["trade_id"].isna()]
    candidates = unmatched_int.merge(no_ref.drop(columns="trade_id"), on=ECON_KEY, suffixes=("_int", "_cust"))
    econ = _assign_one_to_one(candidates)
    for col in ECON_KEY:  # same layout as pass-1 pairs
        econ[f"{col}_int"] = econ[col]
        econ[f"{col}_cust"] = econ[col]
    pairs = pd.concat([pairs, econ], ignore_index=True)

    # Compare matched pairs field by field
    for _, p in pairs.iterrows():
        tid, isin = p["trade_id"], p["isin_int"]
        notional = p["quantity_int"] * p["price_int"]
        if p["side_int"] != p["side_cust"]:
            breaks.append(Break("side_mismatch", "high", tid, isin, "side", p["side_int"], p["side_cust"],
                                round(2 * notional, 2)))
            continue
        if p["quantity_int"] != p["quantity_cust"]:
            diff = abs(p["quantity_int"] - p["quantity_cust"]) * p["price_int"]
            breaks.append(Break("quantity_mismatch", "high", tid, isin, "quantity",
                                str(p["quantity_int"]), str(p["quantity_cust"]), round(diff, 2)))
        if abs(p["price_int"] - p["price_cust"]) > PRICE_TOLERANCE:
            diff = abs(p["price_int"] - p["price_cust"]) * p["quantity_int"]
            breaks.append(Break("price_mismatch", "medium", tid, isin, "price",
                                f"{p['price_int']:.4f}", f"{p['price_cust']:.4f}", round(diff, 2)))
        if p["settle_date_int"] != p["settle_date_cust"]:
            breaks.append(Break("settle_date_mismatch", "medium", tid, isin, "settle_date",
                                str(p["settle_date_int"]), str(p["settle_date_cust"]), round(notional, 2)))

    # Whatever is left unmatched
    matched_ids = set(pairs["trade_id"])
    for _, row in internal[~internal["trade_id"].isin(matched_ids)].iterrows():
        breaks.append(Break("missing_at_custodian", "high", row["trade_id"], row["isin"],
                            notional_impact=round(row["quantity"] * row["price"], 2)))
    matched_rows = set(pairs["cust_row"])
    for _, row in custodian[~custodian["cust_row"].isin(matched_rows)].iterrows():
        ref = "(no reference)" if pd.isna(row["trade_id"]) else row["trade_id"]
        breaks.append(Break("missing_internally", "high", ref, row["isin"],
                            notional_impact=round(row["quantity"] * row["price"], 2)))

    order = {"high": 0, "medium": 1}
    breaks.sort(key=lambda b: (order[b.severity], -b.notional_impact))
    return ReconResult(breaks, len(internal), len(custodian_raw), matched_by_ref, len(econ))


def score(result: ReconResult, truth: list[dict]) -> dict:
    """Compare the breaks found with the breaks that were injected."""
    found = {(b.break_type, b.trade_id) for b in result.breaks}
    expected = {(t["break_type"], t["trade_id"]) for t in truth}
    tp = len(found & expected)
    return {
        "expected": len(expected),
        "found": len(found),
        "true_positives": tp,
        "precision": round(tp / len(found), 4) if found else 1.0,
        "recall": round(tp / len(expected), 4) if expected else 1.0,
        "missed": sorted(expected - found),
        "false_alarms": sorted(found - expected),
    }
