# Finanzamtsgebiete 1.1.7 – räumliche Inferenz und Kontrollfälle

**DEV 0.8.0, Forschungs-/Prüfkandidat.** 1.1.6 bleibt die unveränderte
bundesweite Flächenbasis. 1.1.7 erzeugt eine eigene GeoPackage-Kopie und
zusätzliche Prüf-Layer. Weder eine neue fachliche Freigabe noch ein Import
in PostGIS noch eine Aktivierung ist Teil des Laufs.

## Fragestellung

Können fehlende oder widersprüchliche GemFA-Adresszuordnungen anhand
räumlich benachbarter, positiv gematchter Adresspunkte plausibilisiert werden?
Ein Score ist ein Stimmenanteil, **keine statistisch kalibrierte
Wahrscheinlichkeit**. Räumliche Nähe begründet keine Zuständigkeit.
Kommunale Bezirke und Rechtsgrundlagen sind unabhängige Vergleichsdaten
für die allgemeine räumliche Amtszuständigkeit; Sonderzuständigkeiten
werden nicht inferiert.

Pilotstädte: Chemnitz, Dresden, Leipzig, Köln und Bochum, mit den bereits
archivierten amtlichen Kommunalgrenzen sowie FVwZuVO und FA-ZVO NRW aus
den Läufen 1.1.5 und 1.1.6. URLs, Fassungen, Quell- und Lizenznachweise
stehen in den Manifesten der Basis. Keine neuen Netzwerkabrufe. Die
Software prüft die Quellarchive und Rechtsfassungen erneut. Der sächsische
Original-HK-Snapshot wird anhand seiner SHA256 verifiziert, NRW wird
lesend aus einer konsistenten PostGIS-Transaktion ausgelesen. Beides wird
mit den archivierten Ergebnissen verglichen und der tatsächlich genutzte
Adressbestand als komprimiertes JSONL archiviert (nicht in GitHub).

## Verfahren

| Modell | Methode |
|---|---|
| M1 | Nächster bekannter Standort, bei Stimmengleichheit Enthaltung |
| M2 | k nächste Standorte mit gleichen Gewichten |
| M3 | k nächste Standorte mit inverser Distanzgewichtung (1/max(1 m,d)) |
| M4 | Gleicher amtlicher Straßenschlüssel, PLZ, Stadtteil, gleiche Hausnummernparität; mindestens zwei verschiedene Standorte beidseits der Hausnummer |
| M5 | Distanzgewichtete Nachbarn ausschließlich innerhalb desselben eindeutigen kommunalen Teilgebiets |
| M6 | M3 und M5 müssen dieselbe BUFA, mindestens 3 Standorte und ≥ 0,95 Stimmenanteil haben; vorhandenes M4 darf nicht widersprechen |

Vorläufige Parameter: 250 m Suchradius, k=5, 20 Hausnummern maximaler
numerischer Abstand für M4, Blockgröße 500 m. Alle Werte versioniert in
`config/gemfa/finanzamt_inferenz.json`. Keine Feinabstimmung am Kontrollset.
Bei gleicher k-ter Distanz werden alle gleich weit entfernten Standorte
einbezogen. Widersprüchliche GemFA-Labels an demselben auf cm gerundeten
Standort werden nicht als Stützen benutzt; mehrfache gleiche Labels
ergeben nur eine Stimme. Die Zielkoordinate und Duplikate desselben
Adressschlüssels werden vom Nachbarschaftsvotum ausgeschlossen.
Die kommunale Rechts-BUFA geht **nicht** in die Vorhersage ein.
Der Stadtteil dient nur als räumlicher Filter. Die GemFA-Trainingslabels
können selbst Fehler enthalten. M6 ist eine konservative Heuristik und
nicht automatisch ein Rechtsnachweis.

## Wissenschaftlicher Vergleich

Drei deterministische Hold-outs (je ein Hash-Fünftel): Koordinaten,
Straßenidentitäten und 500-m-Gitterblöcke. Der Testpunkt und die gesamte
zugehörige Koordinatengruppe fehlen im Trainingsbestand; bei Straßen und
Blöcken fehlt zusätzlich die jeweilige Gruppe. Maximal 1000 unterschiedliche
Testkoordinaten pro Stadt und Szenario. Die Modelle werden an der
kommunal/rechtlich abgeleiteten BUFA ausgewertet. Für jedes Modell separat:
korrekt, falsch, Enthaltung, Abdeckung, Genauigkeit unter beantworteten
Fällen, Score-Bänder sowie einzelne Testergebnisse. Bei fehlender
Referenz oder fehlendem GemFA-Label ist eine klassische Hold-out-Prüfung
nicht möglich. Die Auswahl der bereits gematchten Testpunkte ist nicht
repräsentativ für alle fehlenden Adressen. Kein Nachweis der Übertragbarkeit
auf andere Städte ohne weitere Evaluation.

