# Finanzamtsgebiete Deutschland – adaptive räumliche Inferenz 1.1.8
## Zweck und Geltungsbereich

Fortführung des kontrollierten Experiments 1.1.7 für Chemnitz, Dresden, Leipzig, Köln
und Bochum. Der bundesweite Datenbestand bleibt unverändert. Die Ausgabe ist ein
GeoPackage mit allen bisherigen Ebenen und einem zusätzlichen Punktlayer
`adressinferenz_adaptiv`. Weder amtliche Zuständigkeiten noch Freigaben werden
aus statistischen Vorschlägen abgeleitet. Unbekannte oder widersprüchliche Fälle
dürfen offen bleiben. Insbesondere findet kein PostGIS-Import oder current-Wechsel statt.

## Quellen und Reproduzierbarkeit

Die Eingabe ist das vollständige geprüfte Release `1.1.7-inference` mit dessen
`inferenz-adressbasis.jsonl.gz` (archivierte tatsächliche GemFA-/HK-Auswertung,
nicht ein neu aufgelöster Adressbestand), `inferenz-validierung.json`,
`inferenz-adressfaelle.json`, `chemnitz-kontrollfaelle.json` und
`inferenz-flaechen.json`. Die dort dokumentierte Herkunft (kommunale
Gebietsgliederungen, Rechtsverordnungen, Hauskoordinaten, GemFA, Straßenkatalog
Köln, NRW-Import) gilt unverändert. Der Stichtag der VG25-Geometrien und der
GemFA-Export dürfen nicht gleichgesetzt werden.

SHA256-Prüfung aller Dateien der Releases 1.1.7, 1.1.6 und VG25-GemFA,
Vergleich der exakten bisherigen Layerinhalte (einschließlich Geometrie-BLOBs,
Attribute, Metadaten und Tabellenstrukturen), Stadt-Hashes der archivierten
Adresszeilen, Code-/Konfigurationshashes und erneute Prüfsummen am Ende.
Die Eingabereleases müssen aufbewahrt werden; die große Adressdatei wird nicht
nochmals kopiert. Ein zukünftiger GemFA-Export benötigt einen neuen dokumentierten
Adressabgleich nach 1.1.6/1.1.7 und eine neue Kalibrierung, nicht das Fortführen
der historischen Punktlabels.

## Verfahren

| Kennung | Modell |
|---|---|
| M6 | Bisheriges Hybridmodell, fester Radius; erneut auf gleichen Trainings-/Testdaten gerechnet |
| M7 | Adaptiver gewichteter kNN-Konsens im gesamten Nahbereich und im gleichen Stadtteil |
| M8 | M7 mit zusätzlicher Sicherung an der kommunalen Stadtteilgrenze |
| M9 | Eigenständige Diagnose: gleicher Straßenschlüssel, PLZ, Stadtteil, Parität, beidseitige Hausnummernklammer |

M7 beginnt mit 50 m, dann 100, 250, 500 und höchstens 1000 m. Größere
Radien werden nur versucht, wenn zu wenige unabhängige Stützpunkte vorhanden
sind. Widerspruch/Tie, ungenügende Stimmenkonzentration oder eine widersprechende
Straßenklammer führen zur Enthaltung ohne weitere Radiussuche. Maximalradius, k,
Mindeststützpunkte und Mindestscore sind in `config/gemfa/finanzamt_adaptiv.json`
parametrisiert. Gewicht 1/max(1 m, Distanz), gleiche Koordinaten zählen einmal;
Gleichstände am k-ten Abstand werden vollständig berücksichtigt. Identische
Adressen, Koordinaten und gleiche Hausnummerngrundgruppen (auch 17a/17b)
dürfen sich nicht gegenseitig bestätigen. GemFA-Label ist die Stimme;
kommunale Referenz-BUFA ist niemals eine Modellstimme.

M8 nutzt den Abstand der Zieladresse zum tatsächlichen Polygonrand des zuvor
validierten Stadtteils, nicht zu einem schon abgeleiteten Finanzamtspolygon.
Bei unbekanntem Stadtteil/fehlender geometrischer Übereinstimmung enthält
M8 sich. Wenn die ausgewählten globalen Stützpunkte den Grenzabstand erreichen,
sind nur einstimmige Stimmen und ausschließlich eindeutig zum selben Stadtteil
gehörende Stützpunkte zulässig; sonst Enthaltung. Das ist ein konservativer
Sicherungsheurismus, kein Nachweis der tatsächlichen Fachbezirksgrenze.
M9 fordert eine beidseitige Klammer (höchstens 20 Hausnummern Abstand je Seite,
gleiche Parität), keine Extrapolation; er überschreibt M8 nicht.

## Kalibrierung und Prüfung

