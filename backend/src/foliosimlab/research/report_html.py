# ruff: noqa: E501
"""Self-contained HTML representation of a calibration report."""

import html
import json
from importlib.resources import files
from pathlib import Path
from typing import Any


def _assets() -> Any:
    assets = files("foliosimlab.research").joinpath("report_assets")
    if not assets.is_dir():
        assets = Path(__file__).resolve().parents[4] / "frontend" / "src"
    return assets


def _page(section: str, lang: str = "de") -> tuple[dict[str, str], str, Any]:
    assets = _assets()
    labels = json.loads(assets.joinpath("locales", f"{lang}.json").read_text(encoding="utf-8"))[
        section
    ]
    theme = assets.joinpath("theme", "light.css").read_text(encoding="utf-8")

    def esc(value: object) -> str:
        return html.escape(str(labels["unavailable"] if value is None else value))

    return labels, theme, esc


def render(report: dict[str, Any], lang: str = "de") -> str:
    lang = lang if lang in {"de", "en"} else "de"
    labels, theme, esc = _page("calibration", lang)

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
    return f"""<!doctype html><html lang="{lang}" data-theme="light"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(labels["title"])}</title><style>
{theme} body{{margin:0;background:var(--color-bg);color:var(--color-text);font-family:var(--font-family);line-height:var(--line-height)}} main{{max-width:70rem;margin:auto;padding:var(--space-4)}} section{{background:var(--color-surface);padding:var(--space-4);margin-block:var(--space-4)}} .scroll{{overflow-x:auto}} table{{border-collapse:collapse;width:100%}} th,td{{text-align:left;padding:var(--space-2);border-bottom:1px solid var(--color-border)}} dd{{margin-bottom:.5rem}} </style></head><body><main><h1>{esc(labels["title"])}</h1><p>{esc(report["model"]["id"])} v{esc(report["model"]["version"])}</p><p>{esc(labels["disclaimer"])}</p><section><h2>{esc(labels["coverage"])}</h2><dl>{cover}</dl></section><section><h2>{esc(labels["reliability"])}</h2>{quantiles}</section><section><h2>{esc(labels["rankIc"])}</h2>{ic}</section></main></body></html>"""


_CSS = (
    "body{margin:0;background:var(--color-bg);color:var(--color-text);"
    "font-family:var(--font-family);line-height:var(--line-height)}"
    "main{max-width:70rem;margin:auto;padding:var(--space-4)}"
    "section{background:var(--color-surface);padding:var(--space-4);margin-block:var(--space-4)}"
    ".scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}"
    "th,td{text-align:left;padding:var(--space-2);border-bottom:1px solid var(--color-border)}"
)


def render_forecast(
    report: dict[str, Any], benchmark: dict[str, Any] | None = None, lang: str = "de"
) -> str:
    """Quantile forecast report (``research.forecast``) as a self-contained page.

    ``benchmark`` (``research.chronos_bench``) adds one clearly labelled overall row per
    matching horizon; it is never a gate input.
    """
    lang = lang if lang in {"de", "en"} else "de"
    labels, theme, esc = _page("forecast", lang)
    levels = [f"{q:g}" for q in report["quantiles"]]
    sections = []
    for h in report["horizons"]:
        intervals = sorted(h["overall"]["intervals"], key=float)
        heads = (
            [labels["fold"], labels["observations"], labels["crossings"]]
            + [f"{labels['pinball']} {q}" for q in levels]
            + [f"{labels['coverage']} {i}" for i in intervals]
            + [f"{labels['width']} {i}" for i in intervals]
        )

        def row(name: object, m: dict[str, Any], intervals: list[str] = intervals) -> list[object]:
            return (
                [name, m["n"], m["crossings_fixed"]]
                + [m["pinball"][q] for q in levels]
                + [m["intervals"][i]["coverage"] for i in intervals]
                + [m["intervals"][i]["width"] for i in intervals]
            )

        rows = [row(f["fold"], f) for f in h["folds"]] + [row(labels["overall"], h["overall"])]
        bench = next(
            (b for b in (benchmark or {}).get("horizons", []) if b["horizon"] == h["horizon"]),
            None,
        )
        if bench is not None and benchmark is not None:
            name = f"{labels['benchmark']} {benchmark['kind']}: {labels['notPitClean']}"
            rows.append(row(name, bench["overall"]))
        head = "".join(f'<th scope="col">{esc(t)}</th>' for t in heads)
        body = "".join("<tr>" + "".join(f"<td>{esc(v)}</td>" for v in r) + "</tr>" for r in rows)
        sections.append(
            f"<section><h2>{esc(labels['horizon'])} {esc(h['horizon'])}</h2>"
            f'<div class="scroll"><table><thead><tr>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></div></section>"
        )
    if "conformal" in report:
        sections.append(_conformal_html(report["conformal"], labels, esc))
    return (
        f'<!doctype html><html lang="{lang}" data-theme="light"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{esc(labels['title'])}</title><style>{theme} {_CSS}</style></head><body><main>"
        f"<h1>{esc(labels['title'])}</h1><p>{esc(report['model_id'])} · {esc(report['kind'])}</p>"
        f"<p>{esc(labels['disclaimer'])}</p>{''.join(sections)}</main></body></html>"
    )


def _conformal_html(c: dict[str, Any], labels: dict[str, str], esc: Any) -> str:
    gate = c["gate"]
    status = {
        "evaluated": labels["gatePassed"]
        if all(gate["results"].values())
        else labels["gateFailed"],
        "not_evaluated": labels["gateNotEvaluated"],
    }[gate["status"]]
    reason = f" ({esc(gate['reason'])})" if gate.get("reason") else ""
    heads = [
        "horizon",
        "nominal",
        "observations",
        "rawCoverage",
        "conformalCoverage",
        "band",
        "inBand",
    ]
    rows = [
        [
            r["horizon"], r["nominal"], r["n"], f"{r['raw_coverage']:.4f}",
            f"{r['conformal_coverage']:.4f}", f"{r['band'][0]:.4f} – {r['band'][1]:.4f}",
            labels["yes"] if r["in_band"] else labels["no"],
        ]
        for r in c["coverage"]
        if r["fold"] is None
    ]  # fmt: skip
    head = "".join(f'<th scope="col">{esc(labels[h])}</th>' for h in heads)
    body = "".join("<tr>" + "".join(f"<td>{esc(v)}</td>" for v in r) + "</tr>" for r in rows)
    return (
        f"<section><h2>{esc(labels['conformal'])}</h2>"
        f"<p>{esc(labels['gate'])}: {esc(status)}{reason}</p>"
        f'<div class="scroll"><table><thead><tr>{head}</tr></thead>'
        f"<tbody>{body}</tbody></table></div></section>"
    )
