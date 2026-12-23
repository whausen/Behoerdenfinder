# DEV 0.7.0 – Bundesweiter lokaler Geocoder

Stand 23. Dezember 2026. Entwicklungsmeilenstein, keine automatische Freigabe auf `main` oder PROD. Der getestete Funktionsstand ist Commit [0caceb6](https://github.com/whausen/Behoerdenfinder/commit/0caceb6d5d9ea3190eb1f2bc867f41821567fe14). Die Release-Metadaten aktualisieren die Versionsanzeigen; die Adresssuchlogik bleibt unverändert. Python-Paketversionen sind unabhängig.

## Datenbasis und Qualitätsnachweise

| Bestand | Anzahl / Datenstand |
|---|---:|
| Amtliche Landesadressdatensätze | 22.940.729 (16 Länder) |
| OSM-Adresszeilen | 21.697.715 (16 Extraktregionen, einschließlich Überlappungen) |
| Eindeutige OSM-Identitäten | 20.967.447 |
| GN250-Namensobjekte | 172.403 (31.12.2024) |
| GN250-Gemeindeteile | 36.070 |
| Relevante DLM250-Objekte (drei Ebenen) | 67.463 (2025-12) |
| A-Referenzobjekte | 14.293 |
| S-Referenzobjekte (zusätzlich) | 4.368 |
| Amtliche Adresszuordnungen A / S | 7.875.713 / 1.816.928 |
| Eindeutige OSM-Adressidentitäten A / S | 7.503.427 / 1.608.177 |
| A/S-Adresszuordnungen gesamt vor quellenübergreifender Gruppierung | 18.804.245 |
| A/S-Dublettenkandidaten nach auditierter Regel | 6.775.040 |

Die Zahlen sind ein Snapshot der ausgeführten DEV-Qualitätsberichte, keine
garantierte bundesweite Adressvollständigkeit. OSM-Extraktregionen sind keine
administrativen Landeszuordnungen. A/S sind projektspezifische Suchqualitätsklassen.

### Referenzen und Provenienz

- GN250 Shape: SHA-256 `77f97ac0bb0f77661286bfa841400889d40a164e8bdc3bd6ec1335d0f885396a`
- GN250 CSV/Verknüpfungen: SHA-256 `056b27d0bcdff4f176836ee4912126f46ecf25adb114c730f8205da7fc45fc12`
- DLM250 Shape: SHA-256 `7be85756b86102a298805fcf15d5fcd5066b2343c010c2b080e91d22e86ece18`
- VG25-Referenzlauf DEV: 44.
- A-Adressreferenz: `3602bc4a722bbcc4cfc02f4de8f07873c3781bcb5c2644898179d9a3ef7a197f`
- S-Adressreferenz: `e4cc1b6574615b9f739d0eefdfd0596f3022c29e409ff2c4804cbdb97489879c`

Originalbestände bleiben unverändert und separat. Herkunft, Lizenz, Datenstand
und Prüfwerte stehen in Quellmanifesten und Qualitätsberichten. Die Klasse-A-
Referenz nutzt GN250, OSM und VG25; Klasse S GN250, DLM250 und VG25.
Die S-Flächen sind Siedlungsausdehnungen, **keine** amtlichen
Ortsteilgrenzen. Die PLZ-Ergänzung aus OSM ist nicht postalisch-amtlich.

Weitere Dokumentation:

- [Adressquellen aller Länder und OSM](adressen-de.md)
- [GN250-Import](ortsteile-gn250.md), [DLM250-Import](ortsteile-dlm250.md)
- [Ortsteilreferenz A](ortsteile-referenz.md), [Klasse S](ortsteile-dlm250-klasse-s.md)
- [Adressaliase A](ortsteile-adressaliase.md), [A/S-Dublettenanalyse](ortsteile-dubletten-audit.md)
- [Suchintegration mit Prioritäten und Schutzregeln](ortsteile-suchintegration.md)

## Validierung auf DEV

Am 23.12.2026 erfolgreich: 102 automatisierte Adresstests, 17 Ortsnamen-
Regressionstests, der PostGIS-Live-Smoke-Test und fünf HTTP-Aufrufe der
Vorschlags-API. Exemplarische Ergebnisse:

| Eingabe | Ergebnis | Live-Lookup |
|---|---|---:|
| Lorenz-Schneider-Straße 24, Ebersheim | Mainz, Klasse A | 394,7 ms |
| Lorenz-Schneider-Straße 24, Mainz-Ebersheim | Mainz, Klasse A | 265,9 ms |
| Albweg 1, Bernau im Schwarzwald-Unterlehen | Bernau im Schwarzwald, Klasse S | 211,2 ms |
| Holzweg 6, 55270 Jugenheim in Rheinhessen | OSM-Ergänzung | 2,8 ms |
| Holzweg 7, Jugenheim in Rheinhessen | Landesbestand | 2,9 ms |
| Hasestraße 59, Osnabrück | normalisierter amtlicher Ortsname | 5,1 ms |

Alle fünf HTTP-Vorschlagsanfragen waren erfolgreich (0,507–1,390 s).
Es handelt sich um Einzelmessungen, nicht um Lasttests oder eine repräsentative
deutschlandweite Trefferquote.

## DEV-Aktualisierung

Auf bereits vorbereiteten DEV-Systemen ist für die Versionskennzeichnung kein
neuer Geodatenimport nötig. Vom Repository-Wurzelverzeichnis mit aktivierter
passender virtueller Umgebung und konfigurierter Datenbank:

```bash
export PYTHONPATH="$PWD/behoerden-finder/src:$PWD/behoerden-resolver/src:$PYTHONPATH"
python -m unittest discover -s behoerden-finder/tests -p 'test_address*.py'
python -m unittest discover -s behoerden-finder/tests -p 'test_city_alias*.py'
python -u scripts/adressen/smoke_district_search.py
```

Der lokale Geocoder wird wie bisher über die DEV-Webapp ausgewählt; bei
fehlenden oder veralteten Referenzen sind die dokumentierten Import- und
Materialisierungsschritte erforderlich. DEV-Dienste nach erfolgreicher
Prüfung neu starten. MCP meldet ebenfalls 0.7.0, übernimmt die bisherige Karte
unter `ui://behoerdenfinder/v070/karte.html` und unterstützt als Geocoder-
Auswahl weiterhin Nominatim/Photon. Das MCP-Interface wird nicht durch diese
Versionskennzeichnung um den lokalen Geocoder erweitert.

## Nächste Schritte

- Repräsentativer bundesweiter Vergleichstest gegen Nominatim/Photon.
- Latenzoptimierung bei Vorschlägen und Tests unter Last.
- Reine Ortsteil- und Straßenortsteilsuche ohne Hausnummer.
- Wiederholte Datenaktualisierung und Qualitätskontrolle, danach separate
  Entscheidung zur Produktivfreigabe.
