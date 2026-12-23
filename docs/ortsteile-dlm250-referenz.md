# DLM250 als zusätzliche Ortsteil-Suchreferenz: räumliche Vorprüfung

Die getrennt importierten GN250-CSV-Verknüpfungen und DLM250-Objekte dienen
als zusätzliche Evidenz für die Adresssuche, nicht als Ortsteilgrenzen.
Die vorhandene GN250-OSM-Klasse A bleibt unverändert.

## Reproduzierbare Prüfung

`scripts/adressen/audit_dlm250_reference.py` erwartet einen abgeschlossenen
DLM250-Import und einen GN250-OSM-Abgleich:

```bash
python -u scripts/adressen/audit_dlm250_reference.py \
  --import-dir /pfad/zum/dlm250/import \
  --matching-dir /pfad/zum/ortsteile/matching \
  --output-dir /neuer/pfad
```

Der Prozess prüft die SHA-256-Werte der Eingabeartefakte, importierte
Quellen und Objektzahlen, die GN250-Identitäten sowie VG25-Run und
OSM-Snapshot-Metadaten. Die DLM-Verknüpfungsklassen werden aus den
persistierten Originalobjekten erneut berechnet und mit dem Import
verglichen. Die Ausgangstabellen werden nicht geändert. Temporäre
PostGIS-Tabellen werden auch im Erfolgsfall zurückgerollt.

## Konservative Kandidatenregeln

- Nur D1 (einzelne Ortslage), D2 (einzelne Siedlungsfläche) und D3
  (geometrisch identische Ortslage/Siedlungsfläche). D4/D5 werden nicht
  vereinigt und D6/D7 erhalten keine künstlichen Flächen.
- Bei D3 wird die Ortslage stellvertretend geprüft; beide Original-IDs
  bleiben im reproduzierten Verknüpfungsbericht erhalten.
- Mehrfachverwendung einer beteiligten Fläche durch verschiedene GN250-
  Gemeindeteilidentitäten blockiert einen Kandidaten.
- Der GN250-Namenspunkt muss von der Fläche abgedeckt sein und eindeutig
  zur über AGS und ARS identifizierten VG25-Gemeinde gehören.
- DLM-Polygone werden aus EPSG:25832 nach EPSG:4326 transformiert und
  validiert. Gemeindeüberlappungen werden ellipsoidisch gemessen
  (Segmentierung wie im vorangegangenen OSM-Flächenaudit).
  Mindestens 95 % der Gesamtfläche müssen in einer dominanten Gemeinde
  liegen. Diese muss der GN250-Zuordnung entsprechen. Geometrie- und
  Überschneidungskonflikte blockieren Kandidaten; keine Geometriereparatur.
- OSM-Klasse A: nur ergänzende Evidenz. OSM-Klasse B/C: mögliche
  zusätzliche Siedlungsflächen. OSM-Klasse E: weiterhin Prüffall.

## Artefakte

- `gn250-dlm250-review.jsonl`: reproduzierte Verknüpfungen.
- `dlm250-reference-candidates.jsonl`: eine Zeile je GN250-Gemeindeteil,
  mit Klasse, Prüfstatus, ausgewählter ID und Flächenüberlappungen,
  soweit geprüft.
- `quality-dlm250-reference.json`: aggregierte Klassen, Aufschlüsselung
  nach Bundesland, Ebersheim, Quell- und Dateiprüfsummen.

Nur ein vollständig erzeugter Bericht mit Status `audited` gilt als
abgeschlossene Prüfung. Die Ergebnisse sind Suchkandidaten, keine
rechtlich oder postalisch bestätigten Grenzen. Die Prüfung misst noch
keine zusätzliche Adresspunktdeckung. Dafür ist ein separates Audit
notwendig, das bestehende Klasse-A-Zuordnungen und Mehrdeutigkeiten
berücksichtigt. Keine Suche, Zuständigkeit oder Originaladresse wird
durch dieses Skript verändert.
