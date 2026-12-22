"use strict";
// Behördenfinder – Oberfläche. Ruft /api/suche und /api/vorschlaege des lokalen Servers auf.

const TOPPLUS_GRAU = "https://sgx.geodatenzentrum.de/wmts_topplus_open/tile/1.0.0/web_grau/default/WEBMERCATOR/{z}/{y}/{x}.png";
const PVOG_ARS_METHODENHINWEIS = "PVOG-Meldegebiet am Anfrageort, über ARS mit BKG-Verwaltungsgrenzen verknüpft; keine vollständige Abgrenzung des Fachbezirks oder Bestätigung der Einzelfallzuständigkeit.";
const FLAECHE = { color: "#007c84", weight: 2, fillColor: "#00a0aa", fillOpacity: 0.25 };
const QUELLE_TEXT = {
  matcher: ["Aus FIM/PVOG-Daten abgeleitete Projektkategorie", false],
  pvog_organisation: ["Aus Namen der PVOG-Organisationen abgeleitete Projektkategorie, kein amtlicher Behördentyp", false],
  vorgegeben: ["ausgewählt", true],
  fallkatalog: ["Fall-Katalog, nicht amtlich belegt", false],
  themenhinweis: ["aus Stichwörtern, nicht amtlich belegt", false],
};

const $ = (id) => document.getElementById(id);
const form = $("suche"), out = $("ergebnis"), adresse = $("adresse"), liste = $("vorschlaege"), los = $("los");
let gewaehlt = null;            // {lat, lon, text} aus der Vorschlagsliste
let auswahl = -1;

// --- Karte -------------------------------------------------------------------------------------------------
const karte = L.map("karte", { zoomControl: true }).setView([51.1, 10.4], 6);
const topplusGrau = L.tileLayer(TOPPLUS_GRAU, {
  maxZoom: 18,
  attribution: '&copy; <a href="https://www.bkg.bund.de">BKG</a> (' + new Date().getFullYear() +
    ') <a href="https://www.govdata.de/dl-de/by-2-0">dl-de/by-2-0</a>, ' +
    '<a href="https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_topplusopen.html">Datenquellen</a>',
}).addTo(karte);
const topplusFarbe = L.tileLayer(TOPPLUS_GRAU.replace('/web_grau/', '/web/'), {...topplusGrau.options});
karte.createPane("zustGebiete"); karte.getPane("zustGebiete").style.zIndex = "410";
karte.createPane("zustPunkte"); karte.getPane("zustPunkte").style.zIndex = "460";
const gebietsAttribution = new Set();
const ebene = L.featureGroup().addTo(karte);
const fachstellenEbene = L.featureGroup().addTo(karte);
const fachstellenKeys = new Set();
const fachstellenDaten = [];

L.control.layers({"TopPlusOpen – Grau": topplusGrau, "TopPlusOpen – Farbe": topplusFarbe}, {
  "Zuständigkeitsgebiete und Anfrageort": ebene,
  "Fachlich zugeordnete Stellen": fachstellenEbene
}).addTo(karte);

function fachstelleEinzeichnen(stelle, kontext = {}) {
  if (stelle.besuchbar === false || (stelle.adresstyp || "").toLowerCase() === "postanschrift") return;
  if (!standortKoordinaten(stelle)) return;
  const [lat,lon]=standortKoordinaten(stelle);
  if(lat<47||lat>56||lon<5||lon>16)return;
  const key=JSON.stringify([stelle.organisation_id||stelle.name,normalAdresse(stelle.adresse),lat,lon]);
  if(fachstellenKeys.has(key))return;
  fachstellenKeys.add(key);fachstellenDaten.push({...stelle,lat,lon});
  fachstellenEbene.clearLayers();
  for(const p of gruppiereStandorte(fachstellenDaten)){
    L.circleMarker([p.lat,p.lon],{pane:"zustPunkte",radius:9,color:"#fff",weight:2,fillColor:istPvogPopupStelle(p)?"#15803d":"#00828c",fillOpacity:1})
      .bindPopup(kartenPopup(p,kontext,"office"),{maxWidth:310}).addTo(fachstellenEbene);
  }
  const bounds=L.latLngBounds([]);
  for(const group of [ebene,fachstellenEbene])if(group.getBounds().isValid())bounds.extend(group.getBounds());
  if(bounds.isValid())karte.fitBounds(bounds,{padding:[30,30],maxZoom:15});
}

// --- kleine DOM-Helfer (kein innerHTML mit Fremddaten) ------------------------------------------------------
function el(tag, attrs = {}, ...kinder) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v; else if (k === "text") e.textContent = v; else e.setAttribute(k, v);
  }
  for (const k of kinder) if (k != null) e.append(k);
  return e;
}
function link(href, text) {
  try {
    const u = new URL(href.includes("://") ? href : "https://" + href);
    if (!["http:", "https:"].includes(u.protocol)) return text || href;
    return el("a", { href: u.href, target: "_blank", rel: "noopener", text: text || href });
  } catch { return text || href; }
}
function entfernung(m) {
  if (typeof m !== "number") return null;
  return m < 1000 ? `ca. ${Math.round(m)} m entfernt` : `ca. ${(m / 1000).toFixed(1).replace(".", ",")} km entfernt`;
}

