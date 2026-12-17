# Adressdatenbestand DEV 0.6.1

Interner PostGIS-Bestand, unabhängig von Fachgebieten. Keine öffentliche Adress-API.
Berlin: vorhandene WFS-Datei, 403303 erwartete Objekte. Lizenz dl-de/zero-2-0:
https://daten.berlin.de/datensaetze/adressen-berlin-wfs-634ab8ba

Weitere Länder: Quellenprofil und tatsächliches Dateischema vor Import prüfen.
Sachsen: landesweiter CSV-ZIP https://www.geodaten.sachsen.de/downloadbereich-hauskoordinaten-4172.html
Lizenz https://www.geodaten.sachsen.de/rechtsgrundlagen-und-nutzungsbedingungen-4509.html
Rheinland-Pfalz: https://lvermgeo.rlp.de/geodaten-geoshop/open-data/ – insbesondere PLZ-Verfügbarkeit prüfen.
Übrige Länder: noch keine verifizierten Importprofile.

CLI: python -m behoerden_finder.adressen_de berlin
CLI: python -m behoerden_finder.adressen_de status
CLI: python -m behoerden_finder.adressen_de import --file DATEI --profile PROFIL.json
CSV-Profil benötigt state, source, url, license, attribution, format=csv, crs, fields, x, y,
delimiter und encoding falls abweichend. fields mappt normalisierte Namen auf Quellspalten.
Keine implizite PLZ-Ergänzung. Fehlende AGS/ARS bleiben null. Duplikate oder ungültige Zeilen
führen zum Rollback. Eine vollständige Landesabdeckung wird erst nach unabhängiger Prüfung behauptet.

Unvollständige Straßen-/Hausnummernangaben bleiben NULL und werden gezählt. Original-ID und gültige Punktgeometrie bleiben Pflicht. Die Vollständigkeit der Adressfelder ist keine nachgewiesene GemFA-Zuordnung.
