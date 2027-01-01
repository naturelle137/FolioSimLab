<p align="center"><img src="assets/brand/foliosimlab-logo.svg" alt="FolioSimLab" width="560"></p>

**Deutsch** · [English](README.en.md)

# FolioSimLab – Open Investment Simulation Laboratory

FolioSimLab ist ein freies, nicht-kommerzielles Open-Source-Programm, in dem
virtuelle Anleger dauerhafte Aktien- und ETF-Depots mit echten Marktdaten,
realistischen deutschen Steuern und Gebühren, Sparplänen und Ausschüttungen
verwalten – und sich mit passiven Vergleichsdepots messen. Jede Entscheidung
wird begründet; „Nichts tun" ist eine vollwertige Option.

> **Keine Anlageberatung.** FolioSimLab ist ein Simulations- und Lernwerkzeug.
> Es führt niemals echte Orders aus.

## Eigenschaften (v1.5.0)
- Lokal, ohne Konto und ohne Cloud; Windows 11 (x64), macOS (Apple Silicon), Linux (x64)
- Installer **und** portable Version, bringt alle Abhängigkeiten mit
- Mehrere persistente virtuelle Depots, Backtest ab historischem Startdatum und Fortführung bis heute
- Bestehendes Depot übernehmen (ISIN, Anzahl, Durchschnittskosten; Formular, CSV, API, MCP), auch mit nicht handelbaren Positionen
- Eigene Instrumente per ISIN anlegen, ohne Marktdaten mit manuellen Kursen; US-Aktien des Startuniversums in EUR
- Deutsche Abgeltungsteuer, Sparer-Pauschbetrag, Verlusttöpfe, Teilfreistellung, Brokergebühren (Sparpläne für ETFs und Aktien getrennt), Vorabpauschale und ausländische Quellensteuer
- Steuerjahres-Bericht für das Echtdepot (ab Januar, HTML/CSV, keine Steuerberatung)
- Kennzahlen wie TWR, XIRR, CAGR, maximaler Drawdown, Sharpe
- Automatischer Tageslauf (Datenupdate und Fortführung), Datensicherung und Wiederherstellung, optionale Telegram-Benachrichtigungen
- Optionale Update-Prüfung (standardmäßig aus): höchstens einmal täglich eine anonyme Anfrage an die GitHub-Releases-API (`api.github.com`), zeigt „Version X verfügbar“; Installieren nur per Klick (Prüfsumme, Datensicherung, Zurück-Funktion) oder, falls erlaubt, automatisch
- Versionierte Strategie-Konfiguration mit Versionsverlauf
- Konzentrations- und Währungsrisiko für Depotpositionen; optionale ETF-Durchschau anhand selbst importierter Bestände
- Forschungswerkzeuge mit zeitpunktbezogenen Daten, Feature-Snapshots, Walk-forward-Tests und versionierten Vergleichs- und Freigaberegeln
- Optionales lokales Sprachmodell (Ollama oder llama.cpp auf 127.0.0.1, nur Modelle mit Apache-2.0-/MIT-Gewichten): optional, lokal, keine Cloud, nie für Kernfunktionen nötig
- Krisenregeln (beobachten / prüfen / handeln) als Teil der versionierten Strategie
- Kontrafaktische Analyse: Portfolio ab einem Datum mit alternativem Entscheidungspfad nachrechnen (nichts tun, andere Strategie, Entscheidung auslassen); die echte Historie bleibt unverändert
- Strategie-Varianten: Parameterraster, Übernahme nur über vorab festgelegte Out-of-sample-Freigaberegeln nach Kosten und Steuern
- Wahrscheinlichkeitsprognosen: Quantil-Modelle im Walk-forward, konforme Kalibrierung mit Abdeckungsprüfung, Chronos-2 nur als Benchmark (nicht PIT-sauber, optional) und Prognoseansicht
- Vergleichsberichte: alle simulierten Depots und passiven Benchmarks im selben Zeitraum nach Kosten und Steuern, Export als Markdown/HTML
- Portfolio-Optimierung (minimale Varianz, Mittelwert-Varianz) als reiner Vorschlag, ohne Orders (optional: `optimise`)
- ESEF/iXBRL-Import (Arelle) und Wissensansicht: Dokumente, Volltextsuche, Fakten mit Quellenzitat; Entscheidungserklärungen mit festem Textbaustein als Rückfall
- Mehrere Sparpläne je Depot: Instrument, Rate, Tag, Startmonat, Pause und Ende, später als neue Version änderbar
- Entnahmeplanung (Simulation): fester Betrag, Prozent des Depotwerts oder indexierter Betrag, finanziert durch anteilige Verkäufe nach Gebühren und deutscher Steuer; Jahresbericht der Entnahmen; Monte-Carlo-Projektion mit Reichweite, Erfolgswahrscheinlichkeit und optionaler Steuer auf Entnahmen
- MCP-Server für KI-Assistenten
- Oberfläche auf Deutsch und Englisch (Sprachumschaltung); Designs hell, dunkel, Hochkontrast (hell und dunkel) und System; WCAG 2.2 AA (axe-Prüfung); Einrichtung beim ersten Start; Daten bleiben bei Updates erhalten (automatische Sicherung vor der Migration)

