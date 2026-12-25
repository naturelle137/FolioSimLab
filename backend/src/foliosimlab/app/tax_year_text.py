"""The tax-year report (#405) as words: HTML and CSV export and the Telegram messages.

German unless the UI language is English; the same rows the depot page shows. Every export
says "keine Steuerberatung".
"""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal
from html import escape

from foliosimlab.app.tax_year import Country, NewYear, Report, Row

_DE = {
    "title": "Steuerjahr {year} abgeschlossen",
    "depot": "Depot „{name}“",
    "captured": "erfasst ab {date}",
    "captured_note": "Die Summen gelten erst ab diesem Tag, nicht für das ganze Steuerjahr.",
    "nothing": "Seit der Übernahme ist nichts Steuerpflichtiges passiert.",
    "not_modelled_year": "Die Steuerrechnung dieses Jahres ist nicht modelliert.",
    "history": "Verlusttöpfe, genutzter Pauschbetrag und Vorabpauschalen vor der Übernahme sind "
    "nicht erfasst.",
    "open": "Noch offen und in keiner Summe: {n} erwartete Dividenden oder Sparplanausführungen.",
    "data_until": "Depot nur bis {date} fortgeschrieben: Buchungen danach fehlen.",
    "disclaimer": "Keine Steuerberatung. Bitte mit der Jahressteuerbescheinigung des Brokers "
    "abgleichen.",
    "legend": "„vom Broker“: von dir nach der Abrechnung erfasst. „Schätzung“: von FolioSimLab "
    "berechnet.",
    "broker": "vom Broker",
    "estimate": "Schätzung",
    "na": "nicht modelliert",
    "not_recorded": "noch nicht erfasst",
    "column_section": "Abschnitt",
    "column_label": "Angabe",
    "column_amount": "Betrag (EUR)",
    "column_source": "Quelle",
    "s_sales": "Realisierte Gewinne und Verluste",
    "s_income": "Dividenden und Erträge",
    "s_withheld": "Einbehaltene Steuern",
    "s_foreign": "Ausländische Quellensteuer (§ 32d Abs. 5 EStG)",
    "s_allowance": "Sparer-Pauschbetrag bei diesem Broker",
    "s_carry": "Verlusttöpfe, Vortrag ins Folgejahr",
    "s_vorab": "Vorabpauschale {previous} (Zufluss Januar {year})",
    "s_notes": "Hinweise",
    "stock_gains": "Aktien: Gewinne",
    "stock_losses": "Aktien: Verluste",
    "stock_net": "Aktien: Saldo",
    "fund_gains": "Fonds: Gewinne (nach Teilfreistellung)",
    "fund_losses": "Fonds: Verluste (nach Teilfreistellung)",
    "fund_net": "Fonds: Saldo (nach Teilfreistellung)",
    "dividends_gross": "Dividenden brutto",
    "dividends_withholding": "Ausländische Quellensteuer auf Dividenden",
    "dividends_tax": "Deutsche Steuern auf Dividenden",
    "dividends_net": "Dividenden netto",
    "interest": "Zinsen",
    "other_taxable": "Sonstiger Topf: steuerpflichtige Erträge gesamt",
    "kapest": "Kapitalertragsteuer",
    "soli": "Solidaritätszuschlag",
    "church_tax": "Kirchensteuer",
    "allowance_total": "Freistellungsauftrag",
    "allowance_used": "Pauschbetrag genutzt",
    "allowance_unused": "Pauschbetrag ungenutzt",
    "stock_loss_carry": "Aktienverlusttopf",
    "other_loss_carry": "Sonstiger Verlusttopf",
    "vorab_amount": "Vorabpauschale",
    "vorab_taxable": "Steuerpflichtig nach Teilfreistellung",
    "vorab_debited": "Vom Broker abgebuchte Steuer",
    "outlook": "Ausblick: Vorabpauschale {year} etwa {amount}; sie zählt erst im Steuerjahr "
    "{next} (Schätzung).",
    "country": "{country}: einbehalten",
    "country_fund": "{country} (in Fonds): einbehalten",
    "country_unknown": "Land unbekannt",
    "creditable": "{country}: anrechenbar",
    "reclaimable": "{country}: beim Quellenstaat erstattbar",
    "export_hint": "Export als HTML oder CSV auf der Depotseite.",
    "footer": "Simulation, keine Anlageberatung. Keine Steuerberatung.",
    "reminder": "Depot „{name}“: Freistellungsauftrag {year} noch nicht bestätigt. Hinterlegt "
    "sind {amount} von {maximum} bei diesem Broker. Der Pauschbetrag beginnt neu, Verlusttöpfe "
    "gehen mit (Aktien {stock}, sonstige {other}). Bitte auf der Depotseite bestätigen.",
    "flag_late_distribution_year_not_modelled": "Nachgebuchte Fondsausschüttung zählt im "
    "Buchungsjahr",
    "flag_vorabpauschale_not_modelled": "Vorabpauschale nicht modelliert",
    "flag_vorabpauschale_start_price_late": "Vorabpauschale mit spätem Kurs zum Jahresanfang",
    "flag_withholding_credit_not_modelled": "Anrechnung ausländischer Quellensteuer nicht "
    "modelliert",
    "flag_withholding_refund_not_modelled": "Erstattung zu hoch einbehaltener Quellensteuer "
    "nicht gebucht",
    "flag_fees_in_acquisition_cost_not_modelled": "Gebühr ohne Order nicht in den "
    "Anschaffungskosten",
    "flag_spin_off_conditions_not_modelled": "Bedingungen der Abspaltung nicht geprüft",
    "flag_stock_merger_conditions_not_modelled": "Bedingungen des Aktientauschs nicht geprüft",
    "flag_fund_type_unknown_no_teilfreistellung": "Fondstyp unbekannt, keine Teilfreistellung",
    "flag_tax_rules_extrapolated": "Steuerregeln fortgeschrieben",
    "flag_opening_cost_basis_averaged": "Übernommene Positionen: Anschaffungskosten sind "
    "Durchschnittswerte",
    "flag_opening_acquisition_date_unknown": "Kaufdatum übernommener Positionen unbekannt",
    "flag_opening_prior_vorabpauschale_not_modelled": "Vorabpauschalen vor der Übernahme nicht "
    "berücksichtigt",
    "flag_opening_position_not_tradable": "Nicht handelbare Position im Depot",
    "flag_pre_2009_acquisition_not_modelled": "Bestandsschutz für Käufe vor 2009 nicht modelliert",
    "flag_pre_2018_fund_taxation_not_modelled": "Fondsbesteuerung vor 2018 nicht modelliert",
}
_EN = {
    "title": "Tax year {year} closed",
    "depot": 'Depot "{name}"',
    "captured": "captured from {date}",
    "captured_note": "The sums only start on that day, they are not the full tax year.",
    "nothing": "Nothing taxable happened since the take-over.",
    "not_modelled_year": "The tax calculation of this year is not modelled.",
    "history": "Loss pots, allowance used and Vorabpauschalen before the take-over are not "
    "recorded.",
    "open": "Still open and in no sum: {n} expected dividends or savings-plan executions.",
    "data_until": "Depot only advanced up to {date}: later bookings are missing.",
    "disclaimer": "Not tax advice. Please check against the broker's annual tax certificate.",
    "legend": '"from the broker": entered by you from a statement. "estimate": calculated by '
    "FolioSimLab.",
    "broker": "from the broker",
    "estimate": "estimate",
    "na": "not modelled",
    "not_recorded": "not recorded yet",
    "column_section": "Section",
    "column_label": "Item",
    "column_amount": "Amount (EUR)",
    "column_source": "Source",
    "s_sales": "Realised gains and losses",
    "s_income": "Dividends and income",
    "s_withheld": "Taxes withheld",
    "s_foreign": "Foreign withholding tax (§ 32d Abs. 5 EStG)",
    "s_allowance": "Saver's allowance at this broker",
    "s_carry": "Loss pots carried into the next year",
    "s_vorab": "Vorabpauschale {previous} (received January {year})",
    "s_notes": "Notes",
    "stock_gains": "Stocks: gains",
    "stock_losses": "Stocks: losses",
    "stock_net": "Stocks: net",
    "fund_gains": "Funds: gains (after partial exemption)",
    "fund_losses": "Funds: losses (after partial exemption)",
    "fund_net": "Funds: net (after partial exemption)",
    "dividends_gross": "Dividends gross",
    "dividends_withholding": "Foreign withholding tax on dividends",
    "dividends_tax": "German taxes on dividends",
    "dividends_net": "Dividends net",
    "interest": "Interest",
    "other_taxable": "Other pot: taxable income in total",
    "kapest": "Capital gains tax (KapESt)",
    "soli": "Solidarity surcharge",
    "church_tax": "Church tax",
    "allowance_total": "Exemption order",
    "allowance_used": "Allowance used",
    "allowance_unused": "Allowance unused",
    "stock_loss_carry": "Stock loss pot",
    "other_loss_carry": "Other loss pot",
    "vorab_amount": "Vorabpauschale",
    "vorab_taxable": "Taxable after partial exemption",
    "vorab_debited": "Tax debited by the broker",
    "outlook": "Outlook: Vorabpauschale {year} about {amount}; it counts in tax year {next} "
    "(estimate).",
    "country": "{country}: withheld",
    "country_fund": "{country} (inside funds): withheld",
    "country_unknown": "Country unknown",
    "creditable": "{country}: creditable",
    "reclaimable": "{country}: reclaimable from the source state",
    "export_hint": "Export as HTML or CSV on the depot page.",
    "footer": "Simulation, not investment advice. Not tax advice.",
    "reminder": 'Depot "{name}": exemption order {year} not confirmed yet. Recorded: {amount} of '
    "{maximum} at this broker. The allowance starts anew, loss pots are carried over (stocks "
    "{stock}, other {other}). Please confirm it on the depot page.",
    **{
        f"flag_{code}": code.replace("_", " ")
        for code in (
            "late_distribution_year_not_modelled",
            "vorabpauschale_not_modelled",
            "vorabpauschale_start_price_late",
            "withholding_credit_not_modelled",
            "withholding_refund_not_modelled",
            "fees_in_acquisition_cost_not_modelled",
            "spin_off_conditions_not_modelled",
            "stock_merger_conditions_not_modelled",
            "fund_type_unknown_no_teilfreistellung",
            "tax_rules_extrapolated",
            "opening_cost_basis_averaged",
            "opening_acquisition_date_unknown",
            "opening_prior_vorabpauschale_not_modelled",
            "opening_position_not_tradable",
            "pre_2009_acquisition_not_modelled",
            "pre_2018_fund_taxation_not_modelled",
        )
    },
}


