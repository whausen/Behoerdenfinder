"""Interaktive MCP-Kartenressource für Behördenfinder DEV."""

from pathlib import Path

from mcp.server.apps import Apps, ResourceCsp

RESOURCE_URI = "ui://behoerdenfinder/v034/karte.html"

apps = Apps()

html = (
    Path(__file__).parent / "ui" / "karte.html"
).read_text(encoding="utf-8")

apps.add_html_resource(
    RESOURCE_URI,
    html,
    title="Behördenfinder – Interaktive Karte",
    csp=ResourceCsp(
        resource_domains=[
            "https://unpkg.com",
            "https://sgx.geodatenzentrum.de",
        ],
        connect_domains=[
            "https://sgx.geodatenzentrum.de",
        ],
    ),
    prefers_border=True,
)


TEST_RESOURCE_URI = "ui://behoerdenfinder/v035/test.html"

apps.add_html_resource(
    TEST_RESOURCE_URI,
    (
        Path(__file__).parent / "ui" / "test035.html"
    ).read_text(encoding="utf-8"),
    title="Behördenfinder – UI-Test",
    prefers_border=True,
)


MAP037_RESOURCE_URI = "ui://behoerdenfinder/v037/karte.html"

apps.add_html_resource(
    MAP037_RESOURCE_URI,
    (
        Path(__file__).parent / "ui" / "karte036.html"
    ).read_text(encoding="utf-8"),
    title="Behördenfinder – Interaktive BKG-Karte",
    csp=ResourceCsp(
        resource_domains=[
            "https://sgx.geodatenzentrum.de",
        ],
        connect_domains=[
            "https://sgx.geodatenzentrum.de",
        ],
    ),
    prefers_border=True,
)


MAP038_RESOURCE_URI = "ui://behoerdenfinder/v038/karte.html"

apps.add_html_resource(
    MAP038_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte038.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Amtliche Zuständigkeitsflächen (BKG-Karte)",
    csp=ResourceCsp(
        resource_domains=["https://sgx.geodatenzentrum.de"],
        connect_domains=["https://sgx.geodatenzentrum.de"],
    ),
    prefers_border=True,
)


MAP039_RESOURCE_URI = "ui://behoerdenfinder/v039/karte.html"

apps.add_html_resource(
    MAP039_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte039.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Bürgerorientierte Zuständigkeitskarte",
    csp=ResourceCsp(
        resource_domains=["https://sgx.geodatenzentrum.de"],
        connect_domains=["https://sgx.geodatenzentrum.de"],
    ),
    prefers_border=True,
)


MAP0310_RESOURCE_URI = "ui://behoerdenfinder/v0310/karte.html"

apps.add_html_resource(
    MAP0310_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte0310.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Bürgerorientierte Zuständigkeitskarte",
    csp=ResourceCsp(
        resource_domains=["https://sgx.geodatenzentrum.de"],
        connect_domains=["https://sgx.geodatenzentrum.de"],
    ),
    prefers_border=True,
)


MAP0311_RESOURCE_URI = "ui://behoerdenfinder/v0311/karte.html"

apps.add_html_resource(
    MAP0311_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte0311.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Bürgerorientierte Zuständigkeitskarte",
    csp=ResourceCsp(
        resource_domains=["https://sgx.geodatenzentrum.de"],
        connect_domains=["https://sgx.geodatenzentrum.de"],
    ),
    prefers_border=True,
)


MAP0312_RESOURCE_URI = "ui://behoerdenfinder/v0312/karte.html"

apps.add_html_resource(
    MAP0312_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte0312.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Bürgerorientierte Zuständigkeitskarte",
    csp=ResourceCsp(
        resource_domains=["https://sgx.geodatenzentrum.de"],
        connect_domains=["https://sgx.geodatenzentrum.de"],
    ),
    prefers_border=True,
)


MAP0313_RESOURCE_URI = "ui://behoerdenfinder/v0313/karte.html"

apps.add_html_resource(
    MAP0313_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte0313.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Zusammengehöriges Suchergebnis",
    csp=ResourceCsp(
        resource_domains=["https://sgx.geodatenzentrum.de"],
        connect_domains=["https://sgx.geodatenzentrum.de"],
    ),
    prefers_border=True,
)


MAP0314_RESOURCE_URI = "ui://behoerdenfinder/v0314/karte.html"

apps.add_html_resource(
    MAP0314_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte0314.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Räumliche Zuordnung zuerst",
    csp=ResourceCsp(
        resource_domains=["https://sgx.geodatenzentrum.de"],
        connect_domains=["https://sgx.geodatenzentrum.de"],
    ),
    prefers_border=True,
)


MAP0315_RESOURCE_URI = "ui://behoerdenfinder/v0315/karte.html"

apps.add_html_resource(
    MAP0315_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte0315.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Quellenkennzeichen",
    csp=ResourceCsp(
        resource_domains=["https://sgx.geodatenzentrum.de"],
        connect_domains=["https://sgx.geodatenzentrum.de"],
    ),
    prefers_border=True,
)


MAP0316_RESOURCE_URI = "ui://behoerdenfinder/v0316/karte.html"

apps.add_html_resource(
    MAP0316_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte0316.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Geocoding-Quelle",
    csp=ResourceCsp(
        resource_domains=["https://sgx.geodatenzentrum.de"],
        connect_domains=["https://sgx.geodatenzentrum.de"],
    ),
    prefers_border=True,
)


MAP0317_RESOURCE_URI = "ui://behoerdenfinder/v0317/karte.html"

