'use strict';
// Render only freshly queried panels. Offline DOM; no browser or game calls.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),directory=path.resolve(root,process.argv[2]||'local-validation/2026-11-17/shop-refine-routine/fixtures');
const fixture=JSON.parse(fs.readFileSync(path.join(directory,'current-ui-state.private.json'),'utf8'));
const meta=JSON.parse(fs.readFileSync(path.join(directory,'meta.private.json'),'utf8'));
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const html=fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8');
const dom=new JSDOM(html,{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink});
const w=dom.window,ctx=dom.getInternalVMContext(),run=s=>vm.runInContext(s,ctx),get=s=>w.document.querySelector(s),check=(n,f)=>{f();checks.push(n);};
w.fetch=async()=>{throw Error('Unexpected HTTP request');};
w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};w.HTMLDialogElement.prototype.close=function(){this.open=false;};
run(fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8').replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,''));
for(const name of ['game-icons.js','assistant.js','shop-refinement.js'])run(fs.readFileSync(path.join(root,'backend/static',name),'utf8'));
run(`state.meta=${JSON.stringify(meta)};state.settings=${JSON.stringify(fixture.settings)};state.panels=${JSON.stringify(fixture.panels)};state.login={authenticated:true};state.active=null;state.syncStatus={};state.reconciliation=false;state.submitting=false;state.submissionUnknown=false;globalThis.submits=0;api=prepare=()=>{submits++;throw Error('Unexpected submit');};state.page='shops';document.getElementById('feature-body').replaceChildren(shopsPage(state.panels.shops));`);
const products=fixture.panels.shops.shops.flatMap(s=>s.products),seen=new Set();
check('Deployed metadata exposes the shops page and all managed workflows',()=>{assert(meta.features.some(f=>f.id==='shops'));for(const name of ['shop_buy','equip_refine','equip_refine_auto','equip_refine_confirm','daily_room_visit','daily_room_like','daily_arcade_menu','daily_explore'])assert(meta.operations[name]);});
check('All current products render across native pagination',()=>{
  for(let page=0;page<200;page++){
    for(const input of w.document.querySelectorAll('[data-shop-count]'))seen.add(input.getAttribute('data-shop-count'));
    const next=[...w.document.querySelectorAll('button')].find(b=>b.textContent==='下一页');assert(next);
    if(next.disabled)break;next.click();
  }
  assert.equal(seen.size,products.length);for(const p of products)assert(seen.has(p.product_key));
});
check('Render and pagination never start a purchase',()=>{assert.equal(run('submits'),0);assert(get('[data-shop="buy"]').disabled);});
const equipment=fixture.panels.equipment.inventory.equipment;
check('All current equipment keeps existing metadata and new refinement metadata',()=>{assert(equipment.length>0);for(const e of equipment){assert(e._equipment);assert(e._refinement);assert.equal(typeof e.inven_index,'string');}});
const refinable=equipment.find(e=>e._refinement?.available);
if(refinable&&!fixture.panels.equipment.refinement_candidate){
  run(`state.page='equipment';attributeRefinementDialog(${JSON.stringify(refinable)});`);
  check('Actual refinement dialog renders exact main and sub positions',()=>{assert(get('#operation-dialog').open);assert.equal(w.document.querySelectorAll('[data-refinement-lock]').length,refinable._refinement.main.length+refinable._refinement.sub.length);assert(get('[data-refinement-lock="main:0"]').disabled);});
  check('Showing real refinement choices does not generate a candidate',()=>assert.equal(run('submits'),0));
}
check('Current pending candidate state is presented independently of old workshop actions',()=>{run("document.getElementById('feature-body').replaceChildren(...[refinementCandidatePanel(state.panels.equipment.refinement_candidate)].filter(Boolean));");assert.equal(run('submits'),0);});
check('Fresh live panels render without DOM errors',()=>assert.deepEqual(errors,[]));
console.log(JSON.stringify({checks:checks.length,shops:fixture.panels.shops.shops.length,products:products.length,equipment:equipment.length,read_only_fixture:true,game_requests:0,browser_visual_qa:false}));
