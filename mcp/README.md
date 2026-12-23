# Behördenfinder – MCP-Server

MCP-Schnittstelle (Model Context Protocol) zur Ermittlung
zuständiger Behörden in Deutschland.

## Öffentlicher MCP-Endpunkt

https://behoerdenfinder.hack4gdi.de/mcp

Transport: Streamable HTTP

## Werkzeuge

### behoerde_finden

Ermittelt die zuständige Behörde anhand einer Adresse,
einer Behördenkategorie und optionaler LeiKa-Kennungen.

Beispiel:
- Kategorie: stadtverwaltung
- Adresse: Schillerplatz 1, 55116 Mainz
- LeiKa: 99110009104000

### zustaendigkeit_finden

Ermittelt administrative Zuständigkeiten anhand
geografischer Informationen.

## Datenquellen

- BZB-Open / VG250 – BKG
- PVOG – FITKO / Dataport
- OpenStreetMap / Nominatim

## Lokaler Start

Voraussetzung: Python 3.11+

Installation:

    pip install -r requirements.txt

Start des MCP-Servers:

    python mcp_server.py --host 127.0.0.1 --port 8000

Der lokale MCP-Endpunkt ist anschließend unter
http://localhost:8000/mcp erreichbar.

Für die öffentliche Bereitstellung wird ein
HTTPS-Reverse-Proxy empfohlen.

## Repository

https://github.com/whausen/Behoerdenfinder

Die MCP-Komponente befindet sich im Verzeichnis `mcp/`.


## DEV-Version 0.3.7 (17.12.2026)

- DEV-Webanwendung 0.1.1 und MCP 0.3.7: „Fachlich zuständige Stelle (PVOG)“ ausdrücklich kennzeichnen; räumliche Gebietszuordnung getrennt darstellen.
- `verwaltungsleistung_finden` liefert Polygon/MultiPolygon standardmäßig (`geometrien=true`); explizites Opt-out bleibt möglich.
- Die interaktive Karte zeigt belegte Flächen mit eigener Legende, Anzahl und Geodatenquellen. Keine Flächen aus bloßen Näherungstreffern konstruieren.
- Manuelle Abnahme: Hund anmelden, Mainz (PVOG + räumliches Gebiet); Scheidung beantragen, Mainz (BZB Open; fehlende PVOG-Zuordnung deutlich nennen). Beide auch mit vollständiger Adresse testen. Hintergrundkarte ist keine Quelle der Zuständigkeit.
- DEV-Endpunkte: https://behoerdenfinder-dev.hack4gdi.de/ und https://behoerdenfinder-dev.hack4gdi.de/mcp .


## DEV 0.3.8 – Flächenkarte

Eigene MCP-App (`ui://behoerdenfinder/v038/karte.html`) mit getrennten Leaflet-Ebenen für verifizierte Polygon-/MultiPolygon-Flächen und Punktstandorte. Anzeige zählt tatsächlich hinzugefügte Flächen; Datenquellen stehen unter der Karte. Keine zusätzliche reine Punktkarte als Flächenersatz. Bei fehlender App-Unterstützung DEV-Webanwendung öffnen und Anliegen/Adresse erneut eingeben. Die Webanwendung selbst bleibt auf 0.1.1.

Syntax- und Parser-Regressionstest: `node --test mcp/test_karte038.cjs`. Manuelle Abnahme im aktualisierten MCP-Connector: Hund anmelden Mainz (PVOG + VG25/GEMFA) und Scheidung beantragen Mainz (BZB Open); in der eigenen App muss jeweils „1 von 1 belegten Zuständigkeitsflächen gezeichnet“ erscheinen und die Fläche sichtbar sein. Ein erfolgreicher Healthcheck oder GeoJSON-Transfer allein ist keine visuelle Abnahme.


## DEV 0.3.9 – Bürgerorientierte Karten-Popups

Drei getrennte Popup-Typen: räumliche Zuständigkeitsfläche (Anliegen, Gebietszuordnung, kurze Quelle), PVOG-Fachstelle bzw. weiterer Ansprechpunkt (amtlicher Name, Adresse, Telefon, E-Mail, Öffnungszeiten, tatsächlich gelieferte Online-Dienste und Route), Anfrageort (Anliegen und Genauigkeit). Vollständige Quellen- und Lizenzinformationen bleiben unterhalb der Karte in einem aufklappbaren Bereich; Quellenvermerke bleiben zusätzlich sichtbar. Keine Änderung der fachlichen Ermittlung oder der Webanwendung 0.1.1.

Prüfung: `node --test mcp/test_karte039.cjs`. Manuell alle drei Popup-Typen bei Hund anmelden Mainz prüfen; bei Scheidung Mainz ohne PVOG-Fachstelle keine Kontakte oder Online-Dienste erfinden.


