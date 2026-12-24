# Kontrollierte Aktivierung von Landes-Releases

Die Freigabeverwaltung gehört zu Behördenfinder DEV 0.8.0. Sie aktiviert nur
einen internen Verwaltungsgebietsreferenzbestand, nicht einen Finanzamtsbestand
und nicht die produktive Webanwendung. Keine Datenbankmigration und kein
Dienstneustart sind Teil dieses Vorgangs.

## Verzeichnisstruktur

```
geodaten/verwaltungsgebiete/de.sh/
  releases/<ID>-candidate/   # unverändert, inklusive Kandidatenmanifest
  freigaben/.lock
  freigaben/<Zeit>-<ID>-intent.json
  freigaben/<Zeit>-<ID>-activated.json
  current -> releases/<ID>-candidate
```

Der Suffix `candidate` und die Freigabeflags im ursprünglichen Manifest
bleiben absichtlich erhalten. Die Freigabe wird separat protokolliert.
Der Link `current` sowie das zugehörige Aktivierungsprotokoll sind maßgeblich
für den aktuell intern bereitgestellten Landesbestand.

## Befehle

Aus dem Repository mit der DEV-Python-Umgebung ausführen:

```bash
PY=/opt/behoerdenfinder-dev/.venv/bin/python
SCRIPT=/opt/behoerdenfinder-dev/source/scripts/verwaltungsgebiete/release.py
ID=20261224T200316Z-candidate
"$PY" "$SCRIPT" --state de.sh --release "$ID" --check
"$PY" "$SCRIPT" --state de.sh --release "$ID" --activate --reason "Unabhängige Landesprüfung bestanden"
"$PY" "$SCRIPT" --all --status
```

Es wird immer eine explizite Release-ID benötigt. Der Manager wählt keinen
Kandidaten automatisch aus. Die Freigabe benötigt eine Begründung.

## Prüfungen

* Identität und Abstimmung von Manifest, Qualitätsbericht, Landeskonfiguration,
  Geometriebericht, Gemeindekatalog und Builder-Hash.
* SHA256 aller Dateien des Release, keine zusätzlichen nicht manifestierten Dateien.
* Erneute Überprüfung der referenzierten Eingabe- und Nachweisarchive und Quellhashes.
* Verifizierte GeoPackage-Integrität, Ebene, CRS, Typ, RTree, Objektanzahl,
  eindeutige Schlüssel und AGS-/ARS-Abgleich. Geometrievergleich und Topologie
  werden über die unveränderten, gehashten Builder-Berichte nachgewiesen; der
  Freigabemanager berechnet die Geometriegleichheit nicht erneut.
* Freigabe nur mit archivierter Konfiguration, die für eine normale Aktivierung
  der aktuell installierten Landeskonfiguration entspricht.
* Die Statusanzeige prüft die Identität des aktuellen Manifests und des
  Aktivierungsprotokolls. Für eine vollständige Integritätsprüfung ist
  `--check` aufzurufen.

## Umschaltung und Fehlerbehandlung

Nur `--activate` schreibt Freigabedateien oder den symbolischen Link. Eine
Dateisperre verhindert konkurrierende Aktivierungen durch diesen Manager.
Ein vorbereitendes Freigabeprotokoll wird geschrieben, anschließend wird der
relative symbolische Link atomar ersetzt und abschließend ein getrenntes
Aktivierungsprotokoll geschrieben. Sollte der Prozess genau zwischen
Linkwechsel und Abschlussprotokoll unterbrochen werden, meldet der Status
eine Protokollabweichung. Den Zustand prüfen und denselben expliziten
Kandidaten nach erneuter Integritätsprüfung erneut aktivieren.
Die alte Referenz bleibt aufbewahrt. Wiederholte Aktivierung desselben korrekt
protokollierten Kandidaten ist ein No-op. Keine Release-Datei wird geändert.

Für eine Rückstufung auf eine ältere, vollständig prüfbare Version ist
`--allow-rollback --reason "Begründung"` erforderlich. Ein beschädigter
aktueller Bestand oder eine unvollständige Historie blockiert einen Wechsel
auf einen anderen Kandidaten; dies verlangt eine dokumentierte
manuelle Fehlerbehebung. Keine automatischen Löschvorgänge.
Eine gemeinsame Bundesfreigabe und die Synchronisierung der Fachzuständigkeiten
mit GemFA sind separate spätere Funktionen.

## Regressionstests

```bash
cd /opt/behoerdenfinder-dev/source/scripts/verwaltungsgebiete
/opt/behoerdenfinder-dev/.venv/bin/python -m unittest -v test_release_manager.py
```

Die Tests erzeugen temporäre synthetische GeoPackages mit GDAL. Sie verändern
keine echten Landes-Releases. Geprüft werden Lesemodus, Erstfreigabe,
Wiederholung, Kandidatenwechsel, Rückstufung, Prüfsummenfehler,
nicht manifestierte Dateien, unerlaubte current-Verzeichnisse und
veränderte Nachweise.