def labels(lang: str) -> dict[str, str]:
    return _EN if lang == "en" else _DE


def _num(value: Decimal, lang: str) -> str:
    text = f"{value:,.2f}"
    if lang == "en":
        return text
    return text.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def _eur(value: Decimal | None, lang: str) -> str:
    m = labels(lang)
    if value is None:
        return m["na"]
    return f"€{_num(value, lang)}" if lang == "en" else f"{_num(value, lang)} €"


def _day(value: date, lang: str) -> str:
    return value.isoformat() if lang == "en" else value.strftime("%d.%m.%Y")


def _country(c: Country, lang: str) -> str:
    return c.country or labels(lang)["country_unknown"]


# (label, amount, source, text shown instead of an amount)
_Line = tuple[str, Decimal | None, str | None, str | None]


def _row_line(r: Row, lang: str) -> _Line:
    m = labels(lang)
    missing = m["not_recorded"] if r.key == "vorab_debited" else m["na"]
    if r.amount is None:
        return m[r.key], None, None, missing
    return m[r.key], r.amount, r.source, None


def _country_lines(c: Country, lang: str) -> list[_Line]:
    m, name = labels(lang), _country(c, lang)
    head = m["country_fund" if c.fund else "country"].format(country=name)
    out: list[_Line] = [(head, c.withheld, c.source, None)]
    for key, value in (("creditable", c.creditable), ("reclaimable", c.reclaimable)):
        source, text = ("estimate", None) if value is not None else (None, m["na"])
        out.append((m[key].format(country=name), value, source, text))
    return out


