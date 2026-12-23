"""Parsers of the broker's depot statement (#380): generic CSV, ING Depotübersicht."""

from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from foliosimlab.data.depot_export import DepotExportError, parse_depot_export

FIX = Path(__file__).parent / "fixtures" / "reconcile"


def test_ing_depotuebersicht_fixture() -> None:
    export = parse_depot_export((FIX / "ing_depotuebersicht.csv").read_text(encoding="utf-8"))
    assert (export.format, export.version, export.as_of) == (
        "ing-depotuebersicht", 1, date(2021, 4, 1),
    )  # fmt: skip
    a, b = export.positions
    # 12.5 x 19.20 = 240.00; German thousands point: "1.000" = 1000 units, 1000 x 10.50 = 10500.00
    assert (a.isin, a.quantity, a.avg_cost, a.total_cost) == (
        "DE000SYNTH01", D("12.5"), D("19.20"), D("240.00"),
    )  # fmt: skip
    assert (b.quantity, b.total_cost, b.name) == (D(1000), D("10500.00"), "Synthetic BBB")


def test_ing_with_total_cost_column_derives_the_average() -> None:
    text = "Stand;31.12.2020\nISIN;Name;Stück;Einstandswert;Währung\nDE000SYNTH01;A;3;100,00;EUR\n"
    pos = parse_depot_export(text).positions[0]
    assert (pos.total_cost, pos.avg_cost.quantize(D("0.0001"))) == (D("100.00"), D("33.3333"))


@pytest.mark.parametrize(
    "path,as_of",
    [("generic_semicolon.csv", None)],
)
def test_generic_german_excel(path: str, as_of: date | None) -> None:
    export = parse_depot_export((FIX / path).read_text(encoding="utf-8"))
    assert (export.format, export.as_of) == ("generic", as_of)
    assert export.positions[0].total_cost == D("200.00")


def test_generic_comma_file() -> None:
    export = parse_depot_export("isin,quantity,avg_cost\nDE000SYNTH01,2.5,10.10\n")
    assert export.positions[0].total_cost == D("25.25")


@pytest.mark.parametrize(
    "text,line,code",
    [
        ("name;value\na;1\n", 1, "format_unknown"),
        ("", 1, "empty"),
        ("isin,quantity,avg_cost\nDE000SYNTH01,x,10\n", 2, "quantity_format"),
        ("ISIN;Stück;Einstandskurs\nDE000SYNTH01;1;10,00\nXX;2;1,00\n", 3, "isin"),
        ("ISIN;Stück;Einstandskurs\nDE000SYNTH01;abc;10,00\n", 2, "quantity"),
        ("ISIN;Stück;Einstandskurs;Währung\nDE000SYNTH01;1;10,00;USD\n", 2, "currency"),
        ("ISIN;Stück;Einstandskurs\nDE000SYNTH01;1;n/a\n", 2, "avg_cost"),
        ("ISIN;Stück;Kurs\nDE000SYNTH01;1;1,00\n", 1, "cost_column"),
        ("isin,quantity,avg_cost\nA,1,1\nA,1,1\n", 1, "isin_duplicate"),
    ],
)
def test_refused_with_line_and_reason(text: str, line: int, code: str) -> None:
    with pytest.raises(DepotExportError) as exc:
        parse_depot_export(text)
    assert (exc.value.line, exc.value.code) == (line, code)
    assert str(exc.value) == f"reconcile.import_invalid:{line}:{code}"
