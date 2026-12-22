# Bundesweiter Adressdatenbestand (DEV)

## Meilenstein 19.12.2026

Die Statusabfrage auf DEV bestätigte 16/16 importierte Bundesländer und **22.940.729 Adressdatensätze**. Dies belegt die Integration aller Landesbestände, nicht die Vollständigkeit aller realen Adressen oder Adressattribute. Der Bestand ist intern in PostGIS (`behoerden.adressen_de`); keine öffentliche Adress-API allein durch diesen Import.

| Land | Akzeptiert | Quelle/Format | Importweg |
|---|---:|---|---|
| SH | 955109 | ALKIS HK TXT | `sh --file … --info … --expected 955109` |
| HH | 284575 | ALKIS GML | `hamburg --file … --expected 284575` |
| NI | 2646505 | INSPIRE AD WFS → CSV | Profil de.ni.json |
| HB | 176374 | ALKIS Gebäudeadressen WFS → CSV | Profil de.hb.json |
| NW | 4513544 | ALKIS Gebäudereferenzen TXT | `nrw --file … --reference … --expected 4513544` |
| HE | 1592882 | ALKIS NAS ZIP | `hessen --file … --expected 1592882` |
| RP | 1406086 | Amtliche HK CSV | Profil de.rp.json |
| BW | 3385223 | ALKIS HK TXT | Profil de.bw.json |
| BY | 3571261 | Amtliche LoD2-Modelle → abgeleitete Adresspunkte | Profil de.by.json |
| SL | 335602 | INSPIRE AD WFS → CSV | Profil de.sl.json |
| BE | 403303 | WFS GeoJSON | `berlin --file … --expected 403303` |
| BB | 869978 | Gazetteer Brandenburg/Berlin GeoJSON, Landesfilter | `brandenburg --file … --expected 869978 --expected-total …` |
| MV | 519370 | HK light TXT | `mv --file … --expected 519370` |
| SN | 991191 | Amtliche HK TXT | `sachsen --file … --expected 991191` |
| ST | 664766 | ALKIS Gebäudereferenzen TXT | `st --file … --expected 664766` |
| TH | 624960 | Nationales HK-DE 5.2 TXT | Profil de.th.json |

Zahlen gelten für den bestätigten Snapshot und werden bei künftigen Lieferungen nicht blind übernommen. In Bayern handelt es sich ausdrücklich nicht um amtliche Hauskoordinaten. Landesbezogene OSM-Daten sind nicht Bestandteil dieses Imports.

## Quellen und Konfiguration

Die Profile liegen unter [config/adressen](../config/adressen/); für die neun älteren dedizierten CLI-Aktionen sind die quellenspezifischen Konfigurationen im [Importer](../behoerden-finder/src/behoerden_finder/adressen_de.py) hinterlegt. Insbesondere die Zusatzprüfungen für NRW, Brandenburg und SH müssen bei einem späteren Umstieg auf externe Profile erhalten bleiben. Die tatsächliche Importdatei, Prüfsumme, Quellenkonfiguration, Datenstand (soweit bekannt), Lizenz und Importdatum werden in `behoerden.adressen_de_import` gespeichert. Der Qualitätsbericht exportiert diese Informationen je Land.

Amtliche Ausgangsquellen der dedizierten CLI-Aktionen:

- SH: https://geodaten.schleswig-holstein.de/gaialight-sh/_apps/dladownload/dl-hk_alkis.html (verschachteltes ZIP, UTM, Begleitdatei).
- HH: https://daten-hamburg.de/opendata/ALKIS_Adressen/ALKIS_Adressen_HH_2026-04-03.zip (datierte Lieferung; bei Aktualisierung Portal prüfen).
- NW: https://www.opengeodata.nrw.de/produkte/geobasis/lk/akt/gebref_txt/gebref_EPSG25832_ASCII.zip (zusätzlich Gemeindereferenzzahlen).
- HE: https://hvbg.hessen.de/liegenschaftskataster/hauskoordinaten (NAS-ZIP über Downloadcenter).
- BE: https://gdi.berlin.de/services/wfs/adressen_berlin (GeoJSON).
- BB: https://ogc-api.geobasis-bb.de/datasets/gaz/collections/Hauskoordinaten/items?bulk=true&f=json (enthält auch Berlin; Quellgesamtzahl separat prüfen).
- MV: https://www.geodaten-mv.de/dienste/alkis_hklight_atom (ATOM → HKlight.zip).
- SN: https://www.geodaten.sachsen.de/downloadbereich-hauskoordinaten-4172.html (ASCII-ZIP).
- ST: https://www.geodatenportal.sachsen-anhalt.de/gfds/de/gdp-open-data.html (manueller Portalbezug).

## Ausführung auf DEV

```bash
cd /opt/behoerdenfinder-dev/source
export PYTHONPATH="$PWD/behoerden-resolver/src:$PWD/behoerden-finder/src:${PYTHONPATH:-}"
ROOT=/opt/behoerdenfinder-dev/geodaten/adressen
PY=/opt/behoerdenfinder-dev/.venv/bin/python
"$PY" -m behoerden_finder.adressen_de status
```

Allgemeiner CSV-Import (erwartete Anzahl und Profil vorab prüfen):

```bash
"$PY" -m behoerden_finder.adressen_de import --file DATEI --profile PROFIL.json --expected ANZAHL
```

Für den Snapshot 19.12.2026 sind diese Quelldateien und Profile bestätigt:

| Land | Datei relativ zu ROOT | Profil |
|---|---|---|
| NI | de.ni/adressen-ni-inspire.csv | config/adressen/de.ni.json |
| HB | de.hb/adressen-hb.csv | config/adressen/de.hb.json |
| RP | de.rp/HAUSKOORDINATEN_RP_hk.csv | config/adressen/de.rp.json |
| BW | de.bw/adressen-bw.txt | config/adressen/de.bw.json |
| BY | de.by/adressen-by-lod2.csv | config/adressen/de.by.json |
| SL | de.sl/adressen-sl-inspire.csv | config/adressen/de.sl.json |
| TH | de.th/national/adressen-th.txt | config/adressen/de.th.json |

### Besondere Aufbereitung

