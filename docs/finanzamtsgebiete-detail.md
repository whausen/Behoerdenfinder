# Finanzamtsgebiete-DE 1.1.1 – bundesweite innerstädtische Differenzierung

## Ergebnis und Grenzen

Eine GeoPackage-Datei in EPSG:25832. Der Layer **gebietskulisse** ist die bundesweite
Karte: nach BUFA aufgelöste Gebiete und nicht auflösbare Rest-, Sonder- und weitere
VG25-Gebiete. **finanzamtsgebiete** enthält nur aufgelöste BUFA-Gebiete (eine Zeile pro
Nummer). **teilgebiete** dokumentiert die je Gemeinde erzeugten Teilflächen; zusätzlich
**ungeklaerte_gebiete**. Gemeinden/Sondergebiete/weitere VG25 bleiben als originale
Referenzlayer erhalten. **gemeindezuordnungen** ist ausdrücklich die unveränderte
Basis 1.0.0, kein zweiter aktueller Zuständigkeitslayer. Nur die Gebietskulisse für
die bundesweite Visualisierung laden. **datenstand** und **detailpruefung** sind
integrierte Attributtabellen. Keine Adresspunkte oder Einzeladressen im Ergebnis.

Die Fachgrenzen sind modellierte allgemeine räumliche Zuständigkeitskandidaten,
keine amtlich bestätigten Grenzen und keine verbindliche Einzelfallauskunft.
Dieser Schritt integriert die adressbasierte Berliner Methode, aber noch keine
separat verfügbaren amtlichen Fachgebietspolygone. Die unterschiedlichen
Quellenstände bleiben in den Metadaten dokumentiert. Die Prüfung zur bisherigen
VG25-Kulisse ist keine Prüfung der absoluten Lückenfreiheit des Staatsgebietes.

## Erzeugung

Abhängigkeiten: bestehende DEV-Venv, Shapely >= 2.1 / GEOS >= 3.12, psycopg, GDAL.
Basis 1.0.0 und VG25-GemFA 1.0.2 mit SHA256SUMS, GemFA-XML und sein Manifest
sowie der abgeschlossene nationale Audit (summary.json mit passender GemFA-Prüfsumme).
Der Audit dient zur Kandidatenauswahl; seine statistischen Resultate werden nicht
als Geometrien oder neue Adresszuordnungen übernommen. Alle Audit-Gemeinden,
alle offenen Gemeindezuordnungen und Gemeinden mit Detail-PLZ aus dem GemFA-Katalog
werden erneut geprüft.

```bash
export GEMFA_DEV_ROOT=/opt/behoerdenfinder-dev
SOURCE="$GEMFA_DEV_ROOT/source"
export PYTHONPATH="$SOURCE/behoerden-finder/src:$SOURCE/behoerden-resolver/src"
export GEMFA_ALIAS_DIR="$SOURCE/config/gemfa/aliases"
export GEMFA_REFERENCE_DIR="$SOURCE/config/gemfa/references"
cd "$SOURCE"
"$GEMFA_DEV_ROOT/.venv/bin/python" -m unittest discover -s behoerden-finder/tests -p test_finanzamt_detail.py -v
"$GEMFA_DEV_ROOT/.venv/bin/python" -m behoerden_finder.finanzamt_bund detail \
  --base-release /pfad/zur/basisversion \
  --vg25-release /pfad/zum/vg25-gemfa-release \
  --gemfa /pfad/zum/gemfa.xml \
  --audit-summary /pfad/zur/summary.json \
  --output /pfad/zum/neuen-release
```

Der Aufbau läuft in einer lesenden REPEATABLE READ-Transaktion, kein UPDATE,
Import oder Neustart. Eindeutige hausnummernbasierte Zuordnungen stammen aus
`gemfa_abgleich.resolve_address`, einschließlich bestehender Normalisierung,
Hausnummernintervalle, Parität, und kommunalem Referenzabgleich. Amtliche
Adresspunkte kommen aus `behoerden.adressen_de`, PLZ aus den Originalattributen
oder ausschließlich aus einer eindeutigen OSM-PLZ-Geometrie. Auswahl räumlich nach
der tatsächlichen VG25-GemFA-Geometrie, in metrischem CRS. Unbekannte oder
widersprüchliche Adressen werden als unzugeordnete Stützpunkte beibehalten.

