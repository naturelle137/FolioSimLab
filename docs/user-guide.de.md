# FolioSimLab – Benutzerhandbuch (v1.5.1)

> **Keine Anlageberatung.** FolioSimLab simuliert virtuelle Depots mit historischen
> Marktdaten. Es erteilt niemals echte Orders und stellt keine Verbindung zu Brokern her.
> Ergebnisse der Vergangenheit sagen nichts über künftige Erträge voraus; Steuer- und
> Gebührenmodelle sind Annahmen und keine Steuerberatung.

FolioSimLab läuft vollständig lokal: ohne Konto, ohne Cloud, ohne Telemetrie. Der
Server lauscht nur auf `127.0.0.1`.

## Inhalt
1. [Installation](#1-installation)
2. [Portabler Modus](#2-portabler-modus)
3. [Erster Start](#3-erster-start)
4. [Daten aktualisieren](#4-daten-aktualisieren)
5. [Depots anlegen](#5-depots-anlegen)
6. [Entscheidungen lesen](#6-entscheidungen-lesen)
7. [Einstellungen](#7-einstellungen)
8. [MCP für KI-Assistenten](#8-mcp-für-ki-assistenten)
9. [Grenzen](#9-grenzen)
10. [FAQ](#10-faq)
11. [Reproduzierbare Forschung](#11-reproduzierbare-forschung)
12. [Vergleichsbericht](#12-vergleichsbericht)
13. [Texte und Wissen](#13-texte-und-wissen)

## 1. Installation
Alle Pakete stehen auf der Seite [Releases](https://github.com/naturelle137/FolioSimLab/releases)
und bringen ihre Abhängigkeiten (Python, Oberfläche) mit. Version 1.2.0 bildet ein echtes Depot besser ab: bestehendes Depot übernehmen, eigene Instrumente, US-Aktien in EUR und Sparpläne je Wertpapier. Version 1.2.1 korrigiert Werte an Tagen, an denen eine Börse geschlossen ist. Version 1.2.2 korrigiert Renditekennzahlen (Ein- und Auszahlungen, Kosten des ersten Tages und von Geld, das in ein leeres Depot eingezahlt wird) und den Liquidationswert und ist bei langen Depots deutlich schneller. Version 1.2.3 lässt Entnahmepläne weiterlaufen, erklärt einen fehlenden Fondspreis zum Jahresende und sichert importierte Dokumente und Kennzahlen mit. Version 1.2.4 nennt in den Steuerhinweisen jeden Fonds, dem ein Preis zum Jahresbeginn fehlt. Version 1.2.5 lässt eine gebuchte Vorabpauschale unverändert, wenn Kurse später ergänzt oder korrigiert werden. Version 1.2.6 hält auch Liquidationswert, Positionstabelle, Risikokennzahlen, Handelsliste und Entnahmeprognose mit Steuer bei den Kursen des gespeicherten Werts und nimmt in Zahlenfeldern das Dezimalkomma an. Version 1.2.7 behandelt wöchentliche und monatliche Kurse nicht mehr als tägliche und korrigiert damit Risikokennzahlen, Zielprojektion und Optimierer. Version 1.2.8 nimmt die CSV eines bestehenden Depots auch so an, wie ein deutsches Excel sie speichert (`;`, Dezimalkomma, `TT.MM.JJJJ`). Version 1.2.9 nimmt auch die CSV der Fondsbestände so an und lehnt Zeilen mit einem abgeschnittenen Dezimalkomma ab. Frühere Versionen und ihre Korrekturen stehen im [Änderungsprotokoll](../CHANGELOG.md). Die Datei `SHA256SUMS` enthält die Prüfsummen aller Pakete:

    sha256sum -c SHA256SUMS --ignore-missing      # Linux
    shasum -a 256 -c SHA256SUMS --ignore-missing  # macOS

| System | Paket |
|---|---|
| Windows 11 (x64) | `FolioSimLab-<Version>-windows-x64-setup.exe` (Installer, ohne Administratorrechte) oder `…-windows-x64-portable.zip` |
| macOS (Apple Silicon) | `FolioSimLab-<Version>-macos-arm64.dmg` |
| Linux (x64) | `FolioSimLab-<Version>-linux-x64.AppImage` oder `…-linux-x64.tar.gz` |

Die Programme sind nicht von einer Zertifizierungsstelle signiert. Beim ersten Start
warnen Windows und macOS deshalb. Das ist erwartbar und nur einmal nötig.

### Windows (SmartScreen)
1. `…-setup.exe` ausführen. Erscheint „Der Computer wurde durch Windows geschützt",
   auf **Weitere Informationen** und dann **Trotzdem ausführen** klicken.
2. Der Installer installiert für den aktuellen Benutzer; Start über das Startmenü.
3. Für die Portable-Variante das ZIP entpacken und `FolioSimLab.exe` starten
   (siehe [Portabler Modus](#2-portabler-modus)).

Die Oberfläche nutzt WebView2, das unter Windows 11 vorinstalliert ist.

### macOS (Gatekeeper)
1. DMG öffnen und `FolioSimLab.app` nach „Programme" ziehen.
2. Beim ersten Start **Rechtsklick → Öffnen → Öffnen** wählen. Alternativ unter
   „Systemeinstellungen → Datenschutz & Sicherheit" ganz unten **Trotzdem öffnen**
   wählen.
3. Hilft beides nicht, im Terminal die Quarantäne-Markierung entfernen:
   `xattr -dr com.apple.quarantine /Applications/FolioSimLab.app`

### Linux
- AppImage: `chmod +x FolioSimLab-*.AppImage`, dann starten. (Je nach Distribution
  wird FUSE 2 benötigt, z. B. Paket `libfuse2`; alternativ
  `./FolioSimLab-*.AppImage --appimage-extract-and-run`.)
- tar.gz: entpacken und `./FolioSimLab` starten. `./FolioSimLab install-desktop` legt Startmenü-Eintrag und Symbole unter `~/.local/share` an (`uninstall-desktop` entfernt sie).

Unter Linux öffnet FolioSimLab die Oberfläche im Standardbrowser (unter Windows und
macOS in einem eigenen Fenster). Der Server läuft, bis das Programm beendet wird
(`Strg+C` im Terminal).

## 2. Portabler Modus
Liegt eine Datei `portable.flag` neben dem Programm, speichert FolioSimLab alle Daten
im Ordner `data` daneben. Die ZIP- und tar.gz-Pakete enthalten die Datei bereits;
Installer nicht. So lässt sich das Programm samt Daten auf einem USB-Stick mitnehmen.
Ohne Flag liegen die Daten im üblichen Benutzerdatenordner des Systems. Unter
**Einstellungen → Datenspeicher** zeigt die App den aktiven Ordner und den Modus.
Die Umgebungsvariable `FOLIOSIMLAB_DATA_DIR` hat Vorrang vor beidem.

Es läuft immer nur eine Instanz; ein zweiter Start öffnet die laufende.

## 3. Erster Start
Beim ersten Start erscheint ein Hinweis („Bitte vor der Nutzung lesen"): keine
Anlageberatung, keine echten Orders, Marktdaten von Dritten. Mit **Verstanden und
akzeptiert** gelangst du zur Oberfläche.

Danach führt eine kurze Einrichtung durch: (1) Sprache und Farbschema, (2) Steuerangaben
(Kirchensteuer, Zusammenveranlagung, Anteil Sparer-Pauschbetrag; Basiswährung ist EUR),
(3) Marktdaten von den konfigurierten Anbietern laden und (4) das erste simulierte Depot
anlegen; die erste Einzahlung ist das Startkapital. Es gibt keine vorbelegten Beispielkurse,
alle Werte stammen aus deinen Eingaben und den geladenen Daten. Eigene Kursdaten lassen sich
stattdessen als CSV importieren (siehe Datenimport). **Später fortsetzen** überspringt die
Einrichtung und merkt sich den Schritt; leere Ansichten bieten dann **Einrichtung fortsetzen**
an. Abgeschlossen wird sie nie wieder gezeigt; **Einrichtung neu starten** in den
Einstellungen beginnt von vorn.

![Übersicht](screenshots/overview.png)

Die Navigation hat vier Bereiche: **Übersicht** (alle Depots und Vergleich),
**Depots**, **Daten** und **Einstellungen**. Empfohlene Reihenfolge:

1. Unter **Einstellungen** das Steuerprofil prüfen (Kirchensteuer, Zusammenveranlagung,
   Anteil des Freistellungsauftrags).
2. Unter **Daten** die Kursdaten laden.
3. Ein Depot anlegen.

## 4. Daten aktualisieren
Unter **Daten → Daten aktualisieren** lädt FolioSimLab das Startuniversum (etwa 30
Großunternehmen und 10 UCITS-ETFs) von den Datenquellen: Tageskurse, Dividenden und
Splits von Yahoo Finance, Wechselkurse von der EZB. Das braucht eine
Internetverbindung und kann einige Minuten dauern. Wiederholte Aktualisierungen laden
nur Neues nach.

![Datenstatus](screenshots/data.png)

Die Tabelle zeigt je Instrument den Status (*Aktuell*, *Veraltet*, *Keine Daten*),
den ersten und letzten Kurs, Lücken und Fehler. Schlägt ein einzelnes Instrument fehl,
laden die übrigen trotzdem. FolioSimLab erfindet nie fehlende Kurse: Fehlt ein Kurs,
stoppt der betroffene Schritt mit sichtbarem Hinweis.

Im Terminal geht dasselbe mit `foliosimlab data update`.

**Datenlizenzen.** Die Daten werden auf deinem Rechner abgerufen und lokal
zwischengespeichert. Sie gehören nicht zum Projekt und werden nicht weitergegeben. Es
gelten die Nutzungsbedingungen der Anbieter (Yahoo Finance: persönliche Nutzung; EZB:
Quellenangabe „European Central Bank, euro foreign exchange reference rates"). Eine
Weitergabe der Daten oder von Auswertungen, die sie enthalten, ist nicht vorgesehen.
Einzelheiten: [data-sources.md](data-sources.md).

### US-Aktien in EUR
Die US-Aktien des Startuniversums kommen mit ihrer Notierung in EUR (Xetra, Exxon Mobil: Wien). Dividenden und Splits stammen von der US-Börse; Dividenden werden mit dem EZB-Referenzkurs des Ex-Tags umgerechnet, die US-Quellensteuer wird wie bisher angerechnet. Bei einigen Titeln beginnen die Kurse erst später, weil Yahoos ältere Kurse der EUR-Notierung falsch sind oder fehlen: Microsoft ab 09/2010, JPMorgan ab 02/2012, Visa ab 05/2014, NVIDIA ab 05/2017, Exxon Mobil ab 06/2017, Procter & Gamble ab 07/2019.

### Eigene Instrumente
Unter **Daten → Instrument hinzufügen** legst du Aktien und ETFs per ISIN an (die Prüfziffer wird geprüft). „Ticker vorschlagen“ sucht bei Yahoo nach Notierungen; prüfe Name und Anteilsklasse selbst. Vor dem Speichern muss der Ticker Tageskurse in EUR liefern. Bei Aktien aus Ländern ohne Euro ist zusätzlich der Ticker der Heimatbörse nötig: Von dort stammen Dividenden und Splits, und die Kurse beider Plätze werden verglichen. Weicht die EUR-Notierung in älteren Jahren stark ab, beginnen die Kurse erst danach (Hinweis beim Speichern). ETFs brauchen die Fondsart für die Teilfreistellung. Schüttet ein in Deutschland notierter ETF in Fremdwährung aus, gib auch hier die Heimatbörse an, sonst sind die Dividendenbeträge ungenau. Ohne Heimatbörse findet kein Kursvergleich statt. Gibt es für eine Aktie keine Notierung in EUR (zum Beispiel ein junger US-Börsengang), trage nur die Heimatbörse ein: Der Kurs in EUR ist dann je Tag der Schlusskurs geteilt durch den EZB-Referenzkurs desselben Tages. Gibt es an einem Tag keinen EZB-Kurs, gibt es keinen Kurs; es wird nie ein Kurs eines anderen Tages verwendet. Solche Kurse sind unter **Daten** als „Kurse abgeleitet“, in der Depotübersicht als „abgeleiteter Kurs“ und bei Käufen im Journal gekennzeichnet. Kommt später eine Notierung in EUR, trage den EUR-Ticker nach (gleiche ISIN, gleiche Heimatbörse, auch wenn ein Depot die Aktie hält): Ihre Kurse gelten ab dem ersten Tag, die abgeleiteten Kurse davor bleiben erhalten.

**Ohne Marktdaten:** Lass den Ticker leer und erfasse unter **Kurse von Hand erfassen** Datum und Kurs in EUR (ohne Tausendertrennzeichen). Solche Kurse sind als „manuell“ gekennzeichnet. Gehandelt wird nur an Tagen mit Kurs; ist der letzte Kurs zu alt, ist die Position unbewertet. Dividenden und Splits gibt es für diese Instrumente nicht. Hat ein Depot nur wöchentliche oder monatliche Kurse, rechnen Volatilität, Sharpe und Sortino (API/MCP) mit der tatsächlichen Zahl der Kursschritte pro Jahr und sagen das; Zielprojektion und Optimierer laufen auf solchen Kursen nicht.

**Fonds und ETFs brauchen für jedes Jahr einen Kurs vom Anfang und vom Ende:** Die Vorabpauschale (§ 18 InvStG) wird aus beiden berechnet. Erfasse für jedes Jahr mindestens einen Kurs aus den ersten Januartagen (1. bis 10. Januar) **und** einen mit Datum vom 27. bis 31. Dezember.

- **Kein Dezemberkurs:** Die Simulation hält zu Beginn des Folgejahres an und nennt Fonds und Jahr. Ergänze den Kurs (von Hand oder durch eine Datenaktualisierung) und setze die Simulation fort; sie macht dort weiter, wo sie angehalten hat. Übernommene, als nicht handelbar angelegte Positionen halten die Simulation nicht an; sie werden nur gekennzeichnet.
- **Kein Januarkurs** (der erste Kurs des Jahres ist nach dem 10. Januar datiert): Die Simulation läuft weiter, rechnet mit dem ersten späteren Kurs, und die Depotseite nennt Fonds und Jahr. Die Steuer kann zu hoch oder zu niedrig sein; bei nur einem Kurs im Jahr ist sie 0. Ein Fonds, der erst im Laufe des Jahres aufgelegt oder erstmals bewertet wurde, behält diesen Hinweis, weil es keinen früheren Kurs gibt.
- **Später ergänzte oder korrigierte Kurse ändern bereits gebuchte Jahre nicht.** Das Journal zeigt jede gebuchte Vorabpauschale (Typ „Vorabpauschale“) mit den beiden verwendeten Kursen. Ein späterer Verkauf (§ 19 Abs. 1 InvStG, auch im Liquidationswert) zieht genau diesen Betrag ab, und der Hinweis auf den fehlenden Januarkurs bleibt. Erfasse deshalb beide Kurse, bevor du das Jahresende simulierst. Mit Version 1.2.4 oder älter gebuchte Jahre haben keinen Journaleintrag; für sie nimmt die Anwendung die Kurse, die der buchende Lauf gesehen hat (gespeichert seit Version 1.1.7). Depots, die nur davor simuliert wurden, rechnen weiterhin mit den heute vorliegenden Kursen.

Es wird nie ein Kurs geschätzt.

Eigene Instrumente und manuelle Kurse liegen im Datenverzeichnis, bleiben bei Updates erhalten und sind in jeder Sicherung. Ein Instrument lässt sich durch erneutes Anlegen ändern, solange es kein Depot verwendet.

## 5. Depots anlegen
Unter **Depots → Neues Depot**:

Zahlenfelder nehmen Komma oder Punkt als Dezimalzeichen, ohne Tausendertrennzeichen (`1000,50`, nicht `1.000,50`); auf Deutsch wird `1.234` als mehrdeutig abgelehnt.

| Feld | Bedeutung |
|---|---|
| Depotname | frei wählbar |
| Instrument | Kerninstrument, aus den geladenen Daten |
| Startdatum | Beginn der Simulation, auch in der Vergangenheit |
| Startkapital / Monatlicher Sparbetrag | Einmalzahlung und Sparplan (Tag im Monat). Nur die Sparrate zahlt Sparplan-Gebühren; Startkapital und übriges Cash zahlen auch am selben Tag die normale Ordergebühr, und Beträge unter der Schwelle der Strategie (Standard: 1 % des Depotwerts) bleiben als Cash liegen |
| Sparpläne je Wertpapier | Häkchen im Formular: mehrere Sparpläne mit Instrument, Rate, Tag, erstem Ausführungsmonat, optional letztem Monat und einer Pause (von/bis, ohne Ende = bis zur nächsten Änderung). Jeder Sparplan zahlt seine Rate ein und kauft sein Instrument zu Sparplan-Konditionen; pausierte Monate werden nicht nachgeholt. Die Depot-Ansicht zeigt Pläne und Status; „Sparpläne ändern“ speichert eine neue Version, die ab dem nächsten Simulationsschritt gilt. Journal und Entscheidungen nennen den ausgeführten Sparplan. Depots mit einem Sparbetrag verhalten sich wie bisher, bis Sparpläne je Wertpapier gespeichert werden. Im Umstellungsmonat zahlt kein Sparplan, wenn der bisherige Sparbetrag schon eingezahlt wurde. Liegt der Tag eines Sparplans vor dem ersten noch nicht simulierten Tag, führt er in diesem Monat nicht aus – auch wenn der bisherige Sparbetrag noch nicht eingezahlt war |
| Bestehendes Depot übernehmen (API/MCP: `opening_positions` oder `opening_csv`) | Optional: Positionen eines echten Depots als Ausgangsbestand. Je Position ISIN (bekanntes Instrument in EUR), Anzahl (bis 6 Nachkommastellen, Stand am Beginn des Startdatums; ein Split an diesem Tag wird darauf angewendet), Durchschnittskosten je Anteil inklusive Gebühren und optional das Kaufdatum (leer = unbekannt, vor dem Startdatum). Eingabe im Formular oder als CSV (`isin,quantity,avg_cost[,acquired]`, [Format](data-import.md); auch so, wie ein deutsches Excel speichert: Trennzeichen `;`, Dezimalkomma, Datum `TT.MM.JJJJ`, keine Tausendertrennzeichen). Das Startkapital ist dann nur zusätzliches Geld. Die Übernahme zählt nicht als Wertentwicklung (TWR/XIRR beginnen beim Übernahmewert). Je Position entsteht ein Steuerlos mit den Durchschnittskosten; bereits genutzter Pauschbetrag, Verlusttöpfe und frühere Vorabpauschalen werden nicht berücksichtigt. **Nicht handelbar** (kein Markt oder Verkauf lohnt nicht): wird gehalten, nie gehandelt, mit manuellem Kurs (auch 0) oder letztem bekanntem Kurs bewertet. Ist eine Börse am ersten Tag geschlossen, zählt der letzte Schlusskurs der 5 Tage davor; die Übernahme-Entscheidung nennt sein Datum. Fehlt auch dieser oder enthalten die Kursdaten ab dem Startdatum keinen Handelstag, wird nichts gebucht und die Simulation bricht mit Hinweis ab. Simulation, keine Anlageberatung |
| Entnahmeplan (API/MCP: `withdrawal`) | Optional: monatliche Entnahme (Tag, erster und optional letzter Monat) in einem von drei Modi (`mode`): `fixed` fester Euro-Betrag, `percent` jährlicher Prozentsatz (`rate`) des Depotwerts am ersten Handelstag des Jahres (im ersten Jahr am Starttag des Plans), in 12 Monatsraten, `indexed` fester Betrag, der jeden Januar um `indexation` % p. a. steigt (Eingabewert, keine Inflationsdaten). Zuerst wird freies Cash verwendet; sonst werden Positionen anteilig verkauft, sodass der Betrag nach Gebühren und deutscher Steuer auf die Gewinne gedeckt ist. Eine Position wird nicht verkauft, wenn der Verkauf nicht mehr als seine Gebühr (und die einbehaltene Steuer) einbrächte: Die anderen Positionen bringen den Betrag auf, und die Entscheidung nennt die ausgelassenen Positionen. Ist das Depot aufgebraucht, wird alles verkauft, was mehr als seine Gebühr einbringt (der Rest bleibt im Depot), das Geld entnommen und weitere Entnahmen entfallen (Status `shortfall`). Fehlt ein benötigter Kurs, wird die Entnahme am nächsten Handelstag nachgeholt. Simulation, keine Anlageberatung |
| Entnahmeplan im Formular | Häkchen „Entnahmeplan (optional)“ blendet Entnahmeart, Betrag oder Rate, Tag, ersten und optionalen letzten Monat sowie die jährliche Steigerung ein. Ungültige Eingaben werden am Feld gemeldet. Bei einer Vergleichsgruppe gilt der Plan für alle Depots. In der Depot-Ansicht zeigt „Entnahmeplan (Simulation)“ die Zusammenfassung und den Status (noch nicht begonnen, läuft, beendet, Depot reicht nicht seit Monat); die Entnahmen stehen mit Verkäufen, Gebühren und Steuern im Transaktionsjournal. Simulation, keine Anlageberatung |
| Dividenden | wieder anlegen, auszahlen oder anteilig aufteilen |
| Broker-Beispielprofil | Gebührenprofil des Depots: die mitgelieferten Beispiele (Neobroker, Direktbank, Filialbank; erfundene Werte) oder ein in den Einstellungen angelegtes Profil (als „eigenes Profil“ markiert). Die Werte werden beim Anlegen in das Depot übernommen; spätere Änderungen in den Einstellungen wirken nicht auf bestehende Depots. Die Depot-Ansicht zeigt die verwendeten Gebührenwerte. Gebühren gelten für Käufe, Sparpläne, Entnahme-Verkäufe und die Liquidationskosten. API/MCP: `broker_profile` nimmt die Profil-ID; unbekannte IDs werden abgelehnt |
| Strategie | *Halten*, *Passiv*, *Zielgewicht*, *Kern und Satelliten* oder *Hybrid* |

Mit der Option **Vergleichsgruppe** entstehen Passiv- und Hybrid-Depot unter gleichen
Bedingungen nebeneinander. Das neue Depot startet ohne ausgeführte Simulation; auf der
Depotseite führt **Simulation fortsetzen** (bis zu einem Datum) oder **Bis zu den
neuesten Daten fortsetzen** sie aus. Derselbe Ablauf dient für den Backtest ab einem
historischen Startdatum und für die Fortführung bis heute.

![Depot](screenshots/portfolio.png)

**Kosten des ersten Tages:** TWR, XIRR, CAGR und maximaler Rückgang enthalten alle Kosten, auch
die Gebühren der ersten Käufe: Sie rechnen ab dem am ersten Tag eingezahlten Geld (beim
Übernehmen eines Depots: Übernahmewert plus Bargeld). Beispiel: 1.000 € eingezahlt, 7,40 €
Gebühr, unveränderter Kurs ergibt −0,74 %. Das gilt ebenso im Vergleichsbericht, in der
Nachrechnung (Counterfactual) und je Walk-forward-Testfenster. Ein später beginnender
Zeitraum rechnet ab seinem ersten Wert. Dieselbe Regel gilt, wenn Geld in ein leeres Depot
fließt (erste Sparrate nach dem Starttag, erneute Einzahlung nach vollständiger Entnahme):
Beispiel: 100 € Sparrate, 2,50 € Gebühr ergibt −2,5 %. CAGR und maximaler Rückgang beginnen
mit dem ersten Tag, an dem Geld im Depot ist; spätere leere Tage zählen mit. Volatilität,
Sharpe, Sortino und die Zielprojektion
lassen diesen einmaligen Effekt aus. Im Vergleichsdiagramm beginnt ein an diesem Tag
gestartetes Depot deshalb unter 1.

Die Depotseite zeigt Wert und kumulierte Kennzahlen (TWR, XIRR, maximaler Rückgang),
den Wertverlauf, Positionen mit Steuerlosen, das Transaktionsjournal (filterbar) und die
Entscheidungen. Der Reiter **Strategie** zeigt die aktuelle Konfiguration; eine Änderung
erzeugt eine neue Version, die ab dem nächsten Simulationsschritt gilt – frühere
Versionen und Entscheidungen bleiben unverändert.

Der Bereich **Konzentration und Währungsrisiko** zeigt die Gewichtung der Positionen
und ihre Verteilung nach Währung und Anlageart. Die Gewichte beziehen sich auf den
investierten Marktwert ohne Bargeld. Fonds werden nicht in ihre Bestandteile zerlegt;
unbekannte Branchen werden nicht geschätzt. Fehlt ein verwendbarer Kurs, bleibt die
Auswertung unvollständig.

**ETF-Durchschau (optional):** Wer die Bestandsliste eines Fonds selbst importiert
(`foliosimlab data holdings import <ISIN> <Datei.csv> --as-of JJJJ-MM-TT --source <Quelle>`,
Format: [Datenimport](data-import.md)), kann im Risikobereich die Durchschau einschalten.
Die Datei darf so bleiben, wie ein deutsches Excel sie speichert: `;` als Trennzeichen,
Dezimalkomma, Windows-1252 oder UTF-8 und deutsche Spaltennamen (z. B. `Gewichtung (%)`,
`Währung`, `Branche`, `Land`). Namen von Branchen und Ländern werden nicht übersetzt.
Dann werden Positionen, Währung, Branche und Land über die Bestandteile aggregiert; was
unbekannt ist, erscheint als „unbekannt", Fonds ohne importierte Bestände sind markiert.

**Optimierungsvorschlag (optional, nur Forschung):** Für ein Depot berechnet
`foliosimlab research optimise --portfolio <ID> --objective min_variance` (oder
`mean_variance`) Zielgewichte ohne Leerverkäufe, mit Obergrenze je Position
(`--max-weight`) und einer informativen Handelsliste. Grundlage sind nur Kurse bis zum
gewählten Stichtag; sind sie veraltet oder lückenhaft, stoppt die Berechnung mit
sichtbarem Status. Es werden keine Orders erzeugt und kein Depot verändert. Die Funktion
braucht das Zusatzpaket `optimise` (`pip install "foliosimlab[optimise]"`), das nicht
Teil der Desktop-App ist. Das Ergebnis ist ein Rechenbeispiel, keine Anlageberatung.

**Kontrafaktisch nachrechnen:** `foliosimlab sim counterfactual --portfolio <ID>
--alternative hold --fork-date JJJJ-MM-TT` rechnet das Depot ab dem Datum mit einem
anderen Pfad neu (`hold` = nichts tun, `strategy` mit `--strategy Datei.yaml`, `version`
mit `--version N`, `skip` mit `--decision <ID>` lässt eine ausgeführte Order aus). Kurse,
Steuern, Gebühren und Einzahlungen bleiben wie im Original: Jeder Tag verwendet die Kurse,
die bei seiner Simulation vorlagen, auch wenn ein Kurs erst später eingetroffen oder
korrigiert worden ist. Für Tage, die mit Version 1.1.6 oder älter simuliert wurden, ist das
nicht aufgezeichnet; ihre Nachrechnung kann abweichen, wenn ein Kurs verspätet kam. Ausgegeben werden die
Unterschiede bei TWR, XIRR, maximalem Verlust, Steuern und Gebühren sowie die abweichenden
Orders. Die echte Historie wird nicht verändert; das Ergebnis ist ein Rechenbeispiel, keine
Anlageberatung.

**Strategie-Varianten (Freigabe nur außerhalb der Stichprobe):** `foliosimlab strategy variants
evaluate --portfolio <ID> --config varianten.yaml` rechnet ein Parameterraster (begrenzte Zahl
an Kombinationen) mit dem Walk-forward-Lauf nach Gebühren und Steuern durch. Entscheiden
allein die vorab festgelegten Freigaberegeln; die Kennzahlen innerhalb der Stichprobe dienen nur
der Information. Eine bestandene Variante übernimmt `foliosimlab strategy variants adopt
--portfolio <ID> --evaluation <Auswertung> --variant <Variante>` als neue Strategieversion ab
dem nächsten Simulationsschritt; frühere Versionen und das Journal bleiben unverändert.
Ablehnungen und die Zahl der getesteten Varianten (Mehrfachtest) werden festgehalten. Ein- und
Auszahlungen zählen bei der Regel zum maximalen Verlust nicht mit. Nicht übernehmen lässt sich
(`variants.evaluation_outdated`) eine ältere Auswertung (`report_version` unter 6 oder ohne),
wenn das Gebührenprofil Kosten berechnet: Ihr fehlen die Kosten des ersten Tages, die sich je
Variante unterscheiden. Dasselbe gilt für `report_version` 6 bei einem Depot ohne
Startkapital und ohne übernommene Positionen oder mit Entnahmeplan: Dort fehlen die Kosten
von Einzahlungen in das leere Depot. Ohne `report_version` gilt das auch für ein Portfolio mit Sparrate,
Sparplänen, Entnahmeplan oder ausgezahlten Dividenden: Diese Zahlungen zählten als
Kursbewegung. Dann `evaluate` neu ausführen. Das Ergebnis ist ein
Rechenbeispiel, keine Anlageberatung.


Das Buchungsjournal ist unveränderlich: Der Depotzustand lässt sich jederzeit aus den
Ereignissen neu berechnen.

### Entnahmen je Jahr
Hat ein Depot einen Entnahmeplan, zeigt die Depotansicht die Tabelle *Entnahmen je Jahr*:
je Kalenderjahr und gesamt Brutto- und Netto-Entnahme (Netto = ausgezahlt), Verkaufserlöse,
realisierte Gewinne, Kapitalertragsteuer, Solidaritätszuschlag, Kirchensteuer und Gebühren der
Verkäufe für die Entnahme, die Entnahmerate (Netto-Entnahme / Wert zu Jahresbeginn) und den
Wert zum Jahresende. Der Bericht wird aus Ereignissen und Bewertungen berechnet (API
`GET /api/portfolios/{id}/withdrawals`, MCP `get_withdrawal_report`). Simulation, keine
Anlageberatung.

![Entnahmen je Jahr (synthetische Beispieldaten)](screenshots/withdrawals.png)

### Zielprojektion und Entnahmen
Die Zielprojektion (Monte-Carlo, Block-Bootstrap über historische Renditen) ist eine
**Projektion, keine Prognose** und keine Anlageberatung. Mit *Monatliche Entnahme*,
*Entnahmebeginn (Monat)* und *Anpassung der Entnahme (% p. a.)* zeigt sie die
Erfolgswahrscheinlichkeit (Anteil der simulierten Pfade, die im Horizont nie erschöpft sind)
und die Reichweite (Median sowie 25-%- und 5-%-Perzentil des Erschöpfungsmonats; „nicht
erschöpft im Horizont“, wenn der Pfad bis zum Ende reicht). Die Sparrate läuft bis zum
Entnahmebeginn. Gebühren und Inflation sind nicht modelliert.

Die Projektion braucht **tägliche Kurse**. Als täglich gilt eine Kursreihe, wenn beides zutrifft
(Schwellen dieses Projekts): Höchstens 10 % ihrer Schritte sind länger als 5 Kalendertage, und von
den Wochentagen (Montag bis Freitag) zwischen erstem und letztem Tag fehlen nicht zugleich mehr
als 20 % **und** mehr als 5. Zeiten, in denen das Depot leer war, zählen nicht. Sonst, etwa bei
monatlich, wöchentlich oder zwei- bis dreimal pro Woche von Hand erfassten Kursen, rechnet die Projektion nicht und nennt
den Grund. Ausweg: unter *Vergleichsinstrument* ein Instrument mit täglichen Kursen angeben.

Mit **Steuer auf Entnahmen berücksichtigen** wird die Abgeltungsteuer auf Entnahmen
simuliert (Modell „Gewinnanteil“): Jeder Verkauf realisiert den Gewinnanteil der Position
(Wert gegenüber Anschaffungskosten), abzüglich Teilfreistellung (nach den aktuellen
Fondstypen) und des verbleibenden Sparer-Pauschbetrags des Kalenderjahres, besteuert mit
Kapitalertragsteuer, Solidaritätszuschlag und ggf. Kirchensteuer nach dem Steuerprofil des
Depots. Verkäufe werden so hochgerechnet, dass die Netto-Entnahme ausgezahlt wird; die
Reichweite bezieht sich damit auf Geld nach Steuern. Annahmen, die im Panel aufgelistet
werden: Die Vorabpauschale fehlt, Verluste werden nicht vorgetragen, für Jahre nach der
letzten Regeltabelle (2027) gelten die Regeln des letzten Jahres, der Pauschbetrag steht zu
Jahresbeginn vollständig zur Verfügung. Ohne das Häkchen ist das Ergebnis unverändert.

### Typ, Umbenennen, Archiv und Löschen
Jedes Depot ist ein **Echtdepot** oder eine **Simulation** (Auswahl „Typ“ beim Anlegen; „Bestehendes Depot übernehmen“ setzt standardmäßig Echtdepot). Der Typ ist später über **Aktionen** änderbar und steht als Badge in Übersicht, Depotliste, Depotseite und Telegram-Nachricht. Die Ersteinrichtung bietet „Bestehendes Depot übernehmen“ neben „Erstes simuliertes Depot“. Das Menü **Aktionen** (Depots-Liste und Depotseite) bietet:

- **Umbenennen** und **Typ ändern**.
- **Archivieren**: das Depot verschwindet aus der Übersicht, wird vom Tageslauf nicht mehr fortgeschrieben und kommt in keiner Nachricht vor. Unter Depots → **Archiv** lässt es sich zurückholen.
- **Löschen**: nach Eingabe des Depotnamens. Vorher wird automatisch eine Sicherung (`…-before-delete.zip`) angelegt; danach werden Depot, Buchungen, Entscheidungen und Versionen entfernt. Rückgängig nur über die Wiederherstellung dieser Sicherung. Während einer laufenden Berechnung ist Löschen gesperrt.

API: `PATCH /api/portfolios/{id}` (`name`, `kind`, `archived`), `DELETE /api/portfolios/{id}`; MCP: `update_portfolio`, `delete_portfolio`.

### Vergleich mit Alternativen
Auf der Depotseite eines Echtdepots lässt der Abschnitt **Vergleich mit Alternativen** ab dem Übernahmetag Alternativen mitlaufen: **Depot unverändert halten** und **alles in einen Welt-ETF umschichten** (der Umstieg verkauft am ersten Tag alle Positionen und zahlt Gebühren und Steuern auf die Gewinne – FIFO, Teilfreistellung, Sparer-Pauschbetrag –, kauft dann den ETF; Sparpläne laufen ebenfalls in den ETF). Alle Alternativen bekommen dieselben Einzahlungen, Gebühren und Steuerregeln. Der Abschnitt zeigt Wert und Wert nach Steuern bei Verkauf von Depot und Alternativen, den Unterschied zum Depot in EUR seit der Übernahme, ein Diagramm und einen Satz je Alternative. Zusätzlich gibt es ein **Rebalancing** auf die Zielgewichte des Depots (Schwelle 5 Prozentpunkte; Verkäufe zahlen Gebühr und Steuer) und die **Hybrid-Strategie** (Welt-ETF als Kern, Ihre Einzelaktien als Auswahl). Beide wurden erst am Anlagetag gewählt: der Zeitraum davor ist im Nachhinein gewählt (in-sample) und nur danach aussagekräftig (out-of-sample); die Tabelle zeigt das an. Der Wochenbericht auf Telegram enthält dann die Zeile „Dein Depot vs. Alternativen“ mit der besten und der schlechtesten Alternative seit der Übernahme in Euro nach Steuern. Höchstens vier Alternativen je Depot; sie laufen im täglichen Lauf mit und erscheinen weder in der Übersicht noch in Nachrichten. Geld bekommen die Alternativen nur, wenn auch dein Depot es bekommt: Gebuchte **Einzahlungen und Auszahlungen** (auch rückdatierte) und **bestätigte Sparplan-Ausführungen** erreichen alle Alternativen am selben Tag; eine erwartete, noch nicht bestätigte Ausführung erreicht weder Depot noch Alternativen. Mit dem Geld einer Ausführung kaufen die Alternativen (der Umstieg: den ETF). Bucht dein Depot Sparpläne automatisch und trägst du danach die Ausführung des Brokers nach, kaufen auch die Alternativen den Monat nur einmal. **Depot unverändert halten** ist das Depot ohne seine übrigen Käufe und Verkäufe: Es übernimmt die Ausführungen zum Preis des Brokers, außerdem bestätigte Dividenden mit den einbehaltenen Steuern, Gebühren, Bestandskorrekturen und gebuchte Vorabpauschale-Abbuchungen; ohne eigene Verkäufe steht es auf den Cent gleichauf mit dem Depot. Frühere Tage im Diagramm können abweichen, wenn ein Schlusskurs die App erst erreicht hat, nachdem der Tag schon berechnet war. Die anderen Alternativen entscheiden selbst. Eine Stornierung nimmt die Buchung auch in den Alternativen wieder heraus; sie werden dann neu gerechnet. Hat eine Strategie noch nichts gekauft oder verkauft, steht das in ihrer Zeile. Der **Vergleichsbericht** eines Echtdepots nimmt seine laufenden Alternativen automatisch auf und, wenn kein Benchmark gewählt ist, den Welt-ETF; Benchmarks bekommen dieselben Zahlungen wie das Depot. Eine Alternative, deren Simulation den Zeitraum des Depots nicht abdeckt, verkürzt den Bericht nicht: Er nennt sie mit ihren Tagen als nicht enthalten. Eine Simulation, keine Anlageberatung.

## 6. Entscheidungen lesen
Unter **Entscheidungen** erscheint jeder Strategie-Vorschlag mit Datum, Ergebnis
(*Halten*, *Entschieden*, *Ausgeführt*, *Abgelehnt*), Begründung und den **geprüften
Alternativen** (Kauf, Verkauf, Tausch, Halten) mit dem jeweiligen Grund, z. B.
„Steuerpflichtiger Verkauf vermieden" oder „Vorteil unterhalb der Hürde".
**Nichts tun ist eine vollwertige Entscheidung.** Kein Kurs verfügbar bedeutet: Position
halten und das sichtbar festhalten.

Hinweise wie „Vorabpauschale nicht modelliert" oder „Kurs veraltet" an einem Depotwert
besagen, dass dieser Wert eine bekannte Lücke enthält (siehe [Grenzen](#9-grenzen)).

### Krisenregeln
Optional lassen sich in der Strategie-Konfiguration Krisenregeln (`crisis`) festlegen:
Drawdown des Depots und des Vergleichsindex sowie dessen Schwankung werden nur mit Daten
bis zum simulierten Tag gemessen. Die Stufen *beobachten*, *prüfen* und *handeln* werden
im Depot als Abzeichen mit Verlauf angezeigt; erst *handeln* verändert Vorschläge
(Käufe pausieren oder Rückführung auf Zielgewichte). Fehlen Daten, wird die Messung
übersprungen und sichtbar vermerkt. Details: [Strategien](strategies.md). Das ist eine
Simulation, keine Anlageberatung.

## 7. Einstellungen
- **Steuerprofil:** Kirchensteuer (keine/8 %/9 %), Zusammenveranlagung, Anteil des
  Freistellungsauftrags. Sparer-Pauschbetrag 1.000 € bzw. 2.000 € (§ 20 Abs. 9 EStG).
  Das Profil gilt für neue Simulationen.
- **Broker-Gebührenprofile:** eigene Fixgebühren, prozentuale Gebühren, Mindest- und
  Höchstgebühren, Sparplankonditionen getrennt für ETF/Fonds und Aktien (leere Aktien-Felder =
  wie ETF/Fonds), optional eine Handelsplatzgebühr je Einzelorder und ein eigener Preis für die
  Wiederanlage von Aktiendividenden.
- **Datenspeicher:** Datenordner und portabler Modus.
- **Sprache:** Deutsch oder Englisch; beim ersten Start gilt die Sprache des Betriebssystems.
  Zahlen, Prozent- und Datumsangaben, Erklärtexte und Berichte folgen der Sprache.
- **Design:** System, hell, dunkel, Hochkontrast hell oder Hochkontrast dunkel. „System"
  folgt dem Betriebssystem einschließlich der Kontrast-Einstellung und wechselt sofort.
- **Barrierefreiheit:** Die Oberfläche zielt auf WCAG 2.2 Stufe AA und wird auf jeder Seite
  und in jedem Dialog automatisch geprüft. Alles ist per Tastatur bedienbar (Sprunglink,
  Tab, Pfeiltasten in Reitern, Escape schließt Dialoge); Diagramme bieten ihre Daten als
  Tabelle. Details: [accessibility.md](accessibility.md).
- **Update:** die Prüfung ist standardmäßig aus. Wenn aktiv, fragt FolioSimLab höchstens
  einmal täglich die GitHub-Releases-API (`api.github.com`) ab und zeigt „Version X
  verfügbar“ mit den Änderungen (Abschnitt des Änderungsprotokolls). **Jetzt aktualisieren**
  lädt das Paket für deine Installation von github.com, vergleicht es mit der `SHA256SUMS`
  des Releases, sichert deine Daten, tauscht das Programmverzeichnis aus, startet neu und
  zeigt die neue Version. Bei jedem Fehler (falsche Prüfsumme, abgebrochener Download,
  fehlender Platz …) läuft die alte Version weiter und die Meldung nennt den Grund. Vor dem
  Prüfen wird nichts aus dem Download ausgeführt. **Zurück zur vorherigen Version** in den
  Einstellungen stellt für ein Release die vorherige Version samt der Datensicherung von vor
  dem Update wieder her (Änderungen seit dem Update gehen dabei verloren). Die automatische
  Installation ist eine eigene Option, standardmäßig aus. Selbst aktualisieren sich Linux
  (AppImage, `.tar.gz`) und Windows (portable `.zip`); beim Windows-Installer und der
  macOS-`.dmg` zeigt FolioSimLab den Link zum Herunterladen, die Installation bleibt
  Handarbeit (Daten bleiben erhalten). Als systemd-Dienst startet sich FolioSimLab über den
  Exit-Code 75 neu; dafür braucht die Unit `Restart=on-failure` (oder `always`).
- **Einrichtung:** **Einrichtung neu starten** wiederholt die Einrichtung vom ersten Start.
- **Telegram-Benachrichtigungen:** optional und standardmäßig aus. Nach automatischen
  Läufen sendet FolioSimLab eine Nachricht an deinen eigenen Telegram-Bot. Der Token
  bleibt nur auf diesem Rechner. Die Tagesnachricht nennt je Depot Wert, Veränderung zum
  Vortag und seit Start (EUR und %), unrealisierten Gewinn, die drei größten Bewegungen mit
  Namen und den nächsten Sparplan (oder „pausiert bis …“). Fehlt der heutige Schlusskurs,
  gilt der letzte bekannte, mit Datum und Alter. An Wochenenden, Börsenfeiertagen und ohne
  fortgeschriebenes Depot kommt keine Nachricht. Warnungen kommen immer, mit Depot- und
  Wertpapiername: Schlusskurs älter als die eingestellten Handelstage (Standard 3), manuell
  gesetzter Kurs mit Alter, fehlgeschlagene Fortschreibung mit Grund und ein Lauf, der keinen
  Kurs eines gehaltenen Wertpapiers aktualisiert hat (der Lauf gilt dann als fehlgeschlagen).
  Ruhige Tage (Tagesänderung eines Depots unter der Schwelle, Standard 1 %, ohne Warnung und
  ohne neue Entscheidung) bleiben ohne Nachricht. Schwelle, Handelstage und die Depots
  stellst du in den Einstellungen ein. **Testnachricht senden** schickt den Text
  aus den aktuellen Daten; `GET /api/notifications/preview` liefert ihn ebenfalls.
  Der **Wochenbericht** (Ereignis „Wochenbericht“, Wochentag einstellbar, Standard Freitag)
  kommt einmal pro Woche nach dem letzten Handelstag bis zu diesem Wochentag (ein Feiertag
  verschiebt ihn auf den Tag davor, z. B. Donnerstag). Je Depot nennt er Wert, Veränderung
  der Woche und des Jahres (EUR und %), Dividenden, realisierte Gewinne und Steuern des Jahres
  sowie den genutzten und verbleibenden Sparer-Pauschbetrag; bei übernommenen Positionen sind
  Gewinne, Steuern und Pauschbetrag „geschätzt“. Die Vorschau in den Einstellungen schaltet
  zwischen Tagesnachricht und Wochenbericht um.

![Einstellungen](screenshots/settings.png)

### Automatischer Tageslauf
FolioSimLab aktualisiert täglich zur eingestellten Uhrzeit (Standard 18:00, lokale Zeit)
die Kursdaten und führt danach alle Depots bis zum letzten Kurs fort. Ein verpasster Lauf
wird beim nächsten Start nachgeholt, solange die App läuft. Schlägt ein Datenabruf fehl,
bleiben die gespeicherten Kurse unverändert und der Lauf erscheint als *fehlgeschlagen*;
es werden keine Kurse erfunden.

Waren Datenquellen nicht erreichbar, wiederholt FolioSimLab den Lauf am selben Tag von
selbst: nach 5, 15, 45 und 120 Minuten, höchstens viermal. Die Wiederholung fragt nur ab,
was gefehlt hat. Unter **Daten → Letzte Läufe** siehst du die Läufe, die Wiederholungen und
was aus der Telegram-Nachricht wurde.

Eine Nachricht, die Telegram nicht angenommen hat (kein Internet, Störung), bleibt
gespeichert und wird nachgesendet, sobald Telegram wieder antwortet, auch nach einem
Neustart. Sie nennt den Tag ihres Laufs. Vorschläge, Meldungen zu Dividenden und
Kapitalmaßnahmen und neue Entscheidungen gehen nicht verloren; eine wartende
Tageszusammenfassung wird durch eine neuere ersetzt, und ein Ausfall ergibt höchstens eine
„Datenproblem“-Nachricht; eine weitere kommt nur, wenn etwas Neues ausfällt. Fehlgeschlagene
Depots und andere Fehler werden trotzdem gemeldet. Lehnt Telegram Token oder Chat-ID ab, wird nicht wiederholt
versucht: erst der nächste Lauf oder das Speichern der Einstellungen probiert es erneut.
Schaltest du die Benachrichtigungen aus, werden wartende Nachrichten verworfen. Geht nur
die Antwort von Telegram verloren, kann eine Nachricht ausnahmsweise doppelt ankommen.

### Als Hintergrunddienst betreiben
Der tägliche Lauf findet nur statt, solange FolioSimLab läuft. Als Hintergrunddienst startet
es bei der Anmeldung ohne Fenster; die Oberfläche erreichst du unter
<http://127.0.0.1:8765/> (nur auf diesem Rechner). Ein normaler Start der App öffnet dann
diese laufende Instanz im Browser. Ist Port 8765 belegt, wähle einen anderen. Die Pfade unten
passen zur Standardinstallation; passe sie sonst an. Beende den Dienst vor dem Wiederherstellen
einer Sicherung; ein Update kann der Dienst selbst einspielen (siehe Update).

Verwende `desktop --headless`: `serve` liefert dieselbe Oberfläche, verhindert aber keine
zweite Instanz auf demselben Datenordner.

**Linux (systemd-Benutzerdienst).** Lege die AppImage als
`~/Applications/FolioSimLab.AppImage` ab (oder trage in `ExecStart` den Pfad zum entpackten
`FolioSimLab` ein) und speichere diese Datei als `~/.config/systemd/user/foliosimlab.service`:

```ini
[Unit]
Description=FolioSimLab

[Service]
ExecStart=%h/Applications/FolioSimLab.AppImage desktop --headless --port 8765
KillMode=mixed
Restart=on-failure

[Install]
WantedBy=default.target
```

```sh
systemctl --user daemon-reload
systemctl --user enable --now foliosimlab    # Start jetzt und bei jeder Anmeldung
loginctl enable-linger                       # optional: läuft auch ohne Anmeldung
systemctl --user disable --now foliosimlab   # wieder entfernen
```

**Windows (Aufgabenplanung).** In PowerShell, für die mit dem Installer installierte App:

```powershell
$exe = "$env:LOCALAPPDATA\Programs\FolioSimLab\FolioSimLab.exe"
$action = New-ScheduledTaskAction -Execute $exe -Argument "desktop --headless --port 8765"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName FolioSimLab -Action $action -Trigger $trigger -Settings $settings
Start-ScheduledTask -TaskName FolioSimLab
```

Beenden: `Stop-ScheduledTask -TaskName FolioSimLab`; entfernen:
`Unregister-ScheduledTask -TaskName FolioSimLab`.

**macOS (LaunchAgent).** Speichere diese Datei als
`~/Library/LaunchAgents/io.github.naturelle137.foliosimlab.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>io.github.naturelle137.foliosimlab</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Applications/FolioSimLab.app/Contents/MacOS/FolioSimLab</string>
    <string>desktop</string>
    <string>--headless</string>
    <string>--port</string>
    <string>8765</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
</dict>
</plist>
```

```sh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/io.github.naturelle137.foliosimlab.plist
launchctl bootout gui/$(id -u)/io.github.naturelle137.foliosimlab   # beenden
```

### Strategie-Konfiguration und Versionen
Jede Änderung an der Konfiguration einer Strategie erzeugt eine neue Version, die ab dem
nächsten Simulationsschritt gilt. Im Depot zeigt der **Versionsverlauf** alle Versionen;
frühere Versionen und Entscheidungen bleiben unverändert.

### Datenkompatibilität
Bei jedem Start aktualisiert FolioSimLab eine vorhandene Datenbank automatisch. Vor einer Schemaänderung entsteht eine konsistente Sicherung unter `<Datenordner>/backups/`, und zuerst wird eine Kopie migriert; schlägt das fehl, bleiben die Daten unberührt. Alle veröffentlichten Versionen (v0.1.0 bis v1.5.1) sind unterstützte Ausgangspunkte. Ein Downgrade des Datenordners wird nicht unterstützt: Sicherung und passende ältere Version aufbewahren. Version 1.2.0 ändert das Datenbankschema: Daten aus v1.1.8 und älter werden beim ersten Start nach einer automatischen Sicherung umgestellt; danach können ältere Versionen den Datenordner nicht mehr öffnen. Version 1.2.5 ändert das Schema erneut (0020, keine Tabellenänderungen): Daten aus v1.2.4 und älter werden beim ersten Start nach einer automatischen Sicherung umgestellt; v1.2.4 und älter können sie danach nicht mehr öffnen. Version 1.3.0 migriert das Schema von 0020 auf 0022 und kennzeichnet übernommene Depots als Echtdepots; ältere Versionen können die migrierten Daten nicht öffnen. Version 1.4.0 migriert das Schema von 0022 auf 0024 und storniert bereits geschätzt gebuchte Dividenden eines Echtdepots (sie erscheinen als erwartet); ältere Versionen können die migrierten Daten nicht öffnen. Version 1.5.0 behält das Schema 0024: Daten aus v1.4.0 öffnen unverändert; die Alternativen eines Echtdepots werden beim ersten täglichen Lauf neu berechnet. Version 1.5.1 behält das Schema 0024 und berechnet vorhandene Alternativen beim ersten täglichen Lauf noch einmal neu. Siehe [data-compatibility.md](data-compatibility.md).

### Datensicherung
`foliosimlab backup create` legt ein ZIP im Datenordner an,
`backup list` listet, `backup restore <Pfad-zum-ZIP>` stellt wieder her (mit Sicherung des
Vorzustands).

**Enthalten** in jeder Sicherung (auch in den automatischen): die Datenbank, manuelle Kurse, die
Originaldateien importierter Dokumente (`documents/`) und die zeitpunktbezogenen Kennzahlen
(`observations/`, auch aus eigenen ESEF-Berichten und angenommenen Fakten). Mit
`backup create --include-cache` zusätzlich der übrige Marktdaten-Cache. **Nicht enthalten:**
Zugangsschlüssel und Telegram-Token (`secrets/`), heruntergeladene Modelle, `cache/`,
Merkmals-Snapshots (`features/`) und Berichte.

Die Wiederherstellung ersetzt Dokumente und Kennzahlen durch den Stand der Sicherung; den
bisherigen Stand enthält die automatische `pre-restore`-Sicherung. Sicherungen aus v1.2.2 und
älter enthalten beides nicht: Vorhandene Dateien bleiben dann unverändert. Fehlt nach so einer
Wiederherstellung die Originaldatei eines Dokuments, importiere dieselbe Datei erneut.
Sicherungen mit Dokumenten oder Kennzahlen lassen sich mit v1.2.2 und älter nicht
wiederherstellen.

Wer den Datenordner stattdessen von Hand kopiert, schließt vorher die App und kopiert den ganzen Ordner: Während die App läuft und nach einem Absturz stehen neue Daten in `foliosimlab.sqlite-wal`.

## 8. MCP für KI-Assistenten
FolioSimLab enthält einen MCP-Server, über den KI-Assistenten (z. B. Claude Desktop,
Claude Code) deine Depots lesen, vergleichen und Simulationen anlegen können. Es gibt
kein Werkzeug für echte Orders und keines zum Löschen. Jedes Ergebnis trägt den
Hinweis `disclaimer: true`.

Beispiel (Claude Desktop, `claude_desktop_config.json`; Pfad anpassen):

```json
{"mcpServers": {"foliosimlab": {"command": "/Applications/FolioSimLab.app/Contents/MacOS/FolioSimLab", "args": ["mcp"]}}}
```

Windows: `C:\\Users\\<Name>\\AppData\\Local\\Programs\\FolioSimLab\\FolioSimLab.exe`
(Pfad der Installation prüfen; Backslashes in JSON verdoppeln). Linux: Pfad zur
AppImage oder zum entpackten `FolioSimLab`. Claude Code:
`claude mcp add --transport stdio foliosimlab -- <Pfad> mcp`.
Alle Details, auch zu HTTP: [mcp.md](mcp.md).

Beachte: Dein KI-Assistent kann dann Depotdaten lesen. Aktiviere den HTTP-Modus nur für
vertrauenswürdige lokale Programme.

## 9. Grenzen
Version 1.5.0 ist ein Minimum, kein vollständiges Steuerprogramm.

**Modelliert:** Abgeltungsteuer 25 % mit Solidaritätszuschlag (optional Kirchensteuer),
Sparer-Pauschbetrag, Verlusttöpfe (Aktien/sonstige), Teilfreistellung für Aktienfonds,
Vorabpauschale (§ 18 InvStG, aus Fondskursen und Basiszins; fehlen diese, erscheint ein
Kennzeichen), Anrechnung ausländischer Quellensteuer auf Dividenden (§ 32d Abs. 5 EStG,
bis zum DBA-Satz, für Länder des Startuniversums; mit Kirchensteuer nach der Formel
(e − 4q) / (4 + k) des § 32d Abs. 1 EStG), konfigurierbare Brokergebühren.

**Nicht modelliert** (die App zeigt dann ein sichtbares Kennzeichen statt einer
stillen Näherung):
- Steuerjahre nach 2027 (Regeln sind bis 2027 hinterlegt; spätere Jahre werden fortgeschrieben und gekennzeichnet)
- Vorabpauschale ohne Fondskurse oder ohne hinterlegten Basiszins
- Quellensteuer für Länder außerhalb des Startuniversums, fondsintern einbehaltene
  Quellensteuer und die Erstattung des über dem DBA-Satz liegenden Anteils
- Gebühren, die sich keiner Order zuordnen lassen (Order-Gebühren fließen in Anschaffungskosten bzw. mindern den Veräußerungserlös; Depotgebühren sind nicht abzugsfähig, § 20 Abs. 9 EStG)
- Fondstypen außerhalb der erfassten Typen (ohne Teilfreistellung angesetzt)
- Steuerregeln für Jahre, für die keine Regeln hinterlegt sind (fortgeschrieben, markiert)
- Umrechnung mit Wechselkursen in Simulationen (geladene Kurse werden nicht angewendet)
- **Instrumente in Fremdwährung:** Simulieren lassen sich nur Instrumente, die in EUR notieren. Die US-Aktien des Startuniversums werden über ihre Notierung in EUR gehandelt (siehe Abschnitt 4). Andere (z. B. die Schweizer Aktien) sind nur Daten: keine Währungsumrechnung, keine Orders, Bewertungen oder Dividenden. Beim Anlegen eines Depots sind sie ausgegraut; früher angelegte Depots laufen unverändert weiter und nennen sie auf ihrer Seite, auch die, die vor der Umstellung eine US-Aktie in USD enthielten.
- Andere Kapitalmaßnahmen als Aktiensplits, Spin-offs, Aktientausch (Fusion gegen Aktien, steuerneutral nach § 20 Abs. 4a EStG; Fonds und Fremdwährung werden markiert), Delistings und Barabfindungen (z. B. Bezugsrechte)

**Steuer auf die Vorabpauschale ohne genug Cash:** Die Vorabpauschale bringt kein Geld
ins Depot, die Steuer darauf fällt trotzdem an. Reicht das Cash nicht, muss der Anleger
den Fehlbetrag bereitstellen (§ 44 Abs. 1 Satz 7 und Abs. 1b EStG). Die Simulation bucht
genau diesen Betrag als Einzahlung von außen: Es wird nichts verkauft, und die Einzahlung
zählt als Zufluss, nicht als Rendite. Die Depotseite und die Entscheidungsliste nennen
Jahr, Steuer, vorhandenes Cash und eingezahlten Betrag. Nicht simuliert wird der Fall,
dass der Anleger nicht zahlt (dann meldet die Bank dies dem Finanzamt).

**Vorabpauschale beim Echtdepot:** Ab dem 15. Dezember zeigt die Depotseite die Karte
**Vorabpauschale {Jahr}** mit den Zahlen je Fonds (Wert am Jahresanfang, Basiszins mit
Quelle, Basisertrag, Deckel durch den Wertzuwachs, Teilfreistellung, Steuer) als
**Schätzung**; bis zum 31. Dezember gilt der letzte Kurs, mit Datum. Die Vorabpauschale
zählt steuerlich im Folgejahr, deshalb rechnet die Karte mit dessen Sparer-Pauschbetrag:
einmal voll und einmal mit 0 € Freistellungsauftrag bei diesem Broker. Die Prüfung
„reicht / reicht nicht“ nutzt den zweiten, vorsichtigen Wert gegen das Guthaben im Depot.
Zum Jahreswechsel wird **nichts** gebucht (keine geschätzte Steuer, keine Einzahlung): Die
Abbuchung ist „erwartet“, bis du den Betrag des Brokers erfasst oder **Ausgefallen** wählst;
sie steht auch in der Liste der offenen Posten (ohne Sammelbestätigung, der Betrag kommt vom
Broker).
Reicht das Guthaben nicht, bucht die App die Differenz als Einzahlung. Ein stornierter
Eintrag macht die Abbuchung wieder offen. Ist Telegram eingerichtet (Ereignis „neue
Entscheidung“), kommt eine Nachricht in der letzten Dezemberwoche (oder beim ersten Lauf
danach, solange nichts erfasst ist) und eine nach dem Erfassen. Fehlen Kurshistorie ab
Januar, Basiszins oder Fondsart, steht dort „nicht modelliert“ mit Grund – auch nach dem
Jahreswechsel; der Fonds fehlt in den Summen, und der Betrag des Brokers lässt sich trotzdem
erfassen. Bei in diesem Jahr
übernommenen Depots ist die Zahl eine obere Schätzung.

**Steuerjahr abgeschlossen (Echtdepot):** Ab dem 1. Januar zeigt die Depotseite die Karte
**Steuerjahr {Jahr} abgeschlossen**: realisierte Gewinne und Verluste je Topf (Aktien, Fonds),
Dividenden brutto und netto, einbehaltene Kapitalertragsteuer, Soli und Kirchensteuer,
ausländische Quellensteuer je Land mit anrechenbarem und beim Quellenstaat erstattbarem Teil
(§ 32d Abs. 5 EStG; Länder ohne Regel und Fonds: „nicht modelliert“), genutzter und ungenutzter
Pauschbetrag, Verlusttöpfe für das Folgejahr und die Vorabpauschale. Enthalten ist die
Vorabpauschale **des Vorjahres** (Zufluss im Januar des Berichtsjahres, § 18 Abs. 3 InvStG);
die des Berichtsjahres steht nur als Ausblick da. Jede Zahl ist mit **vom Broker** (von dir
erfasst) oder **Schätzung** (berechnet) markiert; Gewinne, Anrechnung, Pauschbetrag und
Verlusttöpfe sind immer berechnet. Erwartete, unbestätigte Dividenden und
Sparplan-Ausführungen sind in keiner Summe, eine Zeile nennt ihre Zahl. Wurde das Depot im
Lauf des Jahres übernommen, steht oben **erfasst ab {Datum}**; ist seither nichts
Steuerpflichtiges passiert, sagt das ein Satz statt einer Tabelle. Über **Als HTML speichern**
oder **Als CSV speichern** legst du den Bericht ab. Er ist keine Steuerberatung: Gleiche ihn
mit der Jahressteuerbescheinigung des Brokers ab.

Im Januar fragt die Karte nach dem **Freistellungsauftrag** dieses Brokers für das neue Jahr.
Der bestätigte Betrag gilt für die Schätzungen ab diesem Jahr (bereits gebuchte Schätzungen
werden angepasst), abgeschlossene Jahre ändern sich nicht. Vertippt oder geändert? **Betrag
ändern** neben dem Satz unter den Zahlen öffnet das Feld wieder, auch außerhalb des Januars.
Während eine Berechnung für das Depot läuft, wird nichts gespeichert. Ist Telegram eingerichtet (Ereignis
„neue Entscheidung“), kommen beim ersten Lauf im Januar einmal der Bericht und, solange nichts
bestätigt ist, einmal die Erinnerung.

**Nachträglich bekannte Kapitalmaßnahmen:** Erreicht ein Split, eine Dividende oder eine
andere Kapitalmaßnahme die App erst, nachdem der Ex-Tag schon simuliert wurde, wird sie
einmal am aktuellen Simulationstag nachgebucht (Steuer dieses Tages), für den Bestand vor
dem Ex-Tag. Bringt das Update keinen neuen Handelstag (z. B. ein zweites Update am selben
Tag oder am Wochenende), wird sie sofort am zuletzt simulierten Tag nachgebucht. Die
Entscheidungsliste nennt den Ex-Tag. Lässt sich das nicht korrekt buchen
(z. B. ein Split nach einem Verkauf oder nachdem Aktien desselben Werts durch eine Fusion
oder Abspaltung dazugekommen sind), wird die Maßnahme mit Grund abgelehnt. Abgelehnt wird
auch eine nachträgliche Fusion oder Abspaltung, wenn der erhaltene Anteil seit dem Ex-Tag
einen Split oder eine andere Kapitalmaßnahme hatte. Bereits ohne die neuen Anteile gebuchte
Dividenden des erhaltenen Anteils nennt die Entscheidungsliste; sie werden nicht
korrigiert. Bei Depots,
die mit Version 1.1.6 oder älter simuliert wurden, wird für bereits simulierte Ex-Tage
nichts nachgebucht.

**Falsch gespeicherte Werte aus Version 1.2.0 und älter:** Fiel ein Split auf einen Tag
ohne Kurs (Börse geschlossen), haben diese Versionen den Depotwert des Tages mit dem alten
Kurs und der neuen Stückzahl gespeichert. Gespeicherte Werte werden nicht neu berechnet.
Die Depotseite nennt die betroffenen Tage und Instrumente: Deren gespeicherter Wert, die
Volatilität und der maximale Drawdown sind verzerrt. Der Liquidationswert dieser Tage
rechnet dagegen mit dem richtigen Positionswert. Ein neues Depot mit denselben
Einstellungen berechnet diese Tage korrekt. Auch die Übersicht und der Vergleichsbericht
(samt Export) nennen diese Tage, wenn ihre Kennzahlen davon betroffen sind. Die Krisenregel
zum Depot-Drawdown rechnet ab dem nächsten simulierten Tag mit dem richtigen Wert: Eine
fälschlich ausgelöste Kaufpause endet dann mit einem Eintrag „resolved“. Frühere
Entscheidungen bleiben, ausgefallene Käufe werden nicht nachgeholt. Haben sich die
Marktdaten seither geändert und lässt sich der gespeicherte Wert nicht mehr nachvollziehen,
wird der Tag weder genannt noch korrigiert.

**Nachträglich korrigierte Kurse:** Marktwert, Wert und Liquidationswert eines simulierten Tages bleiben bei den Kursen, mit denen simuliert wurde. Depots, die vor Version 1.1.7 simuliert wurden, haben diese Kurse nicht gespeichert: Ändert sich ein Kurs eines solchen Tages, zeigt der Tag keinen Liquidationswert und die Depotseite nennt den Grund. Für die Positionstabelle gilt dasselbe: Gewicht und Gewinn/Verlust beruhen auf den Kursen der Simulation; lassen sie sich nicht nachvollziehen, fehlen beide mit dem Hinweis *Kurs nachträglich geändert*, bis ein neuer Tag simuliert ist. Ebenso der Bereich *Konzentration und Währungsrisiko*, die Handelsliste des Optimierungsvorschlags (aktuelle Gewichte und investierter Wert) und die Steuer auf Entnahmen in der Zielprojektion: Sie verwenden die Kurse der Simulation. Lassen sie sich nicht nachvollziehen, entfallen die Risikokennzahlen, die Handelsliste (Status `price_changed`) und die Projektion mit Steuer, jeweils mit Grund; die Projektion ohne Steuer bleibt möglich. Zielgewichte, Volatilität und erwartete Rendite des Optimierers werden weiter aus der aktuellen Kurshistorie geschätzt.

Weitere Grenzen: Kurse sind Tagesschlusskurse; Ausführung zum Schlusskurs ohne
Marktwirkung. Die Daten kommen von Dritten und können Lücken oder Fehler enthalten. Das
Startuniversum ist klein; Ticker können sich ändern (dann *Keine Daten*). macOS-Pakete
sind nicht notarisiert, Windows-Pakete nicht signiert. Die Oberfläche gibt es auf
Deutsch und Englisch.

## 10. FAQ
**Brauche ich ein Konto oder Internet?** Kein Konto. Internet nur zum Laden von
Marktdaten; Simulationen laufen offline.

**Warum steht „Marktdaten sind unvollständig oder veraltet"?** Mindestens ein Instrument
hat alte Kurse oder Lücken. Unter **Daten** aktualisieren.

**Kann ich damit echte Orders aufgeben?** Nein, nie.

**Wo liegen meine Daten?** Unter **Einstellungen → Datenspeicher**.

**Wie deinstalliere ich?** Windows: über „Apps"; macOS: App löschen; Linux: Datei
löschen. Der Datenordner bleibt bestehen und kann von Hand gelöscht werden.

**Die Oberfläche öffnet sich nicht (Linux).** Die Adresse (`http://127.0.0.1:<Port>`)
steht in `instance.json` im Datenordner; im Browser öffnen.

**Fehler melden:** [GitHub Issues](https://github.com/naturelle137/FolioSimLab/issues)
(ohne persönliche Daten).


## 11. Reproduzierbare Forschung
Die folgenden Terminalbefehle arbeiten mit dem aktiven Datenordner. Auf installierten
Systemen gegebenenfalls den vollständigen Pfad zum Programm statt `foliosimlab` angeben.
Kursdaten müssen vorher geladen sein; fehlende Werte werden nicht erfunden.

### Benchmarks und Feature-Snapshots
Vor einem Lauf die mitgelieferten Benchmarks registrieren und prüfen:

```sh
foliosimlab research benchmarks register
foliosimlab research benchmarks list
```

Die Registrierung hält Version und Inhalts-Hash unveränderlich fest. Eine geänderte
Definition braucht eine neue Version. Der Benchmark muss vor dem Konfigurationszeitpunkt
des Laufs registriert sein.

Eine YAML-Datei `features.yaml` kann beispielsweise so aussehen:

```yaml
universe: [IE00B4L5Y983]
dates: ['2024-03-31', '2024-06-30']
features: [ret_1m, vol_60d]
```

`foliosimlab research features build --config features.yaml` erzeugt einen unveränderlichen
Snapshot und gibt dessen ID und Pfad aus. Fehlende oder veraltete Eingaben sind im
Snapshot gekennzeichnet. Das Manifest enthält Feature-Versionen und Fingerabdrücke der
Eingaben; historische Beobachtungen werden nur ab ihrem bekannten Verfügbarkeitszeitpunkt
verwendet.

### Walk-Forward
Die YAML- oder JSON-Konfiguration enthält `sim` (mindestens `instruments` und
`start_capital`), `benchmark` mit `id` und `version`, `configured_at` mit Zeitzone und
`splits` mit `mode` (`expanding` oder `rolling`), `train_size` und `test_size`.
Optional begrenzen `calendar_start` und `calendar_end` den Zeitraum; `purge` und
`embargo` trennen Trainings- und Testbereiche in Kalender-Stichproben. Mit
`feature_snapshot` lässt sich die zuvor ausgegebene Snapshot-ID festhalten.

```sh
foliosimlab research walkforward --config walkforward.yaml --output report.json
```

CAGR und maximaler Verlust je Testfenster rechnen wie TWR, Volatilität und Sharpe ohne Ein- und
Auszahlungen (Sparrate, Sparpläne, Entnahmen, ausgezahlte Dividenden): Sie werden aus der
zeitgewichteten Rendite bestimmt. Berichte vor Version 5 mit solchen Zahlungen zeigen
verzerrte Werte für CAGR und maximalen Verlust. Seit Berichtsversion 6 enthalten die Kennzahlen
jedes Testfensters auch die Kosten seines ersten Tages, seit Version 7 auch die von Einzahlungen
in ein leeres Depot; bitte ältere Berichte neu rechnen.
Seit Version 8 werden Volatilität und Sharpe bei nicht täglichen Kursen mit deren tatsächlichem
Abstand annualisiert, seit Version 9 auch bei zwei bis drei Kursen pro Woche.

Ohne `--output` erscheint der JSON-Bericht im Terminal. Ein fehlender oder veränderter
Snapshot sowie ein nicht registrierter, veränderter oder zu spät registrierter Benchmark
stoppen den Lauf. Der Bericht hält Konfigurations-Hash, Benchmark und gegebenenfalls
Snapshot-ID und Feature-Versionen fest. Der Snapshot wird dabei geprüft und referenziert,
aber nicht als Strategieeingabe verwendet. Die vorhandenen Strategien werden im
Trainingsfenster nicht angepasst; simuliert wird jeweils im Testfenster. Ergebnisse sind
Forschung, keine Anlageberatung.

### Wahrscheinlichkeitsprognosen
`foliosimlab research forecast train --config prognose.yaml` rechnet im Walk-forward
Quantil-Prognosen (naive empirische Quantile, lineare Quantilregression, optional LightGBM
über den Zusatz `gbm`) für konfigurierbare Horizonte und Quantilstufen und schreibt einen
Bericht mit Pinball-Verlust, Abdeckung und Intervallbreite je Zeitfenster. Mit `--conformal`
(oder `conformal: {fraction: …}` in der Konfiguration) werden die Intervalle auf einem
getrennten, zeitlich davor liegenden Kalibrierungsabschnitt konform kalibriert; der Bericht
zeigt Abdeckung roh und kalibriert gegen den Sollwert samt Toleranzband und das Ergebnis der
Abdeckungsprüfung (fehlende Daten ergeben „nicht ausgewertet", nie ein stilles Bestehen).
`foliosimlab research forecast report <Bericht.json> [--conformal] [--benchmark]` erzeugt den
HTML-Bericht. In der Oberfläche zeigt die Ansicht „Forschung" die Prognose mit Intervallen,
Abdeckung je Zeitfenster und Prüfstatus.

**Chronos-2 (nur Vergleich):** `foliosimlab research forecast benchmark --model chronos-2`
vergleicht das vortrainierte Modell auf denselben Zeitfenstern. Es ist als „zeitgenössisch
vortrainiert, nicht PIT-sauber" gekennzeichnet (die Trainingsdaten reichen über den
Prognosezeitpunkt hinaus), wird nie registriert und besteht keine Prüfregel. Der Zusatz
`chronos` (mit PyTorch) ist nicht im Installationspaket enthalten; die Modellgewichte werden
nur mit der ausdrücklichen Option `--download` in den Datenordner (`models/chronos-2`)
geladen. Alle Ergebnisse sind Rechenbeispiele, keine Anlageberatung.

### Makrodaten und FRED-Schlüssel
`foliosimlab data macro --source ecb` lädt die unterstützten EZB-Reihen. Für FRED/ALFRED
ist ein eigener kostenloser [API-Schlüssel](https://fred.stlouisfed.org/docs/api/api_key.html)
erforderlich. Die lokale API `PUT /api/settings/fred` nimmt JSON mit dem Feld `api_key`
entgegen; ein leerer Wert entfernt den Schlüssel. Er liegt außerhalb der Datenbank unter
`secrets/fred_api_key` im Datenordner und ist nicht in Sicherungen enthalten. Den Schlüssel
nicht in Konfigurationsbeispiele oder Berichte kopieren. Danach lädt
`foliosimlab data macro --source fred` alle konfigurierten Reihen; mit `--series UNRATE`
nur eine. Ohne Schlüssel bricht der Abruf sichtbar ab. ALFRED-Versionen werden ab ihrem
jeweiligen Veröffentlichungsstand berücksichtigt; bei älteren Daten muss die erste
verfügbare Version nicht dem ursprünglichen Veröffentlichungstag entsprechen. Details
und Nutzungsbedingungen: [Datenquellen](data-sources.md).

## 12. Vergleichsbericht

Unter „Vergleichsbericht“ werden mehrere Depots (virtuelle Anleger) und passive Benchmarks im selben
Zeitraum nebeneinandergestellt: Kennzahlen nach Kosten und Steuern, Entscheidungen nach Art
(einschließlich „nichts tun“), Krisenregel-Auslöser, übernommene Varianten und das Delta gegenüber
„nichts tun“ (kontrafaktisch, ab Beginn des Zeitraums). „Als Markdown und HTML exportieren“ legt den
Bericht im Datenverzeichnis unter `reports/comparison/` ab; auf der Kommandozeile:
`foliosimlab research compare --portfolio <ID> --portfolio <ID> --benchmark <ID>@<Version>`.
Weichen Kapital, Sparplan, Steuer oder Broker der Depots ab, weist der Bericht darauf hin. Die
Depots selbst bleiben unverändert. Simulation, keine Anlageberatung.

## 13. Texte und Wissen
Seit 0.8.0-alpha kann FolioSimLab Geschäftsberichte und andere Dokumente als zeitpunktbezogene
Belege speichern und Entscheidungen in Worten erklären. Alles bleibt auf deinem Rechner;
ein Sprachmodell ist optional und entscheidet nie. Keine Anlageberatung.

### ESEF-Import
ESEF/iXBRL-Berichte (Arelle) liefern Kennzahlen in den zeitpunktbezogenen Datenspeicher:

```
foliosimlab data esef import <bericht.zip> --entity <Instrument-ID> --available-at 2026-03-31
foliosimlab data esef fetch --lei <LEI> --entity <Instrument-ID>
```

`import` liest einen lokalen Bericht (`.zip` oder `.xhtml`), `fetch` ruft ihn von filings.xbrl.org ab. Der
Zeitpunkt, ab dem eine Zahl bekannt war (`available_at`), kommt aus der Quelle oder wird
ausdrücklich angegeben, nie aus dem Periodenende abgeleitet. Korrekturen erscheinen als
spätere Revisionen. Übersprungene Einträge werden mit Grund gezählt.

### Wissensansicht
Unter **Wissen** (`/wissen`) importierst du Dokumente (Upload oder `foliosimlab knowledge
import`), durchsuchst sie im Volltext und siehst Abschnitte mit hervorgehobenem Zitat.
Die Faktentabelle zeigt Status und Ablehnungsgrund. **Extrahieren** startet die
Faktenextraktion; ein Fakt wird nur akzeptiert, wenn sein wörtliches Zitat an der
angegebenen Stelle im Quelltext steht (und, wo vorhanden, mit XBRL übereinstimmt).
Dokumente werden nie verändert (SHA-256, nur anhängen).

### Optionales lokales Sprachmodell
Unter **Einstellungen → Sprachmodell** wählst du Ollama oder llama.cpp. Der Endpunkt muss
auf diesem Rechner liegen (`127.0.0.1`/`localhost`); nichts verlässt den PC. Erlaubt sind
nur Modelle mit Apache-2.0- oder MIT-Gewichten (Liste: `llm/models.yaml`, z. B.
`qwen3:4b`, `qwen3.5:9b`, `gpt-oss:20b`, `phi4-mini:3.8b`). FolioSimLab lädt keine Gewichte herunter; bei Ollama z. B.
`ollama pull qwen3:4b`, bei llama.cpp den Server mit `--alias <Modell-ID>` starten. Ohne
Modell funktioniert die gesamte App; das Installationspaket startet ohne installiertes LLM.

### Entscheidungserklärungen
Im Entscheidungsjournal steht zu jeder Entscheidung eine Erklärung mit Quellenkennzeichnung.
Sie entsteht immer zuerst als fester deutscher Textbaustein aus den gespeicherten Fakten.
Ein Modelltext wird nur übernommen, wenn jede Zahl, jedes Datum und jedes Instrument in
den zitierten Fakten vorkommt; sonst gilt der Textbaustein und der Grund wird vermerkt.
Interne Verweise und technische Feldnamen erscheinen nicht; die zitierten Fakten tragen
übersetzte Bezeichnungen und Werte.
Erklärungen werden unveränderlich zwischengespeichert. Sie sind Dokumentation der
Simulation, keine Empfehlung.

Die Ansicht **Wissen** importiert lokale HTML-, XHTML- und Textdokumente und durchsucht
ihre Abschnitte. PDF-Import wird nicht unterstützt. Fakten verweisen auf ihre Belegstellen;
die Extraktion benötigt ein bereites lokales Sprachmodell und prüft Vorschläge vor der
Annahme. Ollama oder llama.cpp sind optional und für Kernfunktionen nicht erforderlich.
Entscheidungserklärungen können ein lokales Modell nutzen; generierte Erklärungen werden
geprüft und können auf eine Vorlage zurückfallen. Details und Grenzen stehen in der
[Architektur](architecture.md). Die Erklärungen sind keine Anlageberatung.

## Echte Buchungen auf einem Echtdepot

Auf einem Echtdepot bietet das Journal **Echte Buchung erfassen**: Kauf, Verkauf,
Sparplan-Ausführung, Dividende (brutto, ausländische Quellensteuer), Gebühr, Einzahlung und
Auszahlung mit dem tatsächlichen Datum, Kurs, Menge und Orderentgelt. Es wird nichts an den
Broker gesendet. Ein Datum in der Vergangenheit (höchstens der letzte berechnete Tag) ändert
diesen Tag und alle späteren: Positionen, Kaufposten (FIFO), Steuertöpfe und Wertentwicklung
werden aus den Ereignissen neu berechnet.

Hat der Broker Steuer einbehalten (Kapitalertragsteuer, Solidaritätszuschlag, Kirchensteuer),
trägst du sie bei Verkauf oder Dividende ein; sie ersetzt die Schätzung der Steuer-Engine für
diese Buchung (auch eine eingetragene 0). Leere Felder bleiben Schätzungen. Das Journal kennzeichnet
Buchungen als **echt** und die Zahlen der Simulation als **geschätzt**. Eine Korrektur ist eine
Stornierung: Original und Stornierung bleiben sichtbar, danach buchst du neu. Eine echte Dividende
schließt die erwartete desselben Wertpapiers (siehe unten). Nicht modelliert und
abgelehnt: Fondskauf oder -ausschüttung in einem abgeschlossenen Jahr (Vorabpauschale schon
gebucht), Wertpapiere außerhalb des Depots, Fremdwährung, negativer Cash. Keine Anlageberatung.

**Aus einem Vorschlag buchen:** Nimmst du auf einem Echtdepot einen Vorschlag an (Jahresende, Konzentration, Krise, Nachkauf), wird die Antwort wie bisher im Entscheidungsprotokoll festgehalten und danach **Echte Buchung erfassen** vorbelegt geöffnet: Jahresende mit Verkauf und anschließendem Rückkauf der vorgeschlagenen Menge (nacheinander), Krise mit dem Verkauf der Position, Nachkauf mit dem Kauf einer Sparplanrate (abgerundet auf sechs Nachkommastellen), Konzentration mit dem Verkauf, wenn es keine Sparplan-Umlenkung gibt; eine Umlenkung zeigt die neuen Sparplanbeträge ohne Buchung, den Verkauf erfasst du bei Bedarf über eine Schaltfläche. Datum ist heute (höchstens der letzte berechnete Tag), Kurs der zuletzt gezeigte Schlusskurs mit Datum; du passt alles an die Abrechnung an. Schließen des Formulars lässt die Antwort bestehen und bucht nichts. Eine gespeicherte Buchung verknüpft sich mit dem Vorschlag: das Entscheidungsprotokoll zeigt „Gebucht“ mit der Buchungsnummer.

## Depotauszug abgleichen

Im Journal eines Echtdepots lädt **Depotauszug abgleichen** den Depotauszug deines Brokers als CSV
(allgemeines Format `isin,quantity,avg_cost[,acquired]` oder die „Depotübersicht“ von ING; siehe
`docs/data-import.md`). Die Datei bleibt auf deinem Rechner, es gibt keine Verbindung zum Broker.
Verglichen wird je Position zum Stand des Auszugs (Datum aus der Eingabe, sonst aus der Datei, sonst
der letzte berechnete Tag): Stückzahl und Einstandskosten, fehlende und überzählige Positionen, jeweils
mit einem Satz in Klartext. Positionen, die übereinstimmen, sind eingeklappt.

Die gewählten Abweichungen buchst du als **Bestandskorrektur**: Stückzahl und Einstandskosten werden
angepasst, es bewegt sich kein Geld und es entsteht kein Verkauf. Ist die Abweichung ein echter Verkauf
oder eine Dividende, erfasse sie besser als echte Buchung, damit die Steuer stimmt. Danach zeigt derselbe
Auszug keine Abweichung mehr; Bestand, Steuerlose und Bewertung werden aus den Ereignissen neu berechnet.
Eine Datei in unbekanntem Format oder mit einer unlesbaren Zeile wird mit Zeile und Grund abgelehnt, es
wird nichts gebucht. Eine ISIN außerhalb der Wertpapierliste wird gezeigt, aber nicht gebucht. Keine
Anlageberatung.

## Hinweise für Echtdepots (Konzentration)

Liegt nach dem Tageslauf eine Position eines Echtdepots über der Gewichtsschwelle (Standard 20 %; bei importierten Fondsbeständen mit Durchschau), erscheint auf der Depotseite unter Wert und Gewinn in der Liste **Vorschläge** ein **Vorschlag** mit Status „offen“ und kommt per Telegram (Ereignis „Neue Entscheidung“). Fonds ohne importierte Bestände werden nach ihrem Index beurteilt: Ein breiter Indexfonds (z. B. MSCI World, MSCI ACWI, FTSE All-World, STOXX Europe 600) ist keine Klumpenposition; ein enger (z. B. Euro Stoxx Select Dividend 30) wird wie eine Einzelposition gemeldet. Ist der Index unbekannt (etwa bei selbst angelegten Fonds), steht dort nur „Fondsbestand ohne Durchschau, nicht bewertet“, ohne Verkaufsoption. Die Liste zeigt je Vorschlag Titel, Anlass und Steuereffekt mit **Annehmen** und **Ablehnen**; die Einzelheiten öffnet **Details**. Der Vorschlag nennt Gewicht und Schwelle, empfiehlt zuerst, die **Sparpläne umzulenken** (neue Aufteilung, Monate bis unter die Schwelle bei aktuellen Beträgen und unveränderten Kursen; kein Verkauf, keine Steuer), danach als zweite Option einen **Verkauf** mit Gebühr und geschätzter Steuer (oder „nicht modelliert“) und nennt „Nichts tun“ als Alternative. Annehmen oder Ablehnen verlangt eine Begründung (Feld erscheint nach dem Klick) und steht im Entscheidungsprotokoll; es wird nichts ausgeführt. Pro Depot und Position gibt es höchstens einen offenen Vorschlag, nach einer Antwort 30 Tage Pause. Unter **Einstellungen → Hinweise für Echtdepots** lässt sich jede Regel (Jahresende, Konzentration) ein- und ausschalten und die Schwelle setzen (API `/api/settings/watch-rules`, MCP `get_watch_rules`, `set_watch_rules`, `concentration_proposals`). Simulation, keine Anlageberatung.


## Hinweise für Echtdepots (Krise und Nachkauf)

**Krisenprüfung:** Fällt eine Position eines Echtdepots vom bisherigen Höchstkurs (bereinigter Schlusskurs) auf oder unter die Krisenstufe „Prüfen“ (Standard 20 %; „Beobachten“ ist die Hälfte; eine einzelne Position erreicht höchstens „Prüfen“ – „Handeln“ gibt es nur für die in der Strategie eingestellten Depot- oder Marktschwellen), erscheint ein **Vorschlag** mit dem Rückgang, vergleichbaren früheren, vollständig erholten Rückgängen derselben Position aus den gespeicherten Kursen (Tiefe, Monate bis zur Erholung), Gebühr und geschätzter Steuer eines Verkaufs des gesamten Bestands jetzt (oder „nicht modelliert“) und „Nichts tun“ als erster Alternative. **Nachkauf:** Liegt ein Wert mit aktivem Sparplan mindestens X % (Standard 15 %) unter seinem 52-Wochen-Hoch oder 200-Tage-Mittel, schlägt die App eine einmalige Aufstockung um eine Sparplanrate vor, mit der Gebühr der Einzelorder gegenüber der Sparplanausführung. Beide Regeln lassen sich unter **Einstellungen → Hinweise für Echtdepots** ein- und ausschalten und die Schwellen setzen. Pro Regel und Position gibt es höchstens einen offenen Vorschlag, nach einer Antwort 30 Tage Pause und je Regel und Depot höchstens zwei neue Vorschläge in sieben Tagen. Annehmen oder Ablehnen verlangt eine Begründung (Entscheidungsprotokoll); Telegram meldet neue Vorschläge. Fehlt der Kursverlauf (zu kurz, veraltet, kein Anpassungsfaktor), steht die Position als „nicht modelliert“ da; es werden keine Werte ergänzt. Es wird nichts ausgeführt. Simulation, keine Anlageberatung.

## Sparpläne auf einem Echtdepot: erwartet, bis der Broker ausführt

Auf einem Echtdepot kauft die Simulation nicht zu einem simulierten Schlusskurs. Am
Sparplantag steht die Ausführung als **erwartet** auf der Depotseite, im Journal und in der
täglichen Nachricht; der Bestand ändert sich nicht. **Bestätigen** öffnet das Formular
(Datum und Betrag vorbelegt): trage Kurs, Stückzahl und Orderentgelt der Abrechnung ein.
**Ausgefallen** schließt den Eintrag ohne Buchung. Wer es bequemer mag, schaltet pro Depot
**Sparpläne automatisch zum Schlusskurs bestätigen** ein (Schätzung wie in einer Simulation).
Offene Erwartungen, die älter als 5 Handelstage sind, erscheinen als Datenwarnung in der
täglichen Nachricht.

## Dividenden und offene Posten auf einem Echtdepot

Ein Echtdepot legt Dividenden nie selbst wieder an und bucht keine Schätzung. Am Ex-Tag (bzw.
dem nächsten Handelstag) steht die Dividende als **erwartet** da, mit geschätztem Brutto,
Quellensteuer und Netto: auf der Depotseite, im Journal und in der täglichen Nachricht. Bestand
und Guthaben ändern sich erst, wenn du **Gutschrift bestätigst** (Formular vorbelegt; Datum,
Brutto und Steuern aus der Abrechnung eintragen). **Ausgefallen** schließt den Eintrag ohne
Buchung. Bestätigst du Sparplan-Ausführungen oder erfasst du Trades mit Datum vor dem Ex-Tag,
passt sich die erwartete Dividende an den dann gehaltenen Bestand an; ebenso, wenn du eine
bestätigte Dividende stornierst.

Eine zum Jahreswechsel noch erwartete oder schon gebuchte Fondsausschüttung mindert die
Vorabpauschale dieses Jahres; eine spätere Korrektur zieht sie nicht ein zweites Mal ab.
Abgeschlossene Jahre werden nicht neu berechnet: Setzt du eine solche Ausschüttung erst nach dem
Jahreswechsel auf **Ausgefallen** oder trägst andere Beträge ein, bleibt die gebuchte
Vorabpauschale unverändert.
Auch die darauf gebuchte Steuer bleibt stehen. Reicht das Guthaben nach einem Storno nicht mehr
dafür, bucht die Anwendung den Fehlbetrag als Einzahlung (Schätzung, § 44 Abs. 1 Satz 7 EStG) und
storniert sie wieder, sobald eine spätere Buchung sie überflüssig macht.

Startseite und Depotseite zeigen nur eine Zeile („N Ausführungen offen · M Dividenden offen“).
Darin bestätigst du alle oder ausgewählte Posten auf einmal zum erwarteten Wert (Sparplan:
Schlusskurs am Sparplantag mit Sparplan-Entgelt; Dividende: Schätzung) oder setzt sie auf
ausgefallen. Solche Buchungen sind im Journal als **bestätigt ohne Abrechnung** markiert; zum
Korrigieren stornierst du sie und buchst neu. Fehlt ein Schlusskurs, bleibt der Posten offen.

Früher geschätzt gebuchte Dividenden eines Echtdepots werden beim ersten Start storniert
(samt Wiederanlage oder Auszahlung) und als erwartet geführt. Wurden die wieder angelegten
Stücke inzwischen verkauft, bleibt die Dividende gebucht und die Entscheidungsliste nennt den
Grund. Offene Dividenden, die älter als 30 Handelstage sind, erscheinen als Datenwarnung.
Simulationen behalten ihren Umgang mit Dividenden; die Alternativen eines Echtdepots lassen
Dividenden wie das Depot als Guthaben stehen (»Depot unverändert halten« erst nach deiner Bestätigung). Keine Anlageberatung.
