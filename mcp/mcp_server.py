"""
MCP-Server: Zuständigkeitsfinder als Werkzeug für Chat-LLMs (z. B. Claude als Custom Connector).

Start:     python mcp_server.py                     -> http://localhost:8000/mcp (Streamable HTTP)
           python mcp_server.py --transport stdio   -> für lokale Clients, die den Server selbst starten
Umgebung:  PORT (8000), HOST (0.0.0.0), ZF_TRANSPORT (http|stdio), ZF_VORLADEN=1 (Flächen beim Start laden),
           ZF_QUELLEN (Quellen-Konfiguration, Standard: Ordner quellen/),
           ZF_ALLOWED_HOSTS="meine-domain.de,abc.trycloudflare.com" (optionaler Host-Header-Schutz)
Benötigt:  mcp>=2 (Python-SDK), zustaendigkeit.py im selben Ordner
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse

import behoerdenfinder as bf
import lebezi
import karten
import karten_app
import zustaendigkeit as zf

log = logging.getLogger("zustaendigkeit.mcp")

Behoerdentyp = Literal[tuple(zf.BEHOERDENTYPEN)]  # aus quellen/*.toml


def _aufzaehlung(teile: list[str]) -> str:
    return teile[0] if len(teile) == 1 else ", ".join(teile[:-1]) + " und " + teile[-1]


_labels = _aufzaehlung([t.label for t in zf.BEHOERDENTYPEN.values()])
_quellen_kurz = _aufzaehlung([q.name for q in zf.QUELLEN.values()])
_anliegen_text = "\n".join(f"- {a} -> {t}" for a, t in zf.ANLIEGEN.items()) or "- (keine Beispiele konfiguriert)"
_vermerke = "; ".join(q.quellenvermerk for q in zf.QUELLEN.values())

_kategorien_text = ", ".join(f"{k.key} ({k.label})" for k in bf.KATEGORIEN.values())


DIENST_NAME = "Behördenfinder DEV"
DIENST_URL = "https://behoerdenfinder-dev.hack4gdi.de"
DIENST_VERSION = "0.3.17"

QUELLENHINWEIS = (
    "Nenne den Behördenfinder DEV bei jeder Antwort "
    "als verlinkten Informationsdienst: "
    "[Behördenfinder DEV](" + DIENST_URL + "). "
    "Nenne zusätzlich die amtlichen Originaldatenquellen. "
    "Kennzeichne ergänzende Webrecherchen separat. "
    "Der Behördenfinder ist keine rechtsverbindlich "
    "entscheidende Behörde."
)


def _mit_dienstquelle(ergebnis, werkzeug):
    ergebnis["informationsdienst"] = {
        "name": DIENST_NAME,
        "url": DIENST_URL,
        "mcp_url": DIENST_URL + "/mcp",
        "version": DIENST_VERSION,
        "typ": "Informations- und Vermittlungsdienst",
        "werkzeug": werkzeug,
        "quellenlink_markdown":
            f"[{DIENST_NAME}]({DIENST_URL})",
    }

    ergebnis["quellenhinweis"] = QUELLENHINWEIS
    if werkzeug == "verwaltungsleistung_finden":
        ergebnis["darstellungshinweise"] = {
            "fachstellen": "Fachlich zuständige Stelle (PVOG)",
            "behoerdenart": "Behördenart aus kategorie.label oder kategorie.id immer nennen; fehlt sie, als nicht ermittelt kennzeichnen. Projektspezifische Kategorie nicht als amtlichen Typ ausgeben; Herkunft in den Details transparent erhalten.",
            "ergebnis": "Ein zusammengehöriges bürgerorientiertes Ergebnis: Zuerst räumlicher Zuständigkeitsbereich mit vollständigem Behördennamen und sichtbarem amtlichem Quellenvermerk, dann die eingebettete Karte, darunter fachlich zuständige Stelle (PVOG) im selben Ergebnis. Gebiet nicht als zweite fachliche Anlaufstelle darstellen. Keine doppelte Überschrift, keine wiederholten Kontaktdaten oder Links. Technische Kennungen, Geocoding, Behördenart, Quellen und Lizenzen zusammen am Ende. Keine technische Abnahme im normalen Bürgerdialog.",
            "standorte": "Nutze behoerdenstandorte: ein Standort pro räumlicher Gruppe, spezifischere Organisation zuerst, weitere Organisationseinheiten am selben Standort ausschließlich als untergeordnete Angaben in derselben Standortdarstellung nennen, keine zweite Behördenkarte, Anschrift, Route oder identische Öffnungszeiten wiederholen; alle fachlichen Zuordnungen bleiben erhalten. Nicht geokodierte amtliche Fachstellen ebenfalls erhalten.",
            "raeumliche_zustaendigkeit": "Räumlicher Zuständigkeitsbereich (Geodaten)",
            "karte": "Primär die eingebettete Behördenfinder-MCP-App mit BKG-Karte nutzen; keine zusätzliche reine Punktkarte als Ersatz für Flächen.",
            "hinweis": "Kennzeichne bestätigte räumliche Zuordnung kurz mit Geodaten und amtlich zugeordnete Fachstelle mit PVOG. Bei Erfolg beider Quellen keine wiederholten Warn- oder Quellentexte im Bürgerdialog; vollständige Quellen und fachliche Abgrenzung bleiben in den Detailinformationen. Bei fehlender Bestätigung ausdrücklich darauf hinweisen.",
        }

    bisher = ergebnis.get("quelle")
    ergebnis["quelle"] = (
        f"{DIENST_NAME} ({DIENST_URL})"
        + (f"; {bisher}" if bisher else "")
    )

    return karten.ergaenze_karte(ergebnis)


INSTRUCTIONS = f"""\
Dieser Server ermittelt die örtlich zuständige Stelle in Deutschland aus amtlichen Daten.

