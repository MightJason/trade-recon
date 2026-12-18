# trade-recon

[![CI](https://github.com/MightJason/trade-recon/actions/workflows/ci.yml/badge.svg)](https://github.com/MightJason/trade-recon/actions/workflows/ci.yml)

A small post-trade reconciliation pipeline. It compares trades from an internal booking system against confirmations from a custodian, finds the ones that don't line up ("breaks"), and ranks them by how much money is involved.

[Sample report](https://mightjason.github.io/reports/trade-recon.html)

My first internship was on post-trade data at DTCC, and this is a simplified, from-scratch version of the kind of problem I saw there. Everything here is synthetic data. No code or data from work.

## The problem

The two files describe the same trades but don't look the same. The custodian file uses different column names, `B`/`S` instead of `BUY`/`SELL`, `YYYYMMDD` dates, lowercase references without the dash (`trd000123`), and prices as text with occasional rounding differences. Some confirmations come in with no reference at all.

## How it works

1. Normalize the custodian file into the internal format.
2. Match by trade reference.
3. For confirmations with no usable reference, match on ISIN + side + quantity + trade date.
4. Compare each matched pair field by field. Prices have a $0.001 tolerance so rounding doesn't show up as a break.
5. Anything left unmatched on either side is a break, and so are duplicate confirmations.

Break types: missing at custodian, not booked internally, quantity, price, settlement date, buy/sell mismatch, duplicate. Each one gets a severity and a dollar exposure so the worst ones are at the top of the report.

## Testing

`recon/generate.py` creates the two files and injects a known set of breaks, which it writes to `truth.json`. It also adds noise that should *not* be flagged (small price rounding, missing references). The tests check that the engine reports exactly the injected breaks.

On the default dataset (5,000 trades, 150 injected breaks) it finds all 150 with no false positives. I also ran it on five 20,000-trade datasets with different seeds and got the same result each time (600/600). 20k trades takes about 2 seconds.

## A bug I hit

The first version found 149/150 and had 4 false positives. The reference-less matching was ambiguous. Two trades can have the same ISIN, side, quantity and date, and when one of them was missing at the custodian, a confirmation for the other one sometimes got paired with the wrong trade. That hid a real break and created fake ones.

The fix was to rank candidate pairs by how close the prices are and assign them one-to-one, never reusing a trade or a confirmation (`_assign_one_to_one` in `engine.py`). There's a test for that case now.

## Running it

```bash
pip install -e ".[dev]"
python -m recon generate --trades 5000
python -m recon run --score       # writes reports/report.html, breaks.csv, summary.json
pytest
```

## What's missing

A real system would do the matching in a database, support per-counterparty tolerances, handle partial fills (one order confirmed as several executions), and track how long each break has been open.
