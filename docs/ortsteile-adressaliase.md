# Separate Ortsteil-Adressreferenzen

Die Ortsteilreferenz der Klasse A ist Voraussetzung (siehe
ortsteile-adressdeckung.md). Ortsteilnamen dienen ausschließlich als
zusätzliche Suchbegriffe. Originaler Ortsname, Straße, PLZ, AGS/ARS
und Koordinaten werden niemals überschrieben.

Beispiel: Ebersheim und Mainz-Ebersheim sind Suchvarianten der
bestehenden Adresse Lorenz-Schneider-Straße 24, 55129 Mainz.
Der Gemeindename für die Kombination stammt aus VG25, der
Ortsteilname aus der GN250–OSM-Referenz. Keine neue postalische
Ortsbezeichnung wird erzeugt.

## Aufbau

```bash
python -u scripts/adressen/build_district_address_aliases.py \
  --expected-A 14293 --output-dir /path/to/new/output --apply
```

Der bereits veröffentlichte Klasse-A-Referenzstand wird aus
ortsteile_ref_current geladen; die GN250/OSM-Rohdaten werden nicht
erneut extrahiert. Die räumliche Adressprüfung wird wiederholt, da
die Adresszuordnungen im vorherigen Audit nur temporär gespeichert
wurden. Anzahl, Klassen, Gemeinde-/Ortsteilstatistik und OSM-
Identitätsprüfung müssen mit dem gespeicherten Bericht übereinstimmen.
Dieser Schritt kann mehrere Stunden dauern.

Transaktionale Veröffentlichung erst nach erfolgreicher Prüfung:
* behoerden.ortsteil_adressref_imports: Quellenstände und Prüfbericht.
* behoerden.ortsteil_suchnamen: kleine, versionierte Suchnamenreferenz
  (Ortsteil und Gemeinde-Ortsteil, getrennt vom Adressnamen).
* behoerden.adressen_de_ortsteil_ref: Quell-Identität, NNID, Status
  und Suchschlüssel je eindeutig zugeordneter Landesadresse.
* behoerden.adressen_osm_ortsteil_ref: analog für OSM. Identische
  Auszugskopien bleiben einzeln referenzierbar, widersprüchliche
  Identitäten werden ausgeschlossen.
* _current-Views sind nur verfügbar, solange alle Quellenstände,
  einschließlich PLZ-unabhängiger Ortsgeometrien/VG25, übereinstimmen.

Separater B-Tree-Suchindex auf Referenz-ID, NNID, rohem Straßenschlüssel,
Hausnummer und Zusatz. Nicht alle Adressobjekte haben bereits
vollständige Roh-Suchfelder (z.B. Hessen); sie bleiben referenziert.
Die Anzahl vollständig vorhandener Roh-Suchfelder wird separat
berichtet. Der nächste Integrationsschritt nutzt die vorhandenen
effektiven Namensreferenzen und die bisherige Adressauflösung.
Diese Tabellen sind keine postalische Adressanreicherung und werden
noch nicht von der laufenden Suche abgefragt.

Ohne --apply wird der Aufbau nur geprüft und zurückgerollt.
Die aktiven Adressbestände sowie Verfahrensdetails bleiben unverändert.
Kein Dienstneustart erforderlich. Bei geänderten Eingangssnapshots
ist eine neue Prüfung erforderlich.

Abgeleitete OSM-Produkte behalten ODbL 1.0; GN250 dl-de/by-2-0
und VG25 CC BY 4.0 mit jeweiligen Quellen- und Attributionsnachweisen.
Das Importmanifest bezieht sich auf den bereits importierten
Ortsteil-Referenzstand.
