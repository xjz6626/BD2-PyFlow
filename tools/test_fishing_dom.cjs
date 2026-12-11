'use strict';
// Synthetic UI interactions; every operation is captured locally.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),{JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM(fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8'),{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink});
const w=dom.window,ctx=dom.getInternalVMContext(),run=s=>vm.runInContext(s,ctx),tick=()=>new Promise(r=>setImmediate(r));
w.fetch=async()=>{throw Error('Unexpected network request');};
run(fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8').replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,''));
for(const file of ['game-icons.js','assistant.js','shop-refinement.js','asset-plans.js'])run(fs.readFileSync(path.join(root,'backend/static',file),'utf8'));
run("state.login={authenticated:true};state.settings={};state.meta={operations:{fishing_claim:'领取捕鱼装置累计收益'},features:[],routes:[]};state.page='life';state.active=null;state.reconciliation=false;state.submitting=false;state.submissionUnknown=false;state.panels={};var sent=[];prepare=async(kind,name,parameters)=>{sent.push({kind,name,parameters});};");
const get=s=>w.document.querySelector(s),check=(name,f)=>{f();checks.push(name);},sent=()=>JSON.parse(run('JSON.stringify(sent)'));
const data={field_talents:{available:false,reason:'当前地图无天赋'},fishing:{eligible:true,can_collect:true,reason:'当前可领取捕鱼装置累计收益。',boat_level:4,level:15,fish_count:52,total_add_exp:306,inventory_count:20,inventory_capacity:1000,frequency_seconds:900,max_accumulation_seconds:86400,receipt_time:'1795016843000',full:true}};
const render=overrides=>run('document.getElementById("feature-body").replaceChildren(lifePage('+JSON.stringify({...data,...overrides})+'));');
(async()=>{
render({});
check('Fishing catch, exp, capacity, timing and preserve policy are visible',()=>{const t=w.document.getElementById('feature-body').textContent;for(const v of ['52 条鱼','经验 +306','20 / 1000','15 分钟','24 小时','收益已达上限','保留鱼','上次领取'])assert(t.includes(v),v);assert(!get('[data-fishing="claim"]').disabled);});
get('[data-fishing="claim"]').click();await tick();
check('One click requests exactly one fixed fishing collection workflow preserving fish',()=>assert.deepEqual(sent(),[{kind:'workflow',name:'fishing_claim',parameters:{auto_sell:false}}]));
for(const variant of [{stale:true},{fishing:{...data.fishing,eligible:false,reason:'鱼仓已满，请先整理。'}},{fishing:{eligible:false,reason:'捕鱼装置尚未开启。'}},{fishing:{eligible:false,reason:'正在累积收益。'}}]){
  render(variant);get('[data-fishing="claim"]').click();await tick();
  check('Unavailable or stale fishing cannot send '+JSON.stringify(variant),()=>{assert(get('[data-fishing="claim"]').disabled);assert.equal(sent().length,1);});
}
run('state.active={id:"offline-busy"};');render({});
check('Running task disables fishing collection',()=>assert(get('[data-fishing="claim"]').disabled));
run('state.active=null;');render({fishing:{...data.fishing,eligible:false,inventory_full:true,reason:'鱼仓已满'}});
get('[data-fishing="auto-sell"]').checked=true;get('[data-fishing="auto-sell"]').dispatchEvent(new w.Event('change'));
check('Explicit auto-sale permits collecting a full fish inventory',()=>{assert(!get('[data-fishing="claim"]').disabled);assert(get('[data-fishing="status"]').textContent.includes('全部自动出售'));});
get('[data-fishing="claim"]').click();await tick();
check('Auto-sale sends only the selected trap sale flag',()=>assert.deepEqual(sent().at(-1),{kind:'workflow',name:'fishing_claim',parameters:{auto_sell:true}}));
run('state.active=null;state.meta.daily_steps=[{id:"home",label:"小屋",phase:"activity"},{id:"fishing_claim",label:"领取捕鱼装置累计收益",phase:"claim"}];state.meta.daily_defaults={steps:["home","fishing_claim"]};');
run('document.getElementById("feature-body").replaceChildren(routinePage('+JSON.stringify({...data,resources:[],hunts:[],checklist:{items:[],passes:[],limits:[]}})+'));');
check('Daily fishing is selected by default in the final collection phase',()=>{const input=get('[data-daily-step="fishing_claim"]');assert(input.checked);assert(input.closest('[data-daily-phase="rewards"]'));assert(input.parentElement.textContent.includes('保留鱼'));});
check('Fishing results route to the life page and no runtime errors occurred',()=>{assert.equal(run("operationFeature('fishing_claim')"),'life');assert.deepEqual(errors,[]);});
process.stdout.write(JSON.stringify({passed:checks.length,checks},null,2)+'\n');
})().catch(e=>{process.stderr.write(e.stack+'\n');process.exitCode=1;});