Voronoi-Zellen nach exakten Koordinaten, Clip auf die Gemeindegrenze, Dissolve
der Zellen je BUFA; anschließend bundesweite Vereinigung. Standard-Minimum
100 eindeutige Koordinaten und 50 % eindeutige Koordinaten, im Unterschied zur
Berliner 85-%-Schwelle für Vollinterpolation: offene Stützpunktzellen bleiben
hier explizit offen. Unterhalb 85 % oder bei fehlenden erwarteten BUFA bleibt die
Ableitung besonders prüfbedürftig. Ein einzelner beobachteter BUFA darf bei
weiteren unbestätigten direkten BUFA keine ganze Gemeinde überschreiben. Bei
zu geringer Adressabdeckung und neuer widersprüchlicher Evidenz bleibt ab
1.1.1 eine bereits eindeutige direkte Gemeindezuordnung als **prüfbedürftiger
Kandidat** erhalten, wenn der Basis-BUFA die einzige direkte GemFA-Referenz
ist. Das betrifft nur Basisflächen mit Status `einzeln_ohne_plz_abweichung`.
Ohne solche Basiszuordnung wird die Gemeinde weiterhin als offen geführt.
Bei hinreichender, widersprüchlicher Adressdeckung bleiben die bisherigen
Regeln zur Teilgebietsableitung bzw. zur nicht bestätigten direkten Referenz
unverändert. Kein scheinbar amtlicher oder adressverifizierter Status.
Ohne Hinweise auf widersprüchliche BUFA bleibt die direkte Basiszuordnung
wie bisher bestehen.
Die Schwelle ist eine methodische Entscheidung, kein amtlicher Qualitätsstandard.
Mit `--min-coverage 0.85` lässt sich ein strengerer Kandidat erzeugen.

Je Gemeinde werden eindeutige Koordinaten, Konflikte, BUFA, Ausfallgründe,
Quellen, Prüfsummen der Adressdaten und Flächenbilanz protokolliert. Alle
erzeugten Geometrien werden auf Validität, Abweichungen zur Eingangsfläche
(0,1 m² je betroffener Gemeinde), seed coverage und Überlappungen geprüft.
Nach Export erneute Schlüssel-, Attribut- und Geometrieprüfung, SQLite-
Integritätsprüfung und Vergleich der Eingangsprüfsummen. Kein Release bei
globalem Fehler. Ein lokaler geometrisch nicht auflösbarer Fall bleibt als offene
Gemeinde erhalten. Quellstand und Datenstände werden im Manifest abgelegt.
Neue Releases werden mit eindeutigen Verzeichnissen erstellt, nicht aktiviert.
Die vorhandene Version wird nicht überschrieben; Originalarchive verbleiben
auf dem Server. Für exakte Wiederholung bleiben die ursprünglichen Adress- und
OSM-PLZ-Snapshots bzw. eine Datenbanksicherung erforderlich; das Manifest allein
ersetzt diese Daten nicht.

Die Rohdaten-Lizenzen und Quellenvermerke stehen im Manifest der jeweiligen
Adressimporte und in der VG25/GemFA-Basis. Eine Veröffentlichung bedarf der
fachlichen und lizenzrechtlichen Prüfung; insbesondere bei OSM-PLZ und den
abgeleiteten Fachbezirksflächen.


## Version 1.1.1: Korrekturen und kontrollierte Wiederverwendung