// --- Bürgerorientierte Karten-Popups (analog MCP 0.3.9) ---
function normalAdresse(value) {
  return String(value||"").normalize("NFKC").toLowerCase().replace(/[,\s]+/g," ").trim();
}
function normalName(value) {
  return String(value||"").toLowerCase().replace(/[^\p{L}\p{N}_]+/gu," ").trim().replace(/\s+/g," ");
}
function standortKoordinaten(p) {
  if(p.lat==null||p.lon==null||String(p.lat).trim()===""||String(p.lon).trim()==="")return null;
  const lat=Number(p.lat),lon=Number(p.lon);
  return Number.isFinite(lat)&&Number.isFinite(lon)&&Math.abs(lat)<=90&&Math.abs(lon)<=180?[lat,lon]:null;
}
function standortDistanz(a,b) {
  const rad=x=>x*Math.PI/180;
  const [lat1,lon1]=a.map(rad),[lat2,lon2]=b.map(rad);
  const h=Math.sin((lat2-lat1)/2)**2+Math.cos(lat1)*Math.cos(lat2)*Math.sin((lon2-lon1)/2)**2;
  return 6371000*2*Math.asin(Math.min(1,Math.sqrt(h)));
}
function gruppiereStandorte(stellen) {
  const groups=[];
  for(const p of stellen){
    const addr=normalAdresse(p.adresse),coords=standortKoordinaten(p);
    const konkret=/\d/.test(addr.replace(/\b\d{5}\b/g,""));
    let g=coords&&konkret&&p.besuchbar!==false&&String(p.adresstyp||"").toLowerCase()!=="postanschrift"?
      groups.find(g=>g.addr===addr&&g.merge&&g.orgs.every(o=>standortDistanz(coords,standortKoordinaten(o))<=25)):null;
    if(!g){g={addr,merge:!!(coords&&konkret&&p.besuchbar!==false&&String(p.adresstyp||"").toLowerCase()!=="postanschrift"),orgs:[]};groups.push(g)}
    g.orgs.push(p);
  }
  return groups.map(g=>{
    const rank=p=>2*Number(istPvogPopupStelle(p))+Number(g.orgs.some(o=>o!==p&&istPvogPopupStelle(o)&&normalName(o.name)&&normalName(p.name).startsWith(normalName(o.name)+" ")));
    const sorted=[...g.orgs].sort((a,b)=>rank(b)-rank(a));
    return {...sorted[0],organisationen:sorted,anzahl_organisationen:sorted.length};
  });
}
function gebietsAnzeige(m) {
  return String(m.authority_name||m.name||"Zuständigkeitsgebiet").replace(/,\s*Stadt\s*$/i,"");
}
function sichtbarerQuellenvermerk(value) {
  const box=el("p",{class:"gebiet-quellenvermerk"});
  for(const teil of String(value||"").split(/(https?:\/\/[^\s<>]+)/g)){
    if(!teil)continue;
    if(/^https?:\/\//i.test(teil)){
      const a=popupWebLink(teil,teil);
      if(a){a.className="";box.append(a);continue;}
    }
    box.append(teil);
  }
  return box;
}
function ortsHinweis(h,standort) {
  if(standort?.genauigkeit==="strasse" && standort.quelle==="local" && h.startsWith("Die Koordinate ist nicht hausgenau")){
    return "Für diese Suche wurde ein repräsentativer Adresspunkt der Straße verwendet. Für eine adressgenaue Prüfung bitte die Hausnummer ergänzen.";
  }
  if(standort?.genauigkeit==="ort" && h.startsWith("Die Adresse ist nicht eindeutig")){
    return "Es wurden mehrere Orte gefunden. Verwendet wurde: "+(standort.anzeige_name||"der angezeigte Ort")+". Falls ein anderer Ort gemeint ist, bitte die PLZ ergänzen.";
  }
  if(standort?.genauigkeit==="ort" && h.startsWith("Die Koordinate ist nicht hausgenau")){
    if (standort.quelle==="local") {
      const area=standort.adressdaten?.geometry_method==="vg25_plz_intersection_point"?"Gemeinde- und PLZ-Gebiet":"Gemeindegebiet";
      return "Für diese Suche wurde ein repräsentativer Punkt im "+area+" verwendet, keine Hauskoordinate. Für eine adressgenaue Prüfung bitte Straße und Hausnummer ergänzen.";
    }
    return "Für diese Suche wurde der Ortsmittelpunkt verwendet. Für eine adressgenaue Prüfung können Sie Straße und Hausnummer ergänzen.";
  }
  return h;
}
function popupListe(v) {
  return (Array.isArray(v) ? v : [v]).filter(x => typeof x === "string" && x.trim());
}
function istPvogPopupStelle(p) {
  return p.quelle === "Portalverbund (PVOG)" && ["Zuständige Stelle", "Zuständige Stelle und Ansprechpunkt"].includes(p.rolle);
}
function popupQuellenname(id) {
  if (id === "gemfa_vg25") return "BKG VG25 / BZSt GEMFA";
  if (String(id || "").startsWith("bzb_")) return "BKG – BZB Open";
  if (String(id || "").startsWith("vg25_")) return "BKG VG25";
  return id || "";
}
function popupWebLink(url, label, primary = false) {
  try {
    const u = new URL(url);
    if (!["http:", "https:"].includes(u.protocol)) return null;
    return el("a", {href:u.href, target:"_blank", rel:"noopener noreferrer", class:"popup-action" + (primary?" primary":""), text:label});
  } catch { return null; }
}
function popupZeitenBlock(zeiten) {
  if(zeiten.length===1)return el("p",{text:zeiten[0]});
  return el("ul",{class:"zeiten popup-zeiten"},...zeiten.map(z=>el("li",{text:z})));
}
function popupKontakt(box, label, values, scheme) {
  for (const v of popupListe(values)) {
    const addr = scheme === "tel" ? v.split("(")[0].replace(/[^0-9+]/g, "") : v.split(/\s/)[0];
    const valid = scheme === "tel" ? /^\+?[0-9]+$/.test(addr) : /^[^\s@?]+@[^\s@?]+\.[^\s@?]+$/.test(addr);
    box.append(el("p", {}, el("strong", {text:label+": "}), valid ? el("a", {href:scheme+":"+addr, text:v}) : v));
  }
}
function popupOnline(d, extra = []) {
  const det=d?.leistung?.details;
  const links = [...(det?.fallback ? [] : (det?.online?.links || [])), ...[]];
  const unique = new Map();
  for (const o of links) {
    if (!o || typeof (o.uri||o.url) !== "string") continue;
    const url=o.uri||o.url;
    if (!unique.has(url)) unique.set(url, {uri:url, titel:o.titel||"Online zur Leistung"});
  }
  return [...unique.values()];
}
function geocoderLabel(quelle) {
  const name=String(quelle||"").trim().toLowerCase();
  return name==="nominatim"?"Nominatim":name==="photon"?"Photon":name==="local"?"Eigene Adresssuche":null;
}
function quellenBadge(label) {
  return el("span",{class:"badge quelle-bestaetigt",text:label});
}
function kartenPopup(p, kontext, typ, geoDetails = null) {
  const box = el("div", {class:"citizen-popup"});
  const pvog = istPvogPopupStelle(p);
  const title = typ === "area" ? (p.authority_name||p.name||"Zuständigkeitsgebiet").replace(/,\s*Stadt\s*$/i,"") : p.name||p.authority_name||"Unbenannte Stelle";
  const kicker = typ === "area" ? "Räumlicher Zuständigkeitsbereich" : typ === "origin" ? "Ihr Anfrageort" : pvog ? "Fachlich zuständige Stelle" : "Weitere Stelle / Ansprechpunkt";
  if(!kontext.ohneKicker)box.append(el("div",{class:"popup-kicker quellen-zeile"},kicker,pvog?quellenBadge("PVOG"):null));
  const geoLabel=typ==="origin"?geocoderLabel(p.quelle):null;
  box.append(el("div",{class:"quellen-zeile"},el("strong",{class:"popup-title",text:title}),typ==="area"&&p.derived_spatial_match?quellenBadge("Geodaten (abgeleitet)"):typ==="area"&&p.territorial_match_verified===true?quellenBadge("Geodaten"):geoLabel?quellenBadge(geoLabel):null));
  const service = kontext.leistung?.titel || kontext.anliegen;
  if (typ === "area") {
    if(p.territorial_match_verified!==true)box.append(el("p",{class:"popup-note",text:"Räumliche Zuordnung nicht bestätigt."}));
    if (service) box.append(el("p",{text:"Anliegen: "+service}));
    if(p.territorial_match_verified===true&&!kontext.pvogBestaetigt)box.append(el("p",{class:"popup-note",text:"Räumliche Zuordnung; fachliche Zuständigkeit nicht über PVOG bestätigt."}));
    const source=popupQuellenname(p.source_id||p.quelle);
    if (source) box.append(el("p",{class:"popup-note",text:"Quelle: "+source}));
    if (geoDetails) {
      const button=el("button",{type:"button",class:"popup-source-link",text:"Geodaten und Lizenzinformationen"});
      button.addEventListener("click",()=>{geoDetails.open=true;geoDetails.scrollIntoView({block:"nearest"});});
      box.append(button);
    }
    return box;
  }
  if (typ === "origin") {
    if(service)box.append(el("p",{text:"Anliegen: "+service}));
    const precision={ort:"Ort",strasse:"Straße",hausnummer:"Hausnummer",adresse:"Adresse"};
    if(p.genauigkeit)box.append(el("p",{text:"Adressgenauigkeit: "+(precision[p.genauigkeit]||p.genauigkeit)}));
    if(p.genauigkeit==="ort"||p.genauigkeit==="strasse")box.append(el("p",{class:"popup-note",text:"Für eine genauere Zuständigkeitsprüfung bitte Straße und Hausnummer angeben."}));
    return box;
  }
  if(p.adresse&&!kontext.gemeinsamerStandort)box.append(el("p",{text:p.adresse}));
  popupKontakt(box,"Telefon",p.telefon,"tel");popupKontakt(box,"E-Mail",p.email,"mailto");
  const hours=popupListe(p.oeffnungszeiten).map(v=>/^Alle Ämter sind für den Publikumsverkehr nach Terminvereinbarung geöffnet\.?$/i.test(v.trim())?"Publikumsverkehr nach Terminvereinbarung.":v);
  if(hours.length){
    box.append(el("p",{},el("strong",{text:"Öffnungszeiten"})));
    if(kontext.ohneKicker)box.append(popupZeitenBlock(hours));
    else box.append(el("p",{text:hours.join(" · ")}));
  }
  const actions=el("div",{class:"popup-actions"});
  if(pvog&&!kontext.gemeinsamerStandort)for(const o of (kontext.onlinedienste||[]).slice(0,3)){
    const a=popupWebLink(o.uri||o.url,o.titel||"Online zur Leistung",true);if(a)actions.append(a);
  }
  if(!kontext.gemeinsamerStandort&&p.adresse&&p.besuchbar!==false&&String(p.adresstyp||"").toLowerCase()!=="postanschrift"){
    const params=new URLSearchParams({api:"1",destination:p.adresse});
    if(kontext.standort&&Number.isFinite(kontext.standort.lat)&&Number.isFinite(kontext.standort.lon))params.set("origin",kontext.standort.lat+","+kontext.standort.lon);
    const a=popupWebLink("https://www.google.com/maps/dir/?"+params,"Route planen");if(a)actions.append(a);
  }
  for(const url of popupListe(p.web).slice(0,3)){const a=popupWebLink(url,"Webseite der Stelle");if(a)actions.append(a);}
  if(actions.childElementCount)box.append(actions);
  if(p.quelle&&!pvog)box.append(el("p",{class:"popup-note",text:"Quelle: "+popupListe(p.quelle).join(", ")}));
  const orgs=p.organisationen||[];
  if(orgs.length>1){
    const details=el("details",{},el("summary",{text:"Weitere Organisationseinheiten am selben Standort ("+(orgs.length-1)+")"}));
    for(const org of orgs.slice(1)){
      const einheit=el("div",{class:"standort-organisation"},el("strong",{text:org.name||"Organisationseinheit"}));
      popupKontakt(einheit,"Telefon",org.telefon,"tel");popupKontakt(einheit,"E-Mail",org.email,"mailto");
      const zeiten=popupListe(org.oeffnungszeiten);
      if(zeiten.length&&JSON.stringify(zeiten)!==JSON.stringify(popupListe(p.oeffnungszeiten))){einheit.append(el("p",{},el("strong",{text:"Öffnungszeiten"})),popupZeitenBlock(zeiten));}
      for(const url of popupListe(org.web).filter(u=>!popupListe(p.web).includes(u))){const a=popupWebLink(url,"Webseite der Organisation");if(a)einheit.append(a);}
      if(org.quelle!==p.quelle&&org.quelle)einheit.append(el("p",{class:"popup-note",text:"Quelle: "+popupListe(org.quelle).join(", ")}));
      details.append(einheit);
    }
    box.append(details,el("p",{class:"popup-note",text:orgs.length+" Organisationen · 1 Standort"}));
  }
  return box;
}
// --- Ende Karten-Popups ---

