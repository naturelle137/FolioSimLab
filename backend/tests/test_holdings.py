"""Golden tests for ETF look-through (synthetic holdings, hand-computed)."""

import os
import subprocess
import sys
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app import cli
from foliosimlab.app.server import create_app
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.holdings import HoldingsError, HoldingsStore, parse_holdings
from foliosimlab.perf.risk import Position, compute_risk
from foliosimlab.sim.config import SimConfig
from test_sim import NOW, bars, world

FIX = Path(__file__).parent / "fixtures" / "holdings"


def test_two_funds_sharing_a_constituent_aggregate(tmp_path: Path) -> None:
    w = world(tmp_path, ())
    for iid, isin in (("A", "IE0000000001"), ("B", "IE0000000002")):
        w.ledger.add_instrument(Instrument(iid, InstrumentType.ETF, "EUR", isin))
    store = HoldingsStore(w.engine)
    store.import_file("IE0000000001", FIX / "fund_a.csv", date(2021, 1, 1), "test:a")
    store.import_file("IE0000000002", FIX / "fund_b.csv", date(2021, 1, 1), "test:b")
    a, b = store.as_of("A", date(2021, 6, 1)), store.as_of("B", date(2021, 6, 1))
    r = compute_risk(
        [
            Position("A", D("600"), "EUR", "fund", None, "IE0000000001", a),
            Position("B", D("400"), "EUR", "fund", None, "IE0000000002", b),
        ],
        look_through=True,
    )
    # Fund A (600): Alpha .4->240, Beta .3->180, Gamma .2->120, unknown .1->60.
    # Fund B (400): Alpha .5->200, Delta .5->200. Alpha total 440 = 0.44.
    w_by = {p["instrument_id"]: p["weight"] for p in r["positions"]}
    assert w_by == {
        "XS0000000001": "0.440000",
        "XS0000000004": "0.200000",
        "XS0000000002": "0.180000",
        "XS0000000003": "0.120000",
        "unknown:A": "0.060000",
    }
    assert r["top_n"]["1"] == "0.440000"
    # HHI over known constituents only (unknown remainder excluded, so a lower bound):
    # .44^2 + .2^2 + .18^2 + .12^2 = .1936+.04+.0324+.0144 = .2804
    assert r["herfindahl"] == "0.280400"
    assert r["currency"] == {
        "GBP": "0.200000", "JPY": "0.120000", "USD": "0.440000", "EUR": "0.180000",
        "unknown": "0.060000",
    }  # fmt: skip
    assert r["sector"]["unknown"] == "0.180000"  # Gamma (.12) + remainder (.06)
    assert r["country"]["US"] == "0.440000"
    assert r["not_looked_through"] == [] and r["inconsistent_holdings"] == []
    assert r["holdings"][0] == {
        "instrument_id": "A", "as_of": "2021-01-01", "source": "test:a", "unknown": "0.100000"
    }  # fmt: skip
    assert r["asset_type"] == {"fund": "1.000000"}


def test_direct_holding_aggregates_with_constituent_by_isin() -> None:
    from foliosimlab.data.holdings import Constituent, HoldingsVersion

    h = HoldingsVersion(1, "F", date(2021, 1, 1), "s", (Constituent("X1", "x", D("1"), "EUR"),))
    r = compute_risk(
        [
            Position("F", D("500"), "EUR", "fund", None, None, h),
            Position("S", D("500"), "EUR", "equity", None, "X1"),
        ],
        look_through=True,
    )
    assert [(p["instrument_id"], p["weight"]) for p in r["positions"]] == [("X1", "1.000000")]
    assert r["herfindahl"] == "1.000000"


def test_missing_holdings_flagged_and_off_by_default() -> None:
    p = Position("A", D("100"), "USD", "fund")
    r = compute_risk([p], look_through=True)
    assert r["not_looked_through"] == ["A"] and r["currency"] == {"USD": "1.000000"}
    assert r["positions"][0]["look_through"] == "not_looked_through"


