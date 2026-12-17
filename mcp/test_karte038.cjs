const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const html=fs.readFileSync(path.join(__dirname,"ui","karte038.html"),"utf8");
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
