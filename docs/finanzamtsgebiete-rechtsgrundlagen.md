# Finanzamtsgebiete Deutschland 1.1.4 (DEV 0.8.0)

Stand der fachlichen Prüfung: 25.12.2026. Fortführung der bestehenden nationalen
Datei, kein neuer Parallelbestand. Ausgangspunkt ist der geprüfte Kandidat
1.1.3, dessen vollständige SHA256-Liste in der versionierten Konfiguration
`config/gemfa/finanzamt_rechtsgrundlagen.json` verankert ist.

## Befund und Ziel

1.1.3 enthält 484 BUFA-Gebiete; 119 offene Teilflächen von 788,813 km².
Die Kennzahl für die Zuordnung zur VG25-Referenz beträgt 99,728363 %,
einschließlich statistischer und anderer noch prüfbedürftiger Kandidaten.
Bei erfolgreicher Prüfung aller 22 Fälle sind 420,704 km² ergänzbar.
Erwartung: 97 offene Teilflächen, 368,109 km² und 99,845981 % Zuordnungsfläche.
Das sind Sollwerte, keine vorweggenommene Freigabe. Sondergebiete und weitere
VG25-Objekte sind weiterhin in der Gesamtbilanz enthalten, nicht als
Finanzamtsfläche ausgegeben.

### Quellen und Regeln

