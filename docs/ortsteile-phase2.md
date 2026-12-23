# Ortsteile – Phase 2: Flächengewichtung und GN-DE-Archiv

Keine Veränderung der Adressdaten, Zuständigkeitsberechnung oder Webapp.
Beide Skripte können unabhängig laufen; jeder Ausgabeordner muss neu sein.

## Flächengewichtete Zuordnung

```bash
python -u scripts/adressen/audit_districts_weighted.py \
  --audit-dir /path/to/previous/audit \
  --output-dir /path/to/new/weighted
```

Der vollständige Phase-1-Bericht mit seinen 16 GeoJSON-Sequenzen ist
erforderlich. Die SHA-256-Prüfsummen und die Anzahl gültiger eindeutiger
Objekte sowie der VG25-Run werden abgeglichen. Die Originaldaten werden nicht
neu heruntergeladen. Ausschließlich temporäre Tabellen werden erzeugt und
auch bei Fehlern zurückgerollt.

Die Topologie wird in den validierten Originalgeometrien (EPSG:4326) berechnet.
Die Fläche wird mit ST_Area(geography, true) ellipsoidisch in m² gemessen;
lange Kanten werden vor der Flächenmessung auf maximal 0,01 Grad segmentiert.
Damit wird die bei der Transformation nach EPSG:3035 beobachtete
Ungültigkeit einzelner VG25-Polygone vermieden. Nicht messbare
Schnittflächen blockieren die Zuordnung des gesamten Ortsteils und
werden als geometry_review_required mit AGS und Grund dokumentiert.
Die Originalgeometrien werden nicht repariert oder verändert.
Nenner ist die gesamte Ortsteilfläche, nicht nur der in Deutschland
liegende Anteil. Alle Schnittanteile werden gespeichert. Die Schwellen
90/95/99 Prozent dienen einer Sensitivitätsanalyse.
Standard: 95 % dominierender Anteil und kein weiterer Anteil über 5 %.
Überlappungssummen über 100,1 % und widersprechende, gleichnamige
OSM-Namenspunkte im Polygon verhindern eine Kandidatenzuordnung.
Keine Nähezuordnung und keine amtliche Bestätigung aus Flächenanteilen.
VG25-Zuordnung bleibt unabhängig von postalischem Ort und Zuständigkeit.

Ergebnisse:
- quality-districts-weighted.json: Statistik, Kandidaten je Bundesland,
  drei Schwellenwerte, VG25-Run und Ebersheim-Referenzfall.
- district-municipality-candidates.jsonl: alle administrativen Polygone mit
  Flächenanteilen, Gemeinde-Kandidaten, OSM-Punkt-Evidenz und Prüfergebnis.

## GN-DE: vollständiger Abruf des offenen WFS

```bash
python -u scripts/adressen/download_gn_de.py \
  --output-dir /path/to/new/gn-de --page-size 1000 --allow-page-number-matched
```

