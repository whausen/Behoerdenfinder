# Changelog

## 0.7.0 — 2026-12-23 (DEV)

### Neu

- Bundesweite lokale Adresssuche auf Basis der amtlichen Landesadressbestände aller 16 Länder.
- Separate OSM-Adressbestände als Rückfalloption, inklusive geografisch geprüfter Ortsnamenaliase und `addr:place`-Referenzen.
- GN250-Namensreferenzen und OSM-Ortsteilpolygone (Qualitätsklasse A).
- DLM250-Siedlungsausdehnungen als ergänzende, separat gespeicherte Klasse-S-Suchreferenzen.
- Exakte Hausnummernsuche sowie verifizierte Vorschläge über A/S-Ortsaliase und zusammengesetzte Gemeindeteilnamen.

### Verbessert

- Normalisierte administrative Ortsnamenzusätze, Relevanzsortierung und konservative quellenübergreifende Dublettenerkennung.
- Schutz vor Mehrdeutigkeiten, PLZ-Konflikten und geografisch widersprüchlichen Zuordnungen; originale Quellkoordinaten und Quellenprovenienz bleiben erhalten.
- Versionierte und snapshotgebundene Referenzen, separate Qualitätsberichte, reproduzierbare Import- und Prüfskripte.
- Web-API, Weboberfläche und MCP-Dienst melden 0.7.0; die MCP-Karte nutzt eine neue Ressourcen-URI unter Beibehaltung älterer Versionen.

### Validierung

Auf DEV: 102 Adresstests und 17 Ortsnamen-Regressionstests erfolgreich; Live-Prüfung der A/S-Suche und fünf Web-API-Vorschlagsabfragen erfolgreich (getesteter Funktionscommit `0caceb6d5d9ea3190eb1f2bc867f41821567fe14`).

### Grenzen

Die neue A/S-Suche ist auf vollständige Hausnummernadressen und entsprechende Vorschläge ausgelegt; keine allgemeine reine Ortsteilsuche. Siedlungsflächen sind keine administrativen Grenzen, geografische Suchaliase keine amtlichen postalischen Ortsnamen. Eine bundesweit repräsentative Messung gegenüber Nominatim und Photon steht aus. Der lokale Geocoder ist in der DEV-Webanwendung verfügbar; MCP akzeptiert weiterhin nur Nominatim/Photon als Geocoder-Auswahl. Keine automatische Produktivfreigabe.

Details, Datenstände, Links zu Quellen- und Qualitätsdokumentationen und Betriebshinweise: [DEV 0.7.0](docs/dev-0.7.0.md).