Werkzeuge:
- verwaltungsleistung_finden (erste Wahl bei konkreten Anliegen):
  Freitextanliegen und Adresse direkt an LeBeZi übergeben.
  LeiKa-Erkennung, Leistungsbeschreibung und amtliche Fachstellen
  werden serverseitig ermittelt.
- behoerde_finden (erste Wahl): Behördenkategorie + Adresse -> zuständige Stelle MIT Anschrift, Telefon,
  E-Mail, Öffnungszeiten und Onlinediensten (Zuständigkeitsflächen + Portalverbund PVOG).
  Kategorien: {_kategorien_text}.
- zustaendigkeit_finden: nur der Name aus amtlichen Zuständigkeitsflächen ({_quellen_kurz}) für:
  {_labels}.

Vorgehen:
1. Nutze bei konkreten Anliegen verwaltungsleistung_finden. Bei reinen Behördenabfragen leite die Behördenkategorie ab. Beispiele:
{_anliegen_text}
   Für Behörden außerhalb der Kategorien liefert der Server nichts – sag das offen.
2. Ein Ortsname ist für die erste Suche zulässig. Verwende den angegebenen Ort und nenne die verwendete Ortsmitte; bei Mehrdeutigkeit den gewählten Ort nennen und PLZ oder Straße anbieten. Bei fehlender Ortsangabe nachfragen. Keine adressgenaue Prüfung vortäuschen.
3. Gib Name und Kontaktdaten genau so wieder, wie sie geliefert werden; erfinde keine Anschriften,
   Telefonnummern oder Öffnungszeiten. Ist "eindeutig" false, nenne die in Frage kommenden Stellen
   und dass die Zuständigkeit z. B. vom Stadtteil abhängen kann. Weise auf "hinweise" hin.