def test_weight_tolerance_and_inconsistent_sum() -> None:
    from foliosimlab.data.holdings import Constituent, HoldingsVersion

    def fund(*weights: str) -> Position:
        cs = tuple(Constituent(f"I{n}", None, D(x) / 100) for n, x in enumerate(weights))
        return Position("F", D("1000"), "EUR", "fund", None, None, HoldingsVersion(
            1, "F", date(2021, 1, 1), "s", cs))  # fmt: skip

    # 99.8 % is within +-0.5 %: rescaled to 100 %, no unknown.
    r = compute_risk([fund("49.9", "49.9")], look_through=True)
    assert [p["weight"] for p in r["positions"]] == ["0.500000", "0.500000"]
    assert r["holdings"][0]["unknown"] == "0.000000"
    # 90 %: 10 % remainder is unknown.
    r = compute_risk([fund("90")], look_through=True)
    assert r["sector"] == {"unknown": "1.000000"} and r["holdings"][0]["unknown"] == "0.100000"
    # 101 %: inconsistent, fund stays opaque and is flagged.
    r = compute_risk([fund("60", "41")], look_through=True)
    assert r["inconsistent_holdings"] == ["F"] and r["not_looked_through"] == ["F"]


def test_point_in_time_selection_and_immutable_versions(tmp_path: Path) -> None:
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("A", InstrumentType.ETF, "EUR", "IE0000000001"))
    store = HoldingsStore(w.engine)
    v1, _, created = store.import_file("IE0000000001", FIX / "fund_a.csv", date(2021, 1, 1), "s1")
    again = store.import_file("IE0000000001", FIX / "fund_a.csv", date(2021, 1, 1), "s1")
    assert created and again == (v1, 3, False)
    v2, _, _ = store.import_file("IE0000000001", FIX / "fund_b.csv", date(2021, 7, 1), "s2")
    assert store.as_of("A", date(2020, 12, 31)) is None  # nothing known yet
    assert store.as_of("A", date(2021, 6, 30)).id == v1  # type: ignore[union-attr]
    latest = store.as_of("A", date(2021, 7, 1))
    assert latest is not None and (latest.id, latest.source) == (v2, "s2")
    with w.engine.begin() as c, pytest.raises(Exception, match="immutable"):
        c.execute(text("UPDATE fund_holdings_version SET source='x'"))
    with w.engine.begin() as c, pytest.raises(Exception, match="immutable"):
        c.execute(text("DELETE FROM fund_holding"))


def test_parse_mapping_and_rejections(tmp_path: Path) -> None:
    f = tmp_path / "h.csv"
    f.write_text("Titel;Anteil\nAlpha;12.5%\nBeta;7\n", encoding="utf-8")
    rows = parse_holdings(f, {"name": "Titel", "weight": "Anteil"}, ";")
    assert [(c.name, c.weight) for c in rows] == [("Alpha", D("0.125")), ("Beta", D("0.07"))]
    for body, msg in (
        ("name,weight\nA,x\n", "invalid weight"),
        ("name,weight\nA,101\n", "outside"),
        ("name,weight\nA,1\nA,2\n", "duplicate"),
        ("name,weight\nA,60\nB,41\n", "more than 100.5"),
        ("name,weight\n", "no rows"),
        ("name,pct\nA,1\n", "needs a weight"),
    ):
        f.write_text(body, encoding="utf-8")
        with pytest.raises(HoldingsError, match=msg):
            parse_holdings(f)


@pytest.mark.parametrize(
    ("body", "msg"),
    (
        ("ISIN,Name,Weight\nX1,A,4,5\n", "line 2: more cells"),
        ("ISIN,Name,Weight\nX0,B,1\nX1,A,4,5,\n", "line 3: more cells"),
        # Unnamed trailing header columns do not make room for a value.
        ("ISIN,Name,Weight,,\nX1,A,4,5\n", "line 2: more cells"),
        ("ISIN,Name,Weight,Currency,Country\nX1,A,4,5,USD,US\n", "line 2: more cells"),
        # Empty last columns: the surplus cell is empty, the shift shows after the weight.
        ("ISIN,Name,Weight,Currency,Country\nX1,A,4,5,USD,\n", "line 2: number in the currency"),
        ("ISIN,Name,Weight,Currency\nX1,A,4,5\n", "line 2: number in the currency"),
        ("ISIN,Name,Weight,Sector\nX1,A,4,5,\n", "line 2: number in the sector"),
        ("Weight,Name,ISIN\n4,5,A,\n", "line 2: number in the name"),
    ),
)
def test_unquoted_decimal_comma_is_refused(tmp_path: Path, body: str, msg: str) -> None:
    f = tmp_path / "h.csv"
    f.write_text(body, encoding="utf-8")
    with pytest.raises(HoldingsError, match=msg):
        parse_holdings(f)


