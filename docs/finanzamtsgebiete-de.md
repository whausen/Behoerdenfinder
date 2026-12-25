# Finanzamtsgebiete-DE.gpkg 1.0.0 (DEV 0.8.0)

Ein bundesweiter, gemeindebasierter **Kandidat** im bestehenden Behördenfinder.
Die bestehende CLI `behoerden_finder.finanzamt_bund` erhält den Modus
`candidate`. Der bisherige PostGIS-/GeoJSON-Export und die bestehende
Straßen-/Hausnummernlogik in `gemfa_flaechen.py` bleiben unverändert.

## Reproduzierbare Quellen und Methode

- Geometrien: geprüfter VG25-GemFA-Kandidat 1.0.2.
  BKG VG25, Geometriestand 31.12.2025; unveränderte Polygone. Die
  nachgewiesenen Schlüsseltransformationen Hanau und Perl sind im
  Eingabemanifest und Transformationsbericht archiviert. GV-ISys 30.11.2026
  dient als Nachweis, nicht als Ersatz für den GemFA-Zuständigkeitsbestand.
- BZSt GemFA-Export vom 16.12.2026 (SHA256 des XML wird gegen das Manifest
  dieses Exports und des VG25-GemFA-Kandidaten geprüft).
- Amtliche Originalquellen, URLs, Attribution und Prüfsummen verbleiben im
  Quellenmanifest; der Builder kopiert die relevanten Nachweise in sein Manifest.
- Die XML-Gemeinden werden exakt über GemeindeId/GemeindeRef und AGS
  verknüpft. Adressregeln werden zur konservativen PLZ-Konfliktprüfung
  herangezogen. Die PLZ im Katalog sind nicht flächendeckend.
- Kandidat ist eine Gemeinde mit genau einer direkt referenzierten
  Finanzbehörde, keinem beobachteten zusätzlichen PLZ-Kandidaten und
  eindeutiger vierstelliger BUFA-Nummer. Nur diese Flächen werden pro
  BUFA geometrisch vereinigt. Es findet keine Interpolation statt.
- Mehrfachzuordnungen, mögliche PLZ-Konflikte, fehlende Referenzen und
  Sondergebiete bleiben sichtbar und **ohne** gesicherte BUFA-Zuordnung.
  Die zusätzliche 34 VG25-Objekte bleiben erhalten; sie sind nicht pauschal
  als Sondergebiete klassifiziert.
- Alle Schlüssel und Geometrien werden beim Rücklesen geprüft. Die
  zusammengefassten geometrischen Vereinigungen werden unabhängig mit
  GEOS gegen die Mitglieder geprüft. Damit ist die Gebietskulisse
  mengenidentisch zur geprüften VG25-GemFA-Eingabe; keine Behauptung über
  absolute Lückenfreiheit außerhalb der Eingabe. Flächenbilanz in
  EPSG:25832 (planare Fläche, keine amtliche Flächenangabe).

## Datenmodell (BZB-orientierter eigener Kandidat, kein amtliches BZB-Produkt)

| Ebene | Inhalt |
|---|---|
| gebietskulisse | Vollständige Karte: BUFA-Flächen plus offene AGS und übrige VG25-Objekte |
| finanzamtsgebiete | Vereinigung pro eindeutig referenzierter BUFA; kein vollständiger Fachbezirk |
| gemeindezuordnungen | Alle 10.940 AGS samt Originalschlüsseln, Kandidaten und Ursprungsgeometrie |
| ungeklaerte_gebiete | Restfälle ohne veröffentlichte BUFA |
| sondergebiete | GemFA-Sondergebiete |
| weitere_vg25_gebiete | Alle zusätzlichen VG25-Objekte |
| datenstand | Nicht-räumliche Tabelle mit Manifest, Qualität und Disclaimer |

Die Layer sind Sichtweisen auf denselben Bestand. Insbesondere
`gemeindezuordnungen` und `gebietskulisse` nicht gemeinsam als disjunkte
Teilflächen addieren. `gebiet_id` kodiert BUFA, AGS bzw. VG25-Original-AGS.
BUFA, AGS und ARS werden als Text mit führenden Nullen gespeichert.
`finanzflaeche_ok` und `case_competence_verified` bleiben 0. Die
zugewiesene Gemeindefläche ist eine abgeleitete Kandidatenfläche, keine
bestätigte Fachbezirksgrenze. Die bestehende Detailflächenlogik für Berlin
und amtliche Finanzamtsgebiete aus BY/HH werden später mit geprüften
Ständen und Quellen im selben Datenmodell integriert.

## Erzeugung

```bash
ROOT=/opt/behoerdenfinder-dev
SOURCE="$ROOT/source"
export PYTHONPATH="$SOURCE/behoerden-finder/src:$SOURCE/behoerden-resolver/src"
"$ROOT/.venv/bin/python" -u -m behoerden_finder.finanzamt_bund candidate \
  --vg25-release "$ROOT/geodaten/verwaltungsgebiete/vg25-gemfa/releases/20261224T212250Z-v1.0.2-candidate" \
  --gemfa "$ROOT/geodaten/adressen/finanzaemter/gemfa/snapshots/20261216_0631-9f2ddfc4455d/gemfa.xml" \
  --output "$ROOT/geodaten/adressen/finanzaemter/gemfa/bzb/releases/$(date -u +%Y%m%dT%H%M%SZ)-v1.0.0-candidate"
```

Der Builder verlangt einen neuen Ausgabeordner, erstellt vor der
Veröffentlichung einen temporären Kandidaten, prüft Originale und Ergebnis,
und erzeugt SHA256SUMS, Manifest, Qualitätsbericht und Restfallliste.
Kein current-Wechsel, kein PostGIS-Import, kein Dienstwechsel.
Fortführung mit einem neuen, zuvor validierten kompatiblen VG25-GemFA-Release
und dazu passendem GemFA-Export; neue Builder-Versionen explizit prüfen.
