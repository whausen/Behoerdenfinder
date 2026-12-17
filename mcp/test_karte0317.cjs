const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const html=fs.readFileSync(path.join(__dirname,"ui","karte0317.html"),"utf8");
const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];
test("bundle compiles",()=>{new vm.Script(script)});
const app=script.slice(script.lastIndexOf("// Application code;"));
const parser=app.slice(app.indexOf("function unpack("),app.indexOf("function node("));
const {unpack,isArea,isPoint}=vm.runInNewContext(parser+"\n({unpack,isArea,isPoint})");
const area={type:"Feature",geometry:{type:"MultiPolygon",coordinates:[[[[8,50],[9,50],[9,51],[8,50]]]]},properties:{territorial_match_verified:true}};
const data={karten_geojson:{type:"FeatureCollection",features:[area]}};
test("MCP SDK and legacy payload envelopes",()=>{
 for(const envelope of [data,{structuredContent:data},{structured_content:data},{toolOutput:data},{result:{content:[{type:"text",text:JSON.stringify(data)}]}},JSON.stringify(data)]){
   assert.equal(unpack(envelope).karten_geojson.features.length,1);
 }
 assert.equal(unpack({content:[{text:"not json"}]}),null);
});
test("only verified polygons and actual points",()=>{
 assert.equal(isArea(area),true);
 assert.equal(isArea({...area,properties:{territorial_match_verified:false}}),false);
 assert.equal(isArea({...area,geometry:{type:"Point",coordinates:[8,50]}}),false);
 assert.equal(isPoint({geometry:{type:"Point",coordinates:[8,50]}}),true);
 assert.equal(isPoint({geometry:{type:"Point",coordinates:[180,100]}}),false);
});
test("separate panes and rendered count",()=>{
 assert.match(app,/map\.createPane\("areas"\)/);
 assert.match(app,/map\.createPane\("points"\)/);
 assert.match(app,/layer\.addTo\(areaLayer\);renderedAreas\+\+/);
 assert.match(app,/renderedAreas\+" von "\+sourceAreas\.length/);
});