// --- Adressvorschläge (nur Photon) ----------------------------------------------------------------------------
function geocoder() { return form.elements.geocoder.value; }
let timer = null, letzteAnfrage = 0;
adresse.addEventListener("input", () => {
  gewaehlt = null;
  clearTimeout(timer);
  const nr = ++letzteAnfrage;
  const provider = geocoder(), query = adresse.value.trim();
  schliessen();
  if (!["photon","local"].includes(provider) || query.length < 3) return;
  timer = setTimeout(async () => {
    try {
      const r = await fetch("/api/vorschlaege?q=" + encodeURIComponent(query) + "&geocoder=" + encodeURIComponent(provider));
      const d = await r.json();
      if (nr === letzteAnfrage && geocoder() === provider && adresse.value.trim() === query && document.activeElement === adresse)
        zeigeVorschlaege(d.vorschlaege || []);
    } catch { if (nr === letzteAnfrage) schliessen(); }
  }, 300);
});
function zeigeVorschlaege(v) {
  liste.replaceChildren(...v.map((s, i) => {
    const li = el("li", { role: "option", id: "v" + i, text: s.label || s.text });
    if (Array.isArray(s.alternative_suggestions) && s.alternative_suggestions.length) {
      // Keep selection text unchanged; disclose grouped candidates on hover
      // and to assistive technology, including source attribution.
      const alternatives = s.alternative_suggestions.map(a =>
        a.text + (a.address_inventory === "osm" ? " · OSM · " + (a.attribution || a.license || "") : " · Landesbestand")
      );
      const hint = "Ähnliche Adressangaben (mögliche Dubletten): " + alternatives.join("; ");
      li.title = hint;
      li.setAttribute("aria-label", (s.label || s.text) + ". " + hint);
    }
    li.addEventListener("mousedown", (e) => { e.preventDefault(); waehle(s); });
    return li;
  }));
  liste._daten = v; auswahl = -1;
  liste.hidden = v.length === 0;
}
function waehle(s) { ++letzteAnfrage; gewaehlt = s; adresse.value = s.text; schliessen(); }
function schliessen() { liste.hidden = true; liste.replaceChildren(); auswahl = -1; }
adresse.addEventListener("keydown", (e) => {
  if (liste.hidden) return;
  const n = liste.children.length;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    auswahl = (auswahl + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
    [...liste.children].forEach((li, i) => li.setAttribute("aria-selected", i === auswahl));
  } else if (e.key === "Enter" && auswahl >= 0) {
    e.preventDefault(); waehle(liste._daten[auswahl]);
  } else if (e.key === "Escape") schliessen();
});
adresse.addEventListener("blur", () => setTimeout(schliessen, 100));
form.elements.geocoder.forEach((r) => r.addEventListener("change", () => { gewaehlt = null; clearTimeout(timer); ++letzteAnfrage; schliessen(); }));

// --- Lade-Animation (Amtsstempel mit wechselnden Sprüchen) ---------------------------------------------------
const SPRUECHE = [
  "Anliegen wird zugeordnet …", "Akten werden gewälzt …", "Stempelkissen wird nachgetränkt …",
  "Formular in dreifacher Ausfertigung wird angelegt …", "Zuständigkeit wird geprüft …",
  "Wartemarke Nr. 4711 wird gezogen …", "Amtsschimmel wird gesattelt …", "Aktenzeichen wird vergeben …",
  "Kaffee für die Sachbearbeitung wird gekocht …", "Adresse wird auf der Karte gesucht …",
  "Zuständigkeitsflächen werden ausgemessen …", "Umlaufmappe macht die Runde …",
];
function ladeAnimation() {
  const spruch = el("p", { class: "spruch", text: SPRUECHE[0] });
  const szene = el("div", { class: "stempel-szene", role: "status" },
    el("div", { class: "buehne", "aria-hidden": "true" },
      el("div", { class: "papier" }), el("div", { class: "abdruck", text: "ERLEDIGT" }),
      el("div", { class: "stempel" }, el("div", { class: "griff" }), el("div", { class: "hals" }), el("div", { class: "platte" }))),
    spruch);
  out.replaceChildren(szene);
  let i = 0;
  const t = setInterval(() => {
    spruch.classList.add("weg");
    setTimeout(() => { i = (i + 1 + Math.floor(Math.random() * 2)) % SPRUECHE.length; spruch.textContent = SPRUECHE[i];
                       spruch.classList.remove("weg"); }, 250);
  }, 1600);
  return () => clearInterval(t);
}

// --- Suche ------------------------------------------------------------------------------------------------------
form.addEventListener("submit", (e) => { e.preventDefault(); suche(); });

async function suche(kategorie) {
  const body = { anliegen: $("anliegen").value.trim(), adresse: adresse.value.trim(), geocoder: geocoder() };
  if (kategorie) body.kategorie = kategorie;
  if (body.geocoder === "photon" && gewaehlt && gewaehlt.text === body.adresse) { body.lat = gewaehlt.lat; body.lon = gewaehlt.lon; }
  los.disabled = true; los.textContent = "Suche läuft …";
  const stoppen = ladeAnimation();
  try {
    const r = await fetch("/api/suche", { method: "POST", headers: { "Content-Type": "application/json" },
                                          body: JSON.stringify(body) });
    const d = await r.json();
    if (!r.ok) throw new Error(d.fehler || "HTTP " + r.status);
    await zeige(d);
  } catch (err) {
    out.replaceChildren(el("p", { class: "fehler", text: "Die Suche ist fehlgeschlagen: " + err.message }));
  } finally {
    stoppen();
    los.disabled = false; los.textContent = "Zuständige Behörde finden";
  }
}

