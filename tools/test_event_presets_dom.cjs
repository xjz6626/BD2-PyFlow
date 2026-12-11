'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const root=path.resolve(__dirname,'..');
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM(fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8'),{
  url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink});
const w=dom.window,context=dom.getInternalVMContext(),run=s=>vm.runInContext(s,context);
w.fetch=async()=>{throw Error('Unexpected network');};
for(const file of ['app.js','assistant.js'])run(fs.readFileSync(path.join(root,'backend/static',file),'utf8').replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,''));
run(`state.login={authenticated:true};state.settings={};state.meta={features:[],operations:{}};
state.page='activities';state.syncStatus={};state.active=null;state.reconciliation=false;
state.submitting=false;state.submissionUnknown=false;var sent=[];
prepare=async(kind,name,parameters)=>sent.push({kind,name,parameters});activityTab='battles';`);
const get=s=>w.document.querySelector(s),check=(name,fn)=>{fn();checks.push(name);};
const data={combat:{supported:true,stages:[{uid:'9007199254740993',id:1,name:'当前活动第一关',power:100,cost:1,
  available:true,complete:true,sweepable:true,challenges:[0],challenge_count:1,
  enemy_elements:[{id:0,name:'水',count:9}],counter_elements:['风'],team_available:true,
  team_selection:{slot:4,name:'风5 <img src=x onerror=alert(1)>',unavailable_equipment_slots:1}}]}};
function draw(){run(`document.getElementById('feature-body').replaceChildren(activitiesPage(${JSON.stringify(data)}))`);}
const button=text=>[...get('[data-event-battle]').querySelectorAll('button')].find(b=>b.textContent===text);
(async()=>{
  draw();
  check('Shows real enemy element, counter and one-based preset slot',()=>{
    const text=get('[data-event-battle]').textContent;
    assert(text.includes('水 × 9'));assert(text.includes('克制属性：风'));assert(text.includes('自动预设 5 · 风5'));
    assert(text.includes('1 个旧装备引用'));assert.equal(get('[data-event-battle] img'),null);
  });
  check('Rendering a recommendation sends no game operation',()=>assert.equal(run('sent.length'),0));
  button('再次挑战一场').click();await new Promise(r=>setImmediate(r));
  check('Challenge sends only original event identity and preserves int64 UID',()=>assert.deepEqual(JSON.parse(run('JSON.stringify(sent.at(-1))')),
    {kind:'workflow',name:'event_battle',parameters:{uid:'9007199254740993',id:1}}));
  data.combat.stages[0].team_available=false;data.combat.stages[0].team_reason='请先保存克制属性普通预设';delete data.combat.stages[0].team_selection;draw();
  check('No valid preset blocks challenge, explains next step and leaves sweep usable',()=>{
    assert(button('再次挑战一场').disabled);assert(!button('扫荡一次').disabled);
    assert(get('[data-event-battle]').textContent.includes('请先保存克制属性普通预设'));
  });
  button('扫荡一次').click();await new Promise(r=>setImmediate(r));
  check('Sweep remains its original endpoint and count',()=>assert.equal(JSON.parse(run('JSON.stringify(sent.at(-1))')).name,'event_sweep'));
  data.combat.stages[0].team_available=true;data.combat.supported=false;draw();
  check('Unavailable battle host disables challenge without disabling sweep',()=>{
    assert(button('再次挑战一场').disabled);assert(!button('扫荡一次').disabled);
  });
  run('state.reconciliation=true');draw();
  check('An unresolved operation keeps both mutations disabled',()=>{
    assert(button('再次挑战一场').disabled);assert(button('扫荡一次').disabled);
  });
  check('No browser JavaScript errors',()=>assert.deepEqual(errors,[]));
  console.log(JSON.stringify({checks:checks.length,errors,network_requests:0,names:checks},null,2));
})().catch(e=>{console.error(e);process.exitCode=1;});