class Element {
 constructor(tag){this.tagName=tag;this.children=[];this.textContent="";this.className="";}
 append(...items){this.children.push(...items)}
 get childElementCount(){return this.children.length}
}
const document={createElement:tag=>new Element(tag)};
const helper=app.slice(app.indexOf("function node("),app.indexOf("function fit("));
const {popup}=vm.runInNewContext(helper+"\n({popup})",{document,URL,URLSearchParams});
function flatten(e){return [e.textContent,...e.children.flatMap(x=>[flatten(x)])].join(" ")}
function links(e){return [...(e.href?[e.href]:[]),...e.children.flatMap(links)]}
const result={anliegen:"Hund anmelden",leistung:{titel:"Hund anmelden"},onlinedienste:[{titel:"Hund online anmelden",uri:"https://example.org/hund"}]};
test("area popup has citizen content, no raw legal text",()=>{
 const p=popup({name:"Stadtverwaltung Mainz, Stadt",quelle:"gemfa_vg25",quellenvermerk:"LONG RAW SOURCE",lizenz:"RAW LICENSE"},result,"area");
 assert.match(flatten(p),/Stadtverwaltung Mainz/);
 assert.match(flatten(p),/Hund anmelden/);
 assert.match(flatten(p),/Räumliche Zuordnung nicht bestätigt/);
 assert.doesNotMatch(flatten(p),/LONG RAW SOURCE|RAW LICENSE/);
});
test("PVOG popup includes provided contact and online links",()=>{
 const p=popup({name:"Sachgebiet Hundesteuer",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle",adresse:"Große Bleiche 46",telefon:["06131 122330"],email:["steuerverwaltung@stadt.mainz.de"],oeffnungszeiten:"Alle Ämter sind für den Publikumsverkehr nach Terminvereinbarung geöffnet."},result,"office");
 assert.match(flatten(p),/Fachlich zuständige Stelle PVOG/);
 assert.match(flatten(p),/Publikumsverkehr nach Terminvereinbarung/);
 assert.ok(links(p).includes("tel:06131122330"));
 assert.ok(links(p).includes("mailto:steuerverwaltung@stadt.mainz.de"));
 assert.ok(links(p).includes("https://example.org/hund"));
 assert.ok(links(p).some(x=>x.startsWith("https://www.google.com/maps/dir/")));
});
test("no fabricated PVOG contacts for other points; origin precision",()=>{
 const p=popup({name:"Amtsgericht Mainz",quelle:"bzb_amtsgericht"},result,"office");
 assert.doesNotMatch(flatten(p),/Fachlich zuständige Stelle PVOG|Telefon:|E-Mail:/);
 assert.equal(links(p).length,0);
 const o=popup({name:"Mainz",genauigkeit:"ort"},result,"origin");
 assert.match(flatten(o),/Adressgenauigkeit: Ort/);
 assert.match(flatten(o),/Straße und Hausnummer/);
});

test("MCP colors match web 0.1.3 and team area style",()=>{
 assert.ok(app.includes('color:"#007c84",weight:2,opacity:1,fillColor:"#00a0aa",fillOpacity:0.25'));
 assert.ok(app.includes('colors={origin:"#2563eb",pvog:"#15803d",other:"#00828c"}'));
 assert.ok(html.includes('background:#00a0aa40;border:1px solid #007c84'));
 assert.ok(html.includes('background:#00828c"></i>Weitere Stelle'));
});

test("no redundant global zoom buttons, automatic fit retained",()=>{
 assert.ok(!html.includes('id="fit"'));
 assert.ok(!html.includes('id="fit-areas"'));
 assert.ok(!app.includes('getElementById("fit-areas")'));
 assert.ok(app.includes('needsFit=true;requestAnimationFrame(fit)'));
});
test("area zoom buttons only for multiple successfully rendered areas",()=>{
 const source=app.slice(app.indexOf("function areaZoomControls("),app.indexOf("function render("));
 const {areaZoomControls}=vm.runInNewContext(source+"\n({areaZoomControls})",{node:(tag,label)=>({tag,label})});
 const calls=[];
 const makeEntry=id=>({box:{children:[],append(x){this.children.push(x)}},layer:{getBounds:()=>id}});
 const group={addTo(){calls.push("add")}};
 const map={hasLayer:()=>false,invalidateSize(){calls.push("resize")},fitBounds(bounds){calls.push(bounds)}};
 areaZoomControls([],map,group);
 const a=makeEntry("a"),b=makeEntry("b");
 areaZoomControls([a],map,group);
 assert.equal(a.box.children.length,0);
 areaZoomControls([a,b],map,group);
 assert.equal(a.box.children.length,1);
 assert.equal(b.box.children.length,1);
 assert.equal(b.box.children[0].label,"Auf diese Fläche zoomen");
 b.box.children[0].onclick();
 assert.deepEqual(calls,["add","resize","b"]);
});

test("group popup preserves other organisations",()=>{
 const a={name:"Amt Hundesteuer",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle",telefon:["06131 123"]};
 const b={name:"Allgemeines Amt",quelle:a.quelle,rolle:a.rolle};
 const p=popup({...a,organisationen:[a,b],anzahl_organisationen:2},result,"office");
 assert.match(flatten(p),/Weitere Organisationseinheiten am selben Standort \(1\)/);
 assert.match(flatten(p),/Allgemeines Amt/);
});

test("single citizen result and no duplicate office links",()=>{
 const a={name:"Amt",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle",adresse:"Straße 1"};
 const p=popup({...a,organisationen:[a,{...a,name:"Amt 2"}]},result,"office",{ohneKicker:true});
 assert.doesNotMatch(flatten(p),/Fachlich zuständige Stelle PVOG/);
 assert.match(flatten(p),/Weitere Organisationseinheiten am selben Standort/);
 assert.equal(links(p).filter(x=>x.startsWith("https://www.google.com/maps/dir/")).length,1);
 assert.equal(links(p).filter(x=>x==="https://example.org/hund").length,1);
 assert.match(html,/<section id="zust-ergebnis"/);
 assert.match(app,/renderedOffices\+\+;if\(k==="pvog"\)continue/);
});

test("area before PVOG, full authority name retained",()=>{
 const block=html.slice(html.indexOf('<section id="zust-ergebnis"'),html.indexOf('</section>',html.indexOf('<section id="zust-ergebnis"')));
 assert.ok(block.indexOf('id="flaechen"')>=0);
 assert.ok(block.indexOf('id="flaechen"')<block.indexOf('id="fachstellen"'));
 assert.ok(!app.includes('compactAreaName(p).replace(/^Stadtverwaltung'));
});

test("grouped organisations do not render a second office card",()=>{
 const a={name:"Amt Hundesteuer",adresse:"Stephanstraße 15",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle",oeffnungszeiten:"Mo–Fr 8–12",telefon:"069 123"};
 const p=popup({...a,organisationen:[a,{...a,name:"Amt",telefon:"069 456"}]},result,"office");
 const str=flatten(p);
 assert.equal((str.match(/Stephanstraße 15/g)||[]).length,1);
 assert.equal((str.match(/Mo–Fr 8–12/g)||[]).length,1);
 assert.match(str,/069 456/);
});

test("visible geographic provenance before map and PVOG below map",()=>{
 const block=html.slice(html.indexOf('<section id="zust-ergebnis"'),html.indexOf('</section>',html.indexOf('<section id="zust-ergebnis"')));
 const ids=["flaechen","flaechen-attribution","map","fachstellen"];
 assert.ok(ids.every(id=>block.includes('id="'+id+'"')));
 assert.deepEqual(ids.map(id=>block.indexOf('id="'+id+'"')).slice().sort((a,b)=>a-b),ids.map(id=>block.indexOf('id="'+id+'"')));
});

test("confirmed source badges and compact output",()=>{
 const p=popup({name:"Stadtverwaltung Mainz",territorial_match_verified:true},{...result,fachstellen:[{quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle"}]},"area");
 assert.match(flatten(p),/Stadtverwaltung Mainz Geodaten/);
 assert.doesNotMatch(flatten(p),/keine Bestätigung|nicht bestätigt|Ihr Anfrageort liegt/);
 const a=popup({name:"Amt",quelle:"Portalverbund (PVOG)",rolle:"Zuständige Stelle"},result,"office");
 assert.match(flatten(a),/Fachlich zuständige Stelle PVOG/);
 assert.doesNotMatch(flatten(a),/Quelle: Portalverbund/);
 const b=popup({name:"Unbestätigt",territorial_match_verified:false},result,"area");
 assert.ok(!b.children.some(row=>row.children.some(c=>c.className==="quellen-bestaetigt"&&c.textContent==="Geodaten")));
 assert.match(flatten(b),/nicht bestätigt/);
});

test("origin popup shows actual geocoding source",()=>{
 for(const [quelle,label] of [["nominatim","Nominatim"],["photon","Photon"]]){
  const p=popup({name:"Mainz",quelle,genauigkeit:"ort"},result,"origin");
  assert.match(flatten(p),new RegExp("Mainz "+label));
 }
 assert.doesNotMatch(flatten(popup({name:"Mainz",quelle:"unknown"},result,"origin")),/Nominatim|Photon/);
 assert.ok(html.includes('id="anfrageort"'));
 assert.match(app,/geocoderLabel\(origin\.quelle\)/);
});

test("authority category before origin, even without category value",()=>{
 assert.ok(html.indexOf('id="behoerdenart"')>=0);
 assert.ok(html.indexOf('id="behoerdenart"')<html.indexOf('id="anfrageort"'));
 assert.match(app,/data\.kategorie\?\.label\|\|data\.kategorie\?\.id/);
 assert.match(app,/Nicht ermittelt/);
});
