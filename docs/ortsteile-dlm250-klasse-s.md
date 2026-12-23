# Klasse S – separate DLM250-Siedlungsreferenz

S ist eine **projektinterne Qualitätsklasse** für überprüfte DLM250-Ortslagen
bzw. Siedlungsflächen. Sie ist keine amtliche BKG-Klassifikation, keine
administrative Ortsteilgrenze und kein postalischer Ortsname.
Klasse A (GN250/OSM) und die bestehenden Landes- und OSM-Adressdaten bleiben
unverändert. Der Geocoder verwendet S noch nicht.

## Reproduzierbare Materialisierung

`scripts/adressen/build_dlm250_settlement_reference.py` reproduziert in
einer Repeatable-Read-Transaktion die Vorprüfung und Adresspunktdeckung.
Es verlangt einen abgeschlossenen Abdeckungsbericht plus die ursprünglichen
Import-/Matching-/Referenzaudits. Alle Quellversionen, Input-Dateiprüfsummen,
Adresszahlen, Klassen, Bundesland- und NNID-Summen sowie OSM-Identitätszahlen
müssen exakt übereinstimmen. Es verwendet nur bereits validierte
temporäre Zuordnungen; Klasse-A-Flächentreffer und mehrdeutige Zuordnungen
werden nicht materialisiert. Die Namen der Gemeinde stammen aus VG25;
GN250-Namen bleiben unverändert. Suchnamen sind nur zusätzliche Schlüssel.

Ohne `--apply` werden sämtliche Staging-Tabellen zurückgerollt.
Mit `--apply` werden alle neuen Tabellen, Zeilen und Indizes transaktional
veröffentlicht. Eine vorhandene Referenz-ID (SHA-256 des Abdeckungsberichts)
wird niemals überschrieben. Bei einer Abweichung wird zurückgerollt.

## Separate Tabellen

| Tabelle (Schema behoerden) | Inhalt |
|---|---|
| siedlungsref_imports | Version, Herkunft, Quellenprüfsummen, Qualitätsbericht, Elternreferenz A |
| siedlungsref | NNID, GN250-Name, AGS/ARS, DLM250-Objekt-ID und Layer, S-Geometrie |
| siedlungsref_suchnamen | Ortsteilname und ggf. Gemeinde-Ortsteilname |
| adressen_de_siedlungsref | Landesquell-ID und S-Zuordnung |
| adressen_osm_siedlungsref | OSM-Quellregion, Quell-ID und S-Zuordnung |

Aus allen vier Datentabellen gibt es separate `_current`-Views. Diese
liefern nur die jüngste kompatible S-Version, wenn die aktuelle Klasse A
und alle Landes-/OSM-Quellversionen noch passen. Historische DLM-/GN-Snapshots
werden über Fremdschlüssel referenziert; ein neuer Archivimport allein
aktiviert keinen neuen S-Snapshot. Die Ausgabe des aktiven Geocoders bleibt
unverändert.

OSM-Auszugskopien werden separat gespeichert, aber bei der fachlichen
Zählung nur als eine OSM-Identität berücksichtigt, sofern alle Kopien
übereinstimmen. Eine fehlende Straßen-/Ortsbezeichnung oder Hausnummer
schließt den Rohsuchschlüssel aus, nicht die räumliche Zuordnung.
Die gemeinsame Dublettenprüfung und textuelle Eindeutigkeitsanalyse
sind nächste Schritte, keine Eigenschaften dieser Materialisierung.

## Erwartete Zahlen beim DEV-Snapshot 23.12.2026

- 4.368 S-Flächen (zusätzlich zu 14.293 A-Flächen).
- 1.816.928 Landesquellzeilen, davon 1.796.813 mit Rohsuchschlüssel.
- 1.608.177 OSM-Identitäten in 1.619.208 Auszugszeilen, davon 1.593.143
  Identitäten mit Rohsuchschlüssel.
- Separater Bericht: quality-dlm250-settlement-reference.json.

Keine der Zahlen ist eine quellenübergreifend deduplizierte Anzahl
postalischer Adressen. Keine Integration in Vorschlags- oder Adresssuche
und keine Auswirkung auf Zuständigkeitsberechnungen.
