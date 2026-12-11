/* Offline synthetic DOM contracts. No browser or HTTP/game requests. */
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM('<!doctype html><html><head><meta name="bd2-csrf" content="offline"></head><body><div id="notice"></div><main id="life"></main><dialog id="operation-dialog"><div id="operation-content"></div></dialog></body></html>',{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink});
const w=dom.window,ctx=dom.getInternalVMContext(),run=code=>vm.runInContext(code,ctx),tick=()=>new Promise(resolve=>setImmediate(resolve));
w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};w.HTMLDialogElement.prototype.close=function(){this.open=false;};
w.fetch=async()=>{throw Error('Unexpected fetch in offline field-research test');};
const app=fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8'),withoutInit=app.replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,'');
assert.notEqual(app,withoutInit);run(withoutInit);
run(fs.readFileSync(path.join(root,'backend/static/assistant.js'),'utf8'));
run(fs.readFileSync(path.join(root,'backend/static/asset-plans.js'),'utf8'));
const fixture={stale:false,field_talents:{available:true,wallet_refresh_available:true,pack_id:1,map_id:123,expected:'a'.repeat(64),
  characters:[{index:'9007199254740993',name:'调查甲',label:'调查',class_type:6,level:1,cost:2,duration_seconds:6,available:true,objects:[]},
    {index:'9007199254740995',name:'调查乙',label:'调查',class_type:6,level:2,cost:3,duration_seconds:10,available:true,objects:[]},
    {index:'9007199254740997',name:'吸收角色',label:'吸收',class_type:4,level:1,cost:1,available:true,objects:[{id:201,name:'普通宝箱'}]},
    {index:'9007199254740999',name:'调查锁定角色',label:'调查',class_type:6,level:1,cost:2,duration_seconds:6,available:false,reason:'不满足地图条件',objects:[]}],
  research:[{id:101,name:'固定特殊调查点',type:1,available:false,combo_available:true,reason:'需短时调查侦测'},
    {id:102,name:'普通调查点',type:0,available:true}],manual_rewards:[{id:103,name:'特殊宝箱',available:true}],
  research_effect:{expired:false,remaining_seconds:4}}};