4. Nenne die konkrete Datenquelle aus "datenquelle"/"datenquellen": Herausgeber, Produkt, WFS und exakten Layer. Bei BZB-Open ausdrücklich "Bundesamt für Kartographie und Geodäsie (BKG), Behördenzuständigkeitsbereiche Open (BZB-Open)" nennen. Die BKG-Zuständigkeitsdaten sind von der Hintergrundkarte zu unterscheiden. Nenne außerdem die Lizenz und den Quellenvermerk. Geocoding (Nominatim) separat ausweisen. Räumliche Gebietszuordnung nicht als Nachweis einer persönlichen oder einzelfallbezogenen Zuständigkeit darstellen.
"""

server = MCPServer(
    extensions=[karten_app.apps],
    name="zustaendigkeitsfinder",
    title=f"Zuständigkeitsfinder ({_quellen_kurz})",
    description=f"Örtlich zuständige Stelle zu einer Adresse in Deutschland: {_labels}.",
    instructions=INSTRUCTIONS + "\n" + QUELLENHINWEIS + "\n" + karten.KARTENHINWEIS,
    version=DIENST_VERSION,
)


def _datenquelle(quelle_id: str, layer: str | None = None, typ: str | None = None) -> dict:
    """Liefert Anbieter-, Produkt-, Layer-, Datenstands- und Snapshot-Metadaten."""
    if typ:
        return zf.layer_metadaten(typ)
    quelle = zf.QUELLEN.get(quelle_id)
    if quelle is None:
        return {"id": quelle_id, "layer": layer} if layer else {"id": quelle_id}
    return {**quelle.info(), **({"layer": layer} if layer else {})}


def _kompakt(erg: dict) -> dict:
    """Ergebnis fürs LLM: Treffer plus nachvollziehbare Datenherkunft, ohne Geometrien."""
    def eintrag(e: dict) -> dict:
        treffer = e.get("treffer", [])
        quelle = _datenquelle(e["quelle"], e.get("layer"), e.get("typ"))
        details = []
        for t in treffer:
            attribute = t.get("attribute", {})
            details.append({
                "name": t["name"],
                "feature_kennung": attribute.get("id"),
                "fachliche_kennung": attribute.get("dst_id"),
                "attribute": attribute,
            })
        out = {
            "behoerde": e["label"],
            "zustaendig": [t["name"] for t in treffer],
            "datenquelle": quelle,
            "treffer_details": details,
            "zuständigkeitsart": "räumliche Gebietszuordnung; keine Prüfung der persönlichen oder einzelfallbezogenen Zuständigkeit",
        }
        if any("uebergeordnet" in t for t in treffer):
            out["uebergeordnet"] = [t.get("uebergeordnet") for t in treffer]
        # Rückwärtskompatibel: bisherige Rohattribute bleiben unter "details" verfügbar.
        out["details"] = [t["attribute"] for t in treffer]
        for k in ("hinweis", "fehler"):
            if e.get(k):
                out[k] = e[k]
        return out

    quellen = [_datenquelle(e["quelle"], e.get("layer"), e.get("typ")) for e in erg["ergebnisse"]]
    vermerke = [q["quellenvermerk"] for q in erg["quellen"]]
    if erg.get("geocoding"):
        vermerke.append("Geocoding " + erg["geocoding"])
    return {
        "ort": {"gefunden_als": erg["ort"]["anzeige"], "lat": erg["ort"]["lat"],
                "lon": erg["ort"]["lon"], "hinweise": erg["ort"]["hinweise"]},
        "ergebnisse": [eintrag(e) for e in erg["ergebnisse"]],
        "datenquellen": quellen,
        "quelle": "; ".join(vermerke),
    }


@server.tool(
    name="zustaendigkeit_finden",
    title="Zuständige Stelle zu einer Adresse finden",
    description=f"""Ermittelt für eine Adresse in Deutschland die örtlich zuständige Stelle: {_labels}.

