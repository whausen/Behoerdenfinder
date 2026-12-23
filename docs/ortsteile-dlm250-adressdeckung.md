# Zusätzliche Adresspunktdeckung durch DLM250

Nach der räumlichen Vorprüfung werden ausschließlich die Kandidaten mit
Status `additional_settlement_candidate` untersucht. Die 5.920 bereits in
OSM-Klasse A vertretenen Orte liefern hier keine zusätzlichen Kandidaten.

Das Prüfskript `scripts/adressen/audit_dlm250_address_coverage.py`
reproduziert die DLM250-Vorprüfung aus den unveränderten Quellen, kontrolliert
Artefakte und Snapshot-Metadaten und lädt die aktuelle Klasse-A-Referenz.
Landesbestände und OSM werden separat ausgewertet. Die Quelltabellen,
Referenzen und Suche werden nicht verändert; temporäre Tabellen werden
zurückgerollt.

Eine Adresse ist nur zusätzlicher Kandidat, wenn sie:

- von keinem Klasse-A-Polygon abgedeckt ist (auch Grenz- oder mehrdeutige
  Klasse-A-Treffer bleiben geschützt),
- im Inneren genau einer der ausgewählten DLM-Flächen liegt,
- räumlich eindeutig der zugehörigen VG25-Gemeinde zugeordnet ist,
- vorhandenen amtlichen AGS/ARS und dem Bundesland nicht widerspricht.

Fehlende Quell-AGS werden wie im bisherigen Audit getrennt ausgewiesen.
OSM-Identitäten in mehreren Auszügen werden nur berücksichtigt, wenn sämtliche
Kopien in Attributen und Geometrie übereinstimmen und eindeutig dieselbe
zusätzliche Zuordnung erhalten. Die vollständige Einheit ist der Landes-
Quelldatensatz bzw. die OSM-Identität, nicht eine postalisch deduplizierte Adresse.

Der Bericht `quality-dlm250-address-coverage.json` enthält Zahlen je
Inventar, Bundesland und GN250-NNID. `searchable_raw_units` zählt nur
vorhandene Straßen-/Ortsbezeichnung und Hausnummer, ist noch kein
Nachweis eindeutiger textueller Adresssuche. Die DLM-Flächen sind keine
administrativen Ortsteilgrenzen. Nicht geprüfte DLM-Flächen werden nicht
als Konkurrenzflächen berücksichtigt; bei einer späteren Suchintegration
muss insbesondere die textuelle Mehrdeutigkeit zusätzlich untersucht werden.

Es gibt bewusst keinen Apply-Modus.