async function zeige(d) {
  const teile = [];
  const ergaenzungen = [];
  const geoDetails = new Map();
  let popupKontext = {...d, onlinedienste: popupOnline(d)};
  const kat = d.kategorie || {};
  let zeigeOnline;
  if (d.leistung && d.leistung.titel) {
    const det = d.leistung.details || {};
    const original = det.fallback ? null : det.portal?.[0]?.uri;
    const zeile = el("p", {class: "meta"},
      el("b", {text: "Leistung: "}),
      original ? link(original, d.leistung.titel) : d.leistung.titel);
    const onlineMarke = el("span", { class: "badge amtlich", text: "auch online möglich" });
    zeigeOnline = () => {
      if (!onlineMarke.parentNode) zeile.append(onlineMarke);
    };
    if (det.gefunden && !det.fallback && det.online?.moeglich) zeigeOnline();
    teile.push(zeile);
    const angefragt = ($("anliegen").value || "").toLocaleLowerCase("de-DE");
    if (/vorläufig/.test(d.leistung.titel.toLocaleLowerCase("de-DE")) && !/vorläufig/.test(angefragt)) {
      teile.push(el("p", { class: "fehler", text: "Achtung: Die gefundene Leistung betrifft einen vorläufigen Personalausweis. Bitte prüfen, ob dies dem gewünschten Anliegen entspricht." }));
    }
    if (det.gefunden) teile.push(leistungsDetails(det));


  }
  const sourceLabel = {fallkatalog:"Fall-Katalog",pvog_organisation:"PVOG (abgeleitet)",matcher:"FIM/PVOG (abgeleitet)",vorgegeben:"Ausgewählt",themenhinweis:"Stichwortzuordnung"}[kat.quelle];
  const fallBadge = sourceLabel ? el("span", {class:"badge",text:sourceLabel,title:QUELLE_TEXT[kat.quelle][0]}) : null;
  teile.push(el("p",{class:"meta behoerdenart"},el("b",{text:"Behördenart: "}),kat.label||kat.id||(d.status==="kategorie_mehrdeutig"?"Mehrdeutig – bitte auswählen":"Nicht ermittelt"), fallBadge));
  if (d.standort) {
    const s = d.standort;
    const geoLabel=geocoderLabel(s.quelle);
    teile.push(el("p", { class: "meta anfrageort" }, el("b", { text: "Ihr Anfrageort: " }), s.anzeige_name || `${s.lat.toFixed(5)}, ${s.lon.toFixed(5)}`, geoLabel?" ":null, geoLabel?quellenBadge(geoLabel):null));
  }
  const technik = el("details", { class: "leistung" }, el("summary", { text: "Datenquellen, Leistungskennungen und Lizenzinformationen" }));
  const technischeEintraege = new Set();

  const technikTabelle = el("table", {
    class: "technik-tabelle"
  });

  technik.append(
    el("h4", {text: "Leistung und Zuordnung"}),
    technikTabelle
  );
  const info = (label, value) => {
    if (value == null || value === "") return;
    const key = label + ": " + value;
    if (technischeEintraege.has(key)) return;
    technischeEintraege.add(key);
    technikTabelle.append(el("tr", {},
      el("td", {text: label}),
      el("td", {text: value})
    ));
  };
  info("LeiKa-Schlüssel", d.leistung?.leistungsschluessel);
  info("Erkannte Leistung", d.leistung?.titel);
  info("Behördenart", kat.label || kat.id);
  info("Quelle der Behördenart", kat.quelle ? (QUELLE_TEXT[kat.quelle]?.[0] || kat.quelle) : null);
  info("Geocoding", d.standort?.quelle);
  const ad = d.standort?.adressdaten;
  if (ad) {
    info("Adressquelle", ad.quelle);
    info("Adresslizenz", ad.lizenz);
    if (ad.address_inventory === "osm") {
      info("Adressherkunft", "OpenStreetMap · ergänzende, nicht amtliche Adresse");
      info("OSM-Objekt", ad.source_id);
      if (ad.address_designator === "addr:place") {
        info("Adressbezeichnung", ad.addr_place);
        info("Adressbezeichnungsmethode", "OSM addr:place (keine Straßenbezeichnung)");
      }
      info("Adresspunkt-Methode", ad.geometry_method);
    }
    if (ad.ort_method === "vg25_municipality_search_alias") {
      info("Ortsangabe", "Geografischer Gemeindename aus BKG VG25; keine postalische Ortsangabe");
      info("VG25-Import", ad.locality_vg25_run_id);
      info("Ortsreferenz-Lizenz", ad.ort_license);
      info("Ortsreferenz-Quellenangabe", ad.ort_attribution);
    }
    if (ad.ort_method === "vg25_verified_administrative_suffix_alias") {
      info("Ortsname im Originalbestand", ad.ort_source_name);
      info("Ortsnamensuche", "Verwaltungszusatz anhand BKG VG25 und AGS normalisiert");
      info("VG25-Import", ad.ort_alias_vg25_run_id);
      info("Ortsreferenz-Lizenz", ad.ort_alias_license);
      info("Ortsreferenz-Quellenangabe", "© BKG (Jahr des Datenbezugs) CC BY 4.0, Datenquellen: https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg25.pdf");
    }
    info("Datenstand Adresse", ad.datenstand);
    info("AGS/ARS", [ad.ags, ad.ars].filter(Boolean).join(" / "));
    info("PLZ-Methode", ad.postal?.plz_method);
    if (ad.postal?.plz_method === "osm_point_in_polygon") info("PLZ-Herkunft", "Räumlich abgeleitet (nicht amtlich)");
    info("PLZ-Quelle", ad.postal?.plz_source);
    info("PLZ-Referenz", ad.postal?.plz_reference_version);
    info("PLZ-Lizenz", ad.postal?.plz_license);
  }
  const ergebnisTitel = el("h2", { text: d.ueberschrift || "Kein Ergebnis" });
  teile.push(ergebnisTitel);

  if (d.status === "kategorie_mehrdeutig" && (kat.kandidaten || []).length) {
    const box = el("div", {}, el("p", { class: "meta", text: "Bitte wählen Sie die passende Behördenart:" }));
    for (const k of kat.kandidaten.slice(0, 5)) {
      const b = el("button", { type: "button", class: "chip", text: k.id });
      b.addEventListener("click", () => suche(k.id));
      box.append(b);
    }
    teile.push(box);
  }


  let pvogStellen = [];
  const z = d.zustaendigkeit || {};

  const treffer = z.matches || [];
  const detailsCache = new Map();
  if (d.standort && d.leistung?.leistungsschluessel) {
    // Dieselbe amtliche Detailabfrage wie bisher, jedoch vor dem Rendern der
    // räumlichen Treffer. Kein zweiter Abruf für die Fallback-Darstellung.
    const kandidaten = treffer.some(m=>m.derived_spatial_match) ? [{authority_name:kat.label || kat.id || ""}] : treffer.slice(0, 3);
    if (!kandidaten.length) kandidaten.push({authority_name:kat.label || kat.id || ""});
    const alle = new Map(), online = [];
    for (const m of kandidaten) {
      const g = await ladeBehoerdenDetails(m,d.standort,d.leistung.leistungsschluessel,d.leistung.titel);
      detailsCache.set(m,g);
      if (!g) continue;
      info("ARS", g.ars);
      info("PVOG-Leistungs-ID", g.pvog_leistung_id);
      if(g.organisationsabfrage)info("PVOG-Organisationsabfrage",`${g.organisationsabfrage.abgerufen}/${g.organisationsabfrage.erwartet}${g.organisationsabfrage.vollstaendig?"":" (unvollständig)"}`);
      if (g.hessen_leistung) {
        info("Hessen-Leistungs-ID", g.hessen_leistung.id);
        info("Hessen-Zuordnung", g.hessen_leistung.zuordnung_vorhanden ? "vorhanden" : "nicht vorhanden");
      }
      info("Räumliche Datenbasis",m.source_id);
      online.push(...(g.online_dienste || []));
      for (const f of (g.fachstellen?.length ? g.fachstellen : (g.fachstelle ? [g.fachstelle] : []))) {
        if (!istPvogPopupStelle(f)) continue;
        const key=JSON.stringify([f.organisation_id||normalName(f.name),normalAdresse(f.adresse),standortKoordinaten(f)]);
        if (!alle.has(key)) alle.set(key,f);
      }
    }
    pvogStellen=[...alle.values()];
    popupKontext={...d,onlinedienste:popupOnline(d,online)};
    if(popupKontext.onlinedienste.length)zeigeOnline?.();
  }

  const gemfa=d.gemfa_adresse;
  if(gemfa){
    const msgs={ortsuebersicht:"Alle verfügbaren Finanzamtsgebiete am Ort; bitte Straße und Hausnummer ergänzen.",adresse_erforderlich:"Bitte Straße, Hausnummer und PLZ ergänzen.",rohexport_fehlt:"GEMFA-Rohexport lokal nicht verfügbar.",rohexport_nicht_lesbar:"GEMFA-Rohexport nicht lesbar.",keine_adressregel:"Keine passende Adressregel gefunden.",adresskandidaten:"Mögliche Finanzämter nach allgemeinen Adressregeln.",adressregel_eindeutig:"Eindeutige allgemeine Adresszuordnung; Sonderzuständigkeiten nicht geprüft."};
    info("GemFA",msgs[gemfa.status]||"Keine eindeutige Zuordnung.");
    technik.append(el("a",{class:"navi",href:gemfa.url,target:"_blank",rel:"noopener",text:"Amtliche Finanzamtsuche"}));
    const names=new Set((gemfa.kandidaten||[]).map(f=>normalName(f.name)));
    let matched=[];
    if(names.size){
      const vorher=pvogStellen;
      try{
        const r=await fetch("/api/abgleich",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({gemfa_adresse:gemfa,stellen:vorher})});
        if(!r.ok)throw Error("Abgleich");
        const ab=await r.json();matched=ab.stellen||[];
        info("Abweichende PVOG-Stellen",(ab.abweichende||[]).map(f=>f.name).join(" · "));
      }catch{info("PVOG-Abgleich","Abgleich nicht verfügbar; keine Fachstellen angezeigt.");}
      pvogStellen=matched;
    }
    if(matched.length){info("PVOG-Abgleich","Anzeige auf übereinstimmende GemFA-Adresskandidaten eingegrenzt.");pvogStellen=matched;}
    else if(names.size){info("PVOG-Abgleich","Keine Namensübereinstimmung mit den angezeigten PVOG-Stellen; keine fachliche Bestätigung.");}
    if(names.size||gemfa.status==="adresse_erforderlich"){
      const gb=el("div",{class:"meta"});
      gb.append(el("b",{text:"Adressbezogene Finanzamtszuordnung: "}),quellenBadge("GemFA"));
      gb.append(el("p",{text:msgs[gemfa.status]}));
      for(const f of gemfa.kandidaten||[])gb.append(el("p",{text:f.name+(f.bufa_nr?" (BuFaNr "+f.bufa_nr+")":"")}));
      teile.push(gb);
    }
  }
  const gemfaAktiv=Boolean(gemfa?.kandidaten?.length);
  const fachlicheGruppen=gruppiereStandorte(pvogStellen);
  const ergebnisBlock=el("section",{class:"zust-ergebnis"});
  if (pvogStellen.length) {
    ergebnisTitel.textContent = gemfa?.status==="ortsuebersicht" ? "Mögliche zuständige Stellen" : "Zuständige Stelle";
    info("Fachliche Quelle","Portalverbund (PVOG)");
    info("PVOG-Organisationen",pvogStellen.length);
    info("Behördenstandorte (gruppiert)",fachlicheGruppen.filter(f=>f.adresse&&standortKoordinaten(f)&&f.besuchbar!==false&&String(f.adresstyp||"").toLowerCase()!=="postanschrift").length);
    info("Anzeigepriorität","Spezifischere Organisation zuerst; keine amtliche Rangfolge.");
    const fachBlock=el("div",{class:"zust-fach"},el("h3",{class:"quellen-zeile"},gemfa?.status==="ortsuebersicht"?"Fachlich zugeordnete Stellen (Ortsübersicht)":"Fachlich zuständige Stelle",quellenBadge("PVOG")));
    for (const f of fachlicheGruppen) {
      fachBlock.append(el("div",{class:"behoerde"},kartenPopup(f,{...popupKontext,ohneKicker:true},"office")));
    }
    ergebnisBlock.append(fachBlock);
    teile.push(ergebnisBlock);
  } else {
    if(kat.id)info("Einordnung","Behördenart dient der Suche; eine fachliche PVOG-Zuordnung wurde nicht ermittelt.");
    if(treffer.length)teile.push(el("h2",{text:"Räumlicher Zuständigkeitsbereich"}));
  }
  const gebietsBlock=el("div",{class:"zust-gebiet"});
  if(pvogStellen.length){
    gebietsBlock.append(el("h3",{text:"Räumlicher Zuständigkeitsbereich"}));
    if(!treffer.length)gebietsBlock.append(el("p",{class:"quelle",text:"Keine belegte Zuständigkeitsfläche verfügbar."}));
    ergebnisBlock.prepend(gebietsBlock);
  }

  for (const m of (treffer.some(m=>m.derived_spatial_match) ? treffer : treffer.slice(0, 5))) {
    const k = m.kontakt || {};
    const statusMarke = el("span", { class: "status" });
    const karteEintrag = el("div", { class: pvogStellen.length ? "gebiet-eintrag" : "behoerde" }, el("div",{class:"quellen-zeile"},el(pvogStellen.length?"strong":"h3", { text: gebietsAnzeige(m) }),m.derived_spatial_match?quellenBadge("Geodaten (abgeleitet)"):m.territorial_match_verified===true?quellenBadge("Geodaten"):null,m.match_type==="pvog_ars_boundary"?quellenBadge("PVOG-ARS"):null,statusMarke));
    if (!pvogStellen.length && k.adresse) karteEintrag.append(el("p", {
      class: "verwaltungsanschrift",
      text: k.adresse
    }));
    if (!pvogStellen.length && k.telefon) karteEintrag.append(el("p", {}, "Tel. ", el("a", { href: "tel:" + k.telefon.replace(/[^\d+]/g, ""), text: k.telefon })));
    if (!pvogStellen.length && k.email) karteEintrag.append(el("p", {}, el("a", { href: "mailto:" + k.email, text: k.email })));
    if (!pvogStellen.length && k.web) karteEintrag.append(el("p", {}, link(k.web, "Webseite")));
    const dist = entfernung(m.distance_m);
    if (!pvogStellen.length && dist) karteEintrag.append(el("p", { class: "quelle", text: dist }));
    const hinweise = el("ul", { class: "hinweise" });
    const leistungsportal = d.leistung?.details?.portal?.[0];

    if (m.source_id) {
      // Räumlicher Verwaltungsstellen-Treffer ist kein Nachweis der fachlichen Zuständigkeit.
      // Die Geodatenquelle ist getrennt von der Hintergrundkarte (TopPlusOpen) auszuweisen.
      const fachfremderLink = m.source_id === "gemfa_vg25" &&
        /bzst\.de\/DE\/Service\/Behoerdenwegweiser\/Finanzamtsuche/i.test(m.evidence_url || "");
      const beleg = fachfremderLink ? null : m.evidence_url;
      const quellenNamen = {
        bzb_jobcenter: "BKG – Behördenzuständigkeitsbereiche Open (BZB-Open), Layer bzb-open:ba_jobcenter",
        bzb_geschaeftsstelle: "BKG – Behördenzuständigkeitsbereiche Open (BZB-Open), Layer bzb-open:ba_geschaeftsstellen",
        bzb_arbeitsagentur: "BKG – Behördenzuständigkeitsbereiche Open (BZB-Open), Layer bzb-open:ba_arbeitsagenturen",
        bzb_regionaldirektion: "BKG – Behördenzuständigkeitsbereiche Open (BZB-Open), Layer bzb-open:ba_regionaldirektionen",
        bzb_amtsgericht: "BKG – Behördenzuständigkeitsbereiche Open (BZB-Open), Layer bzb-open:gerichte_amtsgerichte",
        bzb_landgericht: "BKG – Behördenzuständigkeitsbereiche Open (BZB-Open), Layer bzb-open:gerichte_landgerichte",
        bzb_oberlandesgericht: "BKG – Behördenzuständigkeitsbereiche Open (BZB-Open), Layer bzb-open:gerichte_oberlandesgerichte",
      };
      const istBzbOpen = String(m.source_id).startsWith("bzb_");
      const quelle = (z.configured_sources || []).find(q => q.source_id === m.source_id || (m.source_id === "gemfa_vg25" && q.source_id === "vg25_gem"));
      const quellenName = quellenNamen[m.source_id] || (m.source_id === "gemfa_vg25" ? "BKG VG25 / BZSt GEMFA" : null) || (istBzbOpen
        ? "BKG – Behördenzuständigkeitsbereiche Open (BZB-Open), Layer: " + m.source_id
        : m.source_id);
      const bzbProduktseite = "https://gdz.bkg.bund.de/index.php/default/behoerdenzustaendigkeitsbereiche-open-bzb-open.html";
      const datenquelle = el("li", {}, el("b", { text: "Geodatenquelle: " }),
        quellenName, m.territorial_match_verified === true ? " – räumlicher Treffer durch Punkt-in-Fläche-Prüfung" : " – räumlicher Kandidat, nicht als Zuständigkeit bestätigt",
        quelle?.endpoint ? el("p", { class: "quelle" }, "Dienst: ", link(quelle.endpoint, quelle.endpoint)) : null,
        quelle?.layer ? el("p", { class: "quelle", text: "Layer: " + quelle.layer }) : null,
        istBzbOpen ? el("p", { class: "quelle" },
          "Produkt und Datenbereitstellung: ", link(bzbProduktseite, "BKG – Behördenzuständigkeitsbereiche Open (BZB-Open)"),
          " · WFS: ", link("https://sgx.geodatenzentrum.de/wfs_bzb_open", "wfs_bzb_open")) : null,
        m.attribution ? sichtbarerQuellenvermerk(m.attribution) : null,
        m.license ? el("p", { class: "quelle", text: "Lizenz: " + m.license }) : null,
        m.fetched_at ? el("p", { class: "quelle", text: "Datenabruf: " + new Date(m.fetched_at).toLocaleDateString("de-DE") }) : null,
        beleg ? el("span", {}, link(beleg, "Fachliche Quelle / Dokumentation öffnen")) : null);
      hinweise.append(datenquelle);
      hinweise.append(el("li", { class: "quelle", text: "Die Kartenhintergrundkarte ist unabhängig davon TopPlusOpen (BKG)." }));
    }
    const extra = el("div", { class: "extra" });
    const navi = el("a", { class: "navi", target: "_blank", rel: "noopener", href: navigationsLink(m, null, d.standort),
                           text: "Route in Google Maps" });
    if(m.match_type==="pvog_ars_boundary" && m.territorial_match_verified===true){
      karteEintrag.append(el("p",{class:"quelle",text:"Ermittelt anhand der Zuständigkeitsangaben aus PVOG und der Verwaltungsgebiete des BKG (VG25)."}));
      info("Räumliche Zuordnung", PVOG_ARS_METHODENHINWEIS);
    }
    if(pvogStellen.length){
      // Eine Verwaltungsgebietszuordnung ist keine zweite fachliche Anlaufstelle.
      if(m.territorial_match_verified!==true)karteEintrag.append(el("p",{class:"quelle",text:m.scope==="ort"?"Abgeleitetes Gebiet der Ortsübersicht; keine Einzelfallzuständigkeit.":"Räumlicher Kandidat; Gebietszuordnung nicht bestätigt."}));
      info("Räumliche Zuordnung", "Gebietszuordnung ist keine Bestätigung der Einzelfallzuständigkeit.");
    }else if(!gemfaAktiv && !m.derived_spatial_match && m.match_type!=="pvog_ars_boundary"){
      karteEintrag.append(extra,navi);
      if(teile.filter(t=>t.classList&&t.classList.contains("behoerde")).length<3)
        zusatzinfos(m,extra,hinweise,navi,d.standort,statusMarke,(d.leistung||{}).leistungsschluessel,zeigeOnline,(d.leistung||{}).titel,info,popupKontext,detailsCache);
    }
    hinweise.hidden = !hinweise.childElementCount;
    if(m.territorial_match_verified===true&&!pvogStellen.length&&d.leistung?.leistungsschluessel)karteEintrag.append(el("p",{class:"quelle",text:"Fachlich zuständige Stelle nicht über PVOG bestätigt."}));
    if(pvogStellen.length)gebietsBlock.append(karteEintrag);else teile.push(karteEintrag);
    technik.append(el("h4",{text:"Geodaten: "+gebietsAnzeige(m)}),hinweise);
    geoDetails.set(m,technik);
  }
  if (treffer.length > 5) teile.push(el("p", { class: "meta", text: `… und ${treffer.length - 5} weitere` }));
  if (d.fehler) teile.push(el("p", { class: "fehler", text: d.fehler }));
  const relevanteHinweise = (d.hinweise || [])
    .filter(h => !(pvogStellen.length &&
      h.startsWith("Nahegelegener Standort.")))
    .map(h => ortsHinweis(h,d.standort));

  const technischeHinweise = relevanteHinweise.filter(h =>
    h.startsWith("Keine eigene Fläche für") || h === PVOG_ARS_METHODENHINWEIS);

  for (const h of technischeHinweise) {
    info("Räumliche Zuordnung", h);
  }

  const buergerHinweise = relevanteHinweise.filter(h => h !== PVOG_ARS_METHODENHINWEIS).map(h => {
    if (h.startsWith("Keine eigene Fläche für")) {
      return "Die räumliche Zuordnung basiert auf dem " +
        "Zuständigkeitsgebiet der allgemeinen Verwaltung. " +
        "Eine eigene Fläche der Fachstelle liegt nicht vor.";
    }
    return h;
  });

  if (buergerHinweise.length) {
    teile.push(el("h3", {text: "Hinweise zur Zuständigkeit"}));
    teile.push(el("div", {
      class: "kompakte-hinweise"
    }, ...buergerHinweise.map(h =>
      el("p", {text: h}))));
  }

  if(d.finanzamtsgebiete_de){
    const f=d.finanzamtsgebiete_de;
    const block=el("details",{class:"leistung"},el("summary",{text:"Finanzamtszuständigkeitsgebiete Deutschland – Geodaten"}));
    block.append(el("p",{text:"Bundesweiter Datenbestand (DEV); mögliche Abdeckungslücken."}));
    if(f.quality)block.append(el("p",{text:`Flächenabdeckung: ${Number(f.quality.coverage_percent).toFixed(2)} % · ${f.quality.n} Gebietsobjekte`}));
    block.append(el("p",{},el("a",{href:"/api/geodaten/finanzamtsgebiete.geojson",download:"finanzamtsgebiete-de.geojson",text:"GeoJSON herunterladen"})));
    block.append(el("p",{},link("/api/geodaten/finanzamtsgebiete.json","Metadaten und Qualitätsbericht")));
    teile.push(block);
  }
  if (ad?.address_inventory === "osm") {
    technik.append(el("p", {class:"quelle"}, "Adresse: ", link("https://www.openstreetmap.org/copyright", "© OpenStreetMap-Mitwirkende"), " · ", link("https://opendatacommons.org/licenses/odbl/1-0/", "ODbL 1.0")));
  }
  if (ad?.postal?.plz_method === "osm_point_in_polygon" && ad.postal.plz) {
    technik.append(el("p", {class:"quelle"}, "PLZ räumlich abgeleitet (nicht amtlich): ", link("https://www.openstreetmap.org/copyright", "© OpenStreetMap-Mitwirkende"), " · ", link("https://opendatacommons.org/licenses/odbl/1-0/", "ODbL 1.0")));
  }
  teile.push(technik);
  out.replaceChildren(...teile, ...ergaenzungen);
  karte.invalidateSize({pan:false});
  zeichne({...d,pvogBestaetigt:pvogStellen.length>0}, treffer, geoDetails);
  if (pvogStellen.length) {
    pvogStellen.forEach(stelle => fachstelleEinzeichnen(stelle, popupKontext));
    const bounds = L.latLngBounds([]);
    if (ebene.getBounds().isValid())
      bounds.extend(ebene.getBounds());
    if (fachstellenEbene.getBounds().isValid())
      bounds.extend(fachstellenEbene.getBounds());
    if (bounds.isValid())
      karte.fitBounds(bounds, {padding: [30, 30], maxZoom: 15});
  }
}