Args:
    adresse: Vollständige Straßenadresse, z. B. "Jakob-Welder-Weg 18, 55128 Mainz".
    behoerdentypen: Welche Behörden gesucht werden. Ohne Angabe: alle. Möglichst nur die zum Anliegen passenden.
    lat: Breitengrad (WGS84), alternativ zur Adresse; nur zusammen mit lon.
    lon: Längengrad (WGS84), alternativ zur Adresse; nur zusammen mit lat.
""" + QUELLENHINWEIS + "\n" + karten.KARTENHINWEIS,
    annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                idempotent_hint=True, open_world_hint=True),
)
def zustaendigkeit_finden(
    adresse: str | None = None,
    behoerdentypen: list[Behoerdentyp] | None = None,
    lat: float | None = None,
    lon: float | None = None,
) -> dict:
    try:
        erg = zf.finde_zustaendigkeit(adresse, lat=lat, lon=lon, typen=behoerdentypen)
    except zf.AdresseNichtGefunden as e:
        raise ToolError(f"{e} Bitte Straße, Hausnummer und PLZ oder Ort prüfen.") from e
    except ValueError as e:
        raise ToolError(str(e)) from e
    except zf.ZustaendigkeitError as e:
        raise ToolError(f"Datendienst gerade nicht verfügbar: {e}") from e
    return _mit_dienstquelle(_kompakt(erg), "zustaendigkeit_finden")


_OHNE = {"pvog_id", "titel_original"}


@server.tool(
    name="behoerde_finden",
    title="Zuständige Behörde mit Kontaktdaten finden",
    description=f"""Ermittelt zu einer Behördenkategorie und einer Adresse in Deutschland die örtlich zuständige
Stelle mit Anschrift, Telefon, E-Mail, Öffnungszeiten und Onlinediensten.

Args:
    kategorie: Schlüsselwort der Behördenkategorie, z. B. "finanzamt", "buergeramt", "zulassungsstelle".
        Erlaubt: {", ".join(bf.KATEGORIEN)}.
    adresse: Vollständige Straßenadresse, z. B. "Schillerplatz 1, 55116 Mainz".
    lat: Breitengrad (WGS84), alternativ zur Adresse; nur zusammen mit lon.
    lon: Längengrad (WGS84), alternativ zur Adresse; nur zusammen mit lat.
    leika: Optional: LeiKa-Leistungsschlüssel (14-stellig) der konkreten Leistung, falls bekannt.