- Deterministische 500-m-Blöcke: 3/5 Training, 1/5 Kalibrierung, 1/5 Test
  aufgrund eines gesalzenen stabilen Hashs, keine zufällige Laufzeitentscheidung.
  Anteile sind Sollwerte, nicht garantiert exakte Anzahlen. Alle Gruppen des
  Kalibrierungs- und Testbestands werden vor der Stichprobe vom Training
  ausgeschlossen; Überschneidungen der Gruppen von Kalibrierung und Test
  werden nicht bewertet. Die elf Chemnitzer Kontrollfälle einschließlich
  gleicher Grundhausnummern sind vom Training und Stichproben ausgeschlossen.
  Alte 1.1.7-Testidentitäten werden aus den neuen Stichproben entfernt.
- Jede Stadt erhält bis zu 1000 eindeutige Koordinaten je Prüfmenge, nur mit
  GemFA- und kommunalem Referenzlabel, ohne mehrdeutige Referenz am Standort.
  Daher keine repräsentative Stichprobe aller unaufgelösten Adressen.
- 54 Kombinationen (3 Maximalradien × 3 k × 2 Mindeststützen × 3 Scores).
  M8-Kalibrierung: mindestens 1000 beantwortete Fälle, Trefferquote unter
  Antworten >= 99,5 %, je Stadt >= 100 beantwortete und >= 98 % Trefferquote.
  Von zulässigen Varianten höchste Anzahl beantworteter Fälle, dann weniger
  Fehler, kleinerer Radius, strengerer Score, mehr Mindeststützen, kleineres k.
  Ohne zulässige Policy keine neuen M7/M8/M9-Vorschläge.
- Die einmal gewählte globale Policy bleibt für den unabhängigen Blocktest
  eingefroren. Ergänzend Koordinaten- und Straßen-Holdout mit zusätzlicher
  Gruppensperre. Diese drei Prüfszenarien überlappen und dürfen nicht addiert
  werden. Der Blocktest wiederholt dieselben Mindestanforderungen als
  getrenntes Test-Gate; Scheitern wird berichtet und führt niemals zu neuem
  Tuning anhand des Tests. Auch ein bestandenes Gate ist keine fachliche
  Freigabe. Quoten sind empirische deskriptive Werte, keine garantierten
  Wahrscheinlichkeiten; räumliche Autokorrelation und Referenzfehler bleiben.
- M6 wird auf demselben Training und denselben Testkoordinaten berechnet;
  historische M6-Ausgabe bleibt als anderer Vergleich in den realen Prüffällen.
  Die geänderte Hausnummernsperre und Grenzprüfung sind Teil des neuen Modells.
  Die Referenz-informierte Sensitivität (Entfernung aller bekannten
  GemFA/Referenz-Widerspruchsgruppen aus dem Training) verwendet die Referenz
  bewusst zur Auswahl der Stützpunkte und ist daher ausdrücklich **keine**
  unabhängige Validierung und kein Bestandteil der Policywahl.
- Die elf Konflikte und Irkutsker Straße 141 werden getrennt dokumentiert.
  Übereinstimmung mit einer Rechtsreferenz stützt deren Plausibilität; sie
  bestätigt keine Rechtslage. Enthaltung widerlegt eine Rechtszuordnung nicht.

## Flächen

Keine neuen Flächenzuordnungen. Alle ursprünglichen Layer und 1.1.7-Hinweise
bleiben exakt erhalten. Die bestehenden topologischen Flächenhinweise werden
nach AGS/Name und Fläche aggregiert und als Prioritätenliste ausgegeben.
Eine Zusammenführung mit räumlicher Evidenz auf Ebene der Flächen,
weitere Städte und erneute fachliche Amtlichkeitsprüfung bleiben Folgearbeiten.

## Bedienung

Aus dem Repository mit der DEV-Pythonumgebung (Shapely >= 2 und ogr2ogr):

    python -m behoerden_finder.finanzamt_adaptiv --previous /path/to/1.1.7-inference \
      --output /path/to/new-1.1.8-inference --config config/gemfa/finanzamt_adaptiv.json

Ausgabe in ein noch nicht existierendes Verzeichnis; Veröffentlichung erst
nach erfolgreicher Prüfsummen- und GeoPackage-Prüfung. Bei Fehler bleibt
das alte Release unangetastet.

Wesentliche Ergebnisdateien:

- `Finanzamtsgebiete-DE.gpkg`: die eine bundesweite Datei, mit neuem
  Punktlayer; für die unveränderte Karte weiterhin `gebietskulisse`.
- `adaptive-kalibrierung.json`: alle Kombinationen, gewählte Policy und
  Kalibrierungs-IDs; `adaptive-validierung.json`: Testfälle und M6–M9-Vergleich.
- `adaptive-adressfaelle.json`: Evidenz und Gründe pro Fall,
  `adaptive-adressvergleich.json`: Vergleich nach Stadt und Kategorie.
- `chemnitz-kontrollfaelle-adaptiv.json`, `irkutsker-141.json`.
- `adaptive-flaechenprioritaeten.json`, `adaptive-basislayer.json`,
  `manifest.json`, `qualitaetsbericht.json`, `SHA256SUMS`.

Die Eingabearchive sowie die personenbezogenen bzw. adressbezogenen
Prüfprotokolle verbleiben auf dem DEV-Server; lediglich Code, Konfiguration
und Dokumentation gehören in Git.
