# ruff: noqa: E501
"""Self-contained HTML representation of a calibration report."""

import html
import json
from importlib.resources import files
from pathlib import Path
from typing import Any


def render(report: dict[str, Any]) -> str:
    assets = files("foliosimlab.research").joinpath("report_assets")
    if not assets.is_dir():
        assets = Path(__file__).resolve().parents[4] / "frontend" / "src"
    labels = json.loads(assets.joinpath("locales", "de.json").read_text(encoding="utf-8"))[
        "calibration"
    ]
    theme = assets.joinpath("theme", "light.css").read_text(encoding="utf-8")

    def esc(value: object) -> str:
        return html.escape(str(labels["unavailable"] if value is None else value))

    def table(headers: list[str], rows: list[list[object]]) -> str:
        head = "".join(f'<th scope="col">{esc(labels[h])}</th>' for h in headers)
        body = "".join(
            "<tr>" + "".join(f"<td>{esc(v)}</td>" for v in row) + "</tr>" for row in rows
        )
        return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'

    coverage = report["coverage"]
    cover = "".join(
        f"<dt>{esc(labels[k])}</dt><dd>{coverage[v]}</dd>"
        for k, v in [
            ("total", "total"),
            ("complete", "complete"),
            ("missingScore", "missing_score"),
            ("missingReturn", "missing_return"),
        ]
    )
    quantiles = table(
        ["quantile", "count", "meanScore", "meanReturn"],
        [
            [r["quantile"], r["count"], r["mean_score"], r["mean_return"]]
            for r in report["quantiles"]
        ],
    )
    ic = table(
        ["date", "count", "ic"], [[r["date"], r["count"], r["rank_ic"]] for r in report["rank_ic"]]
    )
    return f"""<!doctype html><html lang="de" data-theme="light"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(labels["title"])}</title><style>
{theme} body{{margin:0;background:var(--color-bg);color:var(--color-text);font-family:var(--font-family);line-height:var(--line-height)}} main{{max-width:70rem;margin:auto;padding:var(--space-4)}} section{{background:var(--color-surface);padding:var(--space-4);margin-block:var(--space-4)}} .scroll{{overflow-x:auto}} table{{border-collapse:collapse;width:100%}} th,td{{text-align:left;padding:var(--space-2);border-bottom:1px solid var(--color-border)}} dd{{margin-bottom:.5rem}} </style></head><body><main><h1>{esc(labels["title"])}</h1><p>{esc(report["model"]["id"])} v{esc(report["model"]["version"])}</p><p>{esc(labels["disclaimer"])}</p><section><h2>{esc(labels["coverage"])}</h2><dl>{cover}</dl></section><section><h2>{esc(labels["reliability"])}</h2>{quantiles}</section><section><h2>{esc(labels["rankIc"])}</h2>{ic}</section></main></body></html>"""
