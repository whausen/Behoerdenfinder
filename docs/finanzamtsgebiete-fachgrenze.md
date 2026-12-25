# Finanzamtsgebiete 1.1.9 – fachgrenzensensitive adaptive räumliche Inferenz

## Motivation und Geltungsbereich

Die Enthaltung von M8 an Stadtteilgrenzen ist nicht immer fachlich begründet.
Zwei Stadtteile können demselben allgemeinen Finanzamt (BUFA) zugeordnet sein.
Version 1.1.9 untersucht dies anhand der fünf Pilotstädte Chemnitz, Dresden,
Leipzig, Köln und Bochum, auf Basis des bundesweiten GeoPackage 1.1.8.
Sie ist kein neues amtliches Gebietsprodukt und ändert keinen Geometrie-,
BUFA-, Adress- oder Freigabestatus der bisherigen Layer.

Ausgangsbefund Chemnitz 1.1.8: 174 M8-Enthaltungen, davon 112 mit
`grenznaehe_unsicher`, 60 mit `nahbereich_widerspruch`, zwei mit zu wenig
Stützpunkten. Die 112 sind eine Untersuchungshypothese, kein vorweggenommenes
Ergebnis. Die elf historisch dokumentierten GemFA-Widersprüche bleiben
separat ausgewiesene Kontrollfälle; die Adressen und ihre Identitäten sind
wie zuvor von sämtlichen Trainingsstützpunkten ausgeschlossen.

## Modelle (keine neue Kalibrierung)

M7 und M8 werden mit exakt der in 1.1.8 gewählten Policy wiederholt:
Radien 50/100/250/500/1000 m, k=5, mindestens drei physische Stützorte,
100 % gewichteter Konsens. M7 berücksichtigt auch Stadtteilkontext sowie
gegebenenfalls Hausnummernklammern; M8 ergänzt die bisherige Stadtteilgrenze.
Eine Enthaltung von M7 wird von keinem neuen Modell überstimmt.

### M10a – Rechtsreferenz als fachliche Prüfschranke

1. Originale kommunale Stadtteilflächen mit identischer BUFA je AGS
   vereinigen (Dissolve). Unbekannte Zuordnungen nicht ergänzen. Die
   resultierenden Fachgebietsgrenzen sind abgeleitete Rechtsreferenz, keine
   amtliche Neuveröffentlichung.
2. Das Ziel muss geometrisch genau einem Fachgebiet angehören.
   Der vorhandene M7-Vorschlag muss dieser BUFA entsprechen.
3. Alle verwendeten Stützorte (global, Stadtteil, gegebenenfalls Straße)
   müssen dieselbe GemFA-BUFA haben und eindeutig zum gleichen Fachgebiet
   gehören. Ein Grenzabstand allein reicht nicht aus.
4. Wenn die tatsächliche Stützweite plus 1 m den Fachgrenzabstand erreicht,
   müssen sämtliche Verbindungssegmente vollständig im Fachgebiet bleiben
   und dürfen keine andere Fachregion berühren. Grenzmehrdeutigkeit,
   fremde Stützorte und Enklaven führen zur Enthaltung.

Die Rechtsreferenz wird aktiv im Modell verwendet. Ihre Übereinstimmung
mit dem Resultat ist **keine unabhängige Klassifikationsgenauigkeit**.
Ein M10a-Vorschlag ist kein neuer Rechtsnachweis.

### M10b – empirischer Grenzabstand ohne Rechtsreferenz

Ausgangspunkt ist ebenfalls M7, also ausschließlich GemFA-Stützlabels
(und kommunaler Stadtteilkontext, jedoch keinerlei juristische BUFA-Labels
oder Rechtsreferenzgeometrie). Pro physischem Stützort genau eine Stimme.

Sei A der nächstgelegene Stützort der vorgeschlagenen BUFA, B ein beliebiger
Stützort einer anderen BUFA, P der Zielpunkt. Der vorzeichenbehaftete
Abstand zur A/B-Mittelsenkrechten ist

    d = (|P-B|² - |P-A|²) / (2 |A-B|)

Das Minimum über beobachtete Konkurrenzorte ist eine konservative
Untergrenze des Abstands zur Grenze der gleich beschrifteten Voronoi-Zellen
(für das verwendete Stützpunktmodell, nicht für die reale Zuständigkeit).
Für nicht beobachtete erlaubte Stützorte jenseits des Suchradius R gilt
zusätzlich die Untergrenze (R - |P-A|)/2. Auch wenn keine Konkurrenz
beobachtet wird, wird der Abstand deshalb **nicht** als unendlich behandelt.
Ist das Minimum dieser Schranken größer als die tatsächliche Stützweite
aller M7-Evidenzen plus 1 m, bleibt der Vorschlag bestehen; andernfalls
Enthaltung. Weder Radius-Shopping nach Nahbereichswiderspruch noch
House-Number-Extrapolation werden erlaubt.

