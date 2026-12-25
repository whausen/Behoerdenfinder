# Aktualisierungsverwaltung 1.1.0 – Behördenfinder DEV 0.8.0

Erweiterung der bestehenden Landesarchitektur und Quellenprüfung. Keine zweite
Anwendung, keine zweite Datenbank, keine Änderung der vorhandenen Freigaben.
Die vorhandene Konfiguration, die Prüfungstimer sowie `release.py` bleiben
unverändert. GemFA bleibt im eigenen vorhandenen Updater.

## Schnittstelle

Im Quellbaum mit der DEV-venv:

```bash
python scripts/verwaltungsgebiete/update.py --state de.sh --check-only
python scripts/verwaltungsgebiete/update.py --state de.sh --check-only --deep
python scripts/verwaltungsgebiete/update.py --state de.sh --download
python scripts/verwaltungsgebiete/update.py --state de.sh --compare
python scripts/verwaltungsgebiete/update.py --source gv-isys --compare
python scripts/verwaltungsgebiete/update.py --source vg25 --compare
```

`--download` führt eine vollständige Prüfung durch, archiviert neue Originale
und erstellt einen Objektvergleich bei Änderungen. Die Länderwahl gilt für die
Landesadapter; nationale Quellen werden immer geprüft. Unkonfigurierte Länder
werden weiterhin ausgewiesen. `--compare` ist offline; optional
`--previous` und `--current` mit relativen Pfaden unter
`geodaten/verwaltungsgebiete`, beispielsweise
`de.sh/snapshots/20261224T192645Z-full`. Ohne explizite Pfade wird der bisherige
Referenzsnapshot gegen den neuesten passenden Originalsnapshot verglichen.
Bei SH ist der frühere Snapshot die im aktiven Release verankerte WFS-Quelle.
Der gleiche Snapshot auf beiden Seiten ist ein zulässiger Nulltest.

## Archiv und Herkunft

- Nationale Quellen verbleiben unter `gv-isys/snapshots`,
  `gebietsaenderungen/snapshots`, `vg25/snapshots`; WFS unter
  `de.<land>/snapshots`. Neue Verzeichnisse heißen
  `YYYYMMDDTHHMMSSffffffZ-v110`.
- Vor Veröffentlichung werden Originalprüfsummen, ZIP-CRC (ZIP/XLSX),
  WFS-Vollabrufnachweis und bei GV100AD auch das Schlüsselformat geprüft.
  Die neue Ablage enthält Originaldatei bzw. GML und Downloadnachweise,
  Quellenkonfiguration/Referenzdaten, Vorgängersnapshot, Hash und
  `archive-manifest.json` plus `SHA256SUMS`. Die Veröffentlichung erfolgt
  mit Verzeichnis-Rename, pro Quelle einzeln.
- Inhaltlich identische GV-Daten, identische XLSX/VG25-ZIP und identische
  WFS-Feature-Fingerprints werden bei `--download` nicht erneut als
  persistente Original-Snapshots abgelegt. Für die WFS-Suche nach zuletzt
  archivierten Originalen gilt der zuletzt archivierte passende Adapter;
  `--check-only` vergleicht unverändert gegen die im aktiven Release
  verankerte WFS-Quelle. Identische WFS-Features können sich in ihrer
  XML-Serialisierung unterscheiden.
- Wie bislang protokolliert `--check-only` kleine Prüfdownloads; der
  Archivierungsmodus entfernt identische kleine Originaldownloads aus dem
  Prüfprotokoll. Fehlerhafte/ältere Downloads bleiben ggf. zur Diagnose im
  Prüflauf, nicht als neuer Snapshot. Bei einer technischen
  Objektvergleichsstörung kann ein technisch geprüftes Original mit
  `comparison_status=vergleich_fehlgeschlagen` archiviert sein; der
  Prüflauf meldet einen Fehler, Wiederholung ausdrücklich per `--compare`.
  Unbekannte WFS-Schemata/CRS werden nicht automatisch übernommen.
