"""Read GovData's structured Next.js catalogue metadata without executing JS."""
import json
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

ZERO = "http://dcat-ap.de/def/licenses/dl-zero-de/2.0"


def require(condition, message):
    if not condition:
        raise ValueError("GovData: " + message)


class FlightScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_script = False
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.in_script = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False

    def handle_data(self, data):
        if not self.in_script:
            return
        match = re.fullmatch(r"\s*self\.__next_f\.push\((.*)\)\s*;?\s*", data, re.S)
        if match:
            payload = json.loads(match[1])
            if isinstance(payload, list) and len(payload) == 2 and payload[0] == 1:
                require(isinstance(payload[1], str), "Ungültiger Metadatenblock")
                self.chunks.append(payload[1])


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Doppeltes JSON-Attribut: " + key)
        result[key] = value
    return result


def models(html):
    parser = FlightScripts()
    parser.feed(html)
    parser.close()
    require(parser.chunks, "Keine strukturierten Next.js-Metadaten")
    stream = "".join(parser.chunks).encode("utf-8")
    pos = 0
    while pos < len(stream):
        header = re.match(rb"[0-9a-f]*:", stream[pos:])
        require(header is not None, "Unbekanntes Metadaten-Framing")
        start = pos + header.end()
        # React Flight text records start with T<hex byte length>, and
        # can contain arbitrary newlines and JSON-like text. Never parse those.
        text = re.match(rb"T([0-9a-f]+),", stream[start:])
        if text:
            pos = start + text.end() + int(text[1], 16)
            require(pos <= len(stream), "Unvollständiger Textblock")
            continue
        end = stream.find(b"\n", start)
        require(end >= 0, "Unvollständiger Metadatenblock")
        row = stream[start:end]
        if row.startswith((b"{", b"[")):
            yield json.loads(row, object_pairs_hook=unique_pairs)
        pos = end + 1


def dictionaries(obj):
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from dictionaries(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from dictionaries(value)


def verify(html, city):
    """Match the pinned dataset and JSON distribution, then its own license."""
    candidates = []
    for model in models(html):
        for obj in dictionaries(model):
            if obj.get("type") == "DATASET" and (
                obj.get("id") == city["catalogue_dataset_id"]
                or obj.get("name") == city["catalogue_dataset_slug"]
            ):
                candidates.append(obj)
    require(candidates, "Konfigurierter Datensatz fehlt")
    proofs = []
    endpoint = urlsplit(city["url"] + "/query")
    for ds in candidates:
        require(ds.get("id") == city["catalogue_dataset_id"]
                and ds.get("name") == city["catalogue_dataset_slug"]
                and ds.get("title") == city["catalogue_title"],
                "Datensatz-ID, Name oder Titel geändert")
        resources = ds.get("resources")
        require(isinstance(resources, list) and all(isinstance(x, dict) for x in resources),
                "Ressourcen fehlen")
        matching = [x for x in resources if x.get("id") == city["catalogue_resource"]]
        require(len(matching) == 1, "JSON-Ressourcen-ID fehlt oder ist mehrdeutig")
        resource = matching[0]
        require(resource.get("name") == city["catalogue_resource_name"]
                and resource.get("formatShort") == "JSON",
                "Ressourcenname oder Format geändert")
        url = resource.get("url")
        require(isinstance(url, str), "Ressourcen-URL fehlt")
        selected = urlsplit(url)
        require((selected.scheme, selected.netloc, selected.path)
                == (endpoint.scheme, endpoint.netloc, endpoint.path)
                and bool(selected.query) and not selected.fragment,
                "Ressourcen-URL entspricht nicht dem konfigurierten Dienst")
        license = resource.get("license")
        require(isinstance(license, dict) and license.get("id") == ZERO
                and license.get("open") is True and license.get("active") is True,
                "Lizenz der verwendeten JSON-Ressource fehlt, ist geändert oder inaktiv")
        proofs.append({
            "dataset_id": ds["id"], "dataset_slug": ds["name"],
            "dataset_title": ds["title"], "resource_id": resource["id"],
            "resource_name": resource["name"], "resource_url": url,
            "license_id": license["id"], "license_metadata": license,
            "metadata_method": "govdata_next_flight_json_resource",
        })
    require(all(p == proofs[0] for p in proofs), "Widersprüchliche Datensatz-Metadaten")
    return proofs[0]
