const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const script=fs.readFileSync(path.join(__dirname,"../src/behoerden_finder/web/static/app.js"),"utf8");
test("JavaScript syntax",()=>{new vm.Script(script)});
class Element {
 constructor(tag,attrs={},...children){this.tagName=tag;this.attrs=attrs;this.children=children.filter(x=>x!=null);this.textContent=attrs.text||"";}
 append(...items){this.children.push(...items.filter(x=>x!=null))}
 get childElementCount(){return this.children.filter(x=>typeof x==="object").length}
 addEventListener(event,fn){this[event]=fn}
}
const el=(...args)=>new Element(...args);
const helper=script.slice(script.indexOf("function normalAdresse("),script.indexOf("// --- Ende Karten-Popups ---"));
const {kartenPopup,popupOnline,gruppiereStandorte,gebietsAnzeige,ortsHinweis}=vm.runInNewContext(helper+"\n({kartenPopup,popupOnline,gruppiereStandorte,gebietsAnzeige,ortsHinweis})",{el,URL,URLSearchParams});
function flatten(e){return typeof e==="string"?e:[e.textContent,...e.children.map(flatten)].join(" ")}
function links(e){return typeof e==="string"?[]:[...(e.attrs.href?[e.attrs.href]:[]),...e.children.flatMap(links)]}
const data={anliegen:"Hund anmelden",leistung:{titel:"Hund anmelden",details:{online:{links:[{uri:"https://example.org/hund",titel:"Hund online anmelden"}]}}},standort:{lat:50,lon:8}};
data.onlinedienste=popupOnline(data);
test("area popup has no raw license and opens technical details",()=>{
 const details={open:false,scrollIntoView(){this.scrolled=true}};
 const p=kartenPopup({authority_name:"Stadtverwaltung Mainz, Stadt",source_id:"gemfa_vg25",attribution:"RAW ATTRIBUTION",license:"RAW LICENSE"},data,"area",details);
 assert.match(flatten(p),/Stadtverwaltung Mainz/);
 assert.match(flatten(p),/Hund anmelden/);
 assert.doesNotMatch(flatten(p),/RAW ATTRIBUTION|RAW LICENSE/);
 p.children.find(x=>x.tagName==="button").click();
 assert.equal(details.open,true);assert.equal(details.scrolled,true);
});
test("PVOG contact supports string and array, online service and route",()=>{
 const p=kartenPopup({name:"Sachgebiet Hundesteuer",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle",adresse:"Große Bleiche 46",telefon:"06131 122330",email:["steuerverwaltung@stadt.mainz.de"],oeffnungszeiten:["Nach Terminvereinbarung"]},data,"office");
 assert.match(flatten(p),/Fachlich zuständige Stelle PVOG/);
 assert.ok(links(p).includes("tel:06131122330"));
 assert.ok(links(p).includes("mailto:steuerverwaltung@stadt.mainz.de"));
 assert.ok(links(p).includes("https://example.org/hund"));
 assert.ok(links(p).some(x=>x.startsWith("https://www.google.com/maps/dir/")));
});
test("other points are not promoted to PVOG, no fabricated online links",()=>{
 const p=kartenPopup({name:"Amtsgericht Mainz",quelle:"BKG – BZB Open"},data,"office");
 assert.doesNotMatch(flatten(p),/Fachlich zuständige Stelle PVOG/);assert.equal(links(p).length,0);
 const o=kartenPopup({name:"Mainz",genauigkeit:"ort"},data,"origin");
 assert.match(flatten(o),/Adressgenauigkeit: Ort/);
});
test("only verified areas are drawn and postal addresses are excluded",()=>{
 assert.match(script,/m\.territorial_match_verified === true/);
 assert.match(script,/stelle\.besuchbar === false/);
});

test("team turquoise area style",()=>{
 assert.ok(script.includes('const FLAECHE = { color: "#007c84", weight: 2, fillColor: "#00a0aa", fillOpacity: 0.25 };'));
});

test("Frankfurt: two PVOG organisations, one address and marker",()=>{
 const a={name:"Stadt Frankfurt - Kassen- und Steueramt",organisation_id:"A",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle",adresse:"Stephanstraße 15, 60313 Frankfurt am Main",lat:50.116264356681306,lon:8.682460384442216};
 const b={...a,name:a.name+" Hundesteuer",organisation_id:"B",lat:50.116264,lon:8.68246};
 const groups=gruppiereStandorte([a,b]);
 assert.equal(groups.length,1);assert.equal(groups[0].organisation_id,"B");
 assert.equal(groups[0].organisationen.length,2);
 const popup=kartenPopup(groups[0],data,"office");
 assert.match(flatten(popup),/Weitere Organisationseinheiten am selben Standort \(1\)/);
 assert.match(flatten(popup),/2 Organisationen · 1 Standort/);
});
test("no merge for different addresses, far coordinates, missing address or postal address",()=>{
 const a={name:"A",adresse:"Straße 1, 12345 Ort",lat:50,lon:8};
 const b={...a,name:"B",adresse:"Straße 2, 12345 Ort"};
 const c={...a,name:"C",lat:50.001};
 const d={...a,name:"D",adresse:null};
 const e={...d,name:"E"};
 const f={...a,name:"F",adresstyp:"Postanschrift"};
 assert.equal(gruppiereStandorte([a,b,c,d,e,f]).length,6);
});

test("PVOG fetched before spatial results; cached fallback",()=>{
 const render=script.slice(script.indexOf("async function zeige("),script.indexOf("async function ladeBehoerdenDetails("));
 assert.ok(render.indexOf("await ladeBehoerdenDetails(")<render.indexOf('ergebnisTitel.textContent = "Zuständige Stelle"'));
 assert.ok(render.indexOf('ergebnisTitel.textContent = "Zuständige Stelle"')<render.indexOf('class:"zust-gebiet"'));
 assert.match(script,/detailsCache\.has\(m\) \? detailsCache\.get\(m\)/);
 assert.ok(!script.includes("Öffnungszeiten unterscheiden sich je nach Dienststelle"));
});
test("shared location popup does not duplicate route or online service",()=>{
 const a={name:"Amt",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle",adresse:"Straße 1"};
 const p=kartenPopup({...a,organisationen:[a,{...a,name:"Amt 2"}]},data,"office");
 assert.equal(links(p).filter(x=>x.startsWith("https://www.google.com/maps/dir/")).length,1);
 assert.equal(links(p).filter(x=>x==="https://example.org/hund").length,1);
});

test("single citizen result, details at end, no duplicate kicker",()=>{
 const a={name:"Amt",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle",adresse:"Straße 1"};
 const p=kartenPopup({...a,organisationen:[a,{...a,name:"Amt 2"}]},{...data,ohneKicker:true},"office");
 assert.doesNotMatch(flatten(p),/Fachlich zuständige Stelle PVOG/);
 assert.match(flatten(p),/Weitere Organisationseinheiten am selben Standort/);
 assert.equal(gebietsAnzeige({authority_name:"Stadtverwaltung Frankfurt am Main, Stadt",source_id:"gemfa_vg25",territorial_match_verified:true}),"Stadtverwaltung Frankfurt am Main");
 assert.match(ortsHinweis("Die Adresse ist nicht eindeutig (Treffer an weit entfernten Orten)",{genauigkeit:"ort",anzeige_name:"Frankfurt am Main"}),/Verwendet wurde: Frankfurt am Main/);
 assert.match(script,/ergebnisBlock\.prepend\(gebietsBlock\)/);
 assert.match(script,/geoDetails\.set\(m,technik\)/);
 assert.match(script,/teile\.push\(technik\);\s*out\.replaceChildren/);
});

test("area block precedes PVOG block in the common result",()=>{
 assert.match(script,/ergebnisBlock\.append\(fachBlock\)/);
 assert.match(script,/ergebnisBlock\.prepend\(gebietsBlock\)/);
});

test("grouped organisations do not render nested office cards or repeated hours",()=>{
 const a={name:"Amt Hundesteuer",adresse:"Stephanstraße 15",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle",oeffnungszeiten:["Mo–Fr 8–12"],telefon:"069 123"};
 const p=kartenPopup({...a,organisationen:[a,{...a,name:"Amt",telefon:"069 456"}]},data,"office");
 const str=flatten(p);
 assert.equal((str.match(/Stephanstraße 15/g)||[]).length,1);
 assert.equal((str.match(/Mo–Fr 8–12/g)||[]).length,1);
 assert.match(str,/069 456/);
 assert.equal(p.children.filter(x=>x.tagName==="details").length,1);
});

test("web map stays in separate right-hand pane",()=>{
 const html=fs.readFileSync(path.join(__dirname,"../src/behoerden_finder/web/static/index.html"),"utf8");
 const css=fs.readFileSync(path.join(__dirname,"../src/behoerden_finder/web/static/app.css"),"utf8");
 assert.match(html,/<\/section>\s*<div id="karte"/);
 assert.match(css,/grid-template-columns:minmax\(320px,420px\) minmax\(0,1fr\)/);
 assert.ok(!script.includes("kartenPark"));
 assert.ok(!script.includes("insertBefore(kartenElement"));
 assert.match(script,/ergebnisBlock\.prepend\(gebietsBlock\)/);
 assert.match(script,/karte\.invalidateSize\(\{pan:false\}\)/);
 assert.ok(!script.includes("karteEintrag.append(sichtbarerQuellenvermerk"));
 assert.match(script,/m\.attribution \? sichtbarerQuellenvermerk\(m\.attribution\)/);
 assert.match(script,/karte\.attributionControl\.addAttribution\(credit\)/);
});

test("opening hours in sidebar displayed as individual lines",()=>{
 const a={name:"Amt",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle",oeffnungszeiten:["Montag: 07:30–16:00","Freitag: 07:30–13:00"]};
 const p=kartenPopup(a,{...data,ohneKicker:true},"office");
 const list=p.children.find(x=>x.tagName==="ul");
 assert.ok(list);assert.equal(list.children.length,2);
 assert.match(flatten(list),/Montag: 07:30–16:00/);
});

test("green source labels only for confirmed assignments",()=>{
 const a=kartenPopup({authority_name:"Stadtverwaltung Mainz",territorial_match_verified:true}, {...data,pvogBestaetigt:true},"area");
 assert.match(flatten(a),/Stadtverwaltung Mainz Geodaten/);
 assert.doesNotMatch(flatten(a),/nicht bestätigt|keine Bestätigung|Ihr Anfrageort liegt/);
 const b=kartenPopup({authority_name:"Unbestätigt",territorial_match_verified:false},data,"area");
 assert.doesNotMatch(flatten(b),/Geodaten/);
 assert.match(flatten(b),/nicht bestätigt/);
 const c=kartenPopup({name:"Amt",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle"},data,"office");
 assert.match(flatten(c),/Fachlich zuständige Stelle PVOG/);
 assert.doesNotMatch(flatten(c),/Quelle: Portalverbund/);
 assert.match(script,/m\.territorial_match_verified===true\?quellenBadge\("Geodaten"\)/);
});

test("sidebar action buttons use a single full-width column",()=>{
 const css=fs.readFileSync(path.join(__dirname,"../src/behoerden_finder/web/static/app.css"),"utf8");
 assert.match(css,/\.zust-ergebnis \.citizen-popup \.popup-actions \{ grid-template-columns:minmax\(0,1fr\); \}/);
 assert.match(css,/\.zust-ergebnis \.citizen-popup \.popup-action \{ grid-column:1\/-1; width:100%; box-sizing:border-box; \}/);
});

test("origin popup reflects actual geocoder, not form selection",()=>{
 for(const [quelle,label] of [["nominatim","Nominatim"],["photon","Photon"]]){
  const p=kartenPopup({name:"Mainz",quelle,genauigkeit:"ort"},data,"origin");
  assert.match(flatten(p),new RegExp("Mainz "+label));
 }
 const p=kartenPopup({name:"Mainz",quelle:"unknown"},data,"origin");
 assert.doesNotMatch(flatten(p),/Nominatim|Photon/);
 assert.match(script,/geocoderLabel\(s\.quelle\)/);
});

test("foreign description does not advertise foreign online actions as local",()=>{
 const description={gefunden:true,fallback:true,land:"Berlin",anfrage_land:"Bayern",online:{moeglich:true,links:[{uri:"https://service.berlin.de/dienstleistung/121494/",titel:"Berlin"}]}};
 const d={leistung:{details:description}};
 assert.equal(popupOnline(d).length,0);
 const local=[{uri:"https://example.org/muenchen",titel:"München"}];
 assert.equal(popupOnline(d,local).length,1);
 assert.equal(popupOnline(d,local)[0].uri,local[0].uri);
 assert.match(script,/det\.fallback \? null : det\.portal/);
 assert.match(script,/det\.gefunden && !det\.fallback && det\.online/);
 assert.match(script,/Orientierung – Leistungsbeschreibung aus/);
});

test("authority category always shown before location, provenance remains separate",()=>{
 const render=script.slice(script.indexOf("async function zeige("),script.indexOf("async function ladeBehoerdenDetails("));
 assert.ok(render.indexOf('class:"meta behoerdenart"')>=0);
 assert.ok(render.indexOf('class:"meta behoerdenart"')<render.indexOf('class: "meta anfrageort"'));
 assert.match(render,/kat\.label\|\|kat\.id\|\|/);
 assert.match(render,/info\("Quelle der Behördenart"/);
});
