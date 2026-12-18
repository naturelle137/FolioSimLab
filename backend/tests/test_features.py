"""Feature snapshots: hand-computed values, no look-ahead, deterministic ids (synthetic data)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from foliosimlab.app.cli import main
from foliosimlab.data.observations import ObservationStore
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind, Observation
from foliosimlab.data.store import MarketStore
from foliosimlab.research.features import (
    build_snapshot,
    months_back,
    parse_config,
    read_manifest,
    read_snapshot,
)

FETCHED = datetime(2025, 1, 1, tzinfo=UTC)
D = date(2024, 3, 31)


def bar(iid: str, day: date, close: str, adj: str | None = "1") -> Bar:
    return Bar(iid, day, Decimal(close), None if adj is None else Decimal(adj), None, "syn", "t")


def seed(data: Path) -> None:
    m = MarketStore(data)
    start = date(2023, 1, 1)
    # LIN: one bar per calendar day, close = 100 + days since 2023-01-01, through 2024-04-02
    lin = [bar("LIN", start + timedelta(days=i), str(100 + i)) for i in range(458)]
    m.write_bars(lin, FETCHED)


def val(data: Path, sid: str, iid: str, feat: str, d: date = D) -> Decimal | None:
    (row,) = read_snapshot(data, sid, iid, feat, d)
    return row["value"]  # type: ignore[no-any-return]


def test_months_back_clamps() -> None:
    assert months_back(date(2024, 3, 31), 1) == date(2024, 2, 29)
    assert months_back(date(2024, 1, 15), 12) == date(2023, 1, 15)
    assert months_back(date(2024, 1, 15), 2) == date(2023, 11, 15)


def test_trailing_returns_exact(tmp_path: Path) -> None:
    seed(tmp_path)
    s = build_snapshot(tmp_path, ["LIN"], [D])
    # close = 100 + day index; 2024-03-31 = 455 -> 555; 2024-02-29 = 424 -> 524: 31/524
    assert val(tmp_path, s.snapshot_id, "LIN", "ret_1m") == Decimal("0.059160305344")
    # 2023-12-31 = 364 -> 464: 555/464 - 1 = 91/464
    assert val(tmp_path, s.snapshot_id, "LIN", "ret_3m") == Decimal("0.196120689655")
    # 2023-09-30 = 272 -> 372: 183/372
    assert val(tmp_path, s.snapshot_id, "LIN", "ret_6m") == Decimal("0.491935483871")
    # 2023-03-31 = 89 -> 189: 366/189
    assert val(tmp_path, s.snapshot_id, "LIN", "ret_12m") == Decimal("1.936507936508")
    # 12-1 momentum: 524/189 - 1 = 335/189
    assert val(tmp_path, s.snapshot_id, "LIN", "mom_12_1") == Decimal("1.772486772487")
    # no dividend / fundamentals data -> visible missing, never filled
    (row,) = read_snapshot(tmp_path, s.snapshot_id, "LIN", "dividend_yield_ttm", D)
    assert (row["status"], row["value"], row["reason"]) == ("missing", None, "no_dividend_data")
    (row,) = read_snapshot(tmp_path, s.snapshot_id, "LIN", "ocf_margin", D)
    assert (row["status"], row["reason"]) == ("missing", "no_observation")


def test_drawdown_vol_and_dividend_yield(tmp_path: Path) -> None:
    m = MarketStore(tmp_path)
    d = date(2024, 6, 30)
    m.write_bars(
        [bar("DD", date(2023, 6, 30), "100"), bar("DD", date(2023, 9, 30), "120"),
         bar("DD", date(2023, 12, 31), "60"), bar("DD", date(2024, 6, 30), "90")],
        FETCHED,
    )  # fmt: skip
    # prices alternate 100 / 110: returns +1/10 and -1/11, 30 each, so every deviation from
    # the mean is a = (1/10 + 1/11) / 2 = 21/220 and the sample variance is 60 * a^2 / 59
    vol = [bar("VOL", date(2024, 4, 1) + timedelta(days=i), "110" if i % 2 else "100")
           for i in range(61)]  # fmt: skip
    m.write_bars(vol, FETCHED)
    div = CorporateActionKind.DIVIDEND
    m.write_bars([bar("DIV", date(2023, 6, 30), "40"), bar("DIV", d, "50")], FETCHED)
    m.write_actions(
        [CorporateAction("DIV", date(2023, 6, 15), div, Decimal("0.4"), "syn", "t"),  # outside
         CorporateAction("DIV", date(2023, 12, 1), div, Decimal("0.5"), "syn", "t"),
         CorporateAction("DIV", date(2024, 3, 1), div, Decimal("0.5"), "syn", "t")],
        FETCHED,
    )  # fmt: skip
    s = build_snapshot(tmp_path, ["DD", "VOL", "DIV"], [d, date(2024, 5, 30), date(2024, 5, 31)])
    assert val(tmp_path, s.snapshot_id, "DD", "max_drawdown_12m", d) == Decimal("-0.5")
    assert val(tmp_path, s.snapshot_id, "DIV", "dividend_yield_ttm", d) == Decimal("0.02")
    a = Decimal(21) / 220
    got = val(tmp_path, s.snapshot_id, "VOL", "vol_60d", date(2024, 5, 31))
    assert got is not None and abs(got - (60 * a * a / 59).sqrt()) < Decimal("1e-10")
    # one return fewer than needed on the earlier date -> missing
    assert val(tmp_path, s.snapshot_id, "VOL", "vol_60d", date(2024, 5, 30)) is None
    assert val(tmp_path, s.snapshot_id, "DD", "max_drawdown_12m", date(2024, 5, 30)) is None


def test_split_in_window_and_missing_adjusted_close(tmp_path: Path) -> None:
    m = MarketStore(tmp_path)
    d = date(2024, 6, 30)
    m.write_bars([bar("S", date(2023, 6, 30), "40"), bar("S", d, "50", adj=None)], FETCHED)
    k = CorporateActionKind
    m.write_actions(
        [CorporateAction("S", date(2023, 12, 1), k.DIVIDEND, Decimal("1"), "p", "t"),
         CorporateAction("S", date(2024, 1, 2), k.SPLIT, Decimal("2"), "p", "t")],
        FETCHED,
    )  # fmt: skip
    s = build_snapshot(tmp_path, ["S"], [d], ["dividend_yield_ttm", "ret_12m"])
    rows = {r["feature"]: r for r in read_snapshot(tmp_path, s.snapshot_id)}
    assert rows["dividend_yield_ttm"]["reason"] == "split_in_window"
    assert rows["ret_12m"]["reason"] == "no_adjusted_close"
    assert rows["ret_12m"]["value"] is None


def test_dividend_reported_by_two_providers_counts_once(tmp_path: Path) -> None:
    m = MarketStore(tmp_path)
    d = date(2024, 6, 30)
    m.write_bars([bar("S", date(2023, 6, 30), "40"), bar("S", d, "50")], FETCHED)
    k = CorporateActionKind
    m.write_actions(
        [CorporateAction("S", date(2023, 12, 1), k.DIVIDEND, Decimal("1"), p, "t")
         for p in ("csv", "yahoo")],
        FETCHED,
    )  # fmt: skip
    s = build_snapshot(tmp_path, ["S"], [d], ["dividend_yield_ttm"])
    assert val(tmp_path, s.snapshot_id, "S", "dividend_yield_ttm", d) == Decimal("0.02")


def obs(field: str, value: str, observed: datetime, available: datetime) -> Observation:
    return Observation("FUN", field, Decimal(value), "USD", observed, available, "syn", "ref",
                       available)  # fmt: skip


def test_no_look_ahead_for_observations_and_bars(tmp_path: Path) -> None:
    d = date(2024, 6, 30)
    end = datetime(2024, 3, 31, tzinfo=UTC)
    store = ObservationStore(tmp_path)
    nxt = datetime(2024, 7, 1, tzinfo=UTC)
    store.append([obs("revenue", "200", end, datetime(2024, 6, 30, 12, tzinfo=UTC)),
                  obs("operating_cash_flow", "50", end, nxt)])  # fmt: skip
    # ocf becomes available one day after the decision date -> must not be used
    s = build_snapshot(tmp_path, ["FUN"], [d], ["ocf_margin"])
    (row,) = read_snapshot(tmp_path, s.snapshot_id)
    assert (row["status"], row["reason"]) == ("missing", "no_observation")
    # available on the decision date -> used: 50 / 200
    store.append([obs("operating_cash_flow", "50", end, datetime(2024, 6, 30, 23, tzinfo=UTC))])
    s2 = build_snapshot(tmp_path, ["FUN"], [d], ["ocf_margin"])
    assert val(tmp_path, s2.snapshot_id, "FUN", "ocf_margin", d) == Decimal("0.25")
    assert s2.snapshot_id != s.snapshot_id
    # period mismatch is flagged, not approximated
    store.append([obs("revenue", "300", datetime(2024, 6, 30, tzinfo=UTC),
                      datetime(2024, 6, 30, 1, tzinfo=UTC))])  # fmt: skip
    s3 = build_snapshot(tmp_path, ["FUN"], [d], ["ocf_margin"])
    (row,) = read_snapshot(tmp_path, s3.snapshot_id)
    assert row["reason"] == "period_mismatch"

    # bars after the decision date are ignored
    m = MarketStore(tmp_path)
    m.write_bars([bar("B", date(2023, 12, 31), "100"), bar("B", date(2024, 1, 31), "110")], FETCHED)
    a = build_snapshot(tmp_path, ["B"], [date(2024, 1, 31)], ["ret_1m"])
    m.write_bars([bar("B", date(2024, 2, 1), "1000")], FETCHED)
    b = build_snapshot(tmp_path, ["B"], [date(2024, 1, 31)], ["ret_1m"])
    assert a.snapshot_id == b.snapshot_id
    assert val(tmp_path, a.snapshot_id, "B", "ret_1m", date(2024, 1, 31)) == Decimal("0.1")


def test_deterministic_id_manifest_and_immutability(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    seed(a)
    seed(b)
    s1 = build_snapshot(a, ["LIN"], [D])
    s2 = build_snapshot(b, ["LIN"], [D])
    assert s1.snapshot_id == s2.snapshot_id and len(s1.snapshot_id) == 64
    again = build_snapshot(a, ["LIN"], [D])
    assert again.snapshot_id == s1.snapshot_id
    mf = read_manifest(a, s1.snapshot_id)
    assert mf["feature_versions"]["ret_1m"] == 1 and mf["code_version"]
    assert set(mf["input_fingerprints"]["LIN"]) == {"bars", "corporate_actions", "observations"}
    assert mf["input_fingerprints"] == s2.manifest["input_fingerprints"]
    # different dates -> different id; a changed bar changes the id
    assert build_snapshot(a, ["LIN"], [date(2024, 3, 30)]).snapshot_id != s1.snapshot_id
    MarketStore(b).write_bars([bar("LIN", date(2024, 3, 31), "556")], FETCHED)
    assert build_snapshot(b, ["LIN"], [D]).snapshot_id != s1.snapshot_id
    assert len(list((a / "features").glob("*.parquet"))) == 2


def test_input_validation(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown features"):
        build_snapshot(tmp_path, ["X"], [D], ["nope"])
    with pytest.raises(ValueError, match="empty"):
        build_snapshot(tmp_path, [], [D])
    with pytest.raises(ValueError, match="invalid snapshot id"):
        read_snapshot(tmp_path, "../x")


def test_parse_config_and_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                              capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    cfg = parse_config("universe: [A]\ndates: {start: 2024-01-01, end: 2024-01-10, step_days: 3}")
    assert [d.day for d in cfg.dates] == [1, 4, 7, 10]
    data = tmp_path / "data"
    seed(data)
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(data))
    cfile = tmp_path / "f.yaml"
    cfile.write_text("universe: [LIN]\ndates: ['2024-03-31']\nfeatures: [ret_1m]\n")
    assert main(["research", "features", "build", "--config", str(cfile)]) == 0
    sid = capsys.readouterr().out.split()[1]
    assert json.loads((data / "features" / f"{sid}.manifest.json").read_text())["rows"] == 1
    cfile.write_text("universe: [LIN]\ndates: ['2024-03-31']\nfeatures: [bogus]\n")
    assert main(["research", "features", "build", "--config", str(cfile)]) == 1