def tables(report: Report, lang: str) -> list[tuple[str, list[_Line]]]:
    """(heading, lines) of the report's sections, the countries among them."""
    m = labels(lang)
    out: list[tuple[str, list[_Line]]] = []
    for s in report.sections:
        heading = m[f"s_{s.key}"].format(year=report.year, previous=report.year - 1)
        out.append((heading, [_row_line(r, lang) for r in s.rows]))
        if s.key == "withheld" and report.countries:
            lines = [x for c in report.countries for x in _country_lines(c, lang)]
            out.append((m["s_foreign"], lines))
    return out


def statements(report: Report, lang: str) -> tuple[list[str], list[str]]:
    """(what stands above the figures, what stands below them)."""
    m = labels(lang)
    head = []
    if report.captured_from:
        head.append(m["captured"].format(date=_day(report.captured_from, lang)))
        head.append(m["captured_note"])
    if report.data_until:
        head.append(m["data_until"].format(date=_day(report.data_until, lang)))
    if report.nothing_taxable:
        head.append(m["nothing"])
    if not report.modelled:
        head.append(m["not_modelled_year"])
    foot = []
    if report.open_items:
        foot.append(m["open"].format(n=report.open_items))
    if report.vorab_outlook is not None:
        foot.append(
            m["outlook"].format(
                year=report.year,
                next=report.year + 1,
                amount=_eur(report.vorab_outlook, lang),
            )
        )
    if report.opening_history_unknown:
        foot.append(m["history"])
    return head, foot


