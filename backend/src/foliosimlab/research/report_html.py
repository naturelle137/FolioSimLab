# ruff: noqa: E501
"""Self-contained HTML representation of a calibration report."""

import html
import json
from importlib.resources import files
from typing import Any


def render(report: dict[str, Any]) -> str:
    labels = json.loads(
        files("foliosimlab.research").joinpath("calibration_de.json").read_text(encoding="utf-8")
    )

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
    return f"""<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(labels["title"])}</title><style>
:root{{--color-bg:#f5f7fa;--color-surface:#fff;--color-text:#10172e;--color-border:#c9d0dc;--space-4:1rem;--font-family:system-ui,sans-serif}} body{{margin:0;background:var(--color-bg);color:var(--color-text);font-family:var(--font-family);line-height:1.5}} main{{max-width:70rem;margin:auto;padding:var(--space-4)}} section{{background:var(--color-surface);padding:var(--space-4);margin-block:var(--space-4)}} .scroll{{overflow-x:auto}} table{{border-collapse:collapse;width:100%}} th,td{{text-align:left;padding:.5rem;border-bottom:1px solid var(--color-border)}} dd{{margin-bottom:.5rem}} </style></head><body><main><h1>{esc(labels["title"])}</h1><p>{esc(report["model"]["id"])} v{esc(report["model"]["version"])}</p><p>{esc(labels["disclaimer"])}</p><section><h2>{esc(labels["coverage"])}</h2><dl>{cover}</dl></section><section><h2>{esc(labels["reliability"])}</h2>{quantiles}</section><section><h2>{esc(labels["rankIc"])}</h2>{ic}</section></main></body></html>"""
