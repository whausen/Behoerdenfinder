# GN250 – getrennte Originaldaten und Qualitätsprüfung

Quelle: [BKG GN250](https://gdz.bkg.bund.de/index.php/default/open-data/geographische-namen-1-250-000-gn250.html).
Konfiguration: `config/adressen/gn250.json`; Lizenz dl-de/by-2-0,
Quellenvermerk siehe mitgelieferte Nutzungsbedingungen und
https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_gn250.pdf.
Die Datei im ZIP `dokumentation/aktualitaet.txt` bestimmt den Produktstand,
`DATUM` bleibt davon unabhängig als Objektattribut erhalten.
Punkt und Bounding Box sind keine administrativen Ortsteilgrenzen.

## Download

```bash
python scripts/adressen/download_gn250.py --output-dir /path/to/new/snapshot
```

Der Download wird als ZIP mit SHA-256, CRC-Prüfung, Datum und
Quellenmanifest archiviert. Optional `--expected-sha256` für einen bekannten
Snapshot. Keine automatische Überschreibung alter Dateien.

## Audit (temporäre Tabellen, keine dauerhaften Änderungen)

Voraussetzungen: `gdal-bin` mit System-Python-GDAL (`/usr/bin/python3 -c 'from osgeo import ogr'`),
Projekt-Venv mit psycopg, PostGIS und gültiger eindeutiger VG25-Gemeindereferenz.
Der Reader nimmt WKB aus den Shapefiles in EPSG:25832 und alle von GDAL
dekodierten Attribute einschließlich Nullwerten auf, ohne Koordinatentransformation.
Die Exportdateien sind komprimierte JSONL-Dateien, der Original-ZIP bleibt erhalten.

```bash
python -u scripts/adressen/audit_gn250.py \
  --zip /path/to/gn250.utm32s.shape.zip \
  --sha256 <verified-sha256> --output-dir /path/to/new/audit \
  --expected-objects 172403 --expected-districts 36070
```

Die optionalen Sollzahlen gelten für den am 23.12.2026 bezogenen
Produktstand 31.12.2024, nicht automatisch für zukünftige Stände.
Die ZIP-SHA-256 wird vor/nach Extraktion und vor Veröffentlichung geprüft.
Strukturelle Fehler (z.B. fehlende oder doppelte NNIDs, nicht gültige
Geometrien, falsche Geometrietypen/CRS, nicht übereinstimmende Identitätsmengen
der Layer oder Zählfehler) blockieren den Import. Abweichungen zwischen
Punktlage und Bounding Box (inkl. separatem 1-cm-Toleranzwert), Kernattributen
oder VG25-AGS/ARS werden gemessen und dokumentiert. Bei den VG25-Punkttests
wird nur die Abfragegeometrie nach EPSG:4326 transformiert.
Der Bericht enthält die Bezugsversion der VG25-Referenz und eine
vollständige JSONL-Tabelle der Gemeindeteil-Prüfergebnisse.
Diese Vergleiche dienen der Qualitätsanalyse und sind keine postalische
oder rechtliche Bestätigung. Sie werden nicht in die Quelldaten geschrieben.

## Veröffentlichung

```bash
python -u scripts/adressen/import_gn250.py \
  --zip /path/to/gn250.utm32s.shape.zip \
  --sha256 <verified-sha256> --output-dir /path/to/new/import \
  --expected-objects 172403 --expected-districts 36070 --apply
```

Der Import führt den vollständigen Audit nochmals im selben PostGIS-
Transaktionskontext aus und schreibt nur nach struktureller Validierung.
Er veröffentlicht ausschließlich separate Quelltabellen:
`behoerden.gn250_points`, `behoerden.gn250_bbox` (native Geometrie, JSONB-Attribute,
NNID, Quell-FID, ZIP-Prüfsumme) und `behoerden.gn250_imports` (Metadaten je
ZIP-Prüfsumme). Ein neuer Snapshot wird ergänzt; bestehende Snapshots
werden nicht gelöscht oder überschrieben. Derselbe SHA-256 wird nicht erneut
importiert. Bei einem Fehler wird die DB-Transaktion zurückgerollt.
Die separate Originalreferenz darf dokumentierte nicht-strukturelle
Konflikte enthalten. Diese Fälle dürfen später nicht ungeprüft als
Ortsteil-Suchalias freigegeben werden. Es gibt keine automatische
Suchintegration, keine Änderung an amtlichen HK/OSM/VG25 und keinen
Dienstneustart.

Ergebnisse: `quality-gn250.json`, `district-vg25-review.jsonl`, native
Exporte `points.jsonl.gz` und `bbox.jsonl.gz`. Der Ergebnisordner muss bei
jedem Durchlauf neu sein. Die PostGIS-Tests müssen auf DEV mit den realen
Daten ausgeführt werden; der lokale Test nutzt ein synthetisches Shape-ZIP.
