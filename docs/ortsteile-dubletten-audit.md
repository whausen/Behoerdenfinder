# Bundesweiter Klasse-A/S-Dubletten- und Eindeutigkeitsaudit

`scripts/adressen/audit_district_duplicates.py` untersucht ausschließlich
aktuelle, validierte Klasse-A-/S-Adressreferenzen. Die Basissuche wird
nicht geändert. Es gibt keinen Apply-Modus; sämtliche temporären Tabellen
werden auch nach Erfolg zurückgerollt.

## Quellen und Zählweisen

Aktuelle A- und S-Referenzen sowie Quellenmetadaten müssen kompatibel sein.
Falls die separaten A-Adressalias-Tabellen noch nicht aktuell sind, wird
die A-Abdeckung aus der aktuellen Referenz im selben Audit temporär
reproduziert und mit dem ursprünglichen A-Bericht verglichen.
Alle S- und A-Adresszuordnungen werden anhand der vorhandenen Audit-
Objektzahlen geprüft. OSM-Auszugskopien werden anhand ihrer globalen
Quell-ID zusammengefasst, sofern die bereits in der Materialisierung
validierten Zuordnungen/Suchschlüssel weiterhin übereinstimmen.
Bei Konflikten zwischen A und S wird abgebrochen, nicht still dedupliziert.

Die Einheiten sind Landesquellzeilen und eindeutige OSM-Identitäten.
Adressdatensätze ohne Straßen-/Ortsbezeichnung oder Hausnummer werden
gezählt, jedoch nicht für exakte Textschlüssel verwendet.

## Drei getrennte Analysen

1. **Gemeindebezogener Schlüssel**: AGS, ARS, gespeicherter Straßen-/
   Ortsbezeichnungsschlüssel, Hausnummer, Zusatz. Zählt Einzelidentitäten,
   1:1-Paare Landesbestand/OSM, Mehrfachtreffer innerhalb einer Quelle
   und Mehrfachtreffer über beide Quellen. Kein kartesisches Paarprodukt.
2. **Konservative 1:1-Dublettenkandidaten**: gleicher GN250-NNID,
   Entfernung maximal 10 m (PostGIS Geography, sphäroidisch),
   gleiche eindeutig aufgelöste PLZ. Quell-PLZ hat Vorrang,
   ansonsten nur eindeutige OSM-PLZ-Fläche (kein Nearest Neighbour).
   Unterschiedliche NNID, zu große Entfernung, fehlende/mehrdeutige PLZ
   oder PLZ-Konflikt bleiben getrennte Prüffälle. Mehrfachgruppen werden
   nicht aufgelöst. Die Regeln sind an die bestehende Vorschlags-
   Dublettenerkennung angelehnt, aber nicht identisch mit ihrem
   Haversine- und Namensvariantenalgorithmus.
3. **Bundesweiter Textschlüssel**: exakter gespeicherter Ortsteil-Suchname,
   Straßen-/Ortsbezeichnungsschlüssel, Nummer, Zusatz. Zählt echte
   Einzelidentitäten, Schlüssel mit einer hypothetischen verbleibenden
   Gruppe nach 1:1-Dublettenkandidaten und Schlüssel mit mehreren
   verbleibenden Identitäten/Gruppen. Gleichnamige Ortsteile in
   verschiedenen Gemeinden bleiben als Mehrdeutigkeit sichtbar.
   Die zwei Aliasvarianten eines NNID werden getrennt als Suchschlüssel
   gezählt, nicht als unterschiedliche Adressen.

Die Ergebnisse sind keine postalisch deduplizierte Gebäudedatenbank
und keine Garantie der Eindeutigkeit im gesamten Live-Geocoder: Die
Analyse nutzt nur A/S-Aliase, keine außerhalb liegenden Adressen,
keine unscharfen oder alternativen Straßenschreibweisen, keine
PLZ-gefilterten Suchschlüssel und keine vollständige Parser-Simulation.
Auch die Kandidaten werden noch nicht wirklich zusammengeführt.

## Bericht

`quality-district-duplicates.json` enthält Referenz- und Quellenidentitäten,
Rohsuchbarkeitszahlen, Schlüsselklassen, Paarstatus bundesweit und nach
Bundesland, Textschlüsselklassen, Anzahl der Schlüssel über mehrere
Gemeinden/NNID und die konservative 10-m-Prüfregel. Die Kategorien
`unique_after_candidate_grouping` und `multiple_remaining` beziehen
sich auf die hypothetische Gruppierung; kein Datensatz wird gelöscht.
