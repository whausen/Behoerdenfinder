# Finanzamtsgebiete Deutschland – Fortführung 1.1.3 (DEV 0.8.0)

## Ausgangspunkt

Interner Kandidat 1.1.2: 484 BUFA-Flächen, 157 offene Teilflächen,
1502,242 km² offen, 99,528907 % Flächenabdeckung (einschließlich statistischer
Kandidaten und prüfbedürftiger direkter Gemeindezuordnungen). Die Referenz ist
VG25, Geometriestand 31.12.2025; die GemFA-Schlüssel sind zu 100 % abgedeckt,
jedoch ist der fachliche Gebietsstand nicht vollständig harmonisiert.

Bayern: 106 WFS-Objekte, davon 102 allgemeine Amts-/Dienststellenobjekte,
4 fachfremde Objekte, 42 bereits eindeutige Zuordnungen, 60 Identitäten offen.
111 noch offene Teilflächen betreffen Bayern (790,369 km²).
Die bisherigen 4,09 Mio. Adresspunkte aus 1.1.1 bleiben erhalten.

## Quellen und Regeln

* Amtlicher WFS aus dem unveränderten Archiv von 1.1.2, Konfiguration
  `config/gemfa/finanzamt_amtlich.json`, Original-GML und SHA256 im Manifest.
* [Bayern: ZustVSt, § 4](https://www.gesetze-bayern.de/Content/Document/BayZustVSt-4),
  [Anlage 1](https://www.gesetze-bayern.de/Content/Document/BayZustVSt-ANL_1),
  geprüfte Fassung mit Gültigkeit ab 01.12.2026: organisatorische Amtsbezirke.
  Die Nummer in Anlage 1 ist **nicht** die BUFA-Nummer.
* GemFA vom 16.12.2026 und referenzierte Gemeinden; GV-ISys 30.11.2026.
  Die Regeln sind an die SHA256 des geprüften GemFA-XML und der bayerischen
  WFS-GML gebunden. Geänderte Quelle: Abbruch, keine stillen Folgerungen.
* Die datei `finanzamt_harmonisierung.json` dokumentiert je Dienststellenschlüssel
  die exakten IDs, Namen, laufenden Nummern und objektbezogenen Zeitstände,
  erwartete GemFA-Namen/BUFA sowie die Position in Anlage 1.
  Die Regeln sind aus der geprüften Quellenkombination abgeleitet, nicht
  als amtliche BUFA-Crosswalk-Tabelle veröffentlicht.
* 20 Gruppen mit einer allgemeinen BUFA (38 WFS-Objekte, zwei bereits
  zugeordnet). Hauptstelle, Außenstellen und exakt gleiche Geometrien werden
  geprüft; ein gleicher Flächeninhalt allein genügt nicht. Bei Abweichung
  bleibt die alte Identitätsentscheidung erhalten.
* 6 Gruppen mit mehreren weiterhin gültigen territorialen BUFA (18 Objekte):
  Nördlingen, Kempten–Immenstadt, Wolfratshausen–Bad Tölz,
  Memmingen–Mindelheim, Mittelfranken-Ost und Mittelfranken-West.
  Kein WFS-Objekt erhält hier eine einzelne BUFA. Nur ein bereits nach den
  unveränderten GV-ISys-Regeln geeigneter vollständiger Gemeinde-Kandidat
  darf innerhalb der passenden, konfliktfreien WFS-Geometrie ergänzt werden.
  Das Ergebnis bleibt ausdrücklich `gv_isys_municipality_candidate`.
* München und Nürnberg bleiben in dieser Version ohne neue Zuordnung.
  Dort können allgemeine Zuständigkeit, funktionale BUFA und Organisation
  nicht durch Namensvergleich getrennt werden.
* Lohr 9231 ist die allgemeine Zuordnung; 9232 (Grunderwerbsteuer) wird
  nicht als allgemeines Gebietsamt verwendet. Die allgemeine BUFA muss
  einen GemFA-Gemeindebezug in Bayern besitzen.

## Verarbeitung/Freigabe

Der Builder übernimmt denselben Verarbeitungsweg aus 1.1.2 ab der archivierten
1.1.1-Adresspartition und denselben WFS-Snapshots. Vor Veröffentlichung
werden die Geometrien **für jede BUFA aus 1.1.2** auf Verlust kontrolliert;
Summe und Einzelverlust müssen <= 0,1 m² sein. Die offene Fläche darf nicht
wachsen. Abbruch bei Prüfsummenabweichung, Topologieverletzung oder Regression.
Jeder Export wird gegen seine Eingabegeometrie zurückgelesen; die Flächenbilanz
zur validierten VG25-Referenz wird erneut geprüft. Verwendet wird dieselbe
Geometrie-Prüftoleranz von 0,1 m².

Ausgabe: dieselbe bundesweite GeoPackage-Datei `Finanzamtsgebiete-DE.gpkg`,
mit den bisherigen Layern und zusätzlicher Attributtabelle
`dienststellenabgleich`. Die finalen Kartenlayer sind `finanzamtsgebiete`
und `gebietskulisse`; übrige Layer sind Nachweise, nicht additiv zur
Endpartition. `dienststellenabgleich.json`, `vergleich-v112.json`,
Quellenmanifest und Qualitätsbericht dokumentieren die Fortführung.
Die Einzelobjekte der WFS-Quelle können sich in der Kontrollansicht
überlappen. Absolute Lückenfreiheit außerhalb der VG25-Kulisse wird
nicht behauptet; offene (nicht zugeordnete) Flächen sind keine fehlenden
Geometrien.

Die gesamte bundesweite Datei bleibt Kandidat, ohne fachliche Freigabe,
Current-Wechsel, PostGIS-Import oder Dienstneustart. Die bereits bestehenden
Adresszuordnungen werden nicht noch einmal berechnet. Die nächste Iteration
muss insbesondere die urbanen Restflächen anhand der Adressdaten/amtlicher
Teilgebiete prüfen. Neue GV-ISys-/WFS-/GemFA-Snapshots müssen mit den
Mappingregeln abgeglichen werden; eine ungeprüfte Fortschreibung wird
verhindert. Landesrecht ist über URL, Fassung und Eintragsnummer dokumentiert;
die HTML-Rechtsquelle ist nicht Bestandteil des Pakets.

## Ausführung

`bash run-dev.sh` (nach Upload und Entpacken nach /root). Installationsprüfung,
Installation, lokale Regressionstests und ein separater systemd-Job zur
Erzeugung eines neuen Kandidaten. Der Job verwendet ausschließlich die
im Manifest von 1.1.2 referenzierten Bestände.