def _notes(report: Report, lang: str) -> list[str]:
    m = labels(lang)
    return [m.get(f"flag_{code}", code) for code in report.notes]


def _title(report: Report, lang: str) -> str:
    return labels(lang)["title"].format(year=report.year)


def html(report: Report, lang: str) -> str:
    """One self-contained page: no script, no external resource."""
    m = labels(lang)
    head, foot = statements(report, lang)
    title = _title(report, lang)
    body = [f"<h1>{escape(title)}</h1>", f"<p>{escape(m['depot'].format(name=report.name))}</p>"]
    body += [f"<p><strong>{escape(x)}</strong></p>" for x in head]
    for heading, lines in tables(report, lang):
        rows = "".join(
            f"<tr><th scope='row'>{escape(label)}</th>"
            f"<td>{escape(text or _eur(amount, lang))}</td>"
            f"<td>{escape(m[source]) if source else ''}</td></tr>"
            for label, amount, source, text in lines
        )
        body.append(
            f"<h2>{escape(heading)}</h2><table><thead><tr><th>{escape(m['column_label'])}</th>"
            f"<th>{escape(m['column_amount'])}</th><th>{escape(m['column_source'])}</th></tr>"
            f"</thead><tbody>{rows}</tbody></table>"
        )
    if report.notes:
        items = "".join(f"<li>{escape(x)}</li>" for x in _notes(report, lang))
        body.append(f"<h2>{escape(m['s_notes'])}</h2><ul>{items}</ul>")
    body += [f"<p>{escape(x)}</p>" for x in foot]
    if report.sections:
        body.append(f"<p>{escape(m['legend'])}</p>")
    body.append(f"<p><strong>{escape(m['disclaimer'])}</strong></p>")
    style = (
        "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:48rem;padding:0 1rem}"
        "table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid;padding:.3rem;"
        "text-align:left}td:nth-child(2){text-align:right;white-space:nowrap}"
    )
    return (
        f"<!doctype html><html lang='{'en' if lang == 'en' else 'de'}'><head>"
        "<meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
        f"<title>{escape(title)}</title><style>{style}</style></head><body>"
        f"{''.join(body)}</body></html>"
    )


def _cell(value: str) -> str:
    """A spreadsheet must not read a name as a formula."""
    return f"'{value}" if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def as_csv(report: Report, lang: str) -> str:
    """Semicolon separated with a BOM, decimal comma in German (spreadsheets read it)."""
    m = labels(lang)
    head, foot = statements(report, lang)
    out = io.StringIO()
    w = csv.writer(out, delimiter=";", lineterminator="\r\n")
    w.writerow([_title(report, lang)])
    w.writerow([m["depot"].format(name=report.name)])
    for x in head:
        w.writerow([x])
    if report.sections:
        w.writerow([m[f"column_{k}"] for k in ("section", "label", "amount", "source")])
    for heading, lines in tables(report, lang):
        for label, amount, source, text in lines:
            shown = text if amount is None else _num(amount, lang)
            w.writerow([heading, _cell(label), shown, m[source] if source else ""])
    for x in [*_notes(report, lang), *foot]:
        w.writerow([x])
    if report.sections:
        w.writerow([m["legend"]])
    w.writerow([m["disclaimer"]])
    return "\ufeff" + out.getvalue()


def message(report: Report, lang: str) -> str:
    """The Telegram block of the closed year (the footer is added by the caller)."""
    m = labels(lang)
    head, foot = statements(report, lang)
    lines = [f"{_title(report, lang)} – {m['depot'].format(name=report.name)}", *head]
    for heading, rows in tables(report, lang):
        lines.append(f"{heading}:")
        for label, amount, source, text in rows:
            shown = text if amount is None else _eur(amount, lang)
            mark = f" ({m[source]})" if source else ""
            lines.append(f"- {label}: {shown}{mark}")
    lines += [*foot, m["export_hint"]]
    return "\n".join(lines)


def reminder(name: str, new: NewYear, lang: str) -> str:
    return labels(lang)["reminder"].format(
        name=name,
        year=new.year,
        amount=_eur(new.amount, lang),
        maximum=_eur(new.maximum, lang),
        stock=_eur(new.stock_loss_carry, lang),
        other=_eur(new.other_loss_carry, lang),
    )
