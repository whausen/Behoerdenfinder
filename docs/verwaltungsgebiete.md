# Verwaltungsgebiete – DEV 0.8.0

## Verbindliche Landesstruktur

Unter `geodaten/verwaltungsgebiete/de.<land>/` liegen:
- `snapshots/`: unveränderte amtliche Quellen, Abrufmetadaten und Prüfsummen
- `nachweise/`: amtliche Bekanntmachungen und externe Referenzen; bestehende archivierte Nachweise bleiben am bisherigen Ort
- `validierung/`: Schlüssel- und Geometrieprüfungen
- `konsolidierung/`: administrative/statistische Schlüssel, Sondergebiete, Quellenregeln
- `hierarchiepruefung/`: Vergleich der Original- und Zielhierarchie
- `geometriekonsolidierung/`: geprüfte GeoJSON-Zwischenprodukte (EPSG:25832, nicht RFC 7946)
- `releases/`: unveränderliche GeoPackage-Kandidaten, Manifest, SHA256SUMS

Bundesweite Originalquellen (VG25, GV-ISys und Gebietsaenderungen) bleiben zentral im
bestehenden Verzeichnis. Sie werden nicht in die Länder kopiert. Ein zukünftiges
bundesweites Release referenziert die geprüften Landes-Releases über ihre Manifest-Hashes.

Konfiguration: `config/verwaltungsgebiete/de.<land>.json` für alle 16 Länder.
Nicht fertig konfigurierte Länder tragen `status: pending`. Vorhandene Bestände
bleiben unberührt. Schleswig-Holstein ist die Referenz. Das bisherige statistische
Sonderfallregelwerk bleibt als gehashte Begleitdatei erhalten; die administrative
Sonderfalltabelle wird aus dem bestehenden Algorithmus in die Landeskonfiguration
übernommen, ohne fachliche Veränderung.

## Schleswig-Holstein

Statistischer Referenzstichtag des ersten Kandidaten: 30.11.2026 (GV-ISys).
WFS-Abruf: 24.12.2026; objektbezogene Aktualität ist im Original dokumentiert.
Ein Abrufdatum ist kein Stichtag. Keine Gleichsetzung mit GemFA oder VG25.

* 1.104 Gemeinden, 168 statistische Gemeindeverbände, 166 administrative Amtsgebiete.
* 15 Kreise ohne Sondergebiete, sechs separat ausgewiesene Sondergebiete.
* Ein Landesgebiet inklusive Sondergebiete, keine eigenständige Regierungsbezirksebene.
* Bosau und Tangstedt: kreisübergreifende Amtszugehörigkeit; Bönebüttel: Einamtung zum 1.1.2026.
* Geometrien in EPSG:25832; keine Glättung oder vereinfachende Transformation.
* Abgeleitete Daten, nicht amtliche Neuausgabe der Geometrieprodukte.
* Quellen- und Lizenzangaben stehen in de.sh.json und im Release-Manifest.

## Kandidat erzeugen

```bash
ROOT=/opt/behoerdenfinder-dev
"$ROOT/.venv/bin/python" -u "$ROOT/source/scripts/verwaltungsgebiete/build_release.py" \
    --state de.sh --input /ABSOLUTER/GEOMETRIEKONSOLIDIERUNGSLAUF
```

Der Installer gibt den konkreten Eingabepfad aus. Mit `--check` wird nur geprüft.
Der Builder benötigt GDAL/ogr2ogr und Shapely 2.x (alternativ Python-GDAL).
Das Laufmanifest und die Quellen des Geometrieberichts werden geprüft. Der Export
erhält Schlüssel als Text, prüft Anzahl, CRS, Multipolygone, Gültigkeit,
Geometriegleichheit und RTree-Index. Die Ausgabe entsteht zunächst im temporären
Verzeichnis und wird erst nach Erfolg als Kandidat bereitgestellt. Kein
`current`-Link wird erzeugt oder geändert, keine Datenbank verändert.
Alle Referenzen, Quellenregeln, Laufdateien und Prüfsummen müssen erhalten bleiben.
Bei neuen Geometrieläufen sind die tatsächlich benutzten Skripte und Konfigurationen
mit ihren Prüfsummen zu archivieren; kein rückwirkendes Überschreiben.

## Nächste Ausbaustufen

Automatische Aktualitätsprüfung aller Quellen, landesspezifische Download- und
Validierungsadapter, stichtagsbezogenes Änderungsregister, kontrollierte
Release-Freigabe. Danach ein gemeinsamer, topologisch geprüfter Bundesbestand als
Eingabe für die bestehende GemFA-Flächenableitung. Finanzamtszuständigkeit ist
nicht mit der administrativen Amtszugehörigkeit gleichzusetzen; kein
Gleichsetzen des statistischen Referenzstichtags mit dem GemFA-Exportdatum.
