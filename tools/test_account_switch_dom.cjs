'use strict';
// Real UI state transitions with controlled local promises; no HTTP/game calls.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[];
const sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM(fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8'),{url:'http://localhost:8772/',runScripts:'outside-only',virtualConsole:sink});
const w=dom.window,ctx=dom.getInternalVMContext(),run=s=>vm.runInContext(s,ctx);
w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
w.HTMLDialogElement.prototype.close=function(){this.open=false;};
w.__reloads=0;
const original=fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8');
const source=original.replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,'').replace('location.reload();','window.__reloads++;');
assert.notEqual(source,original);
run(source);
run(fs.readFileSync(path.join(root,'backend/static/assistant.js'),'utf8'));
run(fs.readFileSync(path.join(root,'backend/static/shop-refinement.js'),'utf8'));
run("state.meta={service_instance:'service-one',features:[]};state.page='history';state.login={authenticated:true};state.syncStatus={};renderOverview=renderInventory=renderRelationships=renderHistory=renderFeature=renderRunning=()=>{};");
let calls=[];
w.fetch=(url,options={})=>new Promise((resolve,reject)=>calls.push({url,options,resolve,reject}));
const response=(data,epoch,instance='service-one')=>({ok:true,headers:{get:name=>name==='X-BD2-Account-Epoch'?String(epoch):name==='X-BD2-Service-Instance'?instance:null},json:async()=>data});
const state=(epoch,owner,instance='service-one')=>({service_instance:instance,account_epoch:epoch,login:{authenticated:true,owner_index:owner},snapshot:{owner},panels:{inventory:{owner}},settings:{owner},jobs:[],active:null,synchronization:{},content_adapter:{}});
const check=(name,fn)=>{fn();checks.push(name);};
const pending=()=>calls.shift();
(async()=>{
  let p=run('poll()');pending().resolve(response(state(1,'A'),1));await p;
  run("state.intent='old-preview';state.giftTarget='old-target';state.submissionUnknown=true;equipmentSelection.add('A-equipment');shopView.selected.set('A-product',{});growthSelection.character='A-character';document.getElementById('operation-content').textContent='A-confirmation';document.getElementById('operation-dialog').showModal();");
  const oldSync=run("queueSync('inventory')"),oldRequest=pending();
  p=run('poll()');pending().resolve(response(state(2,'B'),2));await p;
  check('A to B clears old operation dialogs, selections, previews and unknown submission state',()=>{
    assert.equal(run('state.intent'),null);assert.equal(run('state.giftTarget'),null);assert.equal(run('state.submissionUnknown'),false);
    assert.equal(run('equipmentSelection.size'),0);assert.equal(run('shopView.selected.size'),0);assert.equal(run('growthSelection.character'),null);
    assert(!w.document.getElementById('operation-dialog').open);assert.equal(w.document.getElementById('operation-content').textContent,'');
  });
  const newSync=run("queueSync('inventory')"),newRequest=pending();
  assert(newRequest);
  oldRequest.resolve(response({state:'running'},1));await oldSync;
  check('Late old synchronization cannot change B status or erase its in-flight marker',()=>{
    assert.equal(run('state.syncStatus.inventory'),undefined);assert.equal(run('syncInFlight.size'),1);assert.equal(run('state.snapshot.owner'),'B');
  });
  newRequest.resolve(response({state:'running'},2));await newSync;
  check('B synchronization completes independently after the old response',()=>{assert.equal(run('state.syncStatus.inventory.state'),'running');assert.equal(run('syncInFlight.size'),0);});
  const early=run('poll()'),earlyRequest=pending();
  const later=run('poll()'),laterRequest=pending();
  laterRequest.resolve(response(state(2,'B-latest'),2));await later;
  earlyRequest.resolve(response(state(1,'A-stale'),1));await early;
  check('Out-of-order old account polling never overwrites the latest identity or panels',()=>{
    assert.equal(run('state.snapshot.owner'),'B-latest');assert.equal(run('state.panels.inventory.owner'),'B-latest');assert.equal(run('state.settings.owner'),'B-latest');
  });
  const save=run("api('/api/settings',{})"),saveRequest=pending();
  check('Account-bound submissions carry the current account epoch',()=>assert.equal(saveRequest.options.headers['X-BD2-Account-Epoch'],'2'));
  saveRequest.resolve(response({},2));await save;
  p=run('poll()');pending().resolve(response(state(1,'B','service-two'),1,'service-two'));await p;
  check('A restarted process with a lower account epoch still reloads the page',()=>assert.equal(w.__reloads,1));
  check('No browser errors or uncontrolled requests',()=>{assert.deepEqual(errors,[]);assert.equal(calls.length,0);});
  dom.window.close();console.log(JSON.stringify({passed:checks.length,checks,game_requests_sent:0},null,2));
})().catch(e=>{console.error(e);process.exitCode=1;dom.window.close();});