""" + QUELLENHINWEIS + "\n" + karten.KARTENHINWEIS,
    annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                idempotent_hint=True, open_world_hint=True),
)
def behoerde_finden(
    kategorie: str,
    adresse: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    leika: list[str] | None = None,
) -> dict:
    try:
        a = bf.finde_behoerde(kategorie, adresse, lat=lat, lon=lon, leika=leika)
    except zf.AdresseNichtGefunden as e:
        raise ToolError(f"{e} Bitte Straße, Hausnummer und PLZ oder Ort prüfen.") from e
    except ValueError as e:
        raise ToolError(str(e)) from e
    except zf.ZustaendigkeitError as e:
        raise ToolError(f"Datendienst gerade nicht verfügbar: {e}") from e
    ort = a["ort"] and {"gefunden_als": a["ort"]["anzeige"], "gemeinde": a["ort"].get("gemeinde"),
                        "hinweise": a["ort"]["hinweise"]}

    # Exakte Layer-Metadaten je tatsächlich abgefragtem BZB-/VG250-Behördentyp.
    kat = bf.KATEGORIEN[a["kategorie"]["key"]]
    layer_nach_quelle: dict[str, list[dict]] = {}
    for typ_key in dict.fromkeys(([bf.GEMEINDE_TYP] if bf.GEMEINDE_TYP in zf.BEHOERDENTYPEN else []) + list(kat.flaechen)):
        typ = zf.BEHOERDENTYPEN.get(typ_key)
        if typ is None:
            continue
        layer_nach_quelle.setdefault(typ.quelle, []).append(zf.layer_metadaten(typ_key))

    datenquellen = []
    for q in a["quellen"]:
        layer_infos = layer_nach_quelle.get(q["id"], [])
        info = {**q, "layer": layer_infos}
        if len(layer_infos) == 1:
            info.update({
                "wfs_layer": layer_infos[0]["layer"],
                "datenstand": layer_infos[0].get("datenstand"),
                "datenabruf": layer_infos[0].get("datenabruf"),
                "cache_status": layer_infos[0].get("cache_status"),
            })
        datenquellen.append(info)

    stellen = []
    for stelle in a["stellen"]:
        item = {k: v for k, v in stelle.items() if k not in _OHNE}
        ids = stelle.get("quellen", [])
        item["datenquellen"] = [
            {**q, "layer": layer_nach_quelle.get(q["id"], [])}
            for q in a["quellen"] if q["id"] in ids
        ]
        stellen.append(item)

    return _mit_dienstquelle({
        "kategorie": a["kategorie"]["label"],
        "ort": ort,
        "stellen": stellen,
        "eindeutig": a["eindeutig"],
        "leistung": a["leistung"] and a["leistung"]["name"],
        "onlinedienste": a["onlinedienste"],
        "hinweise": a["hinweise"],
        "datenquellen": datenquellen,
        "quelle": "; ".join(q["quellenvermerk"] for q in a["quellen"]),
        "zuständigkeitsart": "Räumliche Gebietszuordnung; keine Prüfung der persönlichen oder einzelfallbezogenen Zuständigkeit.",
    }, "behoerde_finden")



@server.tool(
    meta={
        "ui": {
            "resourceUri": karten_app.MAP0317_RESOURCE_URI,
            "visibility": ["model", "app"],
        },
        "openai/outputTemplate":
            karten_app.MAP0317_RESOURCE_URI,
        "openai/toolInvocation/invoking":
            "Ermittle Behörden und Standorte …",
        "openai/toolInvocation/invoked":
            "Behörden und Karte ermittelt",
    },
    name="verwaltungsleistung_finden",
    structured_output=True,
    title="Verwaltungsleistung und zuständige Stelle finden",
    description="""Ermittelt aus einem Freitextanliegen und einer
Adresse die Verwaltungsleistung, LeiKa-Kennung und zuständigen
Fachstellen über das gemeinsame LeBeZi-Backend.

Liefert amtliche Leistungsbeschreibungen, Quellen, Anschriften,
Öffnungszeiten, Online-Dienste und Kartenlinks.

Postanschriften sind keine besuchbaren Standorte.
Räumliche Näherungstreffer sind keine bestätigte Zuständigkeit.
Zuständigkeitsflächen (Polygon/MultiPolygon) werden standardmäßig mitgeliefert und sollen in der Karte dargestellt werden. Nur bei ausdrücklich gewünschter reiner Textausgabe geometrien=false verwenden.
Zuerst räumlichen Zuständigkeitsbereich mit vollständigem Behördennamen und Quellenvermerk ausgeben, dann die eingebettete Karte, darunter die fachlich zuständigen Stellen unter „Fachlich zuständige Stelle (PVOG)“; beides als zusammengehöriges Ergebnis darstellen. Weitere Ansprechpunkte separat kennzeichnen.