## DEV 0.3.10 – Einheitliche Kartenfarben

Zuständigkeitsflächen wie in der ursprünglichen Team-Webanwendung und Web DEV 0.1.3: Rand #007c84 (2 px), Füllung #00a0aa (25 % Deckkraft). Anfrageort blau, PVOG-Fachstelle grün, weitere Stelle dunkeltürkis; Legende und Popup-Akzente angeglichen. Bürgerorientierte Popup-Inhalte und Datenverarbeitung unverändert. Test: `node --test mcp/test_karte0310.cjs`.


## DEV 0.3.11 – Zoom-Bedienung vereinfacht

Die zwei globalen Zoom-Schaltflächen entfallen. Der automatische Kartenzoom bleibt erhalten. Nur wenn mindestens zwei Zuständigkeitsflächen tatsächlich gezeichnet wurden, erhält jede Fläche eine Schaltfläche „Auf diese Fläche zoomen“. Sämtliche Texte, Fachstellen, Popups, Legende, Farben, Quellen und Lizenzinformationen bleiben erhalten. Test: `node --test mcp/test_karte0311.cjs`.


## DEV 0.3.12 – Organisationen und physische Standorte

Gleiche normalisierte konkrete Anschrift plus maximal 25 m Abstand (für alle Gruppenmitglieder): ein Kartenmarker pro Standort. Alle PVOG-Organisationen bleiben in fachstellen und zusätzlich in behoerdenstandorte[].organisationen erhalten. Sprachlich erkennbare spezifischere PVOG-Untereinheit zuerst, ohne amtliche Rangfolge. Keine Zusammenfassung allein nach Nähe. Test: `python3 -m unittest discover -s mcp -p test_standorte.py` und `node --test mcp/test_karte0312.cjs`.


## DEV 0.3.13 – Ein zusammengehöriges Suchergebnis

Fachstelle und ergänzende räumliche Gebietszuordnung in einer Ergebnisgruppe unter der Karte. PVOG-Standorte nicht noch einmal als separate Marker-Schaltfläche auflisten; Kartenmarker und Popups bleiben interaktiv. Weitere Organisationen am Standort aufklappbar; gemeinsame Route und Online-Dienst nicht wiederholen. Technische Daten und Kennungen gemeinsam einklappen. Keine technische Abnahme im normalen Bürgerdialog. Test: node --test mcp/test_karte0313.cjs.


## DEV 0.3.14 – Räumliche Zuordnung zuerst

Zuerst räumlicher Zuständigkeitsbereich mit vollständigem Behördennamen, anschließend fachlich zuständige Stelle (PVOG) im gemeinsamen Ergebnis. Sonstige Inhalte und Karte unverändert. Test: node --test mcp/test_karte0314.cjs.

Verbindliche Reihenfolge in der eingebetteten Karte: Gebietsname, Hinweis und sichtbarer amtlicher Quellenvermerk vor der interaktiven Karte, darunter PVOG-Fachstelle. Quellenlinks sind anklickbar.

## DEV 0.3.15 – Kompakte Quellenkennzeichen

Grüne Labels Geodaten und PVOG bei bestätigten Zuordnungen. Keine redundanten Erläuterungen im erfolgreichen Ergebnis; Quellenvermerk über der Karte und technische Angaben erhalten. Reihenfolge Gebiet, Karte, PVOG unverändert. Test: node --test mcp/test_karte0315.cjs.

## DEV 0.3.16 – Geocoding-Quelle

Grünes Kennzeichen Nominatim bzw. Photon am Anfrageort und im Ausgangspunkt-Popup, nur bei tatsächlich gelieferter Quelle. Unbekannte Quelle erhält kein grünes Kennzeichen. Kartenposition und bisherige Inhalte unverändert. Test: node --test mcp/test_karte0316.cjs.

## DEV 0.3.17 – Behördenart

Behördenart oberhalb des Anfrageorts sichtbar, Klassifikationsquelle in den technischen Angaben. Bei nicht ermittelter Kategorie entsprechender Hinweis. Keine Änderung der fachlichen oder räumlichen Zuordnungslogik.

## DEV 0.7.0 (23.12.2026) – Bundesweiter lokaler Geocoder

Die Version kennzeichnet den gemeinsamen DEV-Quellstand. Die neue A/S-Adresssuche
ist in der Webanwendung und lokalen Adress-API integriert. Der MCP-Parameter
`geocoder` bietet weiterhin Nominatim und Photon; die MCP-Karte übernimmt die
Funktionalität von v0.6.1 unter einer neuen Ressourcen-URI. Bestehende
Ressourcen-URIs bleiben verfügbar. Siehe [Release-Hinweise](../docs/dev-0.7.0.md).