run(`state.meta={features:[],routes:[],operations:{}};state.page='life';state.panels={};state.syncStatus={};state.login={authenticated:true};state.active=null;state.submitting=false;state.submissionUnknown=false;state.reconciliation=false;
gameIconKeys=()=>[];globalThis.captured=[];prepare=async(kind,name,parameters)=>{captured.push({kind,name,parameters});};
globalThis.fixture=${JSON.stringify(fixture)};globalThis.renderLife=()=>{$('life').replaceChildren(lifePage(fixture));};renderLife();`);
const get=selector=>w.document.querySelector(selector),captured=()=>JSON.parse(run('JSON.stringify(captured)'));
const check=(name,fn)=>{try{fn();checks.push(name);}catch(e){e.message=name+': '+e.message+'; DOM errors: '+errors.join('; ');throw e;}};
const change=(selector,value,event='input')=>{const e=get(selector);e.value=String(value);e.dispatchEvent(new w.Event(event,{bubbles:true}));};
const open=()=>get('[data-field-research-talent="101"]').click();
(async()=>{
check('Rendering never activates a talent or opens the operation dialog',()=>{assert.equal(captured().length,0);assert(!get('#operation-dialog').open);});
check('Only a real special point has a combination action',()=>{assert.equal(w.document.querySelectorAll('[data-field-research-talent]').length,1);assert(get('[data-field-research-talent="101"]'));assert(!get('[data-field-research-talent="102"]'));});
check('Separate talent activation, ordinary research and special chest remain present',()=>{assert(get('[data-field-talent="submit"]'));assert(!get('[data-field-research="102"]').disabled);assert(get('[data-field-reward="103"]'));assert(get('[data-field-research="101"]').disabled);});
check('UI states the real short duration and honestly labels sync-time remainder',()=>{assert(get('#life').textContent.includes('当前等级约 6 秒'));assert(get('[data-field-research-effect]').textContent.includes('同步时剩余 4 秒'));});
open();
check('Opening a fixed point requires a zero-default explicit budget',()=>{assert(get('#operation-dialog').open);assert.equal(captured().length,0);assert.equal(get('[data-field-combo="budget"]').value,'0');assert.equal(get('[data-field-combo="reserve"]').value,'0');assert(get('[data-field-combo="submit"]').disabled);assert(get('#operation-content').textContent.includes('点位 101'));});
check('Character options only include investigation talents and preserve int64 strings',()=>{const options=[...get('[data-field-combo="character"]').options];assert.deepEqual(options.map(o=>o.value),['9007199254740993','9007199254740995','9007199254740999']);assert(options[0].textContent.includes('侦测 6 秒'));});
for(const value of ['1','-1','2.5','']){change('[data-field-combo="budget"]',value);check('Insufficient or invalid explicit budget '+JSON.stringify(value)+' remains disabled',()=>assert(get('[data-field-combo="submit"]').disabled));}
change('[data-field-combo="budget"]','2');
check('Sufficient explicit budget enables exactly one chosen action',()=>assert(!get('[data-field-combo="submit"]').disabled));
change('[data-field-combo="character"]','9007199254740995','change');
check('Switching to the more expensive investigator rechecks cost',()=>assert(get('[data-field-combo="submit"]').disabled));
change('[data-field-combo="budget"]','3');change('[data-field-combo="reserve"]','1.5');
check('Invalid reserve prevents submission',()=>assert(get('[data-field-combo="submit"]').disabled));
change('[data-field-combo="reserve"]','25');
change('[data-field-combo="character"]','9007199254740999','change');
check('Unavailable investigator is never submittable',()=>{assert(get('[data-field-combo="submit"]').disabled);assert(get('#operation-content').textContent.includes('不满足地图条件'));});
change('[data-field-combo="character"]','9007199254740995','change');get('[data-field-combo="submit"]').click();await tick();
check('Explicit submit freezes selected point, snapshot, investigator and resource budget',()=>{assert.equal(captured().length,1);assert.deepEqual(captured()[0],{kind:'workflow',name:'field_research_talent',parameters:{character:'9007199254740995',pack_id:1,map_id:123,object_id:101,expected:'a'.repeat(64),catalyst_budget:'3',reserve_catalyst:'25'}});assert(!get('#operation-dialog').open);});
open();change('[data-field-combo="budget"]','2');run('state.active="other-job";');get('[data-field-combo="submit"]').click();await tick();
check('Job becoming busy while dialog is open prevents prepare',()=>assert.equal(captured().length,1));
run('state.active=null;fixture.stale=true;renderLife();');
check('Stale map disables combination, activation and ordinary interactions',()=>{for(const selector of ['[data-field-research-talent="101"]','[data-field-talent="submit"]','[data-field-research="102"]'])assert(get(selector).disabled);});
run('fixture.stale=false;fixture.field_talents.wallet_refresh_available=false;renderLife();');
check('Missing real wallet refresh disables combination action',()=>assert(get('[data-field-research-talent="101"]').disabled));
run('fixture.field_talents.wallet_refresh_available=true;fixture.field_talents.research_effect={expired:true,remaining_seconds:0};renderLife();');
check('Expired receipt is displayed as expired with no automatic activation',()=>{assert(get('[data-field-research-effect]').textContent.includes('已到期'));assert.equal(captured().length,1);});
check('No DOM errors occurred and no HTTP was used',()=>assert.deepEqual(errors,[]));
console.log(JSON.stringify({checks:checks.length,errors:errors.length,synthetic:true,game_requests:0,resource_mutations:0,browser_visual_qa:false}));
})().catch(error=>{console.error(error.stack);process.exitCode=1;});
