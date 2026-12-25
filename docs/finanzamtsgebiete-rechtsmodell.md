# Finanzamtsgebiete 1.2.0 – rechtsbasierte Rekonstruktion (DEV 0.8.0)

## Ziel und Abgrenzung

Generalisierung des bewährten Stadtteilmodells statt weiterer Interpolation,
wo die allgemeine örtliche Zuständigkeit durch benannte Teilräume beschrieben
ist. Die 23 BZSt-Gemeinden bilden die erste bundesweite Arbeitsliste, nicht
eine Garantie, dass GemFA alle Mehrfachzuständigkeiten abschließend enthält.
Ein zusätzliches Suchregister enthält weitere Gemeinden mit mehreren direkten
oder exklusiv-PLZ-gestützten GemFA-Referenzen. Keine rechtliche Schlussfolgerung
aus PLZ-Kandidaten.

Die versionierte Konfiguration umfasst alle 16 Länder, die bisherigen Quellen
SN/NW/BY/HH und den Rostock-Piloten. Noch nicht geprüfte Länder und Städte
sind ausdrücklich offen, nicht als vollständig recherchiert gekennzeichnet.
Die offenen Flächen werden nach ihrer Größe und dem Quellenstatus priorisiert.

## Rostock: Quellen

- BZSt: [Finanzamtsuche](https://bzst.de/DE/Service/Behoerdenwegweiser/Finanzamtsuche/GemFa/finanzamtsuche_node.html).
  Die veröffentlichte Liste wird beim Quellenabruf gegen die konfigurierten
  23 Namen geprüft.
- [GVOBl. M-V 2019 Nr. 9](https://www.dokumentation.landtag-mv.de/parldok/dokument/43977/gesetz_und_verordnungsblatt_9_2019.pdf),
  FAZustVO M-V vom 25.04.2019, S. 161, § 1 Abs. 2, Anlage Nr. 5/6,
  S. 165–167: 15 Ortsteile Ribnitz-Damgarten und 16 Rostock. Ursprungsfassung,
  in Kraft ab 16.05.2019. **Aktueller konsolidierter Rechtsstand am
  GemFA-Stichtag noch nicht bestätigt.** Der Parser verifiziert beide
  vollständigen Anlagenabschnitte; keine globale Stichwortsuche.
- [Amtliche Hauptsatzung Rostock, November 2026](https://rathaus.rostock.de/sixcms/media.php/rostock_01.a.4984.de/datei/2026%2011%2004%20Hauptsatzung.pdf),
  Anlage 1: Gliederung in 31 Ortsteile und Ortsteilnummern. Die Konfiguration
  enthält explizite Namensvarianten (z. B. Brinckmansdorf, Seebad Markgrafenheide)
  statt Fuzzy Matching. Die Quelle wird als PDF mit Textauszug archiviert.
  Der Bericht unterscheidet maschinell lesbare Namensbelege von der visuellen
  Quellenprüfung.
- [Ortsteile – OpenData.HRO via GovData](https://www.govdata.de/suche/daten/ortsteile?ids=aa8bb351-d1e1-4338-aca8-0ca4005adb87):
  GEOJSON, CC0 laut Ressourcenmetadaten, zuletzt geändert 30.06.2026 laut
  Katalog bei Recherche. Der Adapter verlangt die ausgewählte Ressourcen-ID,
  HTTPS, einen zugelassenen Rostocker Host, offene aktive Lizenz der Ressource,
  zwei identische Downloads und unveränderte Metadaten.
- [Finanzamtsgebiete M-V, Datensatzmetadaten](https://www.geoportal.de/info/c6c63237-876c-4880-93ad-dc34b822a4a2),
  [WFS](https://www.geodaten-mv.de/dienste/finanzamt_wfs).
  DL-DE Zero 2.0; Metadaten nennen 01.01.2022 als Hauptfeststellungszeitpunkt.
  Unabhängiger historischer Vergleich, kein Nachweis des aktuellen Rechtsstands.
  Capabilities, XSD, Hits und polygonale GML-Daten werden ohne angenommene
  Layernamen archiviert. Falls Schema, Lizenz oder Identität der zwei
  Dienststellen nicht eindeutig sind, bleibt der WFS-Vergleich offen.
- GemFA, VG25-GemFA, bestehende bundesweite Version 1.1.9 und Hauskoordinaten:
  ausschließlich referenzierte, versionierte Eingaben.

## Algorithmus und Sicherheitsgates

1. SHA256 des bisherigen Releases, seiner Basis 1.1.6 und VG25-GemFA
   prüfen. Original-Layer über Schema, Attribute und Geometrie-BLOBs hashen.
2. Quellen getrennt archivieren; PDF, Textauszug, HTML, HTTP-Header, GeoJSON,
   WFS, Manifest und SHA256SUMS. Fehlversuche sind unter `-failed` sichtbar,
   nicht als gültige Snapshots verwendbar.
3. Ortsteilnamen müssen bijektiv auf alle 31 rechtlich genannten Ortsteile
   abbildbar sein, eindeutige BUFA aus dem archivierten GemFA-Katalog.
   Keine automatisierte Zuordnung anhand einer Namensähnlichkeit,
   PLZ-Mehrheit oder Nachbarschaft.
4. Geometrien nach EPSG:25832 transformieren. Validität, Überlappungsprüfung,
   Clip auf VG25-GemFA-Gemeinde, Vereinigung nach BUFA, explizite Restfläche.
   Numerische Partitionstoleranz 0,1 m². Keine Lücken durch künstliche
   Extrapolation schließen.
5. Lesender, konsistenter PostGIS-Adressabgleich nach den vorhandenen GemFA-
   Regeln, vollständige Matrix und alle Nichtübereinstimmungen archivieren.
   Ein GemFA-Treffer ist Vergleichsevidenz, nicht automatischer Rechtsnachweis.
   WFS-Vergleich, sofern schema- und identitätsgeprüft, getrennt ausweisen.
6. In der nationalen Alternativkarte nur offene Basisflächen durch
   Geometrieschnitt ergänzen. Bereits zugeordnete Flächen unverändert lassen;
   Widersprüche mit bestehenden BUFA bleiben im Vergleichslayer.
7. Keine automatische fachliche Freigabe, auch nicht bei vollständiger
   Übereinstimmung. Hauptlayer und bisherige Inferenzlayer bleiben unverändert.
   Export-Rückleseprüfung, SQLite integrity_check, foreign_key_check,
   unveränderte Eingabedateien, atomare Release-Erstellung.

## Ausgabe in EINER Datei Finanzamtsgebiete-DE.gpkg

| Layer | Bedeutung |
|---|---|
| finanzamtsgebiete / gebietskulisse | bisherige bundesweite Basis, unverändert |
| rechtsmodell_ortsteile | Ortsteilpolygone mit Nummer und BUFA aus historischer Rechtsgrundlage |
| rechtsmodell_kandidaten | zwei vereinigte Amtsgebiete und ggf. echte geometrische Restfläche |
| rechtsmodell_flaechenvergleich | bisher gleiche, offene oder abweichende BUFA-Flächen |
| rechtsmodell_adressprueffaelle | offene oder widersprüchliche Adresspunkte (falls vorhanden) |
| rechtsmodell_wfs_2022 | optionaler historischer WFS-Vergleich |
| gebietskulisse_rechtsmodell_kandidat | landesweit vollständige Alternativkarte relativ zur VG25-Basis; nur offene Flächen hypothetisch ergänzt |

Die bisherigen 99,8264 % Flächenabdeckung werden erst nach fachlicher
Bestätigung neu ausgewiesen. Der hypothetische Flächengewinn ist eine
separate Kennzahl und darf nicht als tatsächliche Zuordnungsverbesserung
veröffentlicht werden. Sonderzuständigkeiten und zeitliche Differenzen bleiben
außerhalb der Freigabe.

JSON-Ausgaben: Länderregister, 23 Städte, zusätzliche GemFA-Prüfkandidaten,
Flächenprioritäten, Adressprüffälle, WFS-Vergleich, Basislayer-Digests,
Qualitätsbericht und Manifest samt Kopien der zentralen Builder/Quellenkonfiguration.

## Betrieb und Fortführung

Ausführung im DEV-Branch mit vorhandener Python-Umgebung (Shapely >= 2,
GDAL/ogr2ogr, curl, pdftotext, psycopg). Beispiel:

```bash
ROOT=/opt/behoerdenfinder-dev
SOURCE="$ROOT/source"
PY="$ROOT/.venv/bin/python"
export PYTHONPATH="$SOURCE/behoerden-finder/src:$SOURCE/behoerden-resolver/src"
TS=$(date -u +%Y%m%dT%H%M%SZ)
"$PY" -u -m behoerden_finder.finanzamt_rechtsmodell \
  --previous "$(cat /root/finanzamtsgebiete-v119.path)" \
  --config "$SOURCE/config/gemfa/finanzamt_rechtsmodell.json" \
  --archive "$ROOT/geodaten/verwaltungsgebiete" \
  --output "$ROOT/geodaten/adressen/finanzaemter/gemfa/bzb/releases/$TS-v1.2.0-rechtsmodell"
```

`--snapshot-id <UTC-Zeitstempel>` benutzt exakt den geprüften archivierten
Rostock-Quellensatz anstelle eines erneuten Downloads; Adressdaten sind
weiterhin der lesend ermittelte Datenbankstand (im Bericht gehasht).
Quellenänderung bedeutet neue Prüfung, nicht automatische Ersetzung.
Die bestehende Aktualisierungsverwaltung wird in diesem Release nicht
umgestellt; der Kandidatenlauf kann wiederholt und später als separater
Prüftimer eingebunden werden. Erst nach Prüfung des aktuellen Rechtsstands,
der Adresskonflikte und des WFS-Vergleichs eine separate Freigaberegel
entwickeln. Weitere Städte zuerst nach Rechtsgrundlage klassifizieren:
Ortsteil, PLZ, Straße/Hausnummer oder Mischform. Nur im ersten Fall direkt
das Ortsteilmodell übernehmen; ansonsten das passende Fachmodell wählen.

## Erste systematische Vorprüfung weiterer Städte

Die [FA-ZVO NRW in der Fassung vom 01.01.2026](https://recht.nrw.de/lrgv/rechtsverordnung/01012026-finanzamtszustaendigkeitsverordnung-fa-zvo/)
enthält für alle 13 NRW-Gemeinden der BZSt-Liste eine erste fachliche
Klassifikation (Fundstellen und Ergebnis in der Konfiguration). Insbesondere:

- Bonn und Münster: Stadtbezirk; Düsseldorf und Essen: Stadtteil.
- Dortmund, Duisburg und Köln: gemischte kommunale Gliederung.
- Bielefeld: historische Stadtgrenze vor der Neugliederung 1972.
- Oberhausen: Teilung anhand des Rhein-Herne-Kanals zusätzlich zur Stadtgliederung.
- Wuppertal: gesetzlich benannte Stadtteile; heutige Geometriesemantik noch abzugleichen.
- Remscheid und Solingen: allgemeiner Amtsbezirk für das gesamte Stadtgebiet;
  Detailregeln des BZSt separat fachlich untersuchen.

Die Berliner Finanzverwaltung [beschreibt eine Straßen-/Hausnummernsuche](https://www.berlin.de/sen/finanzen/steuern/finanzaemter/zustaendigkeit-finden/artikel.1065064.php).
Das ist noch kein Beleg dafür, dass sämtliche Grenzen von Stadtteilgrenzen
abweichen. Karlsruhe und Mannheim sind mit amtlichen Dienststellenseiten
registriert, die geographischen Abgrenzungen bleiben offen. Hannover und
Seevetal stehen auf der BZSt-Arbeitsliste, ihr Rechtsmodell ist noch zu klären.
Die Quellenbefunde dieser Vorprüfung sind versioniert, keine neue Zuordnung.