// --- Zusatzinfos über Google (Öffnungszeiten, genaue Anschrift) und Navigation ------------------------------------
function navigationsLink(m, g, standort) {
  const p = new URLSearchParams({ api: "1", travelmode: "transit" });
  const k = m.kontakt || {};
  if (k.adresse) {
    p.set("destination", k.adresse);
  } else if (g && g.gefunden && (g.adresse || g.place_id || g.lat == null)) {
    p.set("destination", g.adresse ? `${g.name || m.authority_name || ""}, ${g.adresse}` : (g.name || m.authority_name));
    if (g.place_id) p.set("destination_place_id", g.place_id);
  } else if (g && g.gefunden) {
    p.set("destination", `${g.lat},${g.lon}`);
  } else if (m.geometry && m.geometry.type === "Point") {
    p.set("destination", `${m.geometry.coordinates[1]},${m.geometry.coordinates[0]}`);
  } else {
    p.set("destination", m.authority_name || "");
  }
  if (standort) p.set("origin", `${standort.lat},${standort.lon}`);
  return "https://www.google.com/maps/dir/?" + p.toString();
}

// --- Geöffnet / geschlossen nach der Uhrzeit des Browsers ----------------------------------------------------
const WOCHENTAG = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"];
function oeffnungsStatus(intervalle, jetzt = new Date()) {
  if (!Array.isArray(intervalle) || intervalle.length !== 7) return null;
  const tag = (jetzt.getDay() + 6) % 7;                      // 0 = Montag
  const hm = String(jetzt.getHours()).padStart(2, "0") + ":" + String(jetzt.getMinutes()).padStart(2, "0");
  for (const [von, bis] of intervalle[tag]) {
    if (von <= hm && hm < bis) return { offen: true, text: bis === "24:00" ? (von === "00:00" ? "rund um die Uhr geöffnet" : "geöffnet bis Mitternacht") : `geöffnet bis ${bis} Uhr` };
  }
  const spaeter = intervalle[tag].filter(([von]) => von > hm).map(([von]) => von).sort()[0];
  if (spaeter) return { offen: false, text: `geschlossen · öffnet heute um ${spaeter} Uhr` };
  for (let i = 1; i <= 7; i++) {
    const t = (tag + i) % 7, erste = intervalle[t].map(([von]) => von).sort()[0];
    if (erste) return { offen: false, text: `geschlossen · öffnet ${i === 1 ? "morgen" : WOCHENTAG[t]} um ${erste} Uhr` };
  }
  return { offen: false, text: "geschlossen" };
}
function zeigeStatus(marke, intervalle) {
  const aktualisieren = () => {
    const s = oeffnungsStatus(intervalle);
    if (!s || !marke.isConnected) return false;
    marke.className = "status " + (s.offen ? "offen" : "zu");
    marke.textContent = s.text;
    marke.title = "Nach der Uhrzeit Ihres Geräts (" + new Date().toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" }) + " Uhr)";
    return true;
  };
  if (aktualisieren()) { const t = setInterval(() => { if (!aktualisieren()) clearInterval(t); }, 60000); }
}