Die elf Chemnitzer Kontrollfälle stammen aus dem versionsgebundenen
`gemfa-konflikte-de.sn.json`. Alle bekannten Koordinaten sowie die
zugehörigen Straßen-/Basis-Hausnummerngruppen werden in sämtlichen
Modellen vom Training ausgeschlossen (insbesondere Parkstraße 17a–i).
Der Befund unterscheidet historische Reproduktion, geänderten Fall,
mehrdeutigen Treffer, Unterstützung der Rechtszuordnung bzw. GemFA und
Enthaltung. Unterstützung ist keine Bestätigung im rechtlichen Sinn.
Auch Irkutsker Straße und alle anderen fehlenden/widersprüchlichen
Punkte werden ausgewertet, sofern im Eingabebestand vorhanden.

## Offene Polygonflächen (bundesweit)

Für jede zusammenhängende Komponente offener Flächen wird die Länge
gemeinsamer Grenzen zu vorhandenen BUFA-Polygonen ermittelt. Punktkontakte
zählen nicht. Nur bei mindestens 80 % kontaktierter Außen-/Innengrenze
und mindestens 95 % dominanter BUFA wird ein topologischer Hinweis
ausgegeben. Überzählige Kontaktlängen werden nicht akzeptiert. Diese
Prüfung benutzt auch bisher nur als Kandidat klassifizierte Flächen;
keine Zuordnung ohne weiteren Sachnachweis. Die Reihenfolge bzw.
Priorisierung erfolgt aus der Flächengröße im JSON oder in QGIS.

## Ausgaben

- `Finanzamtsgebiete-DE.gpkg`: Kandidatenkopie der Basis mit identischen
  ursprünglichen Tabellen, einschließlich Geometrie-BLOBs und Status. Neue
  Layer `adressinferenz` (Punkte) und `flaecheninferenz` (Teilpolygone)
  werden nur bei vorhandenen Prüfobjekten erzeugt. Attribute: Original,
  Referenz, Vorschlag, Status, Score/Stützpunkte bzw. Grenzkontakt.
- `inferenz-adressfaelle.json`: M1–M6, Nachbar-IDs, Abstände und Gewichte,
  Original- und Rechtsreferenz.
- `chemnitz-kontrollfaelle.json`: alle elf Fälle, auch wenn nicht gefunden.
- `inferenz-validierung.json`: vollständige Vergleichsmetriken, getrennt
  nach Stadt, Validierungsszenario und Modell.
- `inferenz-adressbasis.jsonl.gz`: exakte Eingaben für spätere
  Reproduzierbarkeit. Adressdaten und Nutzungsbedingungen lokal archivieren,
  nicht ins Repository pushen.
- `inferenz-flaechen.json`: bundesweite Topologiehinweise.
- `inferenz-basisvergleich.json`, `inferenz-basislayer.json`,
  `manifest.json`, `qualitaetsbericht.json`, `SHA256SUMS`: Herkunft,
  Vergleich, Prüfsummen, Basisflächen und getrennte Inferenzzahlen.

Bestehende Layer bleiben per Zeilen-/Geometriehash nachweisbar unverändert.
Der ursprüngliche `datenstand` im GPKG bleibt 1.1.6; der neue Forschungsstand
steht im separaten Manifest. Keine Verbesserung der amtlichen oder
publizierten Flächenabdeckung wird aufgrund von Inferenz behauptet.

## Ausführung

Im DEV-Repository mit vorhandenen Abhängigkeiten (Shapely 2.x, GDAL,
PostGIS/Resolver-Konfiguration):

```bash
export PYTHONPATH="$PWD/behoerden-finder/src:$PWD/behoerden-resolver/src"
ROOT=/opt/behoerdenfinder-dev
PY="$ROOT/.venv/bin/python"
BASE="$(cat /root/finanzamtsgebiete-v116.path)"
TS=$(date -u +%Y%m%dT%H%M%SZ)
OUT="$(dirname "$BASE")/$TS-v1.1.7-inference"
"$PY" -m unittest discover -s behoerden-finder/tests -p test_finanzamt_inferenz.py -v
"$PY" -u -m behoerden_finder.finanzamt_inferenz \
  --previous "$BASE" --output "$OUT" \
  --config config/gemfa/finanzamt_inferenz.json \
  --cases config/gemfa/gemfa-konflikte-de.sn.json
(cd "$OUT" && sha256sum -c SHA256SUMS)
```

Der Lauf ist atomar, nutzt keine automatische Aktivierung und bricht bei
veränderten Quellhashes ab. Bei neuem GemFA-Export muss eine neue
fachlich geprüfte Basis erzeugt und der Konfliktkatalog historisch
fortgeführt werden. Die Aktualisierungsverwaltung kann diesen Lauf
anschließend aufrufen; ein produktiver Timer wird hier noch nicht
geändert. Nach wissenschaftlicher Auswertung der Ergebnisse werden
Parameter und neue Städte gegebenenfalls versioniert.