| Quelle | Historischer/aktueller Bezug | BUFA | Erwartete AGS |
|---|---|---|---:|
| [LStN, Fusion Braunschweig-Altewiekring/Helmstedt](https://lstn.niedersachsen.de/startseite/steuer/finanzamter/braunschweig_helmstedt/fusion-der-finanzamter-braunschweig-altewiekring-und-helmstedt-216995.html), 01.11.2022 | GV-ISys 2328 Helmstedt; GemFA 2313 Braunschweig-Helmstedt | 2313 | 5 |
| [LStN, Fusion Hameln/Holzminden](https://lstn.niedersachsen.de/startseite/steuer/finanzamter/hameln_holzminden/fusion-der-finanzamter-hameln-und-holzminden-222441.html), 01.04.2023 | GV-ISys 2331 Holzminden; GemFA 2322 Hameln-Holzminden | 2322 | 6 |
| [Nds. GVBl. 2026 Nr. 19](https://www.verkuendung-niedersachsen.de/api/ndsgvbl/2026/19/0/nds-gvbl-2026-19.pdf), Art. 1 und 3, wirksam 01.11.2026 | 03359004/18/30/35/40 → 03359041 Nordkehdingen; BUFA nur bei bestätigtem Original-GV100AD-Satz 60 | 2343 falls belegt | 5 |
| [Finanzamt Ratzeburg, Amtsbezirk](https://www.schleswig-holstein.de/DE/landesregierung/ministerien-behoerden/FinanzaemterSH/FA_Ratzeburg/Ueber_FA_Ratzeburg/ueber_ratzeburg) | Herzogtum Lauenburg; direkte GemFA-Referenz/GV, PLZ-Widerspruch | 2127 | 2 |
| [Finanzamt Stormarn, Amtsbezirk](https://www.schleswig-holstein.de/DE/landesregierung/ministerien-behoerden/FinanzaemterSH/FA_Stormarn/Ueber_FA_Stormarn/ueber_stormarn) | Kreis Stormarn; direkte GemFA-Referenz/GV, PLZ-Widerspruch | 2130 | 3 |
| [NRW FA-ZVO § 2, Düsseldorf Nr. 14](https://recht.nrw.de/system/files/pdf/state-law-and-regulations/2025/10/13/bfcfd2/2026-01-01-fa-zvo-finanzamtszustaendigkeitsverordn.pdf), Fassung 01.01.2026 | Stadt Hilden; direkte GemFA-Referenz/GV, Adress-/PLZ-Widerspruch | 5135 | 1 |

Die niedersächsischen Gebiets-/Dienststellennachfolgen sind **statistische
Kandidaten mit amtlichem Nachfolgenachweis**, keine amtlich bereitgestellten
Finanzamtsbezirksgeometrien. Die alten AGS bleiben im GeoPackage erhalten
(GemFA-Kompatibilität). Nordkehdingen wird als vollständige Gruppe geprüft:
aktueller GV-Schlüssel, Name, Stichtag, BUFA und Abwesenheit sämtlicher
Vorgängerschlüssel im GV100AD-Original. Die fünf historischen Geometrien
werden nicht mit einer behaupteten aktuellen Gemeindefläche verwechselt.

Die sechs territorialen Fälle werden ausschließlich für die allgemeine
räumliche Zuordnung mit gesonderter Kennzeichnung ergänzt. Adressbefunde
bleiben unverändert: insbesondere 9 Adresspositionen in Escheburg mit
Hamburg-Ost und 136 von 137 eindeutigen Positionen in Hilden mit anderen
BUFA. Diese sind keine bestätigten Einzelfallzuständigkeiten; die Ursache
der Abweichung ist weiter zu prüfen (PLZ-/Straßennamenszuordnung u.a.).

## Erzeugung und Fortführung

Der Builder übernimmt unveränderte Originale und Eingabearchive aus dem
Manifest. Die amtlichen Publikationen werden beim Lauf abgerufen, als
Original-PDF/HTML samt HTTP-Headern archiviert und mit SHA256 versehen.
Textprüfungen suchen die jeweils zuvor geprüfte Fundstelle; geänderte,
fehlende oder nicht eindeutig erreichbare Nachweise blockieren die
betroffenen Regeln. Ein erneuter Abruf ist nicht nötig, wenn ein bereits
erzeugtes Nachweisarchiv als `--evidence-dir` verwendet wird.

Jeder Regelkandidat muss eine vollständig offene, geometrisch identische
VG25-GemFA-Gemeinde sein, mit exaktem AGS, Name, GPKG-ID, Fläche (0,1 m²),
GemFA-Referenzen, GV-ISys-Vergleich, Adressfingerprint und beobachteten BUFA.
Historische Dienststellen dürfen keine aktuellen direkten Gemeindereferenzen
mehr haben; historische Fälle dürfen keine widersprechenden Adressevidenzen
haben. Die sechs öffentlichen Amtsbezirke sind gesondert geprüft,
die dokumentierten Konflikte werden nicht als gelöst ausgegeben.
Keine automatische Fortschreibung nach veränderten Eingangsdaten:
Festgelegte Quellenfingerprints erzwingen dann einen neuen fachlichen Review.

Der Builder erzeugt atomar einen neuen Kandidaten, ohne den Vorgänger zu
verändern. Er prüft alte und neue Partition, Flächenbilanz, 484 vorhandene
BUFA-Flächen ohne Flächenverlust, Geometrie und Schlüssel nach Rücklesen,
SQLite-Integrität und erneute Eingabeprüfsummen. Kein current-Wechsel, kein
PostGIS-Import, keine Dienste-/Timeränderung. Die Dateizuständigkeiten sind
keine Aussage zu Sonderzuständigkeiten für bestimmte Steuerarten.

### Ergebnis

Eine nationale `Finanzamtsgebiete-DE.gpkg`, bestehende Layer bleiben im
selben GeoPackage. Aktuelle Karte: `gebietskulisse` bzw. `finanzamtsgebiete`.
`ungeklaerte_gebiete` enthält ausschließlich danach noch offene Flächen.
Neue Layer:
- `rechtsgrundlage_ergaenzte_gebiete`: ergänzte allgemeine oder historische Kandidaten.
- `rechtsgrundlage_adresspruefung`: davon Kandidaten mit abweichenden Adress-/PLZ-Befunden.
- `rechtsgrundlagenabgleich`: maschinenlesbarer Entscheidungsnachweis je AGS.

Die ursprünglichen Adress- und WFS-Analysen bleiben erhalten. Die
`quellenabgleich`-Tabelle dokumentiert Version 1.1.3; die neuen
Entscheidungen stehen in `rechtsgrundlagenabgleich`. Seit 1.1.1 ist
`teilgebiete` ein Archiv, nicht die aktuelle Endpartition.
Die neuen JSON-Berichte, Quellenoriginale und SHA256SUMS dienen der
Reproduzierbarkeit. Die Flächenabdeckung beschränkt sich auf die
VG25-Referenz; die absolute bundesweite Lückenfreiheit sowie ein
gemeinsamer fachlicher Stichtag bleiben nicht nachgewiesen.

### Nächste Adressoptimierung

Die verbleibenden innerstädtischen Teilflächen (z.B. Köln, Dresden,
Chemnitz, Rostock, Berlin) benötigen gezielte Stadtteil-/Straßen- und
Hausnummernprüfung oder zuständige amtliche Fachbezirksdaten. Keine
Restflächen per Nächstnachbar oder Mehrheitsentscheidung pauschal füllen.
