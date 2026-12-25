# Finanzamtsgebiete – Fortführung 1.1.5 / 1.1.6 (DEV 0.8.0)

## Baseline und Rechtsstand

Die bundesweite Datei `Finanzamtsgebiete-DE.gpkg` ist ein interner Kandidat, kein
amtlich herausgegebener Finanzamtsgrenzdatensatz und keine Einzelfallauskunft.
1.1.5 verbindet die bisherige bundesweite Partition mit den kommunalen
Stadtteilgeometrien von Chemnitz, Dresden und Leipzig und der sächsischen
Finanzverwaltungszuständigkeitsverordnung (siehe `finanzamt_kommunal.json`).
VG25: 31.12.2025; GV-ISys: 30.11.2026; GemFA: Export 16.12.2026 06:31.
Die Stände sind ausdrücklich verschieden; die AGS-Kompatibilität ist keine
vollständige zeitliche Harmonisierung. Originalgeometrien und Quellenbelege
bleiben separat archiviert. Kein Eingriff in PostGIS oder Produktivdienste.

## Elf reproduzierbare Chemnitzer Widersprüche

`config/gemfa/gemfa-konflikte-de.sn.json` enthält genau elf Adressen (ohne
Hauskoordinaten/Objekt-ID) aus der archivierten Datei
`kommunal-adressabgleich.json`, mit GemFA-Referenzhash und kommunaler Zuordnung.

| Straße, Hausnummer | PLZ | Stadtteil | GemFA | Kommunale Rechtszuordnung |
|---|---|---|---|---|
| An der Heideschänke 5 | 09127 | Adelsberg | 3215 | 3214 |
| Haydnstraße 1 | 09119 | Kapellenberg | 3214 | 3215 |
| Parkstraße 17a–17i (9 Adressen) | 09120 | Kapellenberg | 3214 | 3215 |

Es handelt sich um Konflikte zwischen Quellen, nicht um bereits amtlich
bestätigte Fehler in GemFA. Reproduziert wird die **direkte positive** Regel
mit der vorhandenen GemFA-Logik (PLZ, Straßenname, Hausnummer einschließlich
Zusatz, AGS). Kein automatischer Regelwechsel; keine Erweiterung von
Hausnummernintervallen. Berechnete Ergebnisse werden je Export mit SHA256,
Exportdatum und Matcher-Hashes archiviert. Ein unveränderter Originalexport
muss sämtliche elf Widersprüche reproduzieren. Neue Versionen unterscheiden
unverändert, stimmt mit archivierter Rechtszuordnung überein, keine eindeutige
Regel oder neuer Widerspruch.

## Quellenprüfung

Bestehende tägliche/periodische systemd-Timer der Verwaltungsgebietsprüfung
nutzen weiterhin `scripts/verwaltungsgebiete/update.py`. Bei vorhandener
Konfliktkonfiguration wird automatisch der verifizierte Remote-GemFA-Export
geprüft, nicht bloß die lokale aktuelle Datei. Vollprüfung zusätzlich:
Sachsen-Rechtsquelle, drei sächsische Kommunalquellen, NRW-Rechtsquelle
und zwei NRW-Kommunalquellen. Ursprungsantworten, Metadaten, Hashes und
Vergleich bleiben unter dem jeweiligen Aktualitätsprüflauf erhalten.
Verglichen werden eindeutige Stadtteil-IDs, Attribute und geometrische
Gleichheit, nicht nur Anzahl oder HTTP-Metadaten. Rechtsänderungen, ablaufende
Fassungen, fehlende Quellen und geometrische Änderungen melden Prüfbedarf;
keine automatische Aktivierung. Pro Version muss ein vollständiger Bezugsstand
eindeutig sein; unvollständige Kandidaten werden ignoriert, Mehrdeutigkeit
blockiert die Prüfung. Kandidaten/Originale niemals löschen, um Fehler zu
verdecken. Der Prüflauf ist keine automatische Neuberechnung sämtlicher Flächen.

## Version 1.1.6 – NRW-Pilot, bundesweites GeoPackage

