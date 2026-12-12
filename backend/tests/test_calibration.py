"""Synthetic ranking calibration and CLI integration."""

import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import text

from foliosimlab.app import cli
from foliosimlab.research.calibration import calibration
from foliosimlab.research.models import ModelRegistry
from test_models import add, reg  # noqa: F401, F811


def rows() -> list[dict[str, str]]:
    return [
        {"date": f"2020-01-{day:02}", "instrument": f"i{i}", "score": str(i), "return": str(i)}
        for day in range(1, 11)
        for i in range(10)
    ]


def test_ordered_and_missing() -> None:
    data = rows() + [{"date": "2020-01-01", "instrument": "missing", "score": "", "return": ""}]
    result = calibration(data)
    assert result["coverage"] == {
        "total": 101,
        "complete": 100,
        "missing_score": 1,
        "missing_return": 1,
    }
    assert [float(q["mean_return"]) for q in result["quantiles"]] == [0.5, 2.5, 4.5, 6.5, 8.5]
    assert all(r["rank_ic"] == 1 for r in result["rank_ic"])
    assert result == calibration(list(reversed(data)))


def test_flat_randomized_returns_and_ties() -> None:
    data = rows()
    for i, row in enumerate(data):
        row["return"] = str((i // 10 + i % 10) % 10)
    result = calibration(data)
    assert all(abs(float(q["mean_return"]) - 4.5) < 0.001 for q in result["quantiles"])
    for row in data:
        row["score"] = "1"
    result = calibration(data)
    assert all(r["rank_ic"] is None for r in result["rank_ic"])
    assert sum(q["count"] > 0 for q in result["quantiles"]) == 1
    with pytest.raises(ValueError):
        calibration(data + [data[0]])


def test_cli_report(
    reg: ModelRegistry,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add(reg)
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    import csv

    source = tmp_path / "input.csv"
    with source.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["date", "instrument", "score", "return"])
        writer.writeheader()
        writer.writerows(rows())
    args = ["research", "models", "calibration", "ridge", "1", "--input", str(source)]
    assert cli.main(args) == 0
    assert cli.main(args) == 0
    with reg._engine.connect() as c:
        records = c.execute(
            text("select path, sha256, html_path, html_sha256 from model_calibration")
        ).all()
    assert len(records) == 1
    path, sha, html_path, html_sha = records[0]
    assert hashlib.sha256((tmp_path / path).read_bytes()).hexdigest() == sha
    assert hashlib.sha256((tmp_path / html_path).read_bytes()).hexdigest() == html_sha
    assert json.loads((tmp_path / path).read_text())["model"]["id"] == "ridge"
    assert "Kalibrierungsbericht" in (tmp_path / html_path).read_text()


def test_html_embeds_current_canonical_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from foliosimlab.research import report_html

    source = Path(__file__).resolve().parents[2] / "frontend" / "src"
    assets = tmp_path / "report_assets"
    (assets / "locales").mkdir(parents=True)
    (assets / "theme").mkdir()
    locale = json.loads((source / "locales/de.json").read_text(encoding="utf-8"))
    locale["calibration"]["title"] = "Changed <title>"
    (assets / "locales/de.json").write_text(json.dumps(locale), encoding="utf-8")
    theme = (source / "theme/light.css").read_text(encoding="utf-8").replace("#f5f7fa", "#abcdef")
    (assets / "theme/light.css").write_text(theme, encoding="utf-8")
    monkeypatch.setattr(report_html, "files", lambda _: tmp_path)
    report = calibration(rows())
    report["model"] = {"id": "synthetic", "version": 1}
    rendered = report_html.render(report)
    assert "Changed &lt;title&gt;" in rendered
    assert "#abcdef" in rendered
    assert 'data-theme="light"' in rendered
