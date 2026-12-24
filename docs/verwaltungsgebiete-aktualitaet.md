# Verwaltungsgebiete: Quellen- und Aktualitätsprüfung 1.0.0 (DEV 0.8.0)

## Ziel und Abgrenzung

Erweiterung der bestehenden Landesarchitektur und Freigabeverwaltung, keine zweite Datenpipeline.
16 Landesverzeichnisse bleiben getrennt. Schleswig-Holstein ist der erste konfigurierte
und intern aktive Bestand. Finanzamtsflächen und fachliche Stichtagsharmonisierung
sind noch nicht Teil dieses Moduls.

Der Prüflauf schreibt ausschließlich in
`geodaten/verwaltungsgebiete/aktualitaetspruefungen/<UTC-Lauf-ID>/`.
Er ändert weder Landes-`current` noch GemFA-`current`, Datenbank, Git-Branch,
Dienste oder Timer. Das Prüfarchiv enthält Quellenkonfiguration, Einzelergebnisse,
HTTP-/WFS-Nachweise, gegebenenfalls geprüfte kleine Originaldateien und SHA256SUMS.
Große Vollabrufe (VG25, WFS) werden temporär verglichen und nicht als neue
Quelldaten-Snapshots abgelegt. Das Archiv ist ein Prüfnachweis, kein Landesrelease.

## Aufruf

Aus `/opt/behoerdenfinder-dev/source`:

```bash
PY=/opt/behoerdenfinder-dev/.venv/bin/python
"$PY" scripts/verwaltungsgebiete/update.py --state de.sh --check-only
"$PY" scripts/verwaltungsgebiete/update.py --all --status
# Optional vollständiger Inhaltsvergleich (310 MB VG25 + WFS):
"$PY" scripts/verwaltungsgebiete/update.py --state de.sh --check-only --deep
```

`--all --check-only` berücksichtigt alle 16 Länder; unkonfigurierte Länder werden
als solche ausgewiesen, nicht als aktuell. Nationale Quellen werden nur einmal pro
Lauf geprüft. Exit 1 bei Prüfungsfehlern; Exit 0 bedeutet kein technischer
Prüffehler, nicht automatische Aktualität oder Freigabe. Teilprüfungen und
offene Fernprüfungen sind ausdrücklich gekennzeichnet. Die Intervallwerte
in der Konfiguration sind Planungsvorgaben, kein bereits aktiver Zeitplan.

## Nachweise / Adapter

| Quelle | Bezugsquelle | Prüfung |
| --- | --- | --- |
| GV-ISys | Destatis Gemeindeverzeichnis, Monatsausgabe GV100AD | Dynamischer Publikationslink; Original-ZIP, Nutzdatenhash, Stichtag aus Dateiname und allen Festlängensätzen |
| Gebietsänderungen | Destatis Namens- und Gebietsänderungen | Aktuellster eindeutig datierter Monatslink bzw. eindeutig beschriftete Jahresausgabe; XLSX-Struktur, Hash, Publikationszeitraum |
| VG25 | BKG aktueller VG25-ZIP-Download | Lokales ZIP und amtliches aktualitaet.txt; standardmäßig HTTP-Metadaten, optional vollständiger neuer ZIP-Hash und eingebetteter Datenstand |
| GemFA | BZSt; vorhandener DEV-GemFA-Updateprozess | Lokales Manifest, XML und ZIP-Hash, Übereinstimmung von ZIP/XML; Fernprüfung nur bei eindeutig gefundenem amtlichen Downloadlink |
| SH | LVermGeo Schleswig-Holstein, amtlicher WFS | Wiederverwendung des vorhandenen WFS-Probe-/Downloadadapters; Vergleich von Objektzahlen, Schema, CRS und Stichprobe, optional vollständige Feature-Hashes nach eindeutiger ID |

Die URL der Landesquelle wird aus dem aktiven Release übernommen. Der
Quellennachweis muss mit dem archivierten ursprünglichen Download übereinstimmen.
Bundesquellen werden gegen den jeweils jüngsten manifestierten lokalen
Originalsnapshot geprüft; bei fehlendem oder fehlerhaftem Original wird
nicht auf einen älteren Bestand zurückgefallen.

## Interpretation

- `inhalt_identisch`: jeweils explizit dokumentierter Vergleichsumfang;
  bei GV100AD sind es die Textnutzdaten, bei GemFA XML, bei VG25 und XLSX der ZIP-/Dateihash.
- `inhalt_geaendert`: neue oder korrigierte Ausgabe, nicht automatisch neuer Gültigkeitsstichtag.
- `http_metadaten_identisch_inhalt_ungeprueft` oder
  `wfs_stichprobe_inhalt_ungeprueft`: kein Nachweis unveränderter Geometrie.
- `wfs_featureinhalt_identisch`: alle Feature-XML-Inhalte einschließlich Geometrie
  per ID verglichen, aber keine neue Topologieprüfung; XML-Serialisierung kann
  Änderungen anzeigen, ohne die Geometrie räumlich zu ändern.
- `lokal_geprueft_remote_offen`: GemFA lokal konsistent, aber aktuelle
  externe Veröffentlichung nicht belegt; keine zweite Updatepipeline.
- `prueffehler`: Prüfung gescheitert. Keine Freigabe.
- `compatibility_status: nicht_geprueft`: Gleichstand oder
  fachliche Kompatibilität der Quellen nicht abgeleitet.

Objektbezogene WFS-Aktualität, statistischer Stichtag, GemFA-Exportzeitpunkt,
Gebietsänderungsdatum und Abrufzeitpunkt bleiben getrennte Informationen.
Die Übereinstimmung von AGS/ARS und Gültigkeitszeiträumen ist eine
nachfolgende fachliche Prüfung. Eine Mehrzahl gleich aussehender Datenstände
beweist keinen gemeinsamen Stichtag.

## Fortführung

Nach dem ersten realen Prüflauf: Quellenadapter bei Bedarf präzisieren,
archivierbaren Download nur bei bestätigter Änderung ergänzen, GV-ISys und
Gebietsänderungen mit den Landesgeometrien und GemFA abgleichen, Kandidaten
mit den bestehenden Verfahren erstellen und validieren. Erst danach
Zeitsteuerung und kontrollierte Freigabe ergänzen. Unbekannte Formate,
abweichende Schlüssel und unkonfigurierte Länder bleiben offene Prüfungen.
Keine neue amtliche Ausgabe und noch kein BZB-Open-Finanzamtsdatensatz.

## Tests

`cd scripts/verwaltungsgebiete && /opt/behoerdenfinder-dev/.venv/bin/python -m unittest -v test_update.py test_release_manager.py`

Die Tests verwenden synthetische Quellen und simulierte Netzantworten; die
tatsächliche Quellenverfügbarkeit und das aktuelle HTML-/WFS-Verhalten
werden im ersten Serverlauf geprüft. Das vorhandene SH-Release bleibt unverändert.
