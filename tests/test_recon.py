import pandas as pd
import pytest

from recon import reconcile, score
from recon.__main__ import main
from recon.engine import normalize_ref
from recon.generate import BREAK_TYPES, generate


def internal_row(**overrides) -> dict:
    row = {
        "trade_id": "TRD-000001", "trade_date": "2026-11-02", "settle_date": "2026-11-03",
        "isin": "US0378331005", "side": "BUY", "quantity": 1000, "price": 190.1234,
        "counterparty": "ATLAS MARKETS", "account": "FUND-ALPHA",
    }
    return {**row, **overrides}


def custodian_row(**overrides) -> dict:
    row = {
        "ext_ref": "trd000001", "sec_id": "US0378331005", "bs": "B", "qty": 1000, "px": "190.1234",
        "trd_dt": "20261102", "stl_dt": "20261103", "cpty": "Atlas Markets",
    }
    return {**row, **overrides}


def run(internal: list[dict], custodian: list[dict]):
    return reconcile(pd.DataFrame(internal), pd.DataFrame(custodian))


def types(result) -> list[str]:
    return sorted(b.break_type for b in result.breaks)


# --------------------------------------------------------------------- normalization
@pytest.mark.parametrize("raw, expected", [
    ("trd000123", "TRD-000123"),
    ("TRD-000123", "TRD-000123"),
    ("  trd-42 ", "TRD-000042"),
    ("", None),
    (None, None),
    ("XYZ-1", None),
])
def test_normalize_ref(raw, expected):
    assert normalize_ref(raw) == expected


def test_perfect_match_has_no_breaks():
    result = run([internal_row()], [custodian_row()])
    assert result.breaks == []
    assert result.summary()["clean_match_rate"] == 1.0


# --------------------------------------------------------------------- each break type
@pytest.mark.parametrize("cust_change, expected", [
    ({"qty": 1100}, "quantity_mismatch"),
    ({"px": "192.0000"}, "price_mismatch"),
    ({"stl_dt": "20261104"}, "settle_date_mismatch"),
    ({"bs": "S"}, "side_mismatch"),
])
def test_field_breaks(cust_change, expected):
    assert types(run([internal_row()], [custodian_row(**cust_change)])) == [expected]


def test_price_rounding_within_tolerance_is_not_a_break():
    assert run([internal_row()], [custodian_row(px="190.1235")]).breaks == []


def test_missing_on_each_side():
    result = run([internal_row()], [custodian_row(ext_ref="trd000002")])
    assert types(result) == ["missing_at_custodian", "missing_internally"]


def test_duplicate_confirmation():
    assert types(run([internal_row()], [custodian_row(), custodian_row()])) == ["duplicate_at_custodian"]


def test_side_mismatch_exposure_counts_both_legs():
    brk = run([internal_row()], [custodian_row(bs="S")]).breaks[0]
    assert brk.notional_impact == pytest.approx(2 * 1000 * 190.1234, rel=1e-6)


# --------------------------------------------------------------------- matching without references
def test_confirmation_without_reference_matches_on_economics():
    result = run([internal_row()], [custodian_row(ext_ref="")])
    assert result.breaks == []
    assert result.matched_by_economics == 1


def test_ambiguous_economic_match_picks_closest_price():
    # Two identical-looking trades; only the second is confirmed (with no reference).
    trades = [internal_row(trade_id="TRD-000001", price=190.00), internal_row(trade_id="TRD-000002", price=191.50)]
    result = run(trades, [custodian_row(ext_ref="", px="191.5000")])
    assert [(b.break_type, b.trade_id) for b in result.breaks] == [("missing_at_custodian", "TRD-000001")]


# --------------------------------------------------------------------- end to end
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_finds_exactly_the_injected_breaks(seed):
    data = generate(n_trades=3000, seed=seed)
    result = reconcile(data.internal, data.custodian.astype({"ext_ref": str}))
    s = score(result, data.truth)
    assert s["missed"] == [] and s["false_alarms"] == []
    assert {t["break_type"] for t in data.truth} == set(BREAK_TYPES)


def test_cli_end_to_end(tmp_path, capsys):
    assert main(["generate", "--trades", "1000", "--out", str(tmp_path / "data")]) == 0
    code = main(["run", "--internal", str(tmp_path / "data/internal.csv"),
                 "--custodian", str(tmp_path / "data/custodian.csv"),
                 "--out", str(tmp_path / "reports"), "--score"])
    assert code == 0
    for name in ["breaks.csv", "summary.json", "report.html"]:
        assert (tmp_path / "reports" / name).exists()
    assert "precision 100.0%" in capsys.readouterr().out