Beispiel: anliegen="Hund anmelden", adresse="Mainz".
""" + QUELLENHINWEIS + "\n" + karten.KARTENHINWEIS,
    annotations=ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
def verwaltungsleistung_finden(
    anliegen: str,
    adresse: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    geocoder: Literal["nominatim", "photon"] = "nominatim",
    geometrien: bool = True,
) -> dict[str, object]:
    try:
        return _mit_dienstquelle(lebezi.finde_verwaltungsleistung(
            anliegen, adresse, lat, lon, geocoder, geometrien
        ), "verwaltungsleistung_finden")
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        log.warning("LeBeZi-Abfrage fehlgeschlagen: %s", exc)
        raise ToolError(
            "LeBeZi-Backend derzeit nicht verfügbar."
        ) from exc



@server.tool(
    name="karte_anzeigen",
    title="Interaktive Behördenfinder-Karte testen",
    description=(
        "Startet die interaktive UI-Testkomponente "
        "des Behördenfinders DEV. "
        "Verwende dieses Werkzeug für den Karten-UI-Test."
    ),
    structured_output=True,
    meta={
        "ui": {
            "resourceUri": karten_app.TEST_RESOURCE_URI,
            "visibility": ["model", "app"],
        },
        "openai/outputTemplate":
            karten_app.TEST_RESOURCE_URI,
        "openai/toolInvocation/invoking":
            "Kartenkomponente wird geladen",
        "openai/toolInvocation/invoked":
            "Kartenkomponente bereit",
    },
    annotations=ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def karte_anzeigen() -> dict[str, str]:
    return {
        "status": "ok",
        "version": DIENST_VERSION,
        "name": DIENST_NAME,
        "url": DIENST_URL,
        "nachricht": "MCP Apps UI-Test erfolgreich",
    }


@server.custom_route("/health", methods=["GET"], include_in_schema=False)
async def health(_request: Request) -> JSONResponse:
    """Für Docker-Healthcheck, Tunnel und Hosting-Plattformen. Prüft nur den Server, nicht den WFS."""
    return JSONResponse({
        "status": "ok",
        "server": server.name,
        "version": server.version,
        "mcp_endpunkt": "/mcp",
        "quellen": sorted(zf.QUELLEN),
        "geladene_layer": zf.geladene_layer(),
    })


def _vorladen():
    for typ in zf.BEHOERDENTYPEN:
        if not zf.vorladbar(typ):  # Punktabfrage, z. B. VG250-Gemeinden
            continue
        try:
            zf.lade_flaechen_fuer(typ)
            log.info("Vorgeladen: %s", typ)
        except Exception as e:  # Start nicht blockieren
            log.warning("Vorladen %s fehlgeschlagen: %s", typ, e)


def _argumente(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Zuständigkeitsfinder als MCP-Server.",
        epilog="Beispiele: 'python mcp_server.py' (HTTP auf Port 8000), "
               "'python mcp_server.py --transport stdio' (für Claude Desktop, Cursor, LM Studio).",
    )
    p.add_argument("--transport", choices=["http", "stdio"],
                   default=os.environ.get("ZF_TRANSPORT", "http"),
                   help="http = Streamable HTTP unter /mcp (Standard), stdio = Unterprozess eines lokalen Clients")
    p.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"), help="Nur für http (Standard 0.0.0.0)")
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")), help="Nur für http (Standard 8000)")
    p.add_argument("--vorladen", action="store_true", default=os.environ.get("ZF_VORLADEN") == "1",
                   help="Alle Zuständigkeitsflächen beim Start im Hintergrund laden")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _argumente(argv)
    # Logs immer nach stderr: bei stdio gehört stdout ausschließlich dem MCP-Protokoll.
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    logging.getLogger("mcp.server").setLevel(logging.INFO)
    logging.getLogger("mcp.server.lowlevel.server").setLevel(logging.INFO)

    if args.vorladen:
        threading.Thread(target=_vorladen, daemon=True).start()

    if args.transport == "stdio":
        server.run(transport="stdio")
        return

    hosts = [h.strip() for h in os.environ.get("ZF_ALLOWED_HOSTS", "").split(",") if h.strip()]
    security = (
        TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                  allowed_hosts=hosts + ["localhost:*", "127.0.0.1:*"])
        if hosts else TransportSecuritySettings(enable_dns_rebinding_protection=False)
    )
    log.info("MCP-Endpunkt: http://%s:%d/mcp", "localhost" if args.host == "0.0.0.0" else args.host, args.port)
    server.run(
        transport="streamable-http",
        host=args.host,
        port=args.port,
        stateless_http=True,
        json_response=True,
        transport_security=security,
    )


if __name__ == "__main__":
    main()