- NI: WFS 2.0 `https://www.inspire.niedersachsen.de/doorman/noauth/alkis-dls-ad`. `scripts/adressen/download_ni.py --folder "$ROOT/de.ni"` lädt Adresskacheln mit Mengen-/ID-Prüfung. Referenzdateien `AdminUnitName.gml` und `ThoroughfareName.gml` per GetFeature getrennt herunterladen (Snapshot 1202 und 491526 reale Objekte; neun leere WFS-Mitglieder). Konvertierung: `"$PY" scripts/adressen/convert_inspire.py --folder "$ROOT/de.ni" --land ni --expected 2646505`. Der Konverter dokumentiert Dummy-Straßenreferenzen; andere Konflikte bleiben Fehler.
- HB: WFS `https://geodienste.bremen.de/wfs_AX_GeoreferenzierteGebaeudeadresse`, Typ `app:adressen`, GetFeature COUNT=176374 im Snapshot. `scripts/adressen/convert_hb.py --file INPUT.gml --output "$ROOT/de.hb/adressen-hb.csv" --expected 176374`; UUID und Anzahl prüfen.
- BY: Metalink `https://geodaten.bayern.de/odd/a/lod2/citygml/meta/metalink/09.meta4` als `lod2-by.meta4` speichern. `"$PY" scripts/adressen/download_by.py --folder "$ROOT/de.by" --workers 4`, anschließend `"$PY" scripts/adressen/merge_by.py --folder "$ROOT/de.by"`. Roh-GML-Kacheln werden nach validierter Extraktion gelöscht; Metalink, Manifeste, CSV und Qualitätsberichte erhalten. Adresspunkte liegen auf Gebäudegrundflächen, PLZ, AGS und ARS wurden nicht ergänzt.
- SL: `"$PY" scripts/adressen/download_sl.py --folder "$ROOT/de.sl" --limit 15000`; anschließend `"$PY" scripts/adressen/convert_inspire.py --folder "$ROOT/de.sl" --land sl --expected 335602`. WFS-Referenzen inkl. PostalDescriptor; EPSG:4258 Achsenfolge im Konverter berücksichtigt.
- RP: manueller GeoShop-ZIP-Bezug; ursprüngliches Archiv, Metadaten und HK-CSV erhalten.
- BW: `https://opengeodata.lgl-bw.de/data/hk/hk_bw.zip`, ZIP prüfen, entpacken; Aktualitaet-HK.txt erhalten.
- TH: `https://opengeodata.thueringen.de/hausko_umr/HK-TH.zip` (neue Download-Domain), ZIP prüfen und nach `de.th/national/` entpacken. Begleitdatei info-th.txt: 624960 HK, EPSG:25832, Auslesedatum 26.03.2026. Profil de.th.json dokumentiert Hashes und Datum. INSPIRE-Rückfallprofil de.th-inspire.json getrennt erhalten: Q1 2025, 623802 Adressen, 66360 ohne Geometrie, nicht importiert. Nationale Quelle wurde deshalb vorgezogen.

## Qualitätsbericht aus dem aktuellen Datenbankbestand

```bash
"$PY" scripts/adressen/quality_report.py --output "$ROOT/quality-de.json"
```

Der Bericht liest alle aktuellen Zeilen innerhalb einer konsistenten Nur-Lese-Transaktion. Er gleicht die Anzahl je Land mit dem letzten Import ab, zählt fehlende PLZ/AGS/ARS/Ort/Straße/Hausnummer/Straßenschlüssel/Datenstand, syntaktisch ungültige Schlüssel und geometrisch unplausible Punkte. Er exportiert zusätzlich die beim Import dokumentierte Quelle, Prüfsumme, Originalpfad und Anzahl außerhalb VG25. Ein fehlender Hausnummernzusatz ist **kein** Qualitätsmangel für eine Adresse ohne Zusatz. Die Anzahl syntaktisch suchbarer Adressen ist kein Nachweis einer erfolgreichen Geokodierung oder GemFA-Zuordnung.

Keine implizite PLZ-Ergänzung; fehlende AGS/ARS bleiben NULL. Unvollständige Straßen-/Hausnummernangaben bleiben im Bestand. Landesimporte sind transaktional und ersetzen erst nach bestandener Validierung den jeweiligen Bestand. Der Bericht liefert keinen Nachweis der nationalen fachlichen Vollständigkeit.

## Aktualisierungsprozess (Zielbild; noch nicht als einheitliches all/state/check-only-Kommando implementiert)

1. Neue Lieferung getrennt vom bisherigen Snapshot ablegen; tatsächliche Quelle, Lizenz, Datum, Prüfsumme und Referenzzählung aktualisieren.
2. ZIP/CSV/GML und Anzahl, Schlüssel, IDs und Geometrien prüfen. Bei nationalem HK-DE ist dieses Format bevorzugt; INSPIRE nur als begründete Alternative.
3. Quellenspezifische Aufbereitung ausführen und Ergebnis/Fehler dokumentieren; keine stillschweigende Attributanreicherung.
4. Abweichungen zur bisherigen Lieferung prüfen; neue erwartete Anzahl fachlich bestätigen.
5. Validierten Landesimport ausführen; anschließend Status und Qualitätsbericht erneut erzeugen und vergleichen.
6. Später: landesweise und bundesweite Aktualisierung orchestrieren, getrennte Check-only-Validierung ohne Bestandseintrag, eigene Adresssuche, nachvollziehbare räumliche AGS/ARS- und postalische Ergänzungen, GemFA-Regelzuordnung und getrennt gekennzeichnete abgeleitete Zuständigkeitsgeometrien.

## Postalische Referenz (ODbL, getrennt vom Adressbestand)

