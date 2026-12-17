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
const helper=script.slice(script.indexOf("function popupListe("),script.indexOf("// --- Ende Karten-Popups ---"));
const {kartenPopup,popupOnline}=vm.runInNewContext(helper+"\n({kartenPopup,popupOnline})",{el,URL,URLSearchParams});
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
 assert.match(flatten(p),/Fachlich zuständige Stelle \(PVOG\)/);
 assert.ok(links(p).includes("tel:06131122330"));
 assert.ok(links(p).includes("mailto:steuerverwaltung@stadt.mainz.de"));
 assert.ok(links(p).includes("https://example.org/hund"));
 assert.ok(links(p).some(x=>x.startsWith("https://www.google.com/maps/dir/")));
});
test("other points are not promoted to PVOG, no fabricated online links",()=>{
 const p=kartenPopup({name:"Amtsgericht Mainz",quelle:"BKG – BZB Open"},data,"office");
 assert.doesNotMatch(flatten(p),/Fachlich zuständige Stelle \(PVOG\)/);assert.equal(links(p).length,0);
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