## Screenshots
| Übersicht und Vergleich | Depot mit Entscheidungen |
|---|---|
| ![Übersicht](docs/screenshots/overview.png) | ![Depot](docs/screenshots/portfolio.png) |

(Synthetische Beispieldaten.)

## Status
Version 1.5.0 schließt das Steuerjahr ab: ab Januar gibt es den Jahressteuerbericht (Depot, Telegram, HTML/CSV), Alternativen erhalten nur Geld, wenn auch das Depot welches erhält, ein breiter Welt-ETF gilt nicht mehr als Klumpenrisiko, und eine Nachricht geht bei Internetausfall nicht mehr verloren. Daten aus v1.4.0 öffnen unverändert. Version 1.4.0 hält das Echtdepot auf dem Stand des Brokers: Sparpläne und Dividenden sind **erwartet**, bis du sie (auch gesammelt) bestätigst, Abweichungen zeigt der Abgleich mit dem Depotauszug, ein angenommener Vorschlag öffnet das vorausgefüllte Buchungsformular, und die Vorabpauschale-Abbuchung im Januar ist vorher bekannt. Daten aus v1.3.0 werden nach einer automatischen Sicherung umgestellt; bereits geschätzt gebuchte Dividenden eines Echtdepots werden dabei storniert. Version 1.3.0 stellt echte Depots zuerst dar, bucht echte Käufe, Verkäufe, Dividenden und einbehaltene Steuern, schlägt zum Jahresende, bei Konzentration, Krise und Nachkauf vor (nie ausgeführt), lässt Alternativen zum Depot mitlaufen und ergänzt tägliche und wöchentliche Depotnachrichten sowie die Aktualisierung per Klick. Daten ab v0.1.0 werden unterstützt; bei Schemaänderungen wird vorher gesichert. Version 1.2.9: Die CSV-Datei der Fondsbestände (ETF-Durchschau) wird auch so angenommen, wie ein deutsches Excel sie speichert; ein abgeschnittenes Dezimalkomma in Fondsbeständen und Marktdaten wird abgelehnt. Seit 1.2.8: Die CSV eines bestehenden Depots wird auch so angenommen, wie ein deutsches Excel sie speichert. Seit 1.2.7: Wöchentliche und monatliche Kurse gelten nicht mehr als tägliche; Risikokennzahlen, Zielprojektion und Optimierer sind dafür korrigiert. Seit 1.2.6: Später korrigierte Kurse ändern keine Werte bereits simulierter Tage mehr, und Zahlenfelder nehmen das Dezimalkomma. Seit 1.2.5: Eine gebuchte Vorabpauschale ändert sich durch später ergänzte oder korrigierte Kurse nicht mehr; Daten aus v1.2.4 und älter können ältere Versionen nach der Umstellung nicht mehr öffnen. Seit 1.2.0: echtes Depot übernehmen, eigene Instrumente und Sparpläne je Wertpapier. Daten aus v1.1.8 und älter werden nach einer automatischen Sicherung umgestellt; ältere Versionen können sie danach nicht mehr öffnen. Plan: [Roadmap](docs/roadmap.md) · [Vision](docs/vision.md) ·
[Architektur](docs/architecture.md) · [Änderungen](CHANGELOG.md).

## Download und Installation
Pakete für Windows x64 (Installer, portable ZIP), macOS arm64 (DMG) und Linux x64
(AppImage, tar.gz) samt `SHA256SUMS` unter
[Releases](https://github.com/naturelle137/FolioSimLab/releases).
Erststart-Hinweise (SmartScreen, Gatekeeper), Bedienung, MCP-Einrichtung, Grenzen und FAQ:
[Benutzerhandbuch (Deutsch)](docs/user-guide.de.md) · [User guide (English)](docs/user-guide.en.md). Paketdetails: [docs/packaging.md](docs/packaging.md). Barrierefreiheit (WCAG 2.2 AA): [docs/accessibility.md](docs/accessibility.md).

## Entwicklung
Siehe [AGENTS.md](AGENTS.md) und [Entwicklungsstrategie](docs/strategy.md).
Prüfungen lokal: `scripts/check.sh`; Schwachstellenprüfung der Laufzeit-Abhängigkeiten (Netzwerk nötig): `scripts/audit-deps.sh`.

## Lizenz
[EUPL-1.2](LICENSE). Marktdaten werden zur Laufzeit von Datenanbietern
bezogen und gelten deren Nutzungsbedingungen; sie sind nicht Teil dieses
Projekts.
