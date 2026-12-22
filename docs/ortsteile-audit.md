# Ortsteilreferenz – Bestandsanalyse (Phase 1)

Nur DEV, keine Suchintegration. Bestehende Landes-/OSM-Adresstabellen und
VG25 werden nur gelesen. Temporäre Tabellen werden auch bei Fehlern
zurückgerollt. Original-PBFs werden weder neu heruntergeladen noch verändert.

## Ausführung

Im Repository, mit der bestehenden Finder/Resolver-Umgebung:

```bash
export PYTHONPATH="$PWD/behoerden-finder/src:$PWD/behoerden-resolver/src:$PYTHONPATH"
python -m unittest discover -s behoerden-finder/tests -p test_audit_districts.py
python -u scripts/adressen/audit_districts.py --output-dir /path/to/new-audit --gn-probe
```

Der Ausgabeordner muss neu sein. Die 16 PBF-Pfade und ihre SHA-256-Werte
stammen aus den vorhandenen OSM-Importmanifesten der Datenbank.
Für jede Region werden referenzfreie Auswahl, Auswahl inklusive Referenzen,
GeoJSON-Sequenz, Exportfehler und Prüfsummen gesondert abgelegt.
Bei Abbruch bleiben bereits erzeugte Artefakte erhalten; der Abschlussbericht
wird erst nach der Analyse atomar geschrieben. Kein automatischer Neustart.

## Kennzahlen und Grenzen

* Exportierte benannte administrative Polygone (admin_level 9/10)
  und place-Kandidaten nach Art, getrennt. Exportverluste sind nicht als
  vollständige Grundgesamtheit gemessen; die referenzfreie Auswahl
  dient der späteren Kontrolle.
* Identische OSM-Kopien nach Objekt-ID und Kategorie werden einmal gezählt;
  divergierende Tags/Geometrien werden ausgeschlossen. Ungültige Geometrien
  werden nicht repariert.
* Gemeinden mit überlappenden Polygonen oder enthaltenen place-Objekten
  nach VG25 (positive Flächenüberlappung bzw. Punkt-in-Polygon); eine
  Überlappung ist weder vollständige Flächendeckung noch eine amtliche
  Ortsteilzuordnung. Kleine Überlappungen können Grenzabweichungen sein.
* Adresspunktdeckung je Datenbestand, Region und admin_level:
  kein, genau ein oder mehrere Polygontreffer. Ebenen dürfen nicht
  addiert werden. OSM-Regionen sind Extrakte, keine Länderzuordnung,
  und können sich überschneiden. Kein Vergleich mit PLZ-Gebieten.
* Häufigkeit addr:suburb, addr:district und addr:place in OSM-Adresszeilen.
* Namenskandidaten Ebersheim/Mainz-Ebersheim sowie reale Polygon-Treffer
  für den Landesadresspunkt Lorenz-Schneider-Straße 24 in Mainz.
* GN-DE: optionaler Abruf von Capabilities, Schema und kleiner Stichprobe.
  Der frei zugängliche Dienst ist https://sgx.geodatenzentrum.de/wfs_gnde
  (dl-de/by-2-0; © GeoBasis-DE / BKG, Statistisches Bundesamt (Destatis),
  Jahr gemäß Datenbezug). Bounding Boxes sind keine Ortsteilgrenzen.
  Kein GN-DE-Vollabruf oder Namensabgleich in Phase 1. Das komplexe Schema
  zuerst prüfen; der vereinfachte WFS ist nicht automatisch frei zugänglich.
  [Produktbeschreibung](https://gdz.bkg.bund.de/index.php/default/open-data/wfs-geographische-namen-gn-de-wfs-gnde.html).

OSM-Originale und abgeleitete Kandidaten: © OpenStreetMap-Mitwirkende,
ODbL 1.0, https://www.openstreetmap.org/copyright.
VG25 bleibt eigenständige Referenz. Keine Adresskorrekturen, keine
Gebietszuständigkeit aus Ortsteilnamen, keine persistenten Suchindizes.

Ergebnis: quality-districts.json, erst nach vollständig gelaufener
räumlicher Auswertung status=audited. GN-Probe-Fehler separat im Bericht.
