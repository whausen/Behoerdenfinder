# Finanzamtszuordnung 0.8.0 – Phase 1

Die laufende Version 0.7.0 bleibt unverändert. Phase 1 ist eine reine
Bestandsanalyse des GemFA-Originalexports; keine Datenbank, kein Import, keine
Änderung des Resolvers und kein Dienstneustart.

## Ausführung

```bash
python3 -m unittest discover -s behoerden-finder/tests -p test_gemfa_rules_audit.py
python3 scripts/finanzaemter/audit_gemfa_rules.py --export /pfad/zum/gemfa.gz --output /pfad/quality-gemfa-rules.json
```

Akzeptiert XML, gzip oder ZIP mit genau einer XML-Datei. Archiv und XML werden
separat gehasht, ein bestehender Bericht wird nicht überschrieben.
Die Audit-Klassifikation ist syntaktisch und keine amtliche Regelinterpretation.
Insbesondere werden fehlende Obergrenzen, Ende/ENDE, umgekehrte Bereiche und
Hausnummernzusätze nicht stillschweigend korrigiert.

## Stufen und Freigabe

1. Originalexport inventarisieren, Referenzen, Regeltypen, exakte Dubletten und
   identische textuelle Geltungsbereiche mit mehreren Ämtern zählen.
2. XSD und reale Sonderfälle auswerten, Intervall- und Paritätsüberschneidungen
   prüfen. Regeln für unklare Fälle definieren und testen. Keine pauschale
   Priorität gegenüber Gemeindezuordnungen unterstellen.
3. Amtliche Adressdaten je betroffener Gemeinde/PLZ abgleichen, zuerst als Audit.
   Originale PLZ und abgeleitete PLZ getrennt ausweisen, keine automatische
   Übertragung von OSM-Lizenzen oder Annahme OSM-freier Ableitungen.
4. Integration mit strukturiertem Geocoder-Ergebnis; getrennte Referenz,
   Regelbeleg und Provenienz; Mehrdeutigkeit explizit lassen. Allgemeine
   räumliche Zuständigkeit von aufgabenbezogener Zuständigkeit trennen.
5. Regression und Live-Vergleich (einschließlich Orte mit geteilter
   Zuständigkeit), dann erst Freigabe/Versionswechsel.

Die vorhandene Kandidatensuche in gemfa_adresse.py behandelt B/G/U und
beidseitig numerische Grenzen, aber Ende oder fehlende einzelne Grenzen nicht
eindeutig. Ihre Auswertung verwendet PLZ und Eingabetext, nicht durchgängig
das strukturierte lokale Adressergebnis. Phase 1 ändert dies bewusst nicht.
