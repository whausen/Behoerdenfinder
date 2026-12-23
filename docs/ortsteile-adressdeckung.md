# Separate Ortsteilreferenz und bundesweite Adresspunktdeckung

Voraussetzung ist der abgeschlossene GN250–OSM-Abgleich
(siehe ortsteile-referenz.md). Der erste Referenzstand enthält ausschließlich
Klasse A (14.293 Objekte im Audit vom 23.12.2026), keine GN250-Bounding-Boxen,
keine bloßen Namenspunkte und keine ungeprüften OSM-Flächen.

## Reproduzierbare Ausführung

```bash
python -u scripts/adressen/build_district_reference.py \
  --audit-dir /path/to/phase1 \
  --weighted-dir /path/to/weighted-audit \
  --matching-dir /path/to/matching-audit \
  --expected-A 14293 \
  --output-dir /path/to/new/output \
  --apply
```

Ohne --apply wird ausschließlich auditiert und die DB-Transaktion
zurückgerollt. Mit --apply wird erst **nach** erfolgreicher bundesweiter
Adressprüfung die Referenz atomar publiziert. Die Ausgabe enthält
quality-district-reference.json. Ein identischer Referenzstand wird nicht
überschrieben; erneute Adressprüfung ohne --apply ist möglich.

Der bisherige Abgleich wird mit den vorhandenen versionierten Originalen
reproduziert. Die Eingangsberichte, JSONL-Artefakte, OSM-Exporte und die
VG25-Lauf-ID werden geprüft. Die erwartete Klasse-A-Anzahl und die
GN250/OSM-Verknüpfungen müssen unverändert sein. Eine neue Quelle erfordert
die erneute Prüfung der vorgelagerten Schritte.

## Speicherung

* behoerden.ortsteile_ref_imports: versionierte Referenzmetadaten und
  Qualitätsbericht, Schlüssel = SHA-256 des Matching-Berichts.
* behoerden.ortsteile_osm: Originalgeometrien und Tags der ausgewählten
  Klasse-A-OSM-Polygone, unveränderte EPSG:4326-Geometrien.
* behoerden.ortsteile_ref: GN250-NNID, Name, AGS/ARS, OSM-Identität,
  Polygonart, Flächenanteil, Qualitätsklasse; Fremdschlüssel auf
  separate Geometrietabelle.
* behoerden.ortsteile_ref_current: jüngster passender Referenzstand.
  Die View blendet alte Referenzen aus, wenn die OSM-Snapshotmetadaten
  oder der VG25-Lauf nicht mehr übereinstimmen.

GN250, VG25 und beide Adressbestände bleiben unverändert. Es werden
vorerst keine persistenten Adressaliase angelegt und keine Suchabfragen
umgestellt. Ein Dienstneustart ist nicht erforderlich.

## Adressprüfung

Die räumliche Abfrage nutzt subdividierte Polygone und GiST-Indizes.
Ein Treffer auf einer künstlichen Subdivide-Kante wird anhand des
Originalpolygons geprüft. Mehrere Teilflächen desselben NNID werden
nicht als mehrere Ortsteile gezählt. Mehrere unterschiedliche
Klasse-A-Polygone werden unabhängig vom Admin-Level als mehrdeutig
gewertet; es wird kein kleinster oder höherwertiger Bezirk geraten.

Status pro Quellzeile:

| Status | Bedeutung |
|---|---|
| unique | Genau ein Klasse-A-Polygon, im Inneren, eindeutige deckungsgleiche VG25-Gemeinde; vorhandene Landes-AGS/ARS sind konsistent. |
| unique_spatial_no_source_ags | Landesadresse ohne Quell-AGS, aber eindeutige VG25-Punktlage und ggf. konsistente ARS; separat bilanziert. |
| multiple_A_polygons | Überdeckung mehrerer unterschiedlicher Klasse-A-Polygone. |
| boundary_only | Punkt nur auf der Grenze eines Klasse-A-Originalpolygons. |
| vg25_conflict | Keine, mehrere oder abweichende VG25-Gemeinden. |
| source_admin_conflict | AGS, ARS oder Bundesland der Landesadresse widerspricht der räumlichen Gemeinde. |
| no_A_polygon | Kein Klasse-A-Polygon deckt den Adresspunkt ab. |

Die beiden unique-Klassen zählen zur eindeutigen räumlichen Abdeckung.
Nicht-Klasse-A-Polygone sind ausdrücklich nicht Teil dieses
Eindeutigkeitskriteriums. Keine Aussage über amtliche Ortsteilgrenzen
oder postalische Ortsteilbezeichnungen.

Ausgaben: pro Bestand und Quellregion vollständige Grundgesamtheit und
Statuszahlen; akzeptierte Quellzeilen nach VG25-Bundesland und Ortsteil;
Ebersheim-Testadresse. OSM-Quellregion ist Geofabrik-Auszugsregion,
nicht zwingend Bundesland.

Bei OSM zusätzlich bundesweit Anzahl eindeutiger OSM-Identitäten:
Alle Kopien einer wiederholten Identität werden geprüft, einschließlich
Kopien außerhalb der Klasse-A-Flächen. Nur bei gleicher Geometrie,
Adressattributen und identischem eindeutigem Ortsteil zählen sie einmal.
Unterschiedliche OSM-IDs werden nicht zusammengeführt, auch wenn sie
ein Gebäude bezeichnen. Die pro Region/Ortsteil ausgewiesenen
OSM-Zahlen bleiben Quellzeilenzahlen und können Auszugskopien enthalten.

Quelle und Lizenz bleiben nachvollziehbar: GN250 © BKG dl-de/by-2-0,
VG25 © BKG CC BY 4.0, OSM © OpenStreetMap-Mitwirkende ODbL 1.0.
Keine postalische oder rechtliche Bestätigung; die Lizenz- und
Attributionshinweise sind bei späterer Suchintegration zu erhalten.

Die Adressprüfung kann bei mehreren zehn Millionen Adresspunkten
erhebliche Laufzeit und temporären Plattenplatz benötigen. Die
PostGIS-Liveprüfung erfolgt auf DEV; Unit-Tests prüfen die Klassifikation
und die Reproduzierbarkeit der Matching-Identitäten.