Quelle: https://sgx.geodatenzentrum.de/wfs_gnde
[Produktbeschreibung und Nutzungsbedingungen](https://gdz.bkg.bund.de/index.php/default/open-data/wfs-geographische-namen-gn-de-wfs-gnde.html).
Datenlizenz Deutschland – Namensnennung 2.0; © GeoBasis-DE / BKG,
Statistisches Bundesamt (Destatis) (Jahr laut Produkt/Datenstand).

Alle vom offenen Dienst angebotenen FeatureTypes werden ohne Namens-
oder Geometriefilter abgerufen. Capabilities, Schema, hits-Abfragen vor
und nach dem Abruf, Original-GML-Seiten, URLs und SHA-256 werden
archiviert. Seitengröße 1000, HTTP-Fehler mit begrenzten Wiederholungen.
Jede Seite wird hinsichtlich Anzahl, FeatureType und GML-ID validiert.
Wiederholte IDs, fehlende Seiten, nicht numerische Gesamtzahlen oder
geänderte Objektzahlen führen zum Abbruch. Die letzte Seite wird
zusätzlich auf stabile ID-Reihenfolge geprüft.

Kompatibilitätsmodus (explizit `--allow-page-number-matched`): Beim
GN-DE-Abruf von gn:Ags am 23.12.2026 meldete hits 11.322 Objekte,
die erste Ergebnisseite jedoch numberMatched=numberReturned=1000.
In diesem Modus ist ein vom hits-Gesamtwert abweichendes numberMatched
nur zulässig, wenn es exakt numberReturned entspricht. Die Originalwerte
und die Abweichung werden im Manifest protokolliert. Bei betroffenen
FeatureTypes muss zusätzlich ein Abruf am ersten Offset hinter der
Sollmenge leer sein. Doppelte IDs, falsche Seitengrößen und Änderungen
der hits-Gesamtwerte bleiben Abbruchgründe. Ohne Option gilt weiterhin
die strikte ursprüngliche Prüfung.

manifest.json hat erst nach allen Prüfungen status=count_verified.
Das bedeutet überprüfte Objektzahlen und eindeutige IDs, keine garantierte
serverseitige transaktionale Momentaufnahme. Der Dienst muss Paging
korrekt unterstützen; andernfalls bleibt das Archiv als failed markiert.
Ein neuer vollständiger Abruf erhält einen neuen Ausgabeordner.

### Unterbrochenen GN-DE-Abruf fortsetzen

```bash
python -u scripts/adressen/download_gn_de.py \
  --output-dir /path/to/existing/gn-de --page-size 1000 \
  --allow-page-number-matched --resume
```

Netzwerkabbrüche (einschließlich RemoteDisconnected, ConnectionError und
IncompleteRead) sowie vorübergehende HTTP-Fehler werden bis zu fünfmal mit
2/4/8/16/32 Sekunden Wartezeit wiederholt (numerisches Retry-After wird
bis 300 Sekunden berücksichtigt). Danach bleibt der Abruf fortsetzbar.
Eine Dateisperre verhindert gleichzeitige neue Downloader im selben Archiv.

Resume setzt einen vorhandenen vollständigen initialen hits-Katalog voraus
und benötigt identischen Endpunkt, Seitengröße und Kompatibilitätsmodus.
Vor neuen Seiten werden alle gespeicherten GML-Seiten anhand SHA-256,
Dateigröße, Seitengrenzen, FeatureType, Anzahl und eindeutiger GML-IDs
überprüft. Frische Capabilities, Schema und hits müssen mit den initialen
Referenzen übereinstimmen (FeatureType-Liste bzw. Schema-Prüfsumme und
Objektzahlen). Stichproben der ersten, mittleren und letzten vorhandenen
Seite jedes bereits begonnenen FeatureTypes müssen in IDs und
Member-Inhalten mit dem aktuellen Dienst übereinstimmen.

Erst danach geht es am ersten nicht im Manifest bestätigten Offset weiter.
Vorherige Manifest-Versionen, Original-GML und neue Prüfantworten bleiben
erhalten. Nicht im Manifest bestätigte Seiten werden separat archiviert
und erneut abgerufen. Vollständig gespeicherte FeatureTypes erhalten
erneute Abschlussprüfungen, aber keinen vollständigen Neudownload.
Bei Abweichungen endet die Prüfung ohne Fortsetzung; keine automatische
Vermischung oder Überschreibung des bestehenden Datenbestands.
Stichproben und stabile Anzahlen beweisen keine transaktionale
Momentaufnahme aller Daten über die Dauer eines unterbrochenen Abrufs.
Bei einem Abbruch vor dem vollständigen initialen hits-Katalog ist ein
neuer Ausgabeordner erforderlich.
Der Datenstand ist separat aus Metadaten zu ermitteln. Kein automatischer
Import oder Umdeuten der Bounding Boxes in Ortsteilgrenzen.
Die zugangsbeschränkten Full-/Flat-Varianten sind nicht Bestandteil.

OSM, VG25 und BKG GN-DE bleiben separate Referenzen. Namensabgleich und
Suchintegration erst nach Auswertung der Ergebnisse.
