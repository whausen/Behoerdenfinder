# Finanzamtsgebiete-DE 1.1.2 (DEV 0.8.0)

Erweitert das bereits validierte **1.1.1**-Release, kein separates bundesweites Produkt.
Die vorhandene adressbasierte Aufteilung (Straßen-/Hausnummernregeln und Voronoi) bleibt
unverändert erhalten. Auch die 30 aufgrund einer eindeutigen GemFA-Gemeindereferenz
wiederhergestellten Kandidaten bleiben ausdrücklich prüfbedürftig. Kein neuer Adresslauf.

## Reproduzierbare Quellen

| Land | Fachquelle | WFS / Featuretyp | Zuordnung |
|---|---|---|---|
| de.by | Bayerischer Verwaltungsatlas, Steuerverwaltung | https://gdiserv.bayern.de/srv1970/services/verwaltungsatlas_stmfh-wfs — stmfh:SteuerverwaltungFlaeche | Exakter normalisierter Name und GemFA-Landesbezug; Dienststellenschlüssel ist NICHT BUFA. |
| de.hh | FHH Finanzamtbezirke | https://geodienste.hamburg.de/HH_WFS_Finanzamtbezirke — de.hh.up:finanzamtbezirke | Finanzamtsnummer und exakter normalisierter Name. |

Bayern: CC BY 4.0, Datenquellen Bayerische Vermessungsverwaltung und Bayerisches
Staatsministerium der Finanzen und für Heimat (WFS Capabilities). Hamburg:
Datenlizenz Deutschland – Zero – Version 2.0 laut Transparenzportal; alte
WFS-Zugriffsbeschreibungen werden im Original archiviert. Quellenstand: objektbezogen,
kein pauschaler gemeinsamer Rechtsstand. BY enthält auch Landesamt/Finanzschule;
diese anderen Behördentypen zählen nicht als konkurrierende allgemeine Finanzamtsbezirke.
Nicht eindeutig zuordenbare Finanzämter/Außenstellen bleiben als Sperrmaske erhalten.
Es erfolgt keine automatische Zuordnung von Außenstellen anhand eines ähnlich
klingenden Namens oder des Dienststellenschlüssels.

Je Land versionierte Snapshots unter
`geodaten/adressen/finanzaemter/gemfa/bzb/amtliche_quellen/de.<land>/snapshots/<UTC>`.
Gesichert: Capabilities, XSD, GetFeature, Hits vor/nach Abruf, genaue URLs,
Abrufzeit, Quellkonfiguration, tatsächliche Featureanzahl, SHA256. Manche
GetFeature-Header beider Dienste melden numberReturned=0/numberMatched=unknown
trotz vollständiger Daten: zwei hits-Antworten und tatsächliche IDs entscheiden.
CRS explizit in Roh-GML geprüft, Konvertierung mit GDAL nach EPSG:25832,
IDs und Gültigkeit unabhängig geprüft. Kein stilles Ignorieren fehlerhafter Downloads.

GV-ISys: https://www.destatis.de/DE/Themen/Laender-Regionen/Regionales/Gemeindeverzeichnis/
— der bereits archivierte GV-ISys-Stichtag 30.11.2026 und sein anhand GemFA
erzeugter Vergleich werden über die originalen Prüfsummen erneut verifiziert.
Der GemFA-Export vom 16.12.2026 und VG25 31.12.2025 sind dieselben wie im
Basisrelease. Die Statistikkataloge werden nicht als fachrechtliche Grenzen ausgegeben.

## Verfahren

1. Alle Eingaben inklusive altem Release, VG25-GemFA, GV-ISys und GemFA per SHA256
   und Datenstand verifizieren. Basis-GeoPackage/Statistiktabellen abgleichen.
2. Amtliche WFS-Originalgeometrien als Kontrolllayer importieren, getrennt von
   der disjunkten nationalen Gebietskulisse. Nichtamtliche Teilflächen werden
   nicht zwangsweise ersetzt. Gegen vorhandene 1.1.1-BUFA prüfen und Konflikte
   protokollieren (wfs-bestandsvergleich.json).
3. Nur noch offene Teilflächen mit eindeutig identifizierten amtlichen
   Bezirken schneiden. Überlappungen mit anderen/unaufgelösten amtlichen
   Finanzamtsobjekten bleiben ungeklärt; direkte/PLZ-/Adress-/GV-Evidenz wird
   gegen die Kandidaten geprüft. Die Schnittgeometrie ist eine Ableitung aus
   WFS und VG25, nicht die amtliche Originalgrenze.