@pytest.mark.parametrize(
    "body",
    (
        "ISIN,Name,Weight\nX1,A,4,,\n",
        "ISIN,Name,Weight,,\nX1,A,4,,\n\n",
        "ISIN,Name,Weight,Currency\nX1,A,4,USD, ,\n",
        "ISIN,Name,Weight,Sector\nX1,A,4,45\n",  # numeric sector code, no surplus cell
        ",ISIN,Name,Weight\n0,X1,A,4\n",  # unnamed leading index column
        "ISIN,Name,Weight,Shares\nX1,A,4,100,\n",  # unused numeric column after the weight
    ),
)
def test_empty_trailing_cells_stay_accepted(tmp_path: Path, body: str) -> None:
    f = tmp_path / "h.csv"
    f.write_text(body, encoding="utf-8")
    assert [(c.isin, c.weight) for c in parse_holdings(f)] == [("X1", D("0.04"))]


def test_surplus_cells_are_refused_in_a_semicolon_file(tmp_path: Path) -> None:
    f = tmp_path / "h.csv"
    f.write_text("ISIN;Name;Gewicht\nX1;A;4,5;USD\n", encoding="cp1252")
    with pytest.raises(HoldingsError, match="line 2: more cells"):
        parse_holdings(f)


@pytest.mark.parametrize(
    ("body", "weight"),
    (
        ('ISIN,Name,Weight,Currency\nX1,A,"4,5",USD\n', "0.045"),  # quoted: nothing shifts
        # A ";" file cannot shift on a decimal comma: a numeric code stays a code.
        ("ISIN;Name;Gewicht;Sektor\nX1;A;4,5;45;\n", "0.045"),
    ),
)
def test_decimal_comma_that_cannot_shift_is_accepted(
    tmp_path: Path, body: str, weight: str
) -> None:
    f = tmp_path / "h.csv"
    f.write_text(body, encoding="utf-8")
    assert [(c.isin, c.weight) for c in parse_holdings(f)] == [("X1", D(weight))]


@pytest.mark.parametrize(
    ("body", "field"),
    (
        ("isin,name,weight,currency\nX1,A,4,5%\n", "currency"),
        ("isin,name,weight,currency,sector\nX1,A,4,5%,USD,\n", "currency"),
        ("isin,weight,sector\nX1,4,5%\n", "sector"),
        ("isin,name,weight,sector,country\nX1,A,4,5 %,Tech,\n", "sector"),
        ("name,weight,isin\nA,4,5%\n", "isin"),
        ("isin,weight,name\nX1,4,5 %\n", "name"),
        ("isin,name,weight,country\nX1,A,4,5%\n", "country"),
    ),
)
def test_unquoted_decimal_comma_with_percent_is_refused(
    tmp_path: Path, body: str, field: str
) -> None:
    f = tmp_path / "h.csv"
    f.write_text(body, encoding="utf-8")
    with pytest.raises(HoldingsError, match=f"line 2: number in the {field}"):
        parse_holdings(f)


@pytest.mark.parametrize(
    ("body", "weight"),
    (
        ("isin,name,weight,currency\nX1,A,4.5%,USD\n", "0.045"),
        ("isin,name,weight,currency\nX1,A,4.5 %,USD\n", "0.045"),
        ('isin,name,weight,currency\nX1,A,"4,5%",USD\n', "0.045"),
        ("isin;name;weight;currency\nX1;A;4,5%;USD\n", "0.045"),
        ("isin,name,weight,currency,sector\nX1,A,4.5%,,\n", "0.045"),
    ),
)
def test_percent_weights_that_cannot_shift_are_accepted(
    tmp_path: Path, body: str, weight: str
) -> None:
    f = tmp_path / "h.csv"
    f.write_text(body, encoding="utf-8")
    assert [(c.isin, c.weight) for c in parse_holdings(f)] == [("X1", D(weight))]


