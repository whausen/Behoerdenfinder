# Bundesweiter GN250–OSM-Ortsteilabgleich

Nur Qualitätsanalyse, keine produktive Ortsreferenz und keine Suchintegration.
GN250-Punkte, GN250-Bounding-Boxen, OSM-Originale und VG25 bleiben getrennt
und unverändert. Bounding-Boxen werden ausdrücklich nicht als Grenzen verwendet.

## Eingaben und Reproduzierbarkeit

* GN250: explizite SHA-256 des importierten ZIP-Snapshots; geprüfte
  Importmetadaten und Objektzahlen aus den separaten GN250-Tabellen.
* OSM: erfolgreich abgeschlossene erste Ortsteilanalyse mit allen 16
  Regionen und Prüfsummen der GeoJSONSeq-Exporte; Dubletten über die
  Geofabrik-Auszüge werden wie bei der Flächenanalyse geprüft.
* Flächengewichtete Analyse mit 95-%-Schwelle, identischem erstem Audit
  (SHA-256), geprüfter Kandidatendatei und identischer VG25-Lauf-ID.
* Versionen der importierten OSM-Bestände und VG25 müssen noch dieselben
  wie in den Berichten sein; bei Änderungen bricht das Skript ab.
* Nur temporäre Tabellen; REPEATABLE READ, expliziter Rollback.
  Kein Dienstneustart erforderlich.

## Vergleich

Grundgesamtheit GN250: alle Punkte mit GEMTEIL=Ja, auch Konfliktfälle.
Vergleichsbestand OSM: gültige eindeutige administrative Polygone (Level 9/10)
und Punkte der Kategorien suburb, quarter, neighbourhood, village, hamlet,
isolated_dwelling. Nicht verglichene place-Flächen und locality-Objekte
werden separat über die Bestandszahlen bilanziert; sie sind keine automatisch
bestätigten Siedlungsgrenzen.

Name: ausschließlich Primärname, Unicode NFC, Casefolding, Leerraum vereinheitlicht.
Keine unscharfe Namensangleichung, keine Entfernung von Ortszusätzen.
Gleichnamige Kandidaten derselben Gemeinde bzw. überlappender Gemeinden
werden geprüft, ebenso Polygone, die den GN-Punkt tatsächlich enthalten,
und Namenspunkte bis 500 m auch jenseits der Gemeindegrenze.

| Klasse | Regel |
|---|---|
| A_polygon_match | GN250 AGS/ARS und Punktlage stimmen mit VG25 überein; genau ein gleichnamiges OSM-Adminpolygon enthält den Punkt und hat dieselbe flächengewichtete Gemeindezuordnung. Kein weiteres gleichnamiges, den Punkt enthaltendes Polygon mit widersprüchlicher Zuordnung. |
| B_point_match | GN250/VG25 stimmen überein; keine gleichnamigen Polygonkandidaten; genau ein gleichnamiger OSM-Siedlungsnamenspunkt in derselben Gemeinde und bis 500 m, kein widersprüchlicher naher Punkt. |
| C_gn250_only | Keine Kandidaten nach diesen Regeln. |
| D_osm_only_in_comparison | Rückwärtsvergleich: OSM-Objekt mit Gemeindezuordnung ohne GN250-Kandidat. |
| E_* | Mehrdeutigkeit, widersprüchliche Zuordnung, fehlende Polygonabdeckung, zu großer Abstand, oder Wiederverwendung einer ausgewählten OSM-Identität für mehrere GN250-Objekte. |

A/B sind Evidenzklassen, keine rechtlich oder postalisch bestätigten
Ortsteilgrenzen. Ein A-Treffer hat Vorrang vor reiner Namenspunkt-Evidenz;
alle weiteren Kandidaten bleiben im Ergebnis erhalten. Eine nähere Prüfung
der zusätzlichen Hinweise bleibt möglich. Die 500 m und 95 % sind heuristische
Schwellen, keine gemessenen Genauigkeitsgarantien. C/D belegen keine
Vollständigkeitslücke, sondern nur fehlende Kandidaten nach den Regeln.

## Ausführung

```bash
python -u scripts/adressen/audit_district_matches.py \
  --audit-dir /path/to/phase1 \
  --weighted-dir /path/to/weighted-audit \
  --gn250-sha256 <imported-zip-hash> \
  --output-dir /path/to/new/output
```

Der neue Ausgabeordner enthält:
* quality-district-matches.json: Versionen, Prüfsummen, nationale und
  länderweise Klassenzahlen, Rückwärtsstatistik nach OSM-Kategorie und Ebersheim.
* gn250-osm-matches.jsonl: jeder GN250-Gemeindeteil mit allen Kandidaten,
  Gemeinde-Evidenz, Abstand (Punkte), Flächenanteil (Polygone) und Klasse.
* osm-gn250-matches.jsonl: jedes verglichene OSM-Objekt mit GN250-Kandidaten,
  ausgewählter Verknüpfung oder getrenntem Status.

Die JSONL-Dateien sind abgeleitete Prüfprodukte mit Herkunftsbezug, nicht
neue amtliche Originaldaten. Quellen: © BKG GN250 (dl-de/by-2-0), BKG VG25
(CC BY 4.0), © OpenStreetMap-Mitwirkende (ODbL 1.0, siehe
https://www.openstreetmap.org/copyright). Die vollständigen Import- und
Quellnachweise bleiben bei den Eingangssnapshots. Etwaige Weiterverwendung
der Ergebnisse unter Beachtung der jeweiligen Lizenzen.

Erst nach Prüfung der Ergebnisse eine separate Suchreferenz aufbauen;
keine Adresse erhält durch diesen Audit einen Ortsteilalias.