Die empirische Grenze ist keine durchgehend kartierte Linie und keine
Aussage über nicht erfasste Adressorte. Der Abstand beschreibt ausschließlich
das beobachtete Modell und den Mindestabstand unbekannter Stützorte außerhalb
des Suchfensters. Verdeckte oder fehlerhafte GemFA-Labels bleiben möglich.

## Vergleich und Validierung

* Alle drei historischen Validierungskohorten (Block, Koordinate, Straße)
  werden mit den archivierten 1.1.8-IDs, Trainingsumfang und Modellbefunden
  für M7/M8 reproduziert. Die wiederverwendeten Ergebnisse sind ein
  Vergleichstest, kein neuer unbeeinflusster Holdout.
* Ein zusätzlicher, bisher nicht bewerteter 500-m-Blocktyp (Rolle 2 der
  eingefrorenen 1.1.8-Blockaufteilung) wird vollständig aus dem neuen Training
  ausgeschlossen. Frühere Test-/Kalibrierungsidentitäten und die elf
  Sonderfälle sind von der neuen Stichprobe und dem neuen Training
  ausgeschlossen. Es werden höchstens 1000 Testorte je Stadt deterministisch
  gezogen. Diese Blöcke waren zum Teil im historischen Training enthalten,
  sind jedoch für den neuen Lauf gesperrt; es handelt sich nicht um extern
  unabhängige Felddaten. Referenzlabels sind nur für Auswahl und Scoring
  von M10b, niemals für dessen Stimmen oder Grenzabstände.
* Für jeden Ansatz separat: richtig, falsch, Enthaltung, Abdeckung
  und Trefferquote unter beantworteten Punkten. M10a ist nur ein
  Referenzkonsistenzindikator. Für M10b wird ein Gate auf dem neuen Block
  analog zu 1.1.8 gemeldet, ohne nachträgliche Parameterwahl.
* Alle 8930 archivierten Prüffälle werden erneut ausgewertet. Für Stadt und
  Modell werden neue/entfallene/geänderte Vorschläge, Grenzfälle und
  Referenzwidersprüche gezählt. Kontrollen und Irkutsker Straße 141 werden
  separat archiviert. Eine widersprüchliche Zuordnung wird nicht automatisch
  überschrieben, auch wenn M10a mit der Rechtsreferenz übereinstimmt.

## Daten, Nachvollziehbarkeit und Fortschreibung

Die SHA256-geprüfte 1.1.8-Basis, 1.1.7-Adressbasis und zugehörige
1.1.6-Basis, VG25-GemFA-Release, bisherige Programme, Parameter und
stadtbezogene Adresshashes müssen übereinstimmen. Es wird keine neue
Datenbankabfrage oder Quellenaktualisierung vorgenommen. Für einen
neuen Datenstand zunächst den vorgelagerten Build- und Aktualisierungspfad
reproduzieren; alte Prüffälle nicht ohne Prüfung übertragen.

Das Ergebnis wird erst nach Rückleseprüfung der neuen Layer, unveränderten
SHA256-Layerdigests sämtlicher alter Layer und SQLite-Integritätsprüfung
in ein neues Releaseverzeichnis umbenannt. Das Quell-GeoPackage bleibt
unangetastet. Alle Eingaben/Programme, Qualitäts- und Prüfergebnisse stehen
im Manifest bzw. in SHA256SUMS. Kein current-Wechsel, kein PostGIS-Import.

Neue Layer im weiterhin einzigen bundesweiten `Finanzamtsgebiete-DE.gpkg`:

| Layer | Inhalt |
|---|---|
| adressinferenz_fachgrenze | Punkte mit M7/M8/M10a/M10b, Gründen, Rechtsreferenz, Grenzabständen, Stützweite, Test-Gate |
| fachgrenzen_rechtsreferenz | Dissolve nach AGS/BUFA aus kommunalen Stadtteilflächen, ausschließlich diagnostisch |

Alle bisherigen Layer, insbesondere `finanzamtsgebiete`, `gebietskulisse`,
`ungeklaerte_gebiete`, bleiben in Geometrie und Attributen unverändert.
Es wird keine höhere Flächenabdeckung behauptet. Erst nach fachlicher
Auswertung können weitergehende Flächenverfahren getrennt entwickelt werden.

## Aufruf

    export PYTHONPATH="$SOURCE/behoerden-finder/src:$SOURCE/behoerden-resolver/src"
    "$PY" -m behoerden_finder.finanzamt_fachgrenze \
        --previous "$(cat /root/finanzamtsgebiete-v118.path)" \
        --config "$SOURCE/config/gemfa/finanzamt_fachgrenze.json" \
        --output "$OUTPUT"

Regressionstests: `test_finanzamt_inferenz.py`,
`test_finanzamt_adaptiv.py`, `test_finanzamt_fachgrenze.py`.
Die vollständigen Geometrietests benötigen Shapely 2 und die vorhandene
GDAL-Umgebung.
