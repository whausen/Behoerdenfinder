# VG25-GemFA – reproduzierbarer bundesweiter Gemeindebestand

Builder 1.0.2, Behördenfinder DEV 0.8.0. Dies ist ein abgeleiteter Datensatz zur
Schlüsselkompatibilität mit dem konkreten GemFA-XML, keine neue amtliche Ausgabe
des BKG und kein Finanzamts-Zuständigkeitsdatensatz.

## Eingaben und fachliche Regeln

- **BKG VG25:** unveränderte Original-GPKG-Datei aus dem archivierten ZIP
  (https://daten.gdz.bkg.bund.de/produkte/vg/vg25_ebenen/aktuell/vg25.utm32s.gpkg.zip).
  Geometriestand aus der enthaltenen `aktualitaet.txt`, nicht aus Download- oder
  Änderungsdatum; Original-Nutzungsbedingungen gelten. Das Programm gleicht GPKG,
  Anlagen-PDF und Datumsdatei mit dem SHA256-geprüften ZIP ab.
- **BZSt GemFA:** Original-XML und Manifest, XML-SHA256. Die eindeutigen AGS des
  XML sind die Zielmenge. Keine stillen Datums- oder Schlüsselkorrekturen.
- **Destatis GV-ISys:** archiviertes GV100AD-ZIP, bestehender Parser
  `archive_sources.gv_records`, AGS/ARS, Gemeindetyp, BUFA und Stichtag.
- **Destatis Gebietsänderungen:** archivierte Jahres-XLSX, bestehender
  `parse_gebietsaenderungen`-Parser, Nachweiszeile und Wirksamkeitsdatum.
- **HVBG Hessen:** archivierte GML-Quelle und geprüftes abgeleitetes GPKG.
  WFS: https://basisdienste.geoportal.hessen.de/ogc/borders .
  Nur für den Identitätsnachweis Hanau, nicht als Ersatzgeometrie.

Priorität: identische AGS, dann genau die nachgewiesenen, konditional anwendbaren
Transformationen. Fehlt ein nicht belegbarer AGS, bricht der Builder ab.

1. Hanau: 06435014 → 06415000. Auskreisung, gültig ab 01.01.2026.
   Destatis-Änderungszeile und alter/neuer ARS, GV-ISys-Ziel und Vergleich mit
   der amtlichen Landesgeometrie werden geprüft. Die 99%-Überdeckungsgrenze
   in **beiden** Richtungen dient nur der räumlichen Identitätsprüfung.
   Die ältere VG25-Geometrie wird bewusst nicht durch eine geometrisch
   anders aufgelöste Landesfläche ersetzt; so entstehen keine neuen
   Lücken oder Überschneidungen an Nachbargrenzen.
   Ergänzender Nachweis: https://www.hanau2.hanau.de/rathaus/politik/kreisfreiheit/149702.html .
2. Saarland: 10942115 → 10042999. BKG VG, Anlage D
   (https://sgx.geodatenzentrum.de/web_public/gdz/dokumentation/deu/anlagen_vg.pdf),
   unterscheidet den BKG-Sonderschlüssel (dritte Stelle 9) und die statistische
   Darstellung des saarländischen gemeinsamen Hoheitsgebiets. Im PDF aus dem
   Original-ZIP werden die konkrete Perl-Tabellenzeile und der statistische
   AGS geprüft; GV-ISys bestätigt AGS, ARS, Typ 66, leere BUFA.
   Der Status bleibt Sondergebiet und beinhaltet **keine Finanzamtszuordnung**.

Datenstände können voneinander abweichen. GemFA-AGS, welche im aktuellen
GV-ISys fehlen, werden nicht ohne Beleg geändert (z.B. Nordkehdingen).
ARS-Abweichungen bei unverändertem AGS werden ausgewiesen, nicht automatisch
transformiert. Der Datensatz umfasst ausschließlich die Gemeindeebene.

## Aufruf und Ausgabe

Im DEV-Repository ausführen (Python 3.12, Shapely/GEOS oder OGR/GEOS, GDAL CLI,
pdftotext, openpyxl und vorhandene Verwaltungsskripte):

```bash
PY=/opt/behoerdenfinder-dev/.venv/bin/python
ROOT=/opt/behoerdenfinder-dev
DATA=$ROOT/geodaten/verwaltungsgebiete
cd "$ROOT/source"
"$PY" -m unittest discover -s scripts/verwaltungsgebiete -p test_vg25_gemfa.py -v
"$PY" -u scripts/verwaltungsgebiete/build_vg25_gemfa.py \
    --vg-snapshot "$DATA/vg25/snapshots/20261224T185425Z" \
    --gemfa "$ROOT/geodaten/adressen/finanzaemter/gemfa/snapshots/20261216_0631-9f2ddfc4455d/gemfa.xml" \
    --gv-snapshot "$DATA/gv-isys/snapshots/20261224T185651Z" \
    --changes-snapshot "$DATA/gebietsaenderungen/snapshots/20261224T190633Z" \
    --hvbg-dir "$DATA/de.he/snapshots/20261224T184914Z/validierung-ZItobiXp" \
    --previous "$DATA/vg25-gemfa/releases/20261224T210505Z-v1.0.0-candidate/VG25-GemFA.gpkg" \
    --output "$DATA/vg25-gemfa/releases/$(date -u +%Y%m%dT%H%M%SZ)-v1.0.2-candidate"
```

Der optionale bisherige Kandidat wird unabhängig geprüft. Bei späteren Läufen
die konkreten archivierten Snapshots nach Inhaltsprüfung angeben; keine Auswahl
per ungeprüftem `current` und keine automatische Übertragung unbekannter
Schlüssel. Die XLSX muss in ihrem Snapshot eindeutig sein.
Der Lauf erstellt atomar einen neuen Kandidaten mit:

- `VG25-GemFA.gpkg`: `vg25_gem`, genau ein Objekt pro GemFA-AGS. Original-AGS,
  -ARS, -Name und -OBJID bleiben in eigenen Feldern erhalten. `GEMFA_MATCH=1`
  bedeutet nur Schlüsselzuordnung. `FINANZFLAECHE_OK=0` für alle Objekte,
  weil Finanzzuständigkeiten in diesem Lauf ausdrücklich nicht freigegeben werden.
- `vg25_weitere_gebiete` im selben GPKG: alle übrigen VG25-Flächen mit
  ursprünglichen Attributen; nicht als reguläre GemFA-Gemeinden verwenden.
- `qualitaetsbericht.json`, `schluesseltransformationen.json`, `manifest.json`,
  Skriptkopie und `SHA256SUMS`.

Alle Flächen müssen gültig, nicht leer, positiv groß, in EPSG:25832 und je
Schlüssel eindeutig sein. Jede Ausgabegeometrie muss der zugehörigen
Originalgeometrie räumlich entsprechen (bei nicht identischem WKB:
topologische Gleichheit). Die beiden Ausgabelayer zusammen müssen genau den
Originalbestand abbilden. Insoweit sind neue Lücken und Überschneidungen
gegenüber VG25 ausgeschlossen. Eine zusätzliche Paarprüfung der Originalflächen
ermittelt sämtliche berechneten positiven Schnittflächen; Überschneidungen
größer 1 m² werden zusätzlich gezählt, Sondergebiete getrennt markiert.
Die 1 m² sind eine Berichtsschwelle, keine automatische Freigabe. Absolute
Lückenfreiheit gegenüber einer unabhängigen Landes-/Bundesgrenze wird nicht
behauptet. Die Quelle selbst kann bereits Abweichungen enthalten.

Bei gleichem Eingabestand sind Schlüssel, Attribute und Geometrien reproduzierbar;
GPKG-Dateibytes und Zeitstempel müssen nicht identisch sein. Manifest dokumentiert
SHA256, Quell-URLs, Codehashes, Git-HEAD, GDAL/GEOS und Versionsnummer.
Kein automatisches current-Update, keine Datenbankänderung, kein Service-Neustart.
Bei fachlicher oder geometrischer Abweichung keine automatische Freigabe.

## Nutzung für Finanzamtsflächen

Erst nach Prüfung der Ergebnisse: die vorhandenen GemFA- und
`gemfa_flaechen.py`-Verfahren erweitern. Gemeinden mit einer eindeutig
nachgewiesenen allgemeinen örtlichen Zuständigkeit eignen sich zur Aggregation.
Mehrere Finanzämter, Straßen-/Hausnummernregeln, Sondergebiete sowie fehlende
oder strittige Zuordnungen erfordern die vorhandene Detailprüfung und bleiben
bis dahin ausdrücklich offen. Keine Geometrie aus bloßem Namensmatching.


## Hotfix 1.0.2

GemFA-Gemeinden werden ausschliesslich aus BundeslandListe/Bundesland/GemeindeListe/Gemeinde gelesen. GemeindeRef-Elemente aus Zustaendigkeitsregeln werden nicht als Gemeindestammdaten interpretiert.