function kompakteZeiten(zeiten) {
  if (zeiten.length === 1)
    return el("p", {text: zeiten[0]});

  if (zeiten.every(t =>
      /^(Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonntag):/.test(t))) {
    const tabelle = el("table", {
      style: "width:100%;border-collapse:collapse;font-size:0.92em"
    });

    for (const zeile of zeiten) {
      const i = zeile.indexOf(":");
      tabelle.append(el("tr", {},
        el("td", {
          style: "padding:3px 8px 3px 0;vertical-align:top",
          text: zeile.slice(0, i)
        }),
        el("td", {
          style: "padding:3px 0",
          text: zeile.slice(i + 1).trim()
        })
      ));
    }
    return tabelle;
  }

  return el("ul", {class: "zeiten"},
    ...zeiten.map(t => el("li", {text: t})));
}

async function ladeBehoerdenDetails(m,standort,leika,leistungName) {
  const z = m.zentrum || (standort ? { lat: standort.lat, lon: standort.lon } : null);
  let g;
  try {
    const r = await fetch("/api/behoerde-details", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: m.authority_name || "", adresse: (m.kontakt || {}).adresse || "", lat: z && z.lat,
                             lon: z && z.lon, punkt: !!(m.geometry && m.geometry.type === "Point"), leika: leika || null,
                              leistung_name: leistungName || null,
                             standort_lat: standort && standort.lat, standort_lon: standort && standort.lon,
                             web: (m.kontakt || {}).web || null,
                             ohne_zeiten: !!(m.amtlich && m.amtlich.oeffnungszeiten) }) });
    g = r.ok ? await r.json() : null;
  } catch { g = null; }
  return g;
}