Die frühere Version 1.1.0 konnte eine eindeutige Basisgemeinde vollständig
als offen ausgeben, sobald auch nur ein Gegenhinweis vorlag und der
Adressabgleich die Mindestqualität nicht erreichte. 1.1.1 kennzeichnet solche
Gemeinden mit `basis_erhalten_adresskonflikt_offen` und dem Geometriestatus
`municipality_assignment_address_conflict`. Die bisherige, aus GemFA und VG25
abgeleitete Gemeindezuordnung wird erhalten; der Gegenhinweis bleibt vollständig
in `detailpruefung` und `basis-erhalten.json`. Es ist ausdrücklich keine
Bestätigung der Einzelfallzuständigkeit und keine Behebung des Adresskonflikts.
Die zusätzliche räumliche Kontrollansicht
`pruefbeduerftige_gemeindegebiete` enthält genau diese Flächen und darf nicht
zur Gebietskulisse addiert werden. Der Qualitätsbericht weist Flächenanteile
mit und ohne diese unbestätigten Basiszuordnungen separat aus. BUFA-
Aggregationen mit solchen Flächen sind ebenfalls markiert.

Der AGS-Abgleich des originalen Audits erfolgt im Builder: GemFA-AGS werden
exakt übernommen; belegte eindeutige Hanau-Schlüsseltransformationen stammen
aus dem validierten VG25-GemFA-Release. Ein im Layer `vg25_weitere_gebiete`
nachgewiesener AGS (z. B. Sachsenwald 01053105) wird nicht als GemFA-Gemeinde
geprüft, seine Geometrie bleibt erhalten. Unbekannte oder nicht eindeutig
transformierbare Schlüssel blockieren den Lauf. Jede Behandlung steht in
`audit-ags-abgleich.json` und im Manifest. Der Originalaudit bleibt unangetastet.

Optionale, gemeinsam anzugebende Parameter `--gv-isys-report` und
`--gv-isys-catalog` liefern einen unabhängig archivierten statistischen
Vergleich. SHA256 des Berichts und des Katalogs, GemFA-XML-Hash und
GV-ISys-Stichtag werden geprüft. Die Attributtabelle `gv_isys_vergleich`
sowie `gv-isys-vergleich.json` enthalten pro AGS den Vergleich einschließlich
abweichender, fehlender und nicht mehr eindeutig im GemFA-Katalog vorhandener
BUFA. Der GV-ISys-Hinweis allein erzeugt keine neue Finanzamtsfläche:
die statistische Zuständigkeit ist kein Nachweis einer innerstädtischen
Fachbezirksabgrenzung. Die sechs PLZ-Konfliktgemeinden und die fehlenden
GemFA-Referenzen werden deshalb nicht pauschal geschlossen.

### Schnelllauf

Ergänze die obige Ausführung um
`--previous-detail-release /pfad/zum/validierten/1.1.0-release`.
Dabei wird die bereits abgeschlossene, archivierte Adressauswertung aus
1.1.0 wiederverwendet, **nicht** der aktuelle Datenbankstand abgefragt. Es
werden der exakte alte Builder, alle alten Release-Prüfsummen, GemFA/VG25-
Basis, der alte und neue (normalisierte) Audit, die Resolver-/Referenz-
Fingerprints und die Qualitätsparameter geprüft. Die Adresspunktkennzahlen,
Quellen, Stichtage und bisherige Voronoi-Teilflächen bleiben erhalten; die
Teilflächen werden erneut gegen die Gemeindegrenzen und den archivierten
Flächenbericht geprüft. Der Builder erstellt anschließend sämtliche
Zuständigkeitslayer neu, einschließlich Geometrie-/Überlappungsprüfung,
Flächenbilanz und GPKG-Rückprüfung. Die Prüfsummen aller Eingaben werden
am Ende erneut geprüft. Bei Abweichungen kein automatischer Fallback:
neuer vollständiger Adresslauf ohne diesen Parameter erforderlich.

Die beiden Verfahren liefern bei identischem Daten- und Methodenstand
dieselbe korrigierte Geometriekulisse (durch synthetischen End-to-End-
Regressionstest belegt). Der Schnelllauf ist keine Aktualitätsprüfung
der Adressquellen. Nach neuen Adressimporten ist ein vollständiger Lauf
erforderlich. Die neue Datei bleibt ein Kandidat, keine automatische Freigabe.
