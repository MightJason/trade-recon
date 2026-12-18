# 🏦 Trade Recon

**A post-trade reconciliation pipeline: match internal trade bookings against custodian confirmations, find every break, and rank them by dollar exposure.**

[![CI](https://github.com/MightJason/trade-recon/actions/workflows/ci.yml/badge.svg)](https://github.com/MightJason/trade-recon/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**[▶ See a sample report](https://mightjason.github.io/reports/trade-recon.html)**

## The problem

After a trade executes, at least two systems record it: the firm's own booking system, and the custodian or counterparty that confirms it. They should agree. When they don't (a missing trade, a wrong quantity, a flipped buy/sell), that's a **break**. Unresolved breaks become failed settlements, fines, and real money lost.

The hard part isn't comparing two rows. It's that the files **don't look alike**:

| | Internal system | Custodian file |
|---|---|---|
| Reference | `TRD-000123` | `trd000123`, or sometimes blank |
| Side | `BUY` / `SELL` | `B` / `S` |
| Dates | `2026-11-02` | `20261102` |
| Price | number | text, with rounding differences |

## Results

On 5,000 trades with 150 injected breaks:

| Metric | Result |
|---|---|
| Breaks found | **150 / 150** (100% recall) |
| False alarms | **0** (100% precision) |
| Matched by reference | 4,878 |
| Matched on economics (no reference on the confirmation) | 100 |
| Clean match rate | 97.4% |
| Runtime | ~0.5 s for 5,000 trades, ~2 s for 20,000 |

I also ran 5 more random datasets of 20,000 trades each: **600/600 breaks found every time, zero false alarms.**

## How it works

```
internal.csv ─┐
              ├─► 1. normalize ─► 2. match ─► 3. compare ─► 4. report
custodian.csv ┘      formats       by ref,      field by      breaks.csv
                     refs, dates   then on      field, with   summary.json
                     B/S → BUY     economics    tolerance     report.html
```

1. **Normalize.** Map the custodian's columns and conventions onto the internal schema.
2. **Match.**
   - **Pass 1:** by trade reference.
   - **Pass 2:** confirmations with no usable reference are matched on *economics*: same ISIN, side, quantity, and trade date.
3. **Compare** every matched pair: quantity, price (with a $0.001 tolerance, so rounding noise doesn't create false breaks), settlement date, side.
4. **Report** whatever is left unmatched on either side, plus duplicates. Each break gets a severity and a **notional exposure**, so the riskiest ones are investigated first.

### Break types

| Break | Severity | Exposure counted as |
|---|---|---|
| Missing at custodian | High | full trade value |
| Not booked internally | High | full trade value |
| Buy/sell mismatch | High | 2× trade value (both positions are wrong) |
| Quantity mismatch | High | quantity difference × price |
| Price mismatch | Medium | price difference × quantity |
| Settlement date mismatch | Medium | trade value |
| Duplicate confirmation | Medium | trade value |

## A bug worth explaining

The first version scored 149/150 with 4 false alarms. The cause: **economic matching was ambiguous.** Two trades can be identical on ISIN, side, quantity, and date, for example two 1,000-share Apple buys on the same day. When one of them was missing at the custodian, a reference-less confirmation for the *other* got paired with the wrong trade. That hid one real break and created three fake ones.

The fix ([`_assign_one_to_one`](recon/engine.py)): rank all candidate pairs by how close their prices are, then accept pairs best-first, never reusing a trade or a confirmation. There's a regression test for this exact case.

## Testing approach

All data is **synthetic** ([`generate.py`](recon/generate.py)). It uses real ISINs and fake counterparties, and every injected break is recorded in `truth.json`. The generator also adds noise that must **not** be flagged: price rounding inside tolerance, and confirmations missing their reference. So the tests check that the engine finds **exactly** the injected breaks: no misses and no false alarms, across several random seeds.

## Run it

```bash
git clone https://github.com/MightJason/trade-recon
cd trade-recon
pip install -e ".[dev]"

python -m recon generate --trades 5000     # data/internal.csv, custodian.csv, truth.json
python -m recon run --score                # reports/report.html, breaks.csv, summary.json
pytest
```

## What a production version would add

- Load into PostgreSQL and do the matching in SQL, with indexes on the match keys
- Tolerances configured per asset class and per counterparty
- Track break aging (days open) and the workflow to resolve them
- Partial fills: one order confirmed as several smaller executions (many-to-one matching)

## License

MIT. All trade data is synthetic.