async function zusatzinfos(m, ziel, hinweise, navi, standort, statusMarke, leika, zeigeOnline, leistungName, technischeInfo, popupKontext, detailsCache = new Map()) {
  ziel.append(el("p", { class: "quelle", text: "Öffnungszeiten werden geladen …" }));
  let g = detailsCache.has(m) ? detailsCache.get(m) : await ladeBehoerdenDetails(m,standort,leika,leistungName);
  ziel.replaceChildren();
  if (g) {
    technischeInfo("LeiKa-Schlüssel", leika);
    technischeInfo("ARS", g.ars);
    technischeInfo("PVOG-Leistungs-ID", g.pvog_leistung_id);
    if (g.hessen_leistung) {
      technischeInfo("Hessen-Leistungs-ID", g.hessen_leistung.id);
      technischeInfo("Hessen-Zuordnung", g.hessen_leistung.zuordnung_vorhanden ? "vorhanden" : "nicht vorhanden");
    }
    technischeInfo("Räumliche Datenbasis", m.source_id);
  }
  const a = m.amtlich || {};
  if (a.oeffnungszeiten) g = { ...(g || {}), verfuegbar: true, gefunden: true, oeffnungszeiten: a.oeffnungszeiten,
                               intervalle: a.intervalle, zeiten_quelle: a.zeiten_quelle, zeiten_text: a.zeiten_text };
  if (!g || !g.verfuegbar || (!g.gefunden && !g.hessen_leistung)) {
    hinweise.append(el("li", { text: "Fachliche Zuständigkeit nicht durch PVOG bestätigt; angezeigt wird eine räumlich zugeordnete Verwaltungsstelle." }));
    hinweise.append(el("li", { text: "Öffnungszeiten: bitte bei der jeweiligen Dienststelle prüfen." }));
    hinweise.hidden = false;
    return;
  }
  navi.href = navigationsLink(m, g, standort);
  const k = m.kontakt || {};
  if ((g.fachstellen || []).length || (g.fachstelle && g.fachstelle.name)) {
    const stellen = (g.fachstellen || []).length ? g.fachstellen : [g.fachstelle];
    // Gleiche Dienststellen aus PVOG und Hessen zusammenführen; PVOG-Kontaktdaten behalten.
    const normal = (name) => (name || "").toLocaleLowerCase("de-DE")
      .replace(/[^a-z0-9äöüß]+/g, " ").trim();
    const einzigartig = new Map();
    for (const stelle of stellen) {
      const key = JSON.stringify([stelle.organisation_id || normal(stelle.name),normalAdresse(stelle.adresse),standortKoordinaten(stelle)]);
      if (!key) continue;
      const alt = einzigartig.get(key);
      if (!alt || (alt.quelle !== "Portalverbund (PVOG)" && stelle.quelle === "Portalverbund (PVOG)")) {
        einzigartig.set(key, stelle);
      }
    }
    const prioritaet = (stelle) => {
      const n = normal(stelle.name);
      if (/zentrales bürgeramt|^bürgerbüro$|^zentrales bürgerbüro$/.test(n)) return 0;
      if (/^bürgeramt statistik und wahlen$/.test(n)) return 1;
      if (/außenstelle|ortsverwaltung/.test(n)) return 3;
      return 2;
    };
    const istPvogFachstelle = s => s.quelle === "Portalverbund (PVOG)" && ["Zuständige Stelle", "Zuständige Stelle und Ansprechpunkt"].includes(s.rolle);
    const geordnet = [...einzigartig.values()].map((stelle, i) => ({ stelle, i }))
      .sort((x, y) => Number(istPvogFachstelle(y.stelle)) - Number(istPvogFachstelle(x.stelle)) || prioritaet(x.stelle) - prioritaet(y.stelle) || x.i - y.i)
      .map(x => x.stelle);

    if (out.contains(ziel)) {
      for (const stelle of stellen) {
        fachstelleEinzeichnen(stelle, {...popupKontext, onlinedienste: popupOnline(popupKontext, [...(popupKontext.onlinedienste||[]), ...(g.online_dienste||[])])});
      }
    }

    const gruppen=gruppiereStandorte(geordnet);
    const anzeigen = (liste, container) => {
      for (const stelle of liste) {
        if(stelle.anzahl_organisationen>1){container.append(el("section",{class:"fachstelle"},kartenPopup(stelle,{...popupKontext,onlinedienste:popupOnline(popupKontext,[...(popupKontext.onlinedienste||[]),...(g.online_dienste||[])])},"office")));continue;}
        const fach = el("section", { class: "fachstelle" },
          el("h3", { text: istPvogFachstelle(stelle) ? "Fachlich zuständige Stelle (PVOG)" : "Weitere zugeordnete Stelle" }),
          el("h4", { text: stelle.name }));
        if (stelle.adresse &&
            (stelle.adresstyp || "").toLowerCase() !== "postanschrift") {
          fach.append(el("p", { text: stelle.adresse }));
          const params = new URLSearchParams({ api: "1", travelmode: "transit", destination: stelle.adresse });
          if (standort) params.set("origin", standort.lat + "," + standort.lon);
          fach.append(el("p", {}, link("https://www.google.com/maps/dir/?" + params, "Route zu dieser Dienststelle")));
        }
        popupKontakt(fach,"Telefon",stelle.telefon,"tel");popupKontakt(fach,"E-Mail",stelle.email,"mailto");
        for(const url of popupListe(stelle.web))fach.append(el("p",{},link(url,"Webseite der Dienststelle")));
        fach.append(el("h4", {text: "Öffnungszeiten"}));

        const zeiten = popupListe(stelle.oeffnungszeiten);

        if (zeiten.length) {
          fach.append(kompakteZeiten(zeiten));
        } else {
          fach.append(el("p", {class: "quelle",
            text: "Keine verifizierten Öffnungszeiten verfügbar."}));
        }

        if (zeiten.length && stelle.zeiten_quelle &&
            !/Portalverbund/i.test(stelle.zeiten_quelle)) {
          fach.append(el("p", {class: "quelle",
            text: stelle.zeiten_quelle}));
        }

        fach.append(el("p", { class: "quelle", text: "Quelle: " + (stelle.quelle || "Portalverbund (PVOG)") }));
        container.append(fach);
      }
    };
    if (gruppen.length > 3) {
      anzeigen(gruppen.slice(0, 2), ziel);
      const weitere = el("details", { class: "weitere-fachstellen" },
        el("summary", { text: `Weitere zugeordnete Stellen anzeigen (${gruppen.length - 2})` }));
      anzeigen(gruppen.slice(2), weitere);
      ziel.append(weitere);
      ziel.append(el("p", { class: "quelle", text: "Die Reihenfolge ist keine amtliche Rangfolge. Leistungen und Termine bei der jeweiligen Stelle prüfen." }));
    } else {
      anzeigen(gruppen, ziel);
    }
    // Bei mehreren Standorten darf die Navigation nicht pauschal zum Rathaus führen.
    if (geordnet.length > 1) {
      navi.hidden = true;
    } else if (geordnet.length === 1 && geordnet[0].adresse) {
      const params = new URLSearchParams({
        api: "1",
        travelmode: "transit",
        destination: geordnet[0].adresse
      });
      if (standort) {
        params.set("origin", standort.lat + "," + standort.lon);
      }
      navi.href = "https://www.google.com/maps/dir/?" + params;
      navi.textContent = "Route zur zuständigen Fachstelle";
    }
  } else if (leika) {
    ziel.append(el("p", { class: "quelle", text: "Fachliche Zuständigkeit für diese Leistung nicht bestätigt; allgemeine Verwaltungsstelle." }));
  }
  const navigierbareFachstellen = (g.fachstellen || []).length
    ? g.fachstellen
    : (g.fachstelle?.name ? [g.fachstelle] : []);

  if (navigierbareFachstellen.some(f =>
      f.adresse &&
      (f.adresstyp || "").toLowerCase() === "hausanschrift")) {
    const verwaltung = ziel.closest(".behoerde")
      ?.querySelector(".verwaltungsanschrift");

    if (verwaltung) verwaltung.hidden = true;
  }

  if (navigierbareFachstellen.some(f =>
      f.adresse &&
      (f.adresstyp || "").toLowerCase() !== "postanschrift")) {
    navi.hidden = true;
  }

  if (g.hessen_leistung && !g.hessen_leistung.zuordnung_vorhanden) {
    ziel.append(el("p", { class: "quelle" }, "Verwaltungsportal Hessen: Leistung gefunden, aber keine Organisation zugeordnet. ",
      link(g.hessen_leistung.url, "Amtliche Leistungsseite")));
  }
  const mehrereFachstellen = (g.fachstellen || []).length > 1;
  if (g.adresse && !k.adresse && !mehrereFachstellen) ziel.append(el("p", {}, el("b", { text: "Anschrift: " }), g.adresse));
  if (mehrereFachstellen && g.oeffnungszeiten?.length) ziel.append(el("p", { class: "quelle", text: "Bitte die Öffnungszeiten der jeweiligen Organisation beachten." }));
  if (g.oeffnungszeiten && g.oeffnungszeiten.length &&
      !mehrereFachstellen &&
      !(g.fachstellen || []).length &&
      !g.fachstelle?.name &&
      !/webseite/i.test(g.zeiten_quelle || "")) {
    const heute = (new Date().getDay() + 6) % 7;
    ziel.append(el("p", {}, el("b", { text: "Öffnungszeiten" })),
      el("ul", { class: "zeiten" }, ...g.oeffnungszeiten.map((t, i) => el("li", { text: t, class: g.oeffnungszeiten.length === 7 && i === heute ? "heute" : "" }))));
    if (g.zeiten_quelle) ziel.append(el("p", { class: "quelle" }, "Öffnungszeiten laut " + g.zeiten_quelle,
      g.zeiten_url ? " · " : null, g.zeiten_url ? link(g.zeiten_url, "Seite") : null,
      /Webseite/.test(g.zeiten_quelle) ? " – bitte prüfen" : ""));
    if (g.zeiten_text) ziel.append(el("p", { class: "quelle", text: "Originalangabe: „" + g.zeiten_text + "“" }));
    if (statusMarke) zeigeStatus(statusMarke, g.intervalle);
  } else {
    const fachstellen = (g.fachstellen || []).length
      ? g.fachstellen
      : (g.fachstelle?.name ? [g.fachstelle] : []);

    if (!fachstellen.length) {
      hinweise.append(el("li", {
        text: "Keine verifizierten Öffnungszeiten verfügbar."
      }));
      hinweise.hidden = false;
    }
  }
  if (g.telefon && !k.telefon) ziel.append(el("p", {}, "Tel. ", el("a", { href: "tel:" + g.telefon.replace(/[^\d+]/g, ""), text: g.telefon })));
  if (g.web && !k.web) ziel.append(el("p", {}, link(g.web, "Webseite")));
  if (g.online_dienste && g.online_dienste.some(o=>o.leistung_verifiziert===true)) {
    const links = g.online_dienste.filter(o=>o.leistung_verifiziert===true).map(o => link(o.uri, o.titel)).filter(Boolean);
    for (const a of links) {
      if (a instanceof HTMLElement) {
        a.classList.remove("navi", "online-link");
        a.style.margin = "";
      }
    }
    if (links.length) {
      zeigeOnline?.();
      ziel.append(el("p", {}, el("b", { text: "Online erledigen: " }),
        ...links.flatMap((element, i) => i ? [" · ", element] : [element])));
    }
  }
  if (g.email && !k.email) ziel.append(el("p", {}, el("a", { href: "mailto:" + g.email, text: g.email })));
  const osm = g.quelle === "osm";
  if (g.quelle) ziel.append(el("p", { class: "quelle" }, "Zusatzinfos: ",
    osm ? link("https://www.openstreetmap.org/copyright", "© OpenStreetMap-Mitwirkende (ODbL)") : "Daten von Google",
    g.maps_url ? " · " : null, g.maps_url ? link(g.maps_url, osm ? "Objekt in OSM" : "in Google Maps") : null,
    " – Treffer zum Behördennamen, bitte prüfen"));
}