Quellen und die expliziten BUFA/Stadtteil-ID-Regeln liegen in
`config/gemfa/finanzamt_kommunal_nrw.json`. Rechtsquelle:
[FA-ZVO NRW, § 2, Fassung 01.01.2026](https://recht.nrw.de/lrgv/rechtsverordnung/01012026-finanzamtszustaendigkeitsverordnung-fa-zvo/).
Diese gilt bis 31.12.2026; die bereits publizierten Fassungen 01.01.2027 und
30.01.2027 sind **nicht** Bestandteil dieser historischen Fortschreibung.
Geometrien:
[Köln, 86 Stadtteile](https://data.gov.de/suche/daten/stadtteile-koln),
[Bochum, sechs Stadtbezirke](https://opendata.ruhr/dataset/bochum-stadtgebiet_stadtbezirke).
Lizenz: Datenlizenz Deutschland – Zero 2.0 laut jeweiligen Quellenkatalogen.
Rechtsparagraphen und amtliche Stadtteil-IDs müssen exakt zum versionierten
Mapping passen. Vollabrufe werden doppelt geprüft, Originale archiviert.
Normierung auf EPSG:25832. Köln hat sieben, Bochum zwei allgemeine BUFA-Bezirke.
Die geprüfte Bochumer Originalquelle enthält eine kleine interne Überlappung
von rund 0,219 m² innerhalb desselben Amtsbezirks; diese wird durch dessen
Vereinigung aufgehoben, nicht durch eine heimliche Geometriekorrektur.
BUFA-übergreifende Überlappung ist <0,001 m² und wird separat ausgewiesen
(maximal 0,1 m²). Bei größeren Abweichungen bricht der Builder ab.

Rechtszuordnung nur in belegter kommunaler Maske; außerhalb bleiben
alle vorherigen Flächen erhalten. Abweichende Außengrenzen gegen VG25,
Restflächen und fachliche Wechsel sind separate Prüflayer. Hauskoordinaten
werden lesend aus PostGIS abgeglichen; Köln verwendet zusätzlich den
bereits archivierten amtlichen Straßenkatalog mit eindeutigen Straßen-ID-,
Hausnummern- und PLZ-Belegen. Widersprüche zwischen rohem und kommunal
normalisiertem Treffer werden nicht als eindeutige Treffer gezählt.
Es gibt keine bundesweite automatische Zuweisung aller noch offenen Flächen.

```bash
export PYTHONPATH=/opt/behoerdenfinder-dev/source/behoerden-finder/src:/opt/behoerdenfinder-dev/source/behoerden-resolver/src
ROOT=/opt/behoerdenfinder-dev
PY="$ROOT/.venv/bin/python"
BASE="$(cat /root/finanzamtsgebiete-v115.path)"
TS=$(date -u +%Y%m%dT%H%M%SZ)
DATA="$ROOT/geodaten/adressen/finanzaemter/gemfa/bzb"
CFG="$ROOT/source/config/gemfa/finanzamt_kommunal_nrw.json"
"$PY" -m behoerden_finder.finanzamt_bund fortfuehrung rank --release "$BASE" --config "$CFG" --output "$DATA/prioritaeten/$TS-v115"
"$PY" -u -m behoerden_finder.finanzamt_bund kommunal-nrw --previous "$BASE" --config "$CFG" --archive "$ROOT/geodaten/verwaltungsgebiete/de.nw" --output "$DATA/releases/$TS-v1.1.6-candidate"
```

Wiederholung mit `--snapshot-id <ID>` nutzt die eigenen archivierten NRW-Quellen
statt erneut abzurufen; der Adressdatenstand muss für einen identischen
Adressabgleich zusätzlich unverändert sein. Quellen, Geometrien und
konfigurierte Rechtsfassung werden erneut geprüft. Ausgabe atomar erst
nach erfolgreicher Prüfung. Bestehende Kandidaten werden nicht überschrieben.

Aktuelle Karte: `gebietskulisse` (inklusive offener/Sonderflächen) und
`finanzamtsgebiete` (nur zugeordnete Kandidaten); historische Layer bleiben
als Nachweise erhalten. Der neue Qualitätsbericht gibt Restfläche,
Flächenabdeckung, Wechsel, Quellkonflikte und Topologie getrennt an.

## Arbeitsliste

`fortfuehrung rank` liest die tatsächlichen offenen Polygone einer
vollständigen Version 1.1.5/1.1.6; prüft SHA256 und Flächenbilanz und gruppiert
nach AGS. `prioritaeten.csv` und `prioritaeten.json` enthalten Fläche,
Quellenstatus, GV-ISys-/WFS-Hinweise, Sondergebietshinweis, Quellenrang und
unabhängigen Flächenrang. Zuerst Quellen mit Rechtsgrundlage und kommunaler
Geometrie, innerhalb der Gruppe absteigend nach Fläche; dann weitere
amtliche Quellen, statistische Hinweise, zuletzt noch zu recherchierende
Fälle. Gemeindefreie Flächen werden nicht durch bloße Nachbarschaft einem
Amt zugeschlagen. Der zuletzt gemeldete Restbestand 1.1.5 beträgt 505,51 km²;
die genaue neue Reihenfolge und der Gewinn für 1.1.6 müssen auf dem Server
berechnet werden, nicht aus älteren Berichten geschätzt.

### Katalogprüfung Köln (Korrektur 1.1.6)

GovData veröffentlicht die Lizenz nicht zwingend im sichtbaren HTML.
Der Parser `govdata_catalogue.py` liest die JSON-Modelle der eingebetteten
Next.js/React-Flight-Blöcke **ohne JavaScript-Ausführung**; Textblöcke sind
kein Lizenznachweis. Gepinnt sind der Datensatz `stadtteile-koln`
(ID `78a94908-8085-4e45-8fc2-b2b65becf890`) und die Ressource
Stadtteil JSON (ID `d3f244d7-1515-4fad-afbe-ae383ec4b7b5`).
Geprüft werden Titel, IDs, Format, exakter HTTPS-Dienstpfad und die
eigene aktive, offene Lizenz dieser Ressource
(`http://dcat-ap.de/def/licenses/dl-zero-de/2.0`). Eine Lizenz
einer anderen Ressource oder ein Worttreffer im HTML reicht nicht.
Änderungen an der Identität, der Lizenz oder nicht lesbare Metadaten
blockieren die Verarbeitung. Der Katalog wird unverändert archiviert,
sein konkreter strukturierter Nachweis im Snapshot-Manifest festgehalten
und bei der Wiederverwendung des Snapshots erneut geprüft. Der Parser
wird mit dem Release samt SHA256 archiviert. Diese Korrektur ändert
keine geometrische oder fachliche Zuordnungsregel.

### Korrektur fremder BUFA innerhalb einer geprüften Stadt (1.1.6)

Die archivierte Adressauswertung 1.1.1 (im Bezugsrelease 1.1.5 erhalten)
enthält für Bochum (AGS 05911000) einen eindeutigen Stützpunkt mit BUFA 5314
und daraus eine Voronoi-Fläche von 22.148,644469 m². Die direkten
GemFA-Gemeindereferenzen lauten 5306 und 5350. BUFA 5314 ist FA489
(Dortmund-West), mit direkter Referenz zur Stadt Dortmund (05913000).
Nach § 2 Abs. 3 Nr. 18 FA-ZVO NRW, Fassung 01.01.2026, liegt der
allgemeine Bezirk in Dortmund. Sonderzuständigkeiten und der GemFA-Export
werden nicht verändert.

Die Konfiguration erlaubt diesen konkret belegten Konfliktfall, nicht
beliebige Fremd-BUFA. Vor einem Wechsel werden Dienststellenidentität und
direkte Referenzen im originalen GemFA, der SHA256-Fingerabdruck der
Rechtsklausel, die historische Stützpunktzahl und die Geometrie im
archivierten Layer `teilgebiete` geprüft. Die alte Fläche der BUFA innerhalb
der Stadt muss mit diesem Voronoi-Polygon übereinstimmen (0,1 m²
numerische Toleranz). Unbekannte Fremd-BUFA, andere Herkunft, zusätzliche
direkte Referenzen und nicht identische Geometrien blockieren den Lauf.

Nur der durch Stadtbezirke und Rechtsgrundlage belegte Teil wird an die
dortigen allgemeinen Finanzämter übertragen. Nicht belegte Restflächen
sowie die vollständige Geometrie außerhalb der belegten Masken bleiben
je BUFA unverändert (numerische Toleranz 0,1 m²). Die bundesweite BUFA-Menge
bleibt identisch. Wechsel werden aufgeschlüsselt im räumlichen Layer
`kommunale_zuordnungswechsel_nrw`, als Prüftabelle
`fremdbufa_konflikte_nrw` und in `fremdbufa-konflikte-nrw.json` abgelegt.
Der erneute Adressabgleich dokumentiert Treffer des früheren fremden
Finanzamts innerhalb seines bisherigen Polygons, ohne Einzelfallregeln
umzuschreiben. Der historische Stützpunkt ist erst dann als konkrete
Adresse identifiziert, wenn dieser Abgleich ihn tatsächlich findet.
