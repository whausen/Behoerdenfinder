# Lokale Adresssuche mit Klasse A und S

Die materialisierten, versionierten und getrennten Ortsteil-/Siedlungsreferenzen
werden als letzte Rückfallstufe der vollständigen Hausnummernsuche verwendet.
Es gibt keine Änderungen an den Quelladressbeständen, kein Nearest-Neighbour-
Verfahren und keine neue postalische oder administrative Grenzbehauptung.
Klasse A verwendet GN250 + OSM; Klasse S GN250 + DLM250 Siedlungsausdehnung.
Beide nutzen die bereits geprüfte VG25-Zuordnung.

## Exakte Suche

Landesbestand, OSM-Adressbestand, OSM-Gemeindealias und addr:place behalten
ihre bisherige Priorität. Nur bei keinem untersuchten Treffer wird der neue
Suchweg aktiviert. A und S werden gemeinsam anhand der materialisierten
Suchnamen und exakten Rohschlüssel (Straße/Ortsbezeichnung, Hausnummer, Zusatz)
abgefragt; keine Tippfehler- oder Straßensuffix-Expansion dieser Rohschlüssel.
Veraltete Referenzen sind über die vorhandenen current-Views ausgeschlossen.
Fehlende Referenztabellen werden nicht neu erzeugt.

Die Originalkoordinaten, Quellidentitäten und der effektive Gemeindename
bleiben maßgebend. Nur bei fehlendem Ortsnamen kann der geprüfte geografische
Gemeindename als explizit nicht postalischer Ersatz ausgegeben werden.
Quell- und abgeleitete Ortsnamen bleiben getrennt. AGS und ARS müssen mit der
Referenz übereinstimmen. Bei bereits auditierten Adressen ohne Quell-AGS
dürfen fehlende Schlüssel aus der eindeutigen VG25-Zuordnung übernommen werden.

OSM-Auszugskopien werden nur bei identischer Quelle und konsistenter
Referenz gruppiert. Für genau einen Landes- und einen OSM-Treffer mit gleichem
Ortsteil-NNID, Klasse, normalisiertem Adressdesignator, Hausnummer, Zusatz,
AGS, ARS und gleicher aufgelöster PLZ gilt ein maximaler sphäroidischer
Abstand von 10 m. Ausschließlich dann bleibt der Landesdatensatz bevorzugt,
der OSM-Datensatz bleibt in duplicate_sources nachvollziehbar.
Weitere Identitäten oder Konflikte werden nicht automatisch zusammengeführt.
Die Gruppierung ist Suchergebnis-Evidenz, kein Gebäudenachweis.

## Vorschläge

Ergänzende Hausnummernvorschläge mit mindestens drei Zeichen Ortspräfix
werden aus den getrennten A/S-Referenzen geladen (maximal zwölf Suchschlüssel
pro Eingabevariante), mit der vollständigen Suche verifiziert und nur bei
eindeutigem Treffer ausgegeben. Der auswählbare Text enthält den Suchalias,
das Label den kanonischen Ort und den Ortsteil bzw. die Siedlungsreferenz.
Vorhandene exakte Vorschläge behalten Vorrang; ein kanonischer Alternativtext
wird nur bei identischer verifizierter Identität untergeordnet. Keine
Ortsteil-only- oder Straßen-only-Suche auf Basis dieser Referenzen.

## Freigabe auf DEV

Vom Repository-Wurzelverzeichnis mit konfigurierter Datenbankverbindung:
```bash
export PYTHONPATH="$PWD/behoerden-finder/src:$PWD/behoerden-resolver/src:$PYTHONPATH"
python -m unittest discover -s behoerden-finder/tests -p 'test_address*.py'
python -u scripts/adressen/smoke_district_search.py
```
Der Live-Test erwartet eine aktuelle A- und S-Materialisierung, prüft
Ebersheim mit und ohne PLZ, einen realen S-Treffer, Vorschläge und bestehende
OSM-/Landesadressen. Bei Fehler nicht automatisch den Dienst neu starten.
Keine erneute Materialisierung oder Migration erforderlich.
