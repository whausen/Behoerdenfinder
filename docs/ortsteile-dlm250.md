# GN250/DLM250 – unabhängige Originaldaten und Audit

BKG DLM250, Ebenenformat, native Geometrie EPSG:25832. [Produktseite und
Nutzungsbedingungen](https://gdz.bkg.bund.de/index.php/default/digitale-geodaten/digitale-landschaftsmodelle/digitales-landschaftsmodell-1-250-000-ebenen-dlm250-ebenen.html).
DLM250: dl-de/by-2-0, © GeoBasis-DE / BKG (Jahr des letzten Datenbezugs).
GN250: dl-de/by-2-0, © BKG (Jahr des letzten Datenbezugs), siehe
[GN250-Dokumentation](ortsteile-gn250.md). Bei abgeleiteten Daten sind die
Quellenvermerke und Veränderungshinweise der archivierten Nutzungsbedingungen
zu berücksichtigen. Keine OSM-Geometrien in diesen Originaltabellen.

Quellen-ZIPs unverändert in separaten Snapshot-Verzeichnissen archivieren.
DLM250: [Shape-ZIP](https://daten.gdz.bkg.bund.de/produkte/dlm/dlm250/aktuell/dlm250.utm32s.shape.ebenen.zip),
[MD5](https://daten.gdz.bkg.bund.de/produkte/dlm/dlm250/aktuell/dlm250.utm32s.shape.ebenen.zip.md5).
GN250: [CSV-ZIP](https://daten.gdz.bkg.bund.de/produkte/sonstige/gn250/aktuell/gn250.utm32s.csv.zip).
DLM250-Original enthält drei für die Analyse ausgewählte Layer/Objektarten:
sie01_f (52001), sie01_p (52001), sie02_f (41010; **nur** AX_Siedlungsflaeche).
Andere Objektarten bleiben im ZIP, werden nicht in die DB-Auswahl übernommen.
Die GN250-CSV-Namen und **sämtliche** GN_DLMLink-Zeilen einschließlich
eventueller identischer Zeilen werden separat aufbewahrt.

Bekannter Datenstand DLM250 2025-12, GN250 2024-12-31.
Die Quellen-IDs sind nicht administrativ/zeitlich automatisch äquivalent.
Die GN-CSV-Gemeindeteile werden mit der bereits importierten GN250-Shape-Identität
(NNID, NAME, AGS, ARS und Gemeindeteilmenge) abgeglichen. Der Audit bewertet
Geometrievalidität, Typ, CRS, Referenzkardinalität und topologische Gleichheit.
Er ist **keine** Bestätigung von Ortsteilgrenzen, Postadressen oder
Gemeindezugehörigkeit der DLM250-Flächen.

## Entwicklungssnapshot prüfen (kein persistenter DB-Import)

Voraussetzungen: System-Python mit GDAL, Projekt-Venv mit psycopg, PostGIS,
bereits importierter GN250-Shape-Snapshot; ein neuer Ergebnisordner.

```bash
PY=/opt/behoerdenfinder-dev/.venv/bin/python
ROOT=/opt/behoerdenfinder-dev/geodaten/adressen
"$PY" -u scripts/adressen/import_dlm250.py \
  --dlm-zip "$ROOT/dlm250/snapshot-20261223-163028/dlm250.utm32s.shape.ebenen.zip" \
  --dlm-sha256 7be85756b86102a298805fcf15d5fcd5066b2343c010c2b080e91d22e86ece18 \
  --gn-csv-zip "$ROOT/gn250/csv-snapshot-20261223-163623/gn250.utm32s.csv.zip" \
  --gn-csv-sha256 056b27d0bcdff4f176836ee4912126f46ecf25adb114c730f8205da7fc45fc12 \
  --gn-shape-sha256 77f97ac0bb0f77661286bfa841400889d40a164e8bdc3bd6ec1335d0f885396a \
  --expect-current-counts \
  --output-dir "$ROOT/dlm250/audit-$(date +%Y%m%d-%H%M%S)"
```

Der Schalter `--expect-current-counts` ist nur für diese beiden Stände:
20.122 / 26.894 / 20.447 DLM-Objekte, 36.070 GN-Gemeindeteile,
314.341 unterschiedliche GN/DLM-Verknüpfungen, beobachtete D1–D7-Zahlen.
Er ist bei neuen Datenständen wegzulassen und neue Sollwerte sind zu dokumentieren.
Im Fehlerfall, auch bei einer Abweichung im PostGIS-Geometrievergleich gegenüber
GDAL, wird zurückgerollt und ein Fehlerbericht geschrieben.

## Veröffentlichung

Erst nach Prüfung denselben Aufruf mit einem neuen Ergebnisordner und
`--apply` ausführen. Die Transaktion veröffentlicht nur die getrennten Tabellen
`behoerden.dlm250_imports`, `behoerden.dlm250_objects` (Layer, OBJID,
Quell-FID, native WKB-Geometrie, Attribute), `behoerden.gn250_csv_imports`,
`behoerden.gn250_csv_names`, `behoerden.gn250_dlm_links`.
Bereits bekannte SHA-256-Snapshots werden gegen die Stage geprüft und nur
wiederverwendet, nie ersetzt. Alle tatsächlichen DB-Änderungen werden bei
einem Fehler zurückgerollt. Ergebnisdateien:
`quality-dlm250.json`, `gn250-dlm250-review.jsonl`, drei native gzip-Exporte.
Die Qualitätsprüfung der DLM-Gemeindezugehörigkeit und Abdeckung von Adressen
sowie die Freigabe von Suchaliasen sind eine **spätere, separate Phase**.
Kein automatischer Neustart und keine Suchintegration.

Messung vom 23.12.2026 (GN250-NNID-Schnittmenge aus den vorhandenen Audits):
7.401 sowohl OSM A als auch DLM-Flächenkandidat, 6.892 nur OSM A,
5.647 nur DLM-Flächenkandidat, 16.130 ohne eine der beiden Referenzen.
Die 5.647 sind Kandidaten, keine geprüften zusätzlichen Ortsteilflächen.
B/C: 5.060; E-Konflikte: 587. D1–D3 zunächst konservativ prüfen, D4/D5
gesondert untersuchen; D6 nicht für flächenhafte Zuordnung verwenden.