4. GV-ISys darf nur als **statistischer, prüfbedürftiger Gemeindekandidat**
   ergänzen, wenn die ganze Gemeinde vorher offen war, AGS identisch ist,
   keine direkte oder PLZ-basierte GemFA-Zuordnung vorliegt, eindeutige aktuelle
   BUFA und exakter Name sowie Landesbezug nachgewiesen sind und keine
   widersprechende Adress-/amtliche Evidenz vorliegt. Keine GV-Ergänzung
   bloßer innerstädtischer Voronoi-Restflächen. Keine AGS-Umdeutung oder
   automatische Finanzamtsnachfolge. Keine Unterstellung von Zuständigkeit
   für Sondergebiete außerhalb des GemFA-Katalogs.
5. Alte zugeordnete Flächen unverändert erhalten. Neue Fragmente je BUFA
   dissolve; je Ausgangsfläche Flächenbilanz und Nichtüberdeckung prüfen;
   bundesweit Paarüberschneidungen und Flächenbilanz (0,1 m² numerische
   Toleranz) kontrollieren; exportierte Geometrien und Attribute erneut prüfen.
   Keine neue Lücke relativ zur validierten bisherigen Referenz durch das
   Aufteilen; keine Zusicherung absoluter Lückenfreiheit der Quellgeometrien.
6. Ausgabe atomar als neuer Kandidat. Keine DB-Änderung, kein current-Wechsel,
   keine amtliche/steuerliche Einzelfallfreigabe. Alte Release-Dateien behalten.

## GeoPackage (eine Datei)

- `finanzamtsgebiete`: nach BUFA zusammengefasste Kandidaten, inklusive
  amtlich ergänzter und statistischer Gemeindekandidaten, Methoden im Attribut.
- `gebietskulisse`: aktuelle vollständige Referenzkulisse (inklusive
  nicht zugeordneten Flächen und unveränderten Sondergebieten).
- `ungeklaerte_gebiete`: verbleibende nicht zugeordnete Flächen.
- `amtliche_finanzamtsgebiete`: amtliche WFS-Originalflächen, eventuell
  überlappend; nur Kontrollansicht, enthält auch nicht gemappte Finanzämter.
- `amtlich_ergaenzte_gebiete`: tatsächlich verwendete, geschnittene WFS-Flächen.
- `gv_isys_kandidaten`: tatsächlich ergänzte statistische Kandidaten.
- `quellenabgleich`: je vormals offener Fläche Entscheidung, Evidenz, Flächen.
- `teilgebiete`, `detailpruefung`, `gemeindezuordnungen` und weitere
  bereits vorhandene Layer bleiben zur Nachvollziehbarkeit unverändert.
  `teilgebiete` beschreibt die archivierte Adresspartition 1.1.1, nicht die
  Endpartition 1.1.2.

Die Kontrollansichten überlagern die neue Gebietskulisse absichtlich;
für flächenstatistische Summen ausschließlich gebietskulisse verwenden.
`finanzflaeche_ok` und `case_competence_verified` bleiben 0.
Manifest, Qualitätsbericht, Zuordnungsentscheidungen und Quellenattribute
sind im Release zusätzlich als JSON und mit SHA256 dokumentiert.
Flächenabdeckung wird getrennt mit/ohne GV und ohne wiederhergestellte
Basis ausgewiesen. Eine Verbesserung wird nicht vor dem Lauf behauptet.

## Fortführung

`finanzamt_bund amtlich fetch` archiviert neue Snapshots ohne Aktivierung;
`finanzamt_bund amtlich build` verwendet explizite Snapshotpfade. Die
Quellkonfiguration gehört in Git, die großen Originaldaten und GPKG nach
geodaten. Bei neuen GemFA/Referenzständen zuerst die bestehende
VG25-GemFA- und Adress-Pipeline fortführen, dann ein kompatibles 1.1.1-
Basisrelease erzeugen. Keine automatische Timer-Erweiterung dieser Version.
Weitere amtliche Landesquellen und Änderungen an bestehenden
adressbasierten Teilgebieten werden separat fachlich geprüft, aber in
derselben bundesweiten Datei fortgeführt.