// --- Leistungsbeschreibung (aus den gespeicherten Portalverbund-Daten) ---------------------------------------
function punktListe(items) { return el("ul", { class: "punkte" }, ...items.map((t) => el("li", { text: t }))); }
function linkliste(items) { return el("ul", { class: "punkte" }, ...items.map((l) => el("li", {}, link(l.uri, l.titel)))); }

function leistungsDetails(det) {
  const box = el("details", { class: "leistung" }, el("summary", { text: "Mehr zur Leistung: Unterlagen, Kosten, Ablauf" }));
  if(det.fallback){
    const herkunft=det.land||"einer nicht regional zugeordneten Redaktion";
    const ziel=det.anfrage_land||"den Anfrageort";
    box.append(el("p",{class:"leistung-fallback"},el("strong",{text:"Orientierung – Leistungsbeschreibung aus "+herkunft+". "}),"Für "+ziel+" liegt im lokalen Katalog keine passende Beschreibung vor. Unterlagen, Fristen, Kosten, Formulare und Online-Hinweise können abweichen. Maßgeblich sind die Angaben der örtlich zuständigen Stelle."));
  }
  const abschnitt = (titel, inhalt) => { if (inhalt) box.append(el("h4", { text: titel }), inhalt); };
  const kurz = det.kurztext || (det.beschreibung || []).slice(0, 2);
  if (kurz && kurz.length) box.append(el("p", { class: "kurz", text: kurz.join(" ") }));
  if (det.online) {
    const o = det.online;
    if (o.moeglich) {
      const p = el("p", {}, el("b", { text: det.fallback?"Online-Hinweis der Quellregion: ":"Online erledigen: " }), o.hinweis ? o.hinweis : "laut Beschreibung möglich");
      box.append(p);
      if (o.links?.length) box.append(linkliste(o.links));
    } else if (det.persoenlich) {
      box.append(el("p", {}, el("b", { text: "Online erledigen: " }), "in der Beschreibung ist kein Online-Dienst genannt; persönliches Erscheinen bzw. Formular vorgesehen."));
    }
  }
  abschnitt("Was Sie brauchen", det.unterlagen && det.unterlagen.length ? punktListe(det.unterlagen) : null);
  abschnitt("Voraussetzungen", det.voraussetzungen && punktListe(det.voraussetzungen));
  abschnitt("Kosten", det.kosten && punktListe(det.kosten));
  abschnitt("Fristen", det.fristen && punktListe(det.fristen));
  abschnitt("Bearbeitungsdauer", det.dauer && punktListe(det.dauer));
  abschnitt("Ablauf", det.ablauf && punktListe(det.ablauf.slice(0, 8)));
  abschnitt("Hinweise", det.hinweise && punktListe(det.hinweise.slice(0, 5)));
  abschnitt("Formulare", det.formulare && linkliste(det.formulare.slice(0, 6)));
  const quelle = el("p", { class: "quelle" }, "Quelle: Leistungsbeschreibung im Portalverbund" +
    (det.land ? ` (${det.land})` : "") + " – Regelungen können je nach Bundesland abweichen.");
  if (det.portal && det.portal.length) quelle.append(" · ", link(det.portal[0].uri, det.fallback?"Originalseite der Quellregion":"Originalseite"));
  box.append(quelle);
  return box;
}

function zeichne(d, treffer, geoDetails = new Map()) {
  for(const credit of gebietsAttribution)karte.attributionControl.removeAttribution(credit);
  gebietsAttribution.clear();
  const postal=d.standort?.adressdaten?.postal;
  if (postal?.plz_method==="osm_point_in_polygon" && postal.plz) {
    const credit='PLZ: <a href="https://www.openstreetmap.org/copyright">© OpenStreetMap-Mitwirkende</a>';
    gebietsAttribution.add(credit);
    karte.attributionControl.addAttribution(credit);
  }
  if (d.standort?.adressdaten?.address_inventory === "osm") {
    const credit='Adresse: <a href="https://www.openstreetmap.org/copyright">© OpenStreetMap-Mitwirkende</a>';
    gebietsAttribution.add(credit);
    karte.attributionControl.addAttribution(credit);
  }
  ebene.clearLayers();
  fachstellenEbene.clearLayers();
  fachstellenKeys.clear();
  fachstellenDaten.length=0;

  for (const m of treffer) {
    const g = m.geometry;
    if (!g) continue;
    if (g.type === "Point") {
      const kontakt = m.kontakt || {};
      L.circleMarker([g.coordinates[1], g.coordinates[0]], { pane:"zustPunkte", radius: 7, color: "#fff", weight: 2,
        fillColor: "#00828c", fillOpacity: 1 })
        .bindPopup(kartenPopup({...kontakt, name:m.authority_name, quelle:popupQuellenname(m.source_id)}, d, "office"), {maxWidth:310}).addTo(ebene);
    } else if (["Polygon", "MultiPolygon"].includes(g.type) && (m.territorial_match_verified === true || m.derived_spatial_match === true)) {
      // Kurzvermerk bleibt auf der Karte sichtbar, Details stehen im Quellenbereich.
      const credit=m.source_id==="gemfa_vg25" ? 'GEMFA: BZSt · © BKG VG25, <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a> · <a href="https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg25.pdf">Datenquellen</a>' : String(m.attribution||m.license||"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
      if(credit&&!gebietsAttribution.has(credit)){gebietsAttribution.add(credit);karte.attributionControl.addAttribution(credit);}
      L.geoJSON(g, { pane:"zustGebiete", style:{...FLAECHE,...(m.derived_spatial_match?{dashArray:"6 4",fillOpacity:0.14}:{}),pane:"zustGebiete"} })
        .bindPopup(kartenPopup(m,d,"area",geoDetails.get(m)), {maxWidth:310}).addTo(ebene);
    }
  }
  if (d.standort) {
    L.circleMarker([d.standort.lat, d.standort.lon], {pane:"zustPunkte", radius:9, color:"#fff", weight:2, fillColor:"#2563eb",
      fillOpacity:1}).bindPopup(kartenPopup({...d.standort,name:d.standort.anzeige_name||"Ihre Adresse"}, d, "origin"), {maxWidth:310}).addTo(ebene);
  }
  if (ebene.getLayers().length) karte.fitBounds(ebene.getBounds(), { padding: [30, 30], maxZoom: 15 });
}
