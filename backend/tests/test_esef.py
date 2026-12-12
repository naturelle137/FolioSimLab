"""ESEF/iXBRL import via Arelle, on a hand-written synthetic fixture (no network)."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from foliosimlab.app.cli import main
from foliosimlab.data import esef
from foliosimlab.data.observations import ObservationStatus, ObservationStore
from foliosimlab.data.ports import FundamentalProvider, ProviderError

FIX = Path(__file__).parent / "fixtures" / "esef"
PUB = datetime(2024, 4, 2, 8, 30, tzinfo=UTC)
LEI = "529900SYNTH00000TEST"


def _zip(path: Path, xhtml: str | None = None) -> Path:
    body = xhtml if xhtml is not None else (FIX / "report.xhtml").read_text(encoding="utf-8")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("pkg/META-INF/reportPackage.json", json.dumps({"documentInfo": {}}))
        z.writestr("pkg/reports/report.xhtml", body)
        z.writestr("pkg/reports/synth-ifrs.xsd", (FIX / "synth-ifrs.xsd").read_text("utf-8"))
    return path


def test_import_maps_values_and_skips_counted(tmp_path: Path) -> None:
    n, report = esef.import_report(tmp_path, FIX / "report.xhtml", "SYN", PUB)
    assert n == 7
    assert report.skipped == {"dimensions": 1, "unknown_concept": 1}
    store = ObservationStore(tmp_path)
    t = PUB + timedelta(days=1)
    expect = {
        "revenue": "1250500",
        "operating_cash_flow": "200250",
        "profit_loss": "-15500",
        "dividends_paid": "40000",
        "equity": "800000",
        "total_assets": "2100000",
        "shares_outstanding": "10000000",
    }
    for name, value in expect.items():
        r = store.as_of("SYN", name, t)
        assert r.observation is not None
        assert r.observation.value == Decimal(value)
        assert r.observation.observed_at == datetime(2023, 12, 31, tzinfo=UTC)
        assert r.observation.available_at == PUB
    rev = store.as_of("SYN", "revenue", t).observation
    assert rev is not None
    assert rev.unit == "EUR"
    assert rev.source_ref == f"{LEI}|report.xhtml|decimals=-3"
    shares = store.as_of("SYN", "shares_outstanding", t).observation
    assert shares is not None and shares.unit == "shares"


def test_available_at_is_honoured_not_period_end(tmp_path: Path) -> None:
    esef.import_report(tmp_path, FIX / "report.xhtml", "SYN", PUB)
    store = ObservationStore(tmp_path)
    after_period = datetime(2024, 1, 15, tzinfo=UTC)  # period ended, report not yet public
    assert store.as_of("SYN", "revenue", after_period).status is ObservationStatus.MISSING
    assert store.as_of("SYN", "revenue", PUB).status is not ObservationStatus.MISSING


def test_zip_package_and_provider_protocol(tmp_path: Path) -> None:
    pkg = _zip(tmp_path / "pkg.zip")
    p = esef.EsefFundamentalProvider(pkg, "SYN", PUB)
    assert isinstance(p, FundamentalProvider)
    rows = p.observations("SYN", datetime(2023, 1, 1).date(), datetime(2023, 12, 31).date())
    assert {r.field for r in rows} >= {"revenue", "equity"}
    assert p.capabilities().provider_id == "esef"


def test_restatement_is_later_revision_and_reimport_is_idempotent(tmp_path: Path) -> None:
    assert esef.import_report(tmp_path, FIX / "report.xhtml", "SYN", PUB)[0] == 7
    again, report = esef.import_report(tmp_path, FIX / "report.xhtml", "SYN", PUB)
    assert again == 0 and report.skipped["unchanged"] == 7
    restated = (FIX / "report.xhtml").read_text("utf-8").replace(">1,250.5<", ">1,260.5<")
    path = tmp_path / "restated.xhtml"
    path.write_text(restated, encoding="utf-8")
    later = PUB + timedelta(days=200)
    assert esef.import_report(tmp_path, path, "SYN", later)[0] == 1
    store = ObservationStore(tmp_path)
    old = store.as_of("SYN", "revenue", PUB + timedelta(days=1)).observation
    new = store.as_of("SYN", "revenue", later).observation
    assert old is not None and new is not None
    assert (old.value, new.value) == (Decimal("1250500"), Decimal("1260500"))


def test_non_annual_period_and_conflicting_duplicate_skipped(tmp_path: Path) -> None:
    src = (FIX / "report.xhtml").read_text("utf-8")
    half = src.replace(
        "<xbrli:startDate>2023-01-01</xbrli:startDate>",
        "<xbrli:startDate>2023-07-01</xbrli:startDate>",
        1,
    )
    path = tmp_path / "half.xhtml"
    path.write_text(half, encoding="utf-8")
    _, report = esef.import_report(tmp_path, path, "SYN", PUB)
    assert report.skipped["non_annual_period"] == 4  # all four flows use context d2023
    dup = src.replace(
        "<p>Goodwill:",
        '<p><ix:nonFraction name="ifrs-full:Equity" contextRef="i2023" unitRef="EUR" decimals="-3"'
        ' scale="3" format="ixt:num-dot-decimal">801</ix:nonFraction></p><p>Goodwill:',
    )
    path2 = tmp_path / "dup.xhtml"
    path2.write_text(dup, encoding="utf-8")
    _, report2 = esef.import_report(tmp_path / "d2", path2, "SYN", PUB)
    assert report2.skipped["conflicting_duplicate"] == 2
    assert ObservationStore(tmp_path / "d2").as_of("SYN", "equity", PUB).observation is None


def test_available_at_required_and_validated(tmp_path: Path) -> None:
    with pytest.raises(ProviderError) as e:
        esef.import_report(tmp_path, FIX / "report.xhtml", "SYN", None)
    assert e.value.key == "data.esef.available_at_missing"
    with pytest.raises(ProviderError) as e2:
        esef.parse_available_at("2024-04-02T08:30:00")
    assert e2.value.key == "data.esef.available_at_naive"
    assert esef.parse_available_at("2024-04-02") == datetime(2024, 4, 3, tzinfo=UTC)
    with pytest.raises(ProviderError) as e3:  # before the period end it describes
        esef.import_report(tmp_path, FIX / "report.xhtml", "SYN", datetime(2023, 6, 1, tzinfo=UTC))
    assert e3.value.key == "data.esef.available_before_period"
    with pytest.raises(ProviderError) as e4:
        esef.import_report(tmp_path, tmp_path / "nope.xhtml", "SYN", PUB)
    assert e4.value.key == "data.esef.file_missing"


def test_fetch_uses_date_added_and_cache(tmp_path: Path) -> None:
    listing = (FIX / "entity_synthetic.json").read_bytes()
    calls: list[str] = []
    buf = io.BytesIO()
    _zip(tmp_path / "src.zip")
    buf.write((tmp_path / "src.zip").read_bytes())

    def fake(url: str) -> bytes:
        calls.append(url)
        return listing if "/api/entities/" in url else buf.getvalue()

    data = tmp_path / "data"
    n, report = esef.fetch_reports(data, LEI, "SYN", fake)
    assert calls[0] == esef.ENTITY_URL.format(lei=LEI)
    assert n == 7  # second package carries identical numbers -> unchanged, not appended
    assert report.skipped["no_publication_time"] == 1
    assert (
        data / "cache" / "esef" / LEI / LEI / "2023-12-31" / "ESEF" / "DE" / "0" / "synth-2023.zip"
    ).is_file()
    r = ObservationStore(data).as_of("SYN", "revenue", datetime(2024, 4, 2, 8, 29, tzinfo=UTC))
    assert r.status is ObservationStatus.MISSING
    r2 = ObservationStore(data).as_of("SYN", "revenue", datetime(2024, 4, 2, 8, 31, tzinfo=UTC))
    assert r2.observation is not None
    before = len(calls)
    esef.fetch_reports(data, LEI, "SYN", fake)
    assert len(calls) == before + 1  # only the listing; packages come from cache
    with pytest.raises(ProviderError):
        esef.fetch_reports(data, "bad lei", "SYN", fake)
    with pytest.raises(ProviderError):
        esef.http_fetch("http://evil.example/x")


def test_cli_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    argv = ["data", "esef", "import", str(FIX / "report.xhtml"), "--entity", "SYN"]
    assert main([*argv, "--available-at", "2024-04-02T08:30:00+00:00"]) == 0
    assert "appended 7" in capsys.readouterr().out
    assert main(argv + ["--available-at", "nonsense"]) == 1