def test_percent_decimal_comma_stores_nothing(tmp_path: Path) -> None:
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("E", InstrumentType.ETF, "EUR", "IE0000000001"))
    f = tmp_path / "h.csv"
    f.write_text("isin,name,weight,currency\nX1,A,4,5%\n", encoding="utf-8")
    store = HoldingsStore(w.engine)
    with pytest.raises(HoldingsError, match="line 2: number in the currency"):
        store.import_file("IE0000000001", f, date(2021, 1, 1), "s")
    assert store.as_of("E", date(2021, 6, 1)) is None


def test_cli_refuses_a_cut_off_weight_and_stores_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("E", InstrumentType.ETF, "EUR", "IE0000000001"))
    f = tmp_path / "h.csv"
    f.write_text("ISIN,Name,Weight\nX1,A,4,5\n", encoding="utf-8")
    argv = ["data", "holdings", "import", "IE0000000001", str(f)]
    assert cli.main([*argv, "--as-of", "2021-01-01", "--source", "s"]) == 1
    assert "line 2: more cells than the header has columns" in capsys.readouterr().err
    assert HoldingsStore(w.engine).as_of("E", date(2021, 6, 1)) is None


def test_cli_import_and_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("E", InstrumentType.ETF, "EUR", "IE0000000001"))
    d1 = date(2021, 1, 4)
    bars(w, "E", {d1: "10"})
    cfg = SimConfig(
        ("E",), d1, D("1000"), strategy={"kind": "target_weights", "weights": {"E": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p")
    argv = ["data", "holdings", "import", "IE0000000001", str(FIX / "fund_a.csv")]
    # Holdings dated after the evaluation day (2021-01-04) are never used.
    assert cli.main([*argv, "--as-of", "2021-01-05", "--source", "later"]) == 0
    client = TestClient(create_app(tmp_path))
    later = client.get("/api/portfolios/p/risk?look_through=true").json()
    assert later["not_looked_through"] == ["E"] and later["holdings"] == []
    assert cli.main([*argv, "--as-of", "2021-01-01", "--source", "synthetic"]) == 0
    assert "imported: version 2, 3 rows" in capsys.readouterr().out
    assert cli.main([*argv[:3], "XX0", argv[4], "--as-of", "2021-01-01", "--source", "s"]) == 1
    plain = client.get("/api/portfolios/p/risk").json()
    assert plain["not_looked_through"] == ["E"] and "country" not in plain
    deep = client.get("/api/portfolios/p/risk?look_through=true").json()
    assert deep["not_looked_through"] == [] and deep["country"]["US"] == "0.400000"
    assert deep["holdings"][0]["source"] == "synthetic"


def test_unknown_remainders_of_different_funds_are_not_one_position() -> None:
    from foliosimlab.data.holdings import Constituent, HoldingsVersion

    def fund(i: str) -> Position:
        h = HoldingsVersion(1, i, date(2021, 1, 1), "s", (Constituent("X" + i, "x", D("0.5")),))
        return Position(i, D("500"), "EUR", "fund", None, None, h)

    r = compute_risk([fund("A"), fund("B")], look_through=True)
    keys = sorted(p["instrument_id"] for p in r["positions"])
    assert keys == ["XA", "XB", "unknown:A", "unknown:B"]
    # Each constituent is 25 %; unknown remainders (50 % total) never count as positions.
    assert r["top_n"]["1"] == "0.250000" and r["herfindahl"] == "0.125000"


def test_reimport_with_corrected_mapping_creates_new_version(tmp_path: Path) -> None:
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("A", InstrumentType.ETF, "EUR", "IE0000000001"))
    store = HoldingsStore(w.engine)
    f = tmp_path / "h.csv"
    f.write_text("a;b\nAlpha;10\nBeta;20\n", encoding="utf-8")
    d = date(2021, 1, 1)
    v1, _, _ = store.import_file("IE0000000001", f, d, "s", {"name": "a", "weight": "b"}, ";")
    v2, _, created = store.import_file("IE0000000001", f, d, "s", {"name": "b", "weight": "b"}, ";")
    assert created and v2 != v1 and store.as_of("A", d).id == v2  # type: ignore[union-attr]


ENGLISH = (
    "ISIN,Name,Weight %,Currency,Sector,Country\n"
    "XS0000000001,Münchener Rück,40.5,EUR,Versicherung,DE\n"
    "XS0000000002,Synthetic Beta,30,USD,tech,US\n"
)
SEMICOLON_COMMA = ENGLISH.replace(",", ";").replace("40.5", "40,5")
GERMAN_HEADER = "ISIN;Name;Gewichtung (%);Währung;Branche;Land\n"
GERMAN = GERMAN_HEADER + SEMICOLON_COMMA.split("\n", 1)[1]


def _write(path: Path, content: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(content.encode(encoding))
    return path


@pytest.mark.parametrize(
    ("content", "encoding", "delimiter"),
    [
        (SEMICOLON_COMMA, "utf-8", ";"),  # decimal comma with an explicit separator
        (ENGLISH.replace(",", ";"), "utf-8", None),  # ";" without --delimiter
        (GERMAN, "utf-8", None),  # German headers without --map
        (ENGLISH, "cp1252", None),
        (GERMAN.replace("\n", "\r\n"), "cp1252", None),
        (GERMAN.replace("\n", "\r\n"), "utf-8-sig", None),
        (ENGLISH.replace("\n", "\r\n"), "utf-8-sig", None),
    ],
)
def test_german_excel_file_equals_english_one(
    tmp_path: Path, content: str, encoding: str, delimiter: str | None
) -> None:
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("A", InstrumentType.ETF, "EUR", "IE0000000001"))
    store = HoldingsStore(w.engine)
    english = _write(tmp_path / "en.csv", ENGLISH)
    other = _write(tmp_path / "de.csv", content, encoding)
    d = date(2021, 1, 1)
    version, _, _ = store.import_file("IE0000000001", english, d, "s")
    assert parse_holdings(other, delimiter=delimiter) == parse_holdings(english)
    again = store.import_file("IE0000000001", other, d, "s", delimiter=delimiter)
    assert again == (version, 2, False)


@pytest.mark.parametrize(
    "header",
    [f"{name}{suffix}" for name in ("Gewicht", "Gewichtung") for suffix in ("", " %", " (%)")],
)
def test_german_weight_headers(tmp_path: Path, header: str) -> None:
    f = _write(tmp_path / "h.csv", f"Name;{header};Sektor;Standort\nA;5,12 %;Banken;at\n")
    (row,) = parse_holdings(f)
    assert (row.weight, row.sector, row.country) == (D("0.0512"), "Banken", "AT")


def test_english_headers_win_over_german(tmp_path: Path) -> None:
    f = _write(
        tmp_path / "h.csv",
        "Name;Gewichtung;Weight;Währung;Currency;Branche;Sector;Land;Country\n"
        "A;1;2;CHF;USD;de;en;DE;US\n",
    )
    (row,) = parse_holdings(f)
    got = (row.weight, row.currency, row.sector, row.country)
    assert got == (D("0.02"), "USD", "en", "US")


@pytest.mark.parametrize(
    ("cell", "weight"),
    [
        ("4,123", "0.04123"),
        ("4.123", "0.04123"),
        ("5,12 %", "0.0512"),
        ("5.12%", "0.0512"),
        ("100,0", "1"),
        ("0", "0"),
    ],
)
def test_weight_with_comma_or_point(tmp_path: Path, cell: str, weight: str) -> None:
    f = _write(tmp_path / "h.csv", f"name;weight\nA;{cell}\n")
    assert parse_holdings(f)[0].weight == D(weight)


@pytest.mark.parametrize(
    ("cell", "message"),
    [
        ("1.234,5", "invalid weight"),
        ("1,234.5", "invalid weight"),
        ("1,2,3", "invalid weight"),
        ("1.2.3", "invalid weight"),
        ("", "invalid weight"),
        ("-0,1", "outside"),
        ("100,1", "outside"),
    ],
)
def test_weight_refused_with_line(tmp_path: Path, cell: str, message: str) -> None:
    f = _write(tmp_path / "h.csv", f"name;weight\nA;1\nB;{cell}\n")
    with pytest.raises(HoldingsError, match=f"line 3: .*{message}"):
        parse_holdings(f)


def test_separator_and_file_rejections(tmp_path: Path) -> None:
    f = _write(tmp_path / "h.csv", "name;weight\nA;60\nB;40,6\n")
    with pytest.raises(HoldingsError, match="more than 100.5"):
        parse_holdings(f)
    # An explicit separator is never overridden.
    with pytest.raises(HoldingsError, match="needs a weight"):
        parse_holdings(f, delimiter=",")
    with pytest.raises(HoldingsError, match="needs a weight"):
        parse_holdings(_write(f, "name,weight\nA,1\n"), delimiter=";")
    # A "," file with ";" inside a header name stays a "," file.
    f = _write(f, "name,weight,note; remarks\nA,1,x\n")
    assert parse_holdings(f)[0].weight == D("0.01")
    # The missing mapped column is named for a ";" file too.
    with pytest.raises(HoldingsError, match="mapped column for 'country'"):
        parse_holdings(_write(f, "name;weight\nA;1\n"), {"country": "Staat"})
    mapped = _write(f, "Titel;Anteil\nA;1,5\n")
    assert parse_holdings(mapped, {"name": "Titel", "weight": "Anteil"})[0].weight == D("0.015")
    # 0x81 is undefined in Windows-1252; UTF-16 and a broken "UTF-8 with BOM" are neither.
    for data in (
        b"name,weight\n\x81\xfc,1\n",
        "name,weight\nA,1\n".encode("utf-16"),
        b"\xef\xbb\xbfname,weight\n\xfc,1\n",
    ):
        f.write_bytes(data)
        with pytest.raises(HoldingsError, match="UTF-8 or Windows-1252"):
            parse_holdings(f)


def test_cli_german_excel_file_gives_the_same_exposures(tmp_path: Path) -> None:
    """The real command in its own process, then the real risk endpoint."""
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("E", InstrumentType.ETF, "EUR", "IE0000000001"))
    d1 = date(2021, 1, 4)
    bars(w, "E", {d1: "10"})
    cfg = SimConfig(
        ("E",), d1, D("1000"), strategy={"kind": "target_weights", "weights": {"E": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p")
    client = TestClient(create_app(tmp_path))

    def run(path: Path) -> subprocess.CompletedProcess[bytes]:
        argv = [sys.executable, "-m", "foliosimlab.app.cli", "data", "holdings", "import"]
        argv += ["IE0000000001", str(path), "--as-of", "2021-01-01", "--source", "s"]
        env = {**os.environ, "FOLIOSIMLAB_DATA_DIR": str(tmp_path)}
        return subprocess.run(argv, env=env, capture_output=True, check=False)

    def risk() -> Any:
        return client.get("/api/portfolios/p/risk?look_through=true").json()

    bad = run(_write(tmp_path / "bad.csv", GERMAN.replace("40,5", "1.234,5"), "cp1252"))
    assert bad.returncode == 1 and b"line 2: invalid weight '1.234,5'" in bad.stderr
    assert risk()["not_looked_through"] == ["E"]  # nothing stored
    german = run(_write(tmp_path / "de.csv", GERMAN.replace("\n", "\r\n"), "cp1252"))
    assert german.returncode == 0 and b"imported: version 1, 2 rows" in german.stdout
    from_german = risk()
    english = run(_write(tmp_path / "en.csv", ENGLISH))
    assert english.returncode == 0 and b"unchanged: version 1, 2 rows" in english.stdout
    assert risk() == from_german
    assert from_german["country"] == {"DE": "0.405000", "US": "0.300000", "unknown": "0.295000"}
    names = [h["instrument_id"] for h in from_german["positions"]]
    assert names == ["XS0000000001", "XS0000000002", "unknown:E"]