Quelle: [daimpad/PLZ](https://github.com/daimpad/PLZ), aus OpenStreetMap abgeleitete Zustell-PLZ-Flächen (keine amtliche postalische Bestätigung). Lizenz: ODbL 1.0; © OpenStreetMap-Mitwirkende, https://www.openstreetmap.org/copyright. Datenstand: Release `daten-2026-12-10`, 8175 eindeutige PLZ, 8175 gültige MultiPolygone; SHA256 `6204ba12e5d8c9932f1d8e9d446ec21b528e835db5e15a523e6e1a701894f087`. GeoJSON WGS84. Auch deutsche Postleitzahlen im Ausland können enthalten sein. Keine Postfach-/Großempfänger-PLZ ohne Flächen.

Reproduzierbarer Bezug des geprüften Snapshots:

```bash
PLZ=/opt/behoerdenfinder-dev/geodaten/plz/osm
mkdir -p "$PLZ"
curl -fsSL --retry 3 'https://api.github.com/repos/daimpad/PLZ/releases/tags/daten-2026-12-10' -o "$PLZ/release.json"
curl -fL --retry 3 'https://github.com/daimpad/PLZ/releases/download/daten-2026-12-10/odbl_plz_gebiete_voll.geojson' -o "$PLZ/odbl_plz_gebiete_voll.geojson.part" && mv "$PLZ/odbl_plz_gebiete_voll.geojson.part" "$PLZ/odbl_plz_gebiete_voll.geojson"
"$PY" scripts/adressen/import_plz_osm.py --file "$PLZ/odbl_plz_gebiete_voll.geojson" --release "$PLZ/release.json" --expected 8175 --output "$PLZ/import-report.json" --apply
```

Der Importer prüft Release-Asset, Größe, SHA256, PLZ, Objektanzahl, Geometrietyp und PostGIS-Geometriegültigkeit. Er ersetzt ausschließlich `behoerden.plz_gebiete_osm` samt Metadaten in `behoerden.plz_gebiete_osm_import` transaktional. Keine automatische Anreicherung, keine öffentliche Schnittstelle. Vor einer räumlichen Zuordnung: Abgleich mit vorhandenen PLZ, Prüfung von Lücken/Mehrdeutigkeiten und Klärung der Lizenzpflichten; getrennte Tabellen allein garantieren keine lizenzrechtliche Unabhängigkeit. Bei späteren Releases aktualisierte Referenzzählung bewusst bestätigen.

Nach dem erfolgreichen DEV-Import (8175 Objekte, 19.12.2026) kann der bundesweite räumliche Abgleich ausgeführt werden:

```bash
"$PY" -u scripts/adressen/audit_plz_osm.py --output "$PLZ/quality-plz-de.json"
```

Der Audit arbeitet in einer konsistenten Transaktion mit explizitem Rollback und temporärem GiST-Index auf unterteilten PLZ-Polygonen. Er zählt pro Land Übereinstimmungen, Konflikte, Mehrdeutigkeiten und fehlende Treffer bei vorhandener PLZ sowie eindeutige, mehrdeutige und fehlende Kandidaten bei fehlender PLZ. Es werden nur aggregierte Ergebnisse gespeichert, keine adressbezogenen PLZ-Zuordnungen. Übereinstimmung ist keine postalische Validierung; Punktambiguität ist keine Prüfung der gesamten Flächentopologie.

Bestätigter Audit DEV (19.12.2026): 22940729 Adressen; 4016127 mit Quell-PLZ, davon 4008438 Übereinstimmungen, 7683 Konflikte, 6 ohne Treffer; 18924602 ohne Quell-PLZ, davon 18924583 eindeutige Kandidaten, 13 ohne Treffer und 6 mehrdeutig. Diese Zahlen sind keine unabhängige postalische Validierung.

Interne Einzelabfrage (noch keine Einbindung in öffentliche API oder UI):

```bash
"$PY" -m behoerden_finder.plz_osm --lon 11.5712388 --lat 48.1406966
```

Eine vorhandene fünfstellige Quell-PLZ (`--source-plz`) hat Vorrang. Nur bei fehlender Quell-PLZ wird die separate OSM-Referenz per ST_Covers räumlich abgefragt. Keine dauerhafte Übernahme, keine Wahl einer nächstgelegenen PLZ, keine Entscheidung bei mehreren Treffern. Bei einem OSM-Ergebnis werden Herkunft, Release, Lizenz und Nichtamtlichkeit mitgeliefert.

## Interne exakte Adresssuche (erste Geocoder-Stufe)

Die Einzelabfrage des OSM-PLZ-Ersatzwertes hat auf DEV für die LoD2-Koordinaten der Pacellistraße 8 in München den eindeutigen Kandidaten 80333 geliefert. Der nächste Baustein sucht zunächst exakt in den vorhandenen Landesdaten und amtlichen Anreicherungen, einschließlich der hessischen Namensreferenz. Nur für einzelne gefundene Adressen ohne Quell-PLZ erfolgt eine dynamische OSM-Abfrage.

```bash
"$PY" -m behoerden_finder.address_search prepare-indexes
"$PY" -m behoerden_finder.address_search search --ort München --strasse Pacellistraße --hausnummer 8
"$PY" -m behoerden_finder.address_search search --ort Erfurt --strasse Johannesstraße --hausnummer 77
```

Der erste Aufruf erzeugt zwei B-Tree-Suchindizes (kann Import-Schreibzugriffe während des Aufbaus blockieren; keine Adresszeilen verändert). Die Suche ist lesend, berücksichtigt Groß-/Kleinschreibung unabhängig, verlangt getrennte Felder für Gemeinde/Ort, Straße und Hausnummer; optional `--zusatz` und `--plz`. Mehrdeutige Ergebnisse werden nicht willkürlich ausgewählt; bei über 1000 Treffern wird eine Präzisierung verlangt. Keine Freitextanalyse, Tippfehlertoleranz oder öffentliche Schnittstelle in dieser Stufe. Die ODbL-Herkunft bleibt gekennzeichnet; keine Bulk-Verknüpfung.

DEV-Messung am 19.12.2026 nach der SQL-Optimierung (korrelierte LATERAL-Abfrage der effektiven Sicht nur je Kandidat, Commit `2eecebe`): München 17,25/4,40/4,35 ms; Erfurt 4,81/4,26/4,36 ms; Kassel 12,13/9,48/9,46 ms. Alle neun Abfragen eindeutig und mit erwarteten PLZ, AGS und ARS. Vorher gemessener SQL-Lauf Kassel ca. 2983 ms ohne JIT; der Plan zeigte einen unnötigen Scan fast des gesamten Bestands. Die neuen Zeiten sind interne Einzelabfragen inklusive PLZ-Lookup in einer offenen DB-Verbindung, keine HTTP-/MCP-Latenzen oder Lasttests.

Erste interne Freitextstufe, ohne neue Indizes:

```bash
"$PY" -m behoerden_finder.address_text 'Pacellistraße 8, 80333 München'
"$PY" -m behoerden_finder.address_text '99084 Erfurt, Johannesstraße 77'
"$PY" -m behoerden_finder.address_text 'Akazienweg 3 A, Kassel'
```

Unterstützt Straße/Hausnummer, optional PLZ, Ort (auch umgekehrte Reihenfolge bei Komma). Ohne Komma konservative Straße-zuerst-Kandidaten. Hausnummernzusatz getrennt; ohne Zusatz wird die Adresse ohne Zusatz exakt gesucht. Keine Tippfehlertoleranz, keine automatische Auswahl bei mehreren Treffern, keine Bulk-PLZ-Anreicherung. Keine öffentliche API durch dieses Modul.

DEV-Livetest der Freitextsuche: alle drei o.g. Eingaben ergaben `unique_match` mit erwarteter Quell-ID, PLZ, AGS und ARS.

Erster Pipeline-Adapter (nur explizit gewählter CLI-Anbieter, Standard Nominatim bleibt unverändert):

```bash
/opt/behoerdenfinder-dev/.venv/bin/behoerden-finder --geocoder local --kategorie jobcenter --adresse 'Johannesstraße 77, 99084 Erfurt' --backend local --no-point-fallback --json
```

Der lokale Geocoder akzeptiert genau einen eindeutigen Adresstreffer, sonst stoppt er. Er übergibt WGS84-Koordinaten an den bestehenden Resolver und hält die vollständige Herkunft unter `standort.adressdaten` fest. Keine externe Fallback-Abfrage, keine Änderung der Web-/MCP-Defaults; noch kein öffentlicher Geocoder oder Bulk-Export. Die Weitergabe von PLZ/Adresse an fachliche GemFA-Regelprüfungen ist ein gesonderter Schritt.

### Optionale lokale Adresssuche in der Webapp (DEV)

`behoerden-finder-web --local-geocoder` ergänzt die Anbieterauswahl um „Eigene Adresssuche“. Ohne Startoption bleibt die Webapp unverändert (Nominatim als Standard, Photon als Alternative). Vollständige eindeutige Adressen erforderlich; keine Autovervollständigung, kein impliziter Anbieterwechsel. API: `POST /api/suche` mit `geocoder: "local"`; vorgegebene Koordinaten sind bei diesem Anbieter unzulässig. Quell- und Lizenzinformationen erscheinen am Anfrageort und im technischen Ergebnis. OSM-PLZ bleiben räumlich abgeleitete, nicht amtliche Einzelabfragen. Vor öffentlicher Aktivierung Lizenzbedingungen und Betriebsfreigabe klären.

Interner Loopback-Test: `behoerden-finder-web --host 127.0.0.1 --port 8766 --backend local --local-geocoder`. Bestehenden DEV-Dienst dafür nicht neu starten.

Die Freitextsuche und der lokale Geocoder prüfen zuerst die exakte Schreibweise. Nur wenn kein Treffer und keine ungeklärte PLZ vorliegen, werden die begrenzten Endungsvarianten Straße/Strasse/Str. (sowie getrenntes Str) mit den vorhandenen exakten Indizes geprüft. Ort, PLZ, Hausnummer und Zusatz werden nicht geändert. Mehrere unterschiedliche Treffer bleiben mehrdeutig. `street_match_method` dokumentiert je Treffer `exact` oder `street_suffix_variant`. Keine Änderung der Quellbestände, keine neuen Indizes; allgemeine Tippfehler, Ortsnamenvarianten und Autovervollständigung sind weiterhin nicht implementiert.

Weitere Freitext-Geocodierung: Nach eindeutig erfolgloser exakter und Straßenendungs-Suche testet der Geocoder begrenzte Leerzeichen-/Bindestrichvarianten (maximal fünf Wortteile, 64 Zusatzkandidaten), weiterhin mit exakten Indizes. `street_separator_variant` kennzeichnet Treffer. Eindeutige reine Gemeindenamen werden separat über VG25 gesucht, optional mit fünfstelliger PLZ: repräsentativer Punkt im Gemeindegebiet bzw. in der Schnittfläche mit dem OSM-PLZ-Gebiet; Genauigkeit `ort`, keine Hauskoordinate. Mehrdeutige Gemeinden oder nicht bestätigte PLZ werden nicht automatisch gewählt. Es findet kein Rückfall von einer erfolglosen vollständigen Adresse auf einen Ort statt. Die Verfahrensdetails bleiben unverändert.

Straßensuche ohne Hausnummer: explizite Eingabe `Ort, Straße` oder `Straße, [PLZ] Ort`. Bei eindeutiger Gemeinde und Straße wird ein vorhandener Adresspunkt nahe dem arithmetischen Mittelpunkt der passenden Adresspunkte gewählt (Genauigkeit `strasse`, keine Hausnummer oder automatisch ergänzte PLZ, höchstens 1000 Kandidaten je Suche). Bei angegebener PLZ wird die postalische Referenz geprüft. Keine Rückstufung einer erfolglosen vollständigen Adresse. Die Methode verwendet dieselben Namen-/Trennzeichenvarianten wie die Freitext-Adresssuche, keine Straßenachsen. Mehrdeutige Treffer werden abgelehnt.

Bundesweite Straßensuche ohne Ortsangabe: einmalig `python -m behoerden_finder.street_local --prepare-national-index` ausführen. Der zusätzliche Ausdrucksindex wird nebenläufig aufgebaut (Speicherbedarf und Laufzeit abhängig vom Bestand). Ein einzelner Name wird zuerst als VG25-Gemeinde geprüft; erst bei fehlendem Gemeindetreffer und ohne PLZ folgt die bundesweite Straßensuche. Bei mehreren Ortsnamen werden diese zur Präzisierung genannt. Bei genau einem Ortsnamen prüft die bestehende Straßensuche die tatsächliche Eindeutigkeit der Gemeinde und Straße. Ohne gültigen Index wird kein bundesweiter Tabellenscan ausgeführt.

### Eigene Adress-Autovervollständigung (DEV)

Einmalig und nach Landesimporten/Namensanreicherungen `python -m behoerden_finder.address_suggest --prepare` ausführen. Der separate transaktional erneuerte Straßen-Ort-Katalog enthält keine PLZ oder Adresskoordinaten, nur amtliche bzw. aus dem bisherigen Adressbestand abgeleitete Namen. Prefix-Indizes ermöglichen begrenzte Vorschläge ab drei Zeichen; Hausnummern werden bei eingegebener Nummer aus dem Adressbestand abgefragt. Eingabe: Straßen- oder Ortspräfix, `Ort, Straßenpräfix` oder umgekehrt; Hausnummernpräfix optional. Keine PLZ-Autovervollständigung, keine Tippfehler-Fuzzy-Suche. `GET /api/vorschlaege?geocoder=local&q=...` ist nur bei aktiviertem lokalen Geocoder verfügbar, höchstens sechs Vorschläge; kein Netzgeocoding. Auswahl übermittelt nur Text an die bestehende, erneute lokale Geocodierung, niemals ungeprüfte Koordinaten. Bei mehrdeutigen gleichnamigen Orten muss weiterhin präzisiert werden.

Weitere Wortanfänge: Die Autovervollständigung durchsucht zusätzlich einen separaten, aus dem Straßenkatalog abgeleiteten Alias-Katalog. So findet `Hubertusmühle` auch `An der Hubertusmühle, Nieder-Olm`. Es werden ausschließlich vollständige kanonische Straßennamen vorgeschlagen. Exakte Namens- und Alias-Treffer werden vor bloßen Präfix-Treffern gereiht; doppelte Straßen-Ort-Kombinationen werden vor der Ergebnisbegrenzung zusammengefasst. `--prepare` erneuert beide Kataloge gemeinsam, `--prepare-aliases` ergänzt einen bereits vorhandenen Straßenkatalog. Keine Änderung der Quelladressdaten oder der unmittelbaren Geocodierung ohne Vorschlagsauswahl.

**Optionale begrenzte Tippfehlertoleranz:** Nach Aufbau der beiden Namenskataloge einmalig `python -m behoerden_finder.address_suggest --prepare-fuzzy` ausführen (PostgreSQL-Erweiterung `pg_trgm`, erforderliche DB-Berechtigungen, zusätzliche GIN-Indizes). Die Indizes bleiben bei späteren Katalogaktualisierungen erhalten. Nur wenn weder Orts-/Straßenvorschläge noch exakte Straßenkandidaten vorliegen, werden über indizierte Trigramm-Ähnlichkeit bis zu 48 Kandidaten je Namenskatalog ermittelt und anhand der Editierdistanz überprüft. Bei 6–9 normalisierten Zeichen höchstens eine, bei 10–80 Zeichen höchstens zwei Einfüge-, Lösch-, Ersetzungs- oder benachbarte Vertauschungsoperationen. Ortspräfix und Hausnummer bleiben unverändert, keine Tippfehlerkorrektur für PLZ, Ortsnamen oder Hausnummern. Keine unscharfe Rückstufung einer erkannten Straße mit fehlender Hausnummer. Nur kanonische Vorschläge, keine automatische Trefferauswahl. Ohne die beiden gültigen Trigramm-Indizes bleibt die vorhandene Präfixsuche aktiv. Die bestehende Schnittstellenbegrenzung gilt weiterhin; breite Suchanfragen können unvollständig bleiben.

**PLZ-gestützte Vorschläge und Ortsnamensuche:** `55268 Hubertus`, `55268`, `Hubertus 3, 55268 Nieder-Olm` und `55268 Nieder-Olm, Hubertus` werden als PLZ-Eingaben getrennt behandelt. Für Straßen/Hausnummern wird die Quell-PLZ bevorzugt; bei fehlender Quell-PLZ wird die vollständige ODbL-PLZ-Referenz zur Laufzeit räumlich geprüft (keine persistente Zuordnung; mehrdeutige PLZ-Flächenpunkte ausgeschlossen). Ortsvorschläge mit PLZ erfordern zusätzlich zur VG25-/OSM-Flächenschnittprüfung unterstützende Adresspunkte (Quell-PLZ vorrangig, sonst eindeutige räumliche PLZ; Gemeindezuordnung aus Quell-AGS oder bei fehlendem AGS räumlich). Reine Flächenschnitt-Treffer ohne Adressen erscheinen nicht. Die Rangfolge berücksichtigt zuerst die Anzahl der Quell-PLZ und dann alle unterstützenden Adresspunkte. API-Felder `address_count`, `source_plz_count` und `plz_method` dokumentieren die Evidenz; keine amtliche postalische Ortsbezeichnung. Ergebnis enthält die PLZ-Methode; die Auswahl wird erneut durch den lokalen Geocoder validiert. Ohne PLZ-Eingabe können auch VG25-Gemeindenamen mit beschränkter Editierdistanz vorgeschlagen werden (5–9 Zeichen maximal ein Fehler, 10–80 maximal zwei), ebenso ein korrekter Straßenpräfix mit fehlerhaftem Gemeindenamen. Kein gleichzeitiges unscharfes Korrigieren von Ort und Straße; Hausnummern und PLZ werden nie korrigiert. Diese Zusatzsuche nutzt vorhandene Indizes, die bestehenden Trigramm-Indizes dienen als Aktivierungsbedingung für die unscharfe Namensuche. Die PLZ-Suche ist durch das bestehende Statement-Timeout begrenzt; keine Vollständigkeitsgarantie. Keine zusätzlichen Ortsteilattribut-Anreicherungen.

**Bundesweiter Smoke-Test:** `python scripts/adressen/smoke_search.py --per-state 1` prüft je Land eine reproduzierbar ausgewählte Quelladresse gegen die effektive Suche und Autovervollständigung, berichtet Übereinstimmung der Quell-ID, Mehrdeutigkeit und Laufzeit. `--per-state 5` erweitert auf 80 Stichproben. Kein repräsentativer Abdeckungsnachweis, keine Änderungen an der DB. Exit-Code 1 bei fehlender Quell-ID/fehlenden Stichproben; begrenzte Vorschlagslisten werden separat berichtet.

**Verwaltungs- und postalische Ortsbezeichnung unterscheiden:** Beispiel `Mühlweg 25, 55268 Nieder-Olm` (postalische Nutzung laut Einrichtung), HK-Quelle `DERPLP1500003NDc` mit Gemeinde Ober-Olm. Bei expliziter PLZ, vollständigem Straßennamen und eingegebener Hausnummer darf die Autovervollständigung auch exakt passende Adressen aus einem anderen im Bestand geführten Ort innerhalb derselben PLZ vorschlagen. PLZ, Straße und Hausnummer bleiben geprüft; solche Alternativen erhalten `ort_match_method=alternative_address_place` und ein separates Anzeigelabel mit dem tatsächlichen Adressort im Datenbestand. Ortsvorschläge der reinen PLZ-Suche kennzeichnen den Gemeindenamen im Label als Gemeinde, nicht als postalische Ortsbezeichnung. Bei Auswahl wird weiterhin der kanonische Suchtext übernommen und neu geocodiert. Kein automatischer Wechsel der Gemeinde im direkten Geocoder, keine Speicherung vermuteter postalischer Ortsnamen und keine Änderung der amtlichen Quellattribute.

## Ergänzende OSM-Adressdaten (getrennter ODbL-Bestand, DEV)

Pilotregionen Rheinland-Pfalz und Bayern. **Keine** Übernahme in die bestehenden
Landesadressbestände, keine Änderung der amtlichen Suchsicht, des PLZ-Imports oder
der bestehenden Suchindizes. Die später hinzuzufügende gemeinsame Suche arbeitet
nur zur Abfragezeit; die Adressquelle muss pro Treffer nachvollziehbar bleiben.

- Geofabrik-PBF je Land unter `geodaten/adressen/de.<land>/osm/`.
- Pro Import ein eigener Ordner `osm/snapshots/<Zeitstempel>-…/` mit gefiltertem
  PBF, GeoJSONSeq, extrahierten Punkten, Prüfsummen, Fehlerlisten und Manifest.
  Der Original-PBF wird nicht verändert oder automatisch gelöscht.
- PostgreSQL/PostGIS: `behoerden.adressen_osm` und
  `behoerden.adressen_osm_import` (ODbL 1.0, siehe Manifest).
  `quellregion` bezeichnet den Geofabrik-Ausschnitt, nicht eine amtlich
  ermittelte Landeszugehörigkeit. Randüberlappungen können dieselbe OSM-ID
  in mehreren Ausschnitten enthalten. Künftige Suche muss diese deduplizieren.
- Schlüssel: Region und OSM-Typ/ID; Adress-Tags bleiben erhalten. Keine
  Rekonstruktion fehlender Ortsnamen, Postleitzahlen oder Hausnummern.
  Nur einzelne numerische Hausnummern mit optionalem Buchstabenzusatz werden
  zusätzlich normalisiert; sonst bleibt die Rohangabe erhalten.
- Geometrie: Punkt direkt, bei validen Gebäude-/anderen Polygonen Punkt auf
  der Fläche; kein Eingangs- oder amtlicher Hauskoordinatenbeleg. Keine
  Interpolation. Originalgeometrie im GeoJSONSeq.
- Import prüft den Geofabrik-Header, Quellobjektanzahl (addr:housenumber),
  Identitäten, Geometrien und Prüfsummen. Nicht geometrisch exportierte
  Objekte und abgelehnte Datensätze werden gezählt, bei über 1 % Verlust
  erfolgt kein Datenbankersatz. Auch ein erfolgreicher Import beweist keine
  räumlich oder fachlich vollständige Adressabdeckung.
- Transaktionaler Ersatz ausschließlich der ausgewählten OSM-Quellregion;
  ältere Replikationssequenzen werden nicht übernommen.

Beispiel (aus dem Repository, mit der üblichen PYTHONPATH-Umgebung):

```bash
PY=/opt/behoerdenfinder-dev/.venv/bin/python
ROOT=/opt/behoerdenfinder-dev/geodaten/adressen

"$PY" -u scripts/adressen/import_addresses_osm.py --land rp \
  --pbf "$ROOT/de.rp/osm/rheinland-pfalz-latest.osm.pbf" --apply

"$PY" -u scripts/adressen/import_addresses_osm.py --land by \
  --pbf "$ROOT/de.by/osm/bayern-latest.osm.pbf" --apply
```

Ohne `--apply` wird nur ein eigener geprüfter Dateisnapshot erzeugt.
Die Integration in Adresssuche und Vorschläge erfolgt erst nach dem
Qualitätsabgleich der beiden getrennten Bestände.

### Read-only OSM comparison (RP/BY pilot)

Run `python scripts/adressen/audit_addresses_osm.py --output /path/to/quality-osm-comparison.json` after both imports. This compares OSM objects with the corresponding state inventory using case-insensitive exact address keys (including suffix, ignoring postcode), distance checks at 100 m, and nearby street/number variants. The distance is a diagnostic threshold only; potential additions are not proven new addresses. Distinct text keys are not unique real-world addresses. No source or joined address tables are changed; the JSON contains aggregates and snapshot references only.

### OSM full-address lookup fallback

The DEV local geocoder and `address_text` CLI first query the existing inventory (including street variants). Only a no-match with zero examined candidates permits independent OSM lookup. Conflicting postcodes, ambiguous matches and unresolved municipality assignments do not trigger automatic selection. OSM rows retain their identity, data snapshot, ODbL attribution and source postcode; VG25 AGS/ARS is resolved spatially at lookup time. Overlapping extract records are treated conservatively as ambiguous. No persistent joined dataset is created. Street/place-only lookup and autocomplete remain unchanged in this step.

### OSM house-number autocomplete (DEV)

After the OSM import run `python -m behoerden_finder.address_suggest --prepare-osm` once to build two separate expression indexes on `behoerden.adressen_osm`. The indexes are maintained by PostgreSQL when region rows are replaced. Existing suggestions remain independent; supplemental house-number suggestions use normalized street and locality prefixes, plus an optional postcode. The existing resolver verifies each supplemental candidate as a unique OSM fallback before displaying it. Exact house numbers precede number-prefix matches; existing suggestions win at equal number relevance. At most twelve supplemental candidate texts are checked. Selecting an OSM suggestion uses its unchanged canonical address text. The display label adds `OSM`; source and license metadata remain separate. If the optional indexes are missing or an OSM statement times out, existing suggestions remain available. Street-only, place-only, and fuzzy OSM suggestions are intentionally not included yet.

### Nationwide OSM downloads and overlapping extracts

Run `python scripts/adressen/download_import_osm.py --root /path/to/adressen` to import remaining Geofabrik regions one at a time. Already imported regions are skipped unless `--refresh` is explicit. `--land` is repeatable. Each download is retained in a new region-specific directory and checked against Geofabrik's published MD5 before the existing SHA-256/geometry/count validation and transactional region import. The batch stops at the first failure; earlier successful regions remain intact. A 20 GiB minimum free-space check on the download filesystem is a guardrail, not an estimate of all database and extraction space requirements.

Brandenburg includes Berlin and Niedersachsen includes Bremen; other border overlap is also possible. All 16 source extracts may be retained, and raw region totals are not unique address counts. The separate OSM source-identity index supports checking every stored copy of a candidate ID. Only identical address tags/fields and point geometries are collapsed at query time; newest identical copy supplies provenance, with the list of contributing extract regions. Conflicting copies (even if their text differs), and different OSM object identities, are not automatically merged. No official records are altered.

### Nationwide OSM coverage audit

After all 16 extracts have been imported, run `python scripts/adressen/audit_addresses_osm_national.py --output /path/to/quality-osm-national.json`. Unlike the RP/BY pilot, this audit counts identical copies of OSM object identities once, excludes conflicting copies, and assigns the remaining object points to states by VG25 municipality coverage. Points outside or ambiguously assigned to state coverage are counted separately. It compares with the local inventory per state (Hessen uses the effective official name reference) and reports the same 100 m diagnostic classes. Distinct OSM object IDs may still refer to the same address. The audit uses temporary PostGIS tables and explicitly rolls back; sources and search indexes are not modified. Runtime and temporary space may be substantial. The output is aggregate counts and source snapshot references only.


### Incomplete OSM addresses: municipality alias audit

Run `python scripts/adressen/audit_osm_localities.py --output /path/to/quality-osm-localities.json` after the nationwide import. The audit independently counts missing city, street and normalized house number fields, and `addr:place` records. It checks all copies of each incomplete OSM identity (even complete copies in overlapping extracts), excludes conflicting identities, and spatially assigns canonical objects to unique VG25 municipalities. Counts of municipality aliases eligible for further review require a missing city, existing street and normalized house number, and an unambiguous named municipality. Such an alias is geographic, **not** a verified postal locality; it must never overwrite `addr:city`. `addr:place` is not converted into a street. The report retains OSM source snapshots and the VG25 import run, with counts per assigned state and an unassigned group. It uses only temporary tables and rolls back; no persistent enrichment, changes to search behavior or merging of sources. The report is a prerequisite for a separate, version-checked enrichment and search integration after review.


### Separate version-bound OSM municipality aliases

Run `python scripts/adressen/enrich_osm_localities.py --audit /path/to/quality-osm-localities.json --output /path/to/quality-osm-localities-enriched.json --apply` after reviewing the locality audit. The script repeats the spatial audit in the same transaction, checks all source snapshots, VG25 import run and all counts against the reviewed audit, and replaces only the separate `behoerden.adressen_osm_locality_alias` and `behoerden.adressen_osm_locality_snapshot` tables after validation. The alias table retains the canonical OSM identity and region, VG25 AGS/ARS/municipality name, and derived exact street/house-number search keys. The original source address and `addr:city` are unchanged. `behoerden.adressen_osm_locality_current` exposes no aliases if any of the 16 OSM source snapshots or current VG25 run changes; regenerate from a fresh audit after updating sources. Source tables are locked in SHARE mode during the repeat audit and transactional replacement, so run outside concurrent imports; ordinary reads remain possible. The alias is geographic only, not a postal locality. Alias rows are not verified new physical addresses, and search integration remains a subsequent step.


### Locality alias fallback and suggestions

After creating the current municipality alias view, run `python -m behoerden_finder.address_suggest --prepare-osm-locality` to create the separate prefix index. Full-address lookup checks the Landesbestand first, then complete OSM address tags, then the current geographic alias view only if neither earlier inventory examined any candidates. The alias still requires unique OSM identity, current VG25 agreement, and compatible postcode; never replace a rejected or ambiguous result. API metadata retains `source_ort=null`, `ort_method=vg25_municipality_search_alias`, `ort_postal_authoritative=false`, and VG25 provenance. The geocoder display marks these names as municipality names. Autocomplete requires at least three characters of a locality prefix; verified supplemental house-number suggestions are labeled `OSM · Gemeinde (VG25)` and retain an unmodified selection text. Missing/stale reference views do not provide matches. No new street-only/addr:place/fuzzy alias support in this step. After the index is prepared, run `python scripts/adressen/smoke_osm_localities.py --state 03 --state 09` against DEV PostGIS: it searches a bounded sample of current aliases with source postcodes, confirms the exact resolver and autocomplete agree, and reports higher-priority source matches or inconclusive samples separately. Unit tests are not a substitute for this live check.


### OSM `addr:place` diagnostic

Run `python scripts/adressen/audit_osm_places.py --audit /path/to/quality-osm-localities.json --output /path/to/quality-osm-places.json` after the locality audit. The read-only diagnostic repeats the audited canonical identity and VG25 assignment checks and verifies the source snapshots and counts before counting street-less objects with `addr:place`. It distinguishes nonstandard numbers, unresolved municipalities, source `addr:city`, and geographic municipality aliases; reports where place equals or differs from the lookup city, source postcode availability, and nationwide exact-text-key ambiguity without using the postcode or state in the key. It neither converts `addr:place` into `addr:street` nor fills source postal city fields. Unique text keys are not proof of unique real-world addresses or additional addresses absent from the Landesbestand. No persistent data or search behavior is changed. The results guide a subsequent separately indexed, lower-priority place-address lookup.


### Administrative Namenszusätze im Landesbestand

`scripts/adressen/enrich_city_aliases.py` ermittelt bundesweit separat gespeicherte Suchnamen, wenn der Namensbestandteil vor dem ersten Komma exakt dem VG25-Gemeindenamen desselben AGS entspricht und alle nachfolgenden Zusätze in der geprüften Titelliste stehen. Keine pauschale Komma-Entfernung, keine Änderung von Originaladressdaten oder postalischen Ortsangaben. Der Bericht weist alle Ausnahmen aus. Die aktuelle Sicht `behoerden.adressen_de_city_alias_current` prüft den jeweiligen Landesimport und VG25-Lauf; nach Änderungen muss die Referenz erneut erzeugt werden. Der Aufbau allein aktiviert noch keine Suche oder Autovervollständigung.

Beispiel für den geprüften Datenstand vom 22.12.2026 (436 Aliase, 2.502.669 Adresspunkte):

```bash
python scripts/adressen/enrich_city_aliases.py --expected-aliases 436 \
  --expected-addresses 2502669 --output quality-city-aliases.json --apply
```

Ohne `--apply` bleibt die Prüfung vollständig lesend. Bei neuen Datenständen zunächst die geänderten Kandidatenzahlen und Ausnahmen prüfen.


Die Suchintegration verwendet die aktuelle Alias-Sicht optional in der exakten Hausnummern- und Straßensuche, der bundesweiten Straßensuche, der Ortssuche und im Vorschlagsdienst (auch mit PLZ). Die Kandidaten werden mit dem **originalen AGS, Landescode und Ortsnamen** verbunden; Originalnamen bleiben als Eingabe zulässig. Keine globale Ersetzung von Ortsnamen oder Annahme eines postalischen Ortsnamens. Der vorhandene Vorschlagskatalog bleibt unverändert; die kanonische Darstellung wird aus den zugehörigen Quellzeilen beim Abruf ermittelt. Es ist daher kein erneuter Katalogaufbau erforderlich. Die OSM-Fallback- und PLZ-Quellenregeln bleiben bestehen; bei einem bestätigten vorrangigen Landestreffer gibt es keinen zusätzlichen OSM-Vorschlag für exakt denselben Anzeigetext. Die Adressmetadaten weisen die Originalbezeichnung und den VG25-Import aus. Bei fehlender oder veralteter Alias-Referenz verbleiben die ursprünglichen Namen.


### Separate OSM-Adressreferenz für `addr:place`

Nach erfolgreichem Orts- und Place-Audit erstellt `scripts/adressen/enrich_osm_places.py` eine separate Suchreferenz für OSM-Objekte mit `addr:place`, ohne `addr:street`, mit normalisierter Hausnummer und eindeutig räumlich zugeordneter VG25-Gemeinde. Es werden beide Ortsklassen (OSM-Quellort bzw. geografische Gemeinde) sowie alle mehrdeutigen Textschlüssel erhalten. Die Quelldaten bleiben unverändert. Die Referenz und ihre aktuelle Sicht `behoerden.adressen_osm_place_current` sind an sämtliche OSM-Importstände und den VG25-Lauf gebunden. Bei Änderungen muss der Audit und Aufbau wiederholt werden. `addr:place` ist kein ersetzter Straßenname; keine postalische Ortsangabe wird aus VG25 abgeleitet. Der Aufbau allein aktiviert noch keine Suche.

```bash
python scripts/adressen/enrich_osm_places.py \
  --locality-audit /pfad/quality-osm-localities.json \
  --audit /pfad/quality-osm-places.json \
  --output /pfad/quality-osm-places-enriched.json --apply
```

Der geprüfte Datenstand umfasst 198.688 Referenzobjekte, 194.503 verschiedene Textschlüssel und 3.503 mehrdeutige Textschlüssel (7.688 Objekte). Vor transaktionalem Schreiben werden beide Auditberichte reproduziert und die Datenstände sowie die Zählungen abgeglichen.


#### Integration der Place-Referenz in die lokale Suche

Nach der bestehenden Landes-, direkten OSM-Straßen- und geografischen OSM-Straßensuche werden nur bei fehlenden Kandidaten vollständige Adressen anhand der separaten `addr:place`-Referenz geprüft. Der Place-Name wird exakt verglichen (Groß-/Kleinschreibung ignoriert), nicht mit Straßenabkürzungsregeln verändert. `strasse` bleibt null; `addr_place`, `address_designator=addr:place`, `place_method` und die Ortsherkunft bleiben separat im Ergebnis. Die Anzeige verwendet die Adressbezeichnung und Hausnummer, ohne einen Straßennamen zu erfinden. Mehrdeutige Identitäten, administrative Konflikte und ungeklärte PLZ bleiben Ablehnungsgründe. Kein Überschreiben bereits untersuchter höherpriorer Adresskandidaten.

Vorschläge mit Hausnummer und Ortspräfix verwenden einen separaten Index und werden gegen dieselbe finale Suche verifiziert. Die nachfolgende Erweiterung erlaubt außerdem bundesweite Place-Präfixvorschläge mit Hausnummer ohne Ortsangabe. Keine Place-only-Suche ohne Hausnummer.

```bash
python -m behoerden_finder.address_suggest --prepare-osm-place
python scripts/adressen/smoke_osm_places.py --sample 40
```

Der lesende Smoke-Test sucht nach realen Beispielen für beide Ortsherkunftsklassen und prüft einen mehrdeutigen Schlüssel. Höherpriorisierte Treffer werden bei der Beispielsuchauswahl übersprungen; bei ausbleibendem Beispiel kann die Stichprobe erhöht werden.


#### Relevanz der Adressvorschläge und bundesweite Place-Präfixe

Eine reine Ortseingabe mit exaktem VG25-Namen liefert nur den exakten Ort (keine sachfremden Straßenpräfixe). Hausnummernvorschläge aus den getrennten Beständen werden nach expliziter PLZ, Ortsname, Straßen-/Place-Name (exakt vor Präfix vor innerem Wortanfang) und Hausnummer (exakt vor Präfix) sortiert. Bei gleicher Textrelevanz bleibt der Landesbestand zuerst. Die Reihenfolge der eigentlichen Geocodierung, Identitäts- und Mehrdeutigkeitsprüfung wird nicht verändert. Bestehende begrenzte Tippfehlertoleranz bleibt unverändert.

`--prepare-osm-place` erzeugt zusätzlich den separaten Index `adressen_osm_place_suggest_name_idx` in der bestehenden Place-Referenz. Ohne Orts- und PLZ-Angabe kann die bundesweite Vorschlagssuche ab drei Zeichen mit Hausnummer (z. B. Frauenchiemsee 43) bis zu 48 Referenzkandidaten vor dem Rohdatenzugriff auswählen und höchstens zwölf prüfen. Die Anzeige verwendet die OSM-Quell-PLZ, falls vorhanden und formal gültig; jede angebotene OSM-Adresse wird weiterhin durch den vollständigen Resolver geprüft. Keine Vollständigkeitsgarantie für breite Präfixanfragen, keine Place-only-Suche und keine bundesweite Place-Suche nur mit PLZ anstelle des Ortsnamens. Ohne neuen Index bleiben die bisherigen Vorschläge verfügbar. Keine Änderung der Quell- oder Referenzdaten, kein neuer Import. OSM-Ortsalias- und Place-Herkunft bleiben in den Metadaten erhalten.

```bash
python -m behoerden_finder.address_suggest --prepare-osm-place
python scripts/adressen/smoke_suggestion_relevance.py
```

Der lesende Smoke-Test verwendet bekannte Beispiele des DEV-Datenstands vom 22.12.2026 und ein SQL-Zeitlimit. Ändern sich die Quelldaten, müssen ggf. auch die Beispieladressen angepasst werden.


#### Zweistufige konservative Dublettengruppierung der Vorschläge

Die Gruppierung ist rein lesend und betrifft nur bereits ausgegebene Hausnummernvorschläge. Bereits bekannte, eindeutig aufgelöste OSM-Treffer werden wiederverwendet; nur potenziell passende Landesvorschläge werden bei Bedarf über den unveränderten Resolver geprüft. In beiden Stufen müssen Hausnummer und Zusatz, vollständige AGS/ARS und aufgelöste PLZ übereinstimmen und gültige Koordinaten vorliegen.

* **Stufe 1:** identischer normalisierter Straßen-/Place-Name (Unicode, Groß-/Kleinschreibung und Leerraum), maximal 10 m Punktabstand. Vergleichsmethode `cross_inventory_nearby`.
* **Stufe 2:** nur OSM-`addr:place` gegen Landes-Straßenbezeichnung, maximal 1 m Punktabstand. Der kürzere Place-Name (mindestens sechs Zeichen, Buchstaben/Leerraum/Bindestrich) muss exakt am Anfang des längeren Namens stehen, gefolgt von optionalem „er“ und genau einem Facility-Wort aus der kleinen Liste `mühle, muehle, hof, gut, hofgut`. Beispiel: Schwaigfurt / Schwaigfurter Mühle. Keine generelle Präfix- oder Fuzzy-Regel. Vergleichsmethode `cross_inventory_related_place`.

Die Schwellenwerte beruhen auf den beobachteten DEV-Beispielen (Frauenchiemsee 43: 8,31 m; Schwaigfurt 3: 0,47 m) und sind keine Bestätigung der physischen Gebäudeidentität. Unterschiedliche Identitäten innerhalb desselben Bestands werden nicht zusammengefasst, auch nicht bei identischen Koordinaten. Dieselbe verifizierte Quellidentität darf bei gleichen Feldern und höchstens 10 m Abstand als `same_source_identity` gruppiert werden. Bei konkurrierenden möglichen Gegenstücken über beide Regeln hinweg wird keine Zuordnung gewählt. Gruppen werden paarweise geprüft, keine transitiven Ketten.

Die erste Adresse gemäß bisheriger Relevanzreihenfolge bleibt als unveränderter Auswahltext bestehen. Andere Vorschläge bleiben unter `alternative_suggestions` mit Originaltext, Herkunft, Lizenz (soweit bekannt), Objekt-ID, Vergleichsmethode, Distanz und Schwellenwert (`duplicate_match_threshold_m`) verfügbar. Die Weboberfläche zeigt diese Informationen bei Mausfokus und für assistive Technik; die eigentliche Geocodierung, Zuständigkeitsberechnung und Originalbestände bleiben unverändert. Eine abweichende Ortsbezeichnung kann weiterhin direkt gesucht werden. Bei fehlender eindeutiger Evidenz oder SQL-Zeitlimit bleiben die bisherigen Vorschläge erhalten. Es wird nur die begrenzte aktuelle Vorschlagsliste gruppiert, keine globale Dublettentabelle erzeugt; freigewordene Plätze werden noch nicht nachgefüllt. Keine neuen Indizes oder Importe.

```bash
python scripts/adressen/smoke_suggestion_duplicates.py --expect-dev-fixtures
```

Der lesende Live-Bericht prüft Gruppen und zeigt für bekannte Beispiele auch Abstände und Identitäten nicht gruppierter Kandidaten. Der optionale Schalter prüft die beiden beobachteten DEV-Gruppen des Datenstands vom 22.12.2026 und dass beide unterschiedlichen Frauenchiemsee-43a-Objekte getrennt bleiben. Ohne diesen Schalter sind null Gruppen zulässig; bei neuen Datenständen können die Beispiele abweichen. Mit `--query` lassen sich zusätzliche Adressen prüfen. Eine repräsentative bundesweite Kalibrierung der Schwellenwerte steht noch aus.