- Die vorhandene Sperre verhindert parallele Prüf-/Archivierungsläufe.
  Die Archivierung ist nicht transaktional über alle Quellen hinweg:
  ein spätes Problem nimmt bereits archivierte Originale nicht zurück.
  Ein Absturz kann einen unveröffentlichten versteckten Arbeitsordner
  hinterlassen. Die Originalarchive sind revisionsfähig, nicht gegen
  administrative Manipulation geschützt.
- Prüfläufe: `aktualitaetspruefungen/<run>`, inklusive SHA256.
  Offlineberichte: `aenderungsvergleiche/<run>/vergleich.json`.
  Bei geändertem GemFA meldet die Verwaltung den bestehenden Updater als
  zuständig; kein GemFA-Import oder current-Wechsel durch dieses Skript.

## Vergleichsmethoden

GV100AD: Satzart 10,20,30,40,50,60 mit eigener Schlüsselsemantik.
Gemeinde-AGS aus Stellen 11–18, Verbandsteil 19–22; ARS aus AGS-Präfix
+ Verbandsteil + AGS-Gemeindeteil. Textschlüssel behalten führende Nullen.
Satzdatum getrennt von Inhalten vergleichen; neue/entfallene Schlüssel,
ARS-, Namens-, Sitz-, BUFA- und übrige Attributänderungen protokollieren.
Keine Namensheuristik für Nachfolger.

VG25: fünf Ebenen (Gemeinden, Verbände, Kreise, Regierungsbezirke, Länder)
mit Objekt-ID und Attributen; Geometrieblob-Prüfsumme ist nur ein
Änderungsindikator, keine topologische Flächengleichheit.
ZIP-Hülle kann sich auch bei gleichbleibenden Objekten ändern.
Die übrigen VG25-Layer werden als Teil des Original-ZIP erhalten.

SH WFS: Originalattribute je gml:id; vollständiges GML per Featurehash.
Polygonvergleich nach GDAL-Konvertierung auf EPSG:25832 und GEOS
(Shapely bevorzugt), Flächen der symmetrischen Differenz in m². Keine
Toleranzunterdrückung. Ein Wechsel der Objekt-ID erscheint als Zugang und
Abgang. Neue Gebietsgeometrien brauchen zusätzlich die bestehenden
Freigabeprüfungen (Topologie, Hierarchie, Schlüssel).

Gebietsänderungen: vorhandenen Destatis-XLSX-Parser wiederverwenden.
Exakte AGS/ARS-Treffer mit amtlichen Zeilen, juristischem und statistischem
Datum, Quellen-URL und Hash als **Nachweiskandidaten** protokollieren;
keine automatisch bestätigte Kausalität. Die aktuelle XLSX kann historische
Ereignisse nicht mehr enthalten; fehlende Kandidaten sind keine Negativbelege.
Bei fehlendem openpyxl in der Haupt-venv nutzt das Skript die bereits
eingerichtete `tools/verwaltungsgebiete/.venv`.

## Freigabe und Grenzen

Keine Veröffentlichung oder Änderung an current, PostGIS, GemFA,
Zuständigkeitsflächen oder Diensten. Ein gleicher Quellenabruf beweist
keinen gleichen fachlichen Gültigkeitsstichtag. Kein automatischer
Nachfolgeschlüssel, keine automatische Stichtagsharmonisierung, keine
Zuordnung von Steuerbezirken. Fachliche und geometrische Freigabe bleibt
`release.py` und den bisherigen Landes-Buildern vorbehalten.

Nach Liveprüfung kann der wöchentliche Vollprüftimer kontrolliert auf
`--download` umgestellt werden. Tagesprüfung bleibt leichtgewichtig.
Erst danach folgen automatische Kandidatenbildung und Freigabeprüfungen.