apps.add_html_resource(
    MAP0317_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte0317.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Behördenart",
    csp=ResourceCsp(
        resource_domains=["https://sgx.geodatenzentrum.de"],
        connect_domains=["https://sgx.geodatenzentrum.de"],
    ),
    prefers_border=True,
)


MAP040_RESOURCE_URI = "ui://behoerdenfinder/v040/karte.html"
apps.add_html_resource(
    MAP040_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte040.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Geodaten und PVOG-ARS",
    csp=ResourceCsp(resource_domains=["https://sgx.geodatenzentrum.de"],
                    connect_domains=["https://sgx.geodatenzentrum.de"]),
    prefers_border=True,
)


MAP041_RESOURCE_URI = "ui://behoerdenfinder/v041/karte.html"
apps.add_html_resource(
    MAP041_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte041.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – Fachflächen und PVOG-ARS",
    csp=ResourceCsp(resource_domains=["https://sgx.geodatenzentrum.de"], connect_domains=["https://sgx.geodatenzentrum.de"]),
    prefers_border=True,
)


MAP042_RESOURCE_URI = "ui://behoerdenfinder/v042/karte.html"
apps.add_html_resource(
    MAP042_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte042.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – GemFA-Adresskandidaten",
    csp=ResourceCsp(resource_domains=["https://sgx.geodatenzentrum.de"], connect_domains=["https://sgx.geodatenzentrum.de"]),
    prefers_border=True,
)


MAP043_RESOURCE_URI = "ui://behoerdenfinder/v043/karte.html"
apps.add_html_resource(
    MAP043_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte043.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – GemFA-Adressregeln",
    csp=ResourceCsp(resource_domains=["https://sgx.geodatenzentrum.de"], connect_domains=["https://sgx.geodatenzentrum.de"]),
    prefers_border=True,
)


MAP044_RESOURCE_URI = "ui://behoerdenfinder/v044/karte.html"
apps.add_html_resource(
    MAP044_RESOURCE_URI,
    (Path(__file__).parent / "ui" / "karte044.html").read_text(encoding="utf-8"),
    title="Behördenfinder DEV – konsolidierte Zuständigkeit",
    csp=ResourceCsp(resource_domains=["https://sgx.geodatenzentrum.de"], connect_domains=["https://sgx.geodatenzentrum.de"]),
    prefers_border=True,
)


MAP050_RESOURCE_URI = "ui://behoerdenfinder/v050/karte.html"
apps.add_html_resource(MAP050_RESOURCE_URI,(Path(__file__).parent / "ui" / "karte050.html").read_text(encoding="utf-8"),title="Behördenfinder DEV – abgeleitete Gebiete",csp=ResourceCsp(resource_domains=["https://sgx.geodatenzentrum.de"],connect_domains=["https://sgx.geodatenzentrum.de"]),prefers_border=True)

MAP051_RESOURCE_URI = "ui://behoerdenfinder/v051/karte.html"
apps.add_html_resource(MAP051_RESOURCE_URI,(Path(__file__).parent / "ui" / "karte051.html").read_text(encoding="utf-8"),title="Behördenfinder DEV – Ortsübersicht",csp=ResourceCsp(resource_domains=["https://sgx.geodatenzentrum.de"],connect_domains=["https://sgx.geodatenzentrum.de"]),prefers_border=True)

MAP052_RESOURCE_URI = "ui://behoerdenfinder/v052/karte.html"
apps.add_html_resource(MAP052_RESOURCE_URI,(Path(__file__).parent / "ui" / "karte052.html").read_text(encoding="utf-8"),title="Behördenfinder DEV – flächendeckende Gebiete",csp=ResourceCsp(resource_domains=["https://sgx.geodatenzentrum.de"],connect_domains=["https://sgx.geodatenzentrum.de"]),prefers_border=True)

MAP060_RESOURCE_URI = "ui://behoerdenfinder/v060/karte.html"
apps.add_html_resource(MAP060_RESOURCE_URI,(Path(__file__).parent / "ui" / "karte060.html").read_text(encoding="utf-8"),title="Behördenfinder DEV – bundesweite Geodaten",csp=ResourceCsp(resource_domains=["https://sgx.geodatenzentrum.de"],connect_domains=["https://sgx.geodatenzentrum.de"]),prefers_border=True)

MAP061_RESOURCE_URI = "ui://behoerdenfinder/v061/karte.html"
apps.add_html_resource(MAP061_RESOURCE_URI,(Path(__file__).parent / "ui" / "karte061.html").read_text(encoding="utf-8"),title="Behördenfinder DEV – Adressdatenbestand",csp=ResourceCsp(resource_domains=["https://sgx.geodatenzentrum.de"],connect_domains=["https://sgx.geodatenzentrum.de"]),prefers_border=True)

# v0.7.0 has no map functionality changes. Reuse the versioned v0.6.1
# bundle with a new resource URI and release label; keep older URI immutable.
MAP070_RESOURCE_URI = "ui://behoerdenfinder/v070/karte.html"
_map070_html = (Path(__file__).parent / "ui" / "karte061.html").read_text(encoding="utf-8")
_map070_html = _map070_html.replace("· Version 0.6.1", "· Version 0.7.0").replace('version:"0.6.1"', 'version:"0.7.0"')
apps.add_html_resource(MAP070_RESOURCE_URI,_map070_html,title="Behördenfinder DEV – bundesweiter lokaler Geocoder",csp=ResourceCsp(resource_domains=["https://sgx.geodatenzentrum.de"],connect_domains=["https://sgx.geodatenzentrum.de"]),prefers_border=True)
