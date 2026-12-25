# Bundesweite Finanzamtsgebiete – kommunale Rechtsgrundlagen (1.1.5)

## Zweck und Geltungsbereich

Ein zusammenhängender, interner Kandidat für allgemeine räumliche Zuständigkeiten,
nicht amtlich publizierte Finanzamtsgrenzen und kein Nachweis der Zuständigkeit in
einem individuellen Steuerfall. Voronoi dient nicht mehr als maßgebliche Grenze
innerhalb der nachstehend belegten Stadtteilmasken. Nur Chemnitz (14511000),
Dresden (14612000) und Leipzig (14713000) werden neu aufgeteilt. Außerhalb dieser
drei VG25-Gemeindegeometrien bleibt 1.1.4 räumlich unverändert. Andere offene
Gemeinden, Sonderzuständigkeiten und frühere GV-ISys-Kandidaten bleiben offen
bzw. als Kandidaten gekennzeichnet.

## Amtliche Grundlagen

* Sachsen: [Finanzamts-Zuständigkeitsverordnung (FVwZuVO)](https://www.recht.sachsen.de/vorschrift/3402-Finanzamts-Zustaendigkeitsverordnung),
  Anlage II, allgemeine Amtsbezirke, Fassung gültig ab 10.07.2025. Die exakten
  Gebietsnamen je Finanzamt stehen in der versionierten JSON-Konfiguration.
  Die Rechtsquelle wird jedes Mal archiviert und der Text der Aufzählungen
  exakt gegen die Konfiguration geprüft. Geänderte Fassung oder Zuordnung
  erfordert eine neue fachliche Prüfung, nicht eine stillschweigende Anpassung.
* Chemnitz: [Stadtteile, Stadt Chemnitz](https://portal-chemnitz.opendata.arcgis.com/datasets/chemnitz::stadtteile),
  [ArcGIS FeatureServer](https://services6.arcgis.com/jiszdsDupTUO3fSM/arcgis/rest/services/Stadtteile_FL_1/FeatureServer/0).
  ID STADTTS, Name STADTTNAME. 39 Stadtteile; Namensnennung Stadt Chemnitz,
  Datenlizenz Deutschland – Namensnennung 2.0 laut Item-Metadaten.
* Dresden: [Stadtbezirke/Ortschaften](https://www.govdata.de/suche/daten/stadtbezirke-ortschaften1d6f5),
  [WFS Dresden](https://kommisdd.dresden.de/net3/public/ogc.ashx?NodeId=190),
  WFS 2.0.0, cls:L139, EPSG:25833, 10 Stadtbezirke + 9 Ortschaften,
  ID id, Name bez, Typ art. Quelle Landeshauptstadt Dresden, Kommunale
  Statistikstelle. Capabilities enthalten keine eindeutige explizite
  Weiterverbreitungslizenz; diese ist vor einer Veröffentlichung zu prüfen.
  Die WFS-Vollantwort kann einen fehlerhaften numberReturned-Wert liefern;
  maßgeblich sind geprüfte Hits vor/nach Abruf und die tatsächlichen Member.
* Leipzig: [Stadtbezirke](https://opendata.leipzig.de/dataset/geodaten-stadtbezirke-leipzig),
  [CKAN-Metadaten](https://opendata.leipzig.de/api/3/action/package_show?id=geodaten-stadtbezirke-leipzig).
  Ressource 81a423d8-1a2b-4f84-b9f1-0d8b9533d5a8, EPSG:25833,
  SBZ/Name, 10 Stadtbezirke; Stadt Leipzig, Amt für Statistik und Wahlen,
  Datenlizenz Deutschland – Namensnennung 2.0.

| Stadt | AGS | BUFA | Anzahl Quellgebiete |
|---|---|---|---:|
| Chemnitz | 14511000 | 3214 Süd / 3215 Mitte | 39 |
| Dresden | 14612000 | 3202 Nord / 3203 Süd | 19 |
| Leipzig | 14713000 | 3231 II / 3232 I | 10 |

Geometrische Grundlage bleibt VG25-GemFA 1.0.2 (VG25 vom 31.12.2025,
GV-ISys 30.11.2026, GemFA 16.12.2026 06:31), SHA256 exakt in der
Konfiguration. Sächsische Hauskoordinaten:
`geodaten/adressen/de.sn/hk_sn_adressen_20261022.txt`, originaler
SHA256 aus dem Chemnitzer Pilot (39.919 Chemnitzer Adressdatensätze).
Abrufdatum, Geometriedatenstände und statistischer Schlüsselstichtag werden
nicht gleichgesetzt. Keine Änderung der Originaldaten.

## Verarbeitung

1. Prüfe Integrität von 1.1.4, VG25-GemFA, GemFA, Hauskoordinaten und
   Konfiguration; prüfe BUFA in GemFA. Kein Download-Austausch der Basis.
2. Archiviere Rechtsdokument und seine HTTP-Header; überprüfe alle
   68 Namen und die sechs BUFA-Zuordnungen. Archiviere Originale,
   Dienst-/Ressourcenmetadaten, Abruf-URLs und SHA256. Kein Fuzzy-Matching
   der Stadtteile, keine stille Typumdeutung. ArcGIS und WFS mit Hits vor/nach.
3. Konvertiere über GDAL nach EPSG:25832. Exakte IDs, Namen und erwartete
   Anzahl, gültige Polygone, keine relevanten Überlappungen.
4. Quantifiziere Abweichung der kommunalen Außengrenze zur VG25-Grenze.
   Summe beider Richtungen maximal 1% der VG25-Stadtfläche (konservativer,
   explizit konfigurierter Plausibilitätsgrenzwert, keine amtliche Toleranz).
   Clip auf VG25 und auf belegten Flächen kartiere die Zuordnungen gemäß
   Rechtsgrundlage. Außerhalb der kommunalen Maske bisherige Zuordnung
   bzw. offen erhalten; keine ungeprüfte Lückenfüllung. Keine Änderungen
   anderer BUFA in den Stadtgrenzen zulassen. Je Wechsel alte und neue BUFA
   und Fläche dokumentieren.
5. Prüfe Original-Hauskoordinaten aller drei Städte gegen GemFA und
   Stadtteilpolygone. Der bestehende GemFA-Matcher wird zunächst unverändert
   benutzt. Nur fehlende Treffer werden mit eindeutig belegten
   Ortsteilzusätzen und konservativer Paritätsprüfung nachgeprüft.
   Keine Umkehr fehlerhafter Hausnummernintervalle, keine automatische
   PLZ-Zuweisung. Der Abgleich ist diagnostisch, keine Änderung des
   produktiven Matchers und kein Überschreiben des GemFA-XML.
   Abweichungen zwischen GemFA und Stadtteilrecht werden gezählt und
   Beispiele mit amtlichen IDs dokumentiert; sie bleiben sichtbar.
   Beispiel Irkutsker Straße 141: GemFA-Regel 2–48 gerade greift nicht;
   Kappel gehört laut Anlage II zum allgemeinen Amtsbezirk Chemnitz-Mitte.
   Die Punktlage wird im Rechenlauf anhand der HK überprüft.
6. Ersetze räumlich nur die sechs betroffenen BUFA innerhalb ihrer
   Stadtgrenzen, überprüfe unveränderte Flächen außerhalb, offene Reste,
   gültige Gesamtpartition (0,1 m² technische Prüftoleranz), fehlende/
   doppelte Schlüssel, GDAL-Rücklesen, Attribute, SQLite-Integrität,
   Fremdschlüssel und erneute Prüfsummen aller Quellen. Die bisherigen
   Statistik-/Adresskennzahlen werden als archivierte Befunde gekennzeichnet.
   Die absoluten Abdeckungszahlen werden neu berechnet. Die
   ursprüngliche absolute VG25-Lückenfreiheit ist damit nicht neu belegt.

## Archiv und Reproduktion

Quellen unter `geodaten/verwaltungsgebiete/de.sn/`:
* `rechtsquellen/fvwzuvo/snapshots/<UTC-ID>/`
* `kommunal/<AGS>/snapshots/<UTC-ID>/`

Die Ordner enthalten vollständige Originalantwort, Header, Manifest und
SHA256SUMS. Bei unterbrochenem Abruf kann ein unvollständiges Archiv
verbleiben; es darf nicht als vollständiger Snapshot wiederverwendet werden.
Bei einem erneuten Lauf eine neue UTC-ID verwenden; die alten Dateien bleiben.
Die Ausgabe besitzt ein eigenes Manifest mit allen Quellpfaden/Prüfsummen,
Builder-, Matching-Code- und Konfigurations-Prüfsummen. Kein `current`-Wechsel.
Der Kandidat wird erst nach Abschluss aller Prüfungen aus einem temporären
Geschwisterverzeichnis in das Release-Verzeichnis verschoben.

Wiederholung mit identischen archivierten kommunalen Quellen und identischer
Rechtsfassung (UTC-ID dem Manifest entnehmen, neues Ausgabeverzeichnis wählen):

    ROOT=/opt/behoerdenfinder-dev
    SOURCE="$ROOT/source"
    export PYTHONPATH="$SOURCE/behoerden-finder/src:$SOURCE/behoerden-resolver/src"
    "$ROOT/.venv/bin/python" -u -m behoerden_finder.finanzamt_bund kommunal build \
      --previous "$(cat /root/finanzamtsgebiete-v114.path)" \
      --config "$SOURCE/config/gemfa/finanzamt_kommunal.json" \
      --addresses "$ROOT/geodaten/adressen/de.sn/hk_sn_adressen_20261022.txt" \
      --archive "$ROOT/geodaten/verwaltungsgebiete/de.sn" \
      --snapshot-id <UTC-ID> \
      --output "$ROOT/geodaten/adressen/finanzaemter/gemfa/bzb/releases/<neue-ID>-v1.1.5-candidate"

Wiederholung garantiert nachgewiesene fachliche Eingaben; kein Versprechen
byte-identischer GeoPackages (Metadaten/Speicherlayout/Zeitstempel).

## Eine GeoPackage-Datei – Ebenen

* `gebietskulisse`: aktuelle bundesweite Karte mit offenen und Sonderflächen.
* `finanzamtsgebiete`: aktuelle zusammengeführte BUFA-Flächen.
* `ungeklaerte_gebiete`: aktuelle offene Teilflächen.
* `kommunale_stadtteile`: kommunale Originalgliederung, reprojiziert.
* `kommunale_finanzamtsgebiete`: aus FVwZuVO und Stadtteilen abgeleitete
  sechs allgemeine Amtsbezirke, an VG25 geclippt.
* `kommunale_zuordnungswechsel`: geänderte BUFA bzw. zuvor offene Flächen,
  alter Status in zuordnungsstatus, neue BUFA in bufa_nr.
* `kommunale_restflaechen`: Grenzabweichungen VG25 ohne kommunale Abdeckung.
* `kommunalabgleich` und `kommunal_adressabgleich`: Tabellen mit Prüfbefunden.
* Frühere Detail-/WFS-/Rechtsquellen-Layer bleiben als historische Evidenz
  erhalten, nicht als Endpartition. Siehe Manifest und qualitaetsbericht.json.
  Bei neu aufgebauten gemischten BUFA bleiben bisherige Adresspunktzähler
  historische Werte, keine Behauptung neuer vollständiger Adressdeckung.

## Lokale Paketprüfungen (25.12.2026)

Die drei städtischen Originalquellen wurden tatsächlich geladen, die
Rechtsfassung und 39 + 19 + 10 Polygone geprüft. Der lokale Test mit dem
übermittelten Chemnitz-Vergleich.gpkg ergibt:
* vorher offen: 37,215085 km²; nach Überlagerung 0,013975 km²;
* 37,201109 km² geschlossen, ohne neue Lücke/Überdeckung im Pilot;
* 1,665499 km² vorher einer anderen BUFA zugeordnet (Wechsel protokolliert).
* VG25 ohne kommunales Polygon: 0,087549 km²; kommunales Polygon außerhalb
  VG25: 0,096322 km². Keine Erweiterung VG25.

Die Bundesdaten 1.1.4 und die vollständige HK-Datei liegen auf dem DEV-Server;
der vollständige Lauf samt Dresden/Leipzig-VG25-Vergleich und HK-Audit wurde
vor Auslieferung nicht ausgeführt. Die Testzahlen sind keine bundesweiten
Release-Ergebnisse. Vor jeder fachlichen Freigabe müssen insbesondere die
Dresdner Nutzungsbedingungen, Zeitpunkt der Quellen, gemeldete Abweichungen
und Sonderzuständigkeiten separat geprüft werden.
