# Finanzamtsgebiete DE 1.2.2 – Mehrquellenkonsens Rostock

Weiterentwicklung von 1.2.0. Kein produktiver Import, kein Wechsel von
`current`, keine Freigabe und keine Änderung bestehender Layer. Der zusätzliche
bundesweite Kartenlayer ist ein **Prüfkandidat**, nicht ein amtlicher
Zuständigkeitsdatensatz.

## Grundlage

- Prüfsummenvalidiertes Release 1.2.0 und dessen unveränderte Rechtsquellen.
- CSW-Datensatz c6c63237-876c-4880-93ad-dc34b822a4a2, Dienst
  d9f94378-f0ff-47db-9f9c-edd7e2cb9396, WFS `gz:fa_gebiete`,
  https://www.geodaten-mv.de/dienste/finanzamt_wfs, Datenlizenz Deutschland
  Zero 2.0, historischer Vergleichsstand 2022-01-01. Vollständiger
  archivierter Abruf mit 10 Objekten, Schema und Hits vor/nach Abruf.
- Rostock (AGS 13003000), BUFA 4079 und 4081. Die Dienststellennamen sind
  im Quellenstand eindeutig belegt. Der aktuelle Rechtsstand bleibt offen.

Das Rechtsmodell 2019 mit kommunalen Ortsteilen und der historische WFS sind
zwei unterschiedliche Quellen. Übereinstimmung ist keine aktuelle
Rechtsbestätigung. Die 394 Konflikte der pauschalen PLZ-Regel 18146 werden
nicht überschrieben. Der vorherige Vergleich meldete 272 WFS-Treffer zugunsten
GemFA und 122 zugunsten Rechtsmodell. 7.193 von 7.196 GemFA-offenen Adressen
zeigten Konsens. Diese Werte werden unabhängig erneut berechnet; abweichende
bzw. mehrdeutige Grenztreffer bleiben ausdrücklich offen.

## Hotfix 1.2.2: WFS-Zählwerte und Archivdiagnose

Der historische WFS kann in der eigentlichen FeatureCollection
`numberMatched="unknown"` liefern (OGC 09-025r2, Abschnitt 7.7.4.2).
Das wird nur akzeptiert, wenn beide getrennt archivierten Hits-Abfragen
numerisch die konfigurierte Sollanzahl bestätigen. Weiterhin erforderlich:
`numberReturned` entspricht der Sollanzahl, exakt so viele direkt enthaltene
`wfs:member`, eindeutige `gml:id`, kein Paging und identische ID-Menge im
GeoPackage. Fehlende, mehrdeutige oder widersprüchliche Zählwerte führen
zum Abbruch. Die Nachweise stehen in Manifest und Qualitätsbericht.

Die strenge Prüfsummenpflicht für alle Dateien bleibt bestehen.
Zusatzdateien werden nun namentlich gemeldet. Für den Rostock-Abruf wird die
bereits validierte Archivkopie `20261225T221528Z-manifest-v121` verwendet.
Sie enthält das zusätzlich dokumentierte, erfolgreich überprüfte
`metadaten/SHA256SUMS`; das Originalarchiv bleibt unverändert.

## Geometrische Regel

Für jedes der zwei Ämter: Rechtsmodell ∩ gleichnamiger WFS-Fachbezirk
minus alle konkurrierenden WFS-Bezirke, auch nicht zugeordneten Dienststellen.
Ausschließlich Schnitt mit tatsächlich offenen Basisobjekten mit AGS Rostock.
Enthält eine zusammenhängende Schnittkomponente eine widersprechende
GemFA-Adresse, bleibt diese Komponente offen. Keine Nachbarschaftsextrapolation,
kein Grenzbuffer, keine Änderung bereits zugeordneter Basisflächen.
Bei Lücken oder Überschneidungen oberhalb 0,1 m² in der neuen Partition wird
abgebrochen. Die absolute Lückenfreiheit der originalen VG25 ist nicht belegt.

Das bisherige Ergebnis von 57,217799 km² ist nur ein theoretischer Höchstwert;
Überlappungen, Konfliktvetos und die AGS-Abgrenzung können die tatsächlich
erzeugte Ergänzungsfläche reduzieren. Kein fester Mindestgewinn.

## Ausgabe

Eine GeoPackage-Datei `Finanzamtsgebiete-DE.gpkg`; Original-Layer aus 1.2.0
mit gleichem Inhalt und gleicher gespeicherter Geometrie bleiben erhalten.

- `gebietskulisse_mehrquellen_kandidat`: bundesweite alternative Karte:
  Basisflächen, offene Reste und Mehrquellenkandidaten.
- `mehrquellen_ergaenzungen`: nur neue, doppelt gestützte Teilflächen.
- `mehrquellen_konfliktveto`: ausgeschlossene Teilflächen mit Konflikt-ID.
- `mehrquellen_adressvergleich`: alle archivierten Rostocker Prüffälle,
  separater Dreiquellenvergleich; mehrdeutige und fehlende WFS-Treffer offen.
- `mehrquellen_wfs_mv_2022`: vollständige historische WFS-Referenz.
  Nicht als heutiger flächendeckender Fachbezirk zu verwenden.

Leere Zusatzlayer werden nicht erzeugt und mit Objektanzahl 0 im Bericht
dokumentiert. Der Qualitätsbericht trennt hypothetische Abdeckung strikt von
unveränderter Basisabdeckung. Der Builder validiert verschachtelte
Quellarchive, ursprüngliche Layer-Digests, alle neuen Exportattribute und
Geometrien sowie SQLite-Integrität; Ausgabe atomar in neuem Verzeichnis.

## Reproduzierbarer Start

Aus dem DEV-Repository auf dem Server, mit dem System-Python (GDAL/OGR):
```bash
export PYTHONPATH="/opt/behoerdenfinder-dev/source/behoerden-finder/src"
cd /opt/behoerdenfinder-dev/source
/usr/bin/python3 -m unittest discover -s behoerden-finder/tests -p test_finanzamt_mehrquellen.py -v
/usr/bin/python3 -m behoerden_finder.finanzamt_mehrquellen \
  --previous "$(cat /root/finanzamtsgebiete-v120.path)" \
  --wfs "$(cat /root/finanzamtsgebiete-mv-wfs-v121.path)" \
  --config config/gemfa/finanzamt_mehrquellen.json \
  --output /pfad/zu/neuem/1.2.2-candidate
```

Diese Version verwendet keine Datenbank, keine externen Downloads und keine
neue virtuelle Umgebung. Keine automatische Ableitung in weiteren Städten.
Für Nordkehdingen sind zuerst die historisch unterschiedlichen AGS und der
aktuelle fachliche Zuständigkeitsnachweis zu klären. Der bestehende
bundesweite Prioritätenbericht 1.2.0 bleibt erhalten.
