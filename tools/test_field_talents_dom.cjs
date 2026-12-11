'use strict';
// UI interactions are offline: prepare is captured and no game request is sent.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),{JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM(fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8'),{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink}),w=dom.window,ctx=dom.getInternalVMContext(),run=s=>vm.runInContext(s,ctx),tick=()=>new Promise(r=>setImmediate(r));
w.fetch=async()=>{throw Error('Unexpected request');};w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};w.HTMLDialogElement.prototype.close=function(){this.open=false;};
run(fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8').replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,''));
for(const file of ['game-icons.js','assistant.js','shop-refinement.js','asset-plans.js'])run(fs.readFileSync(path.join(root,'backend/static',file),'utf8'));
run("state.login={authenticated:true};state.settings={};state.meta={operations:{},features:[],routes:[]};state.page='equipment';state.active=null;state.reconciliation=false;state.submitting=false;state.submissionUnknown=false;state.panels={equipment:{inventory:{items:[{type:8,item_id:7,item_count:'100',item_unique_id:'700',name:'史莱姆'}]}}};var sent=[];prepare=async(kind,name,parameters)=>{sent.push({kind,name,parameters});};");
const get=s=>w.document.querySelector(s),all=s=>[...w.document.querySelectorAll(s)],set=(s,v,event='input')=>{const e=get(s);assert(e,s);e.value=v;e.dispatchEvent(new w.Event(event,{bubbles:true}));},captured=()=>JSON.parse(run('JSON.stringify(sent)')),check=(label,f)=>{f();checks.push(label);};

(async()=>{
const data={field_talents:{available:true,pack_id:1,map_id:2,expected:'a'.repeat(64),wallet_refresh_available:true,characters:[
{index:'9007199254740993',name:'吸收角色',class_type:4,label:'吸收',level:5,cost:50,available:true,objects:[{id:101,name:'宝箱甲'},{id:102,name:'宝箱乙'}]},
{index:'12',name:'调查角色',class_type:6,label:'调查',level:2,cost:5,available:true,objects:[]},
{index:'13',name:'召集角色',class_type:20,label:'召集',level:1,cost:2,available:false,reason:'本周期次数已用完',objects:[]}],
research:[{id:401,name:'真实调查点',available:true,reward_count:10},{id:402,name:'特殊点',available:false,reason:'请先开启调查天赋。'}],
manual_rewards:[{id:5031,type:2,available:true},{id:5032,type:2,available:false,reason:'此宝箱包含尚未接入的增益或怪物交互。'}]}};
run('var data='+JSON.stringify(data)+';document.getElementById("feature-body").replaceChildren(lifePage(data));');
check('Field talents default to zero catalyst and no targets',()=>{assert.equal(get('[data-field-talent="budget"]').value,'0');assert(get('[data-field-talent="submit"]').disabled);assert.equal(all('[data-field-object]:checked').length,0);assert.equal(captured().length,0);});
get('[data-field-talent="all"]').click();set('[data-field-talent="budget"]','49');
check('One cast price applies to entire target set and requires its complete budget',()=>{assert.equal(all('[data-field-object]:checked').length,2);assert(get('[data-field-talent="submit"]').disabled);});
set('[data-field-talent="budget"]','50');set('[data-field-talent="reserve"]','100');get('[data-field-talent="submit"]').click();await tick();
check('Absorption sends exact int64 character, current map, fixed objects and hard budget',()=>{const s=captured().at(-1);assert.equal(s.name,'field_talent');assert.equal(s.parameters.character,'9007199254740993');assert.deepEqual(s.parameters.object_ids,['101','102']);assert.equal(s.parameters.catalyst_budget,'50');assert.equal(s.parameters.reserve_catalyst,'100');assert.equal(s.parameters.expected,'a'.repeat(64));assert.equal(s.parameters.map_id,2);});
set('[data-field-talent="character"]','12','change');set('[data-field-talent="budget"]','5');get('[data-field-talent="submit"]').click();await tick();
check('Investigation has no object list and does not inherit absorption targets',()=>{const s=captured().at(-1);assert.equal(s.parameters.character,'12');assert.deepEqual(s.parameters.object_ids,[]);assert(get('[data-field-talent="all"]').disabled);});
set('[data-field-talent="character"]','13','change');
check('Exhausted talent shows server-derived reason and remains disabled',()=>{assert(get('[data-field-talent="submit"]').disabled);assert(w.document.body.textContent.includes('本周期次数已用完'));});
check('Special research remains disabled until investigation is active',()=>{assert(!get('[data-field-research="401"]').disabled);assert(get('[data-field-research="402"]').disabled);});
get('[data-field-research="401"]').click();await tick();
check('Research binds actual point and current fingerprint without catalyst authority',()=>{const s=captured().at(-1);assert.equal(s.name,'field_research');assert.deepEqual(s.parameters,{pack_id:1,map_id:2,object_id:401,expected:'a'.repeat(64)});});
check('Unique boxes have separate zero-catalyst controls and block unknown side effects',()=>{assert(!get('[data-field-reward="5031"]').disabled);assert(get('[data-field-reward="5032"]').disabled);assert(w.document.body.textContent.includes('不计入吸收天赋'));});
get('[data-field-reward="5031"]').click();await tick();
check('Opening a unique box sends one exact object and snapshot without a talent budget',()=>{const s=captured().at(-1);assert.equal(s.name,'field_reward');assert.deepEqual(s.parameters,{pack_id:1,map_id:2,object_id:5031,expected:'a'.repeat(64)});});
run('document.getElementById("feature-body").replaceChildren(lifePage({...data,stale:true}));');
check('Stale panel disables talent, research and unique-box mutations',()=>{assert(get('[data-field-talent="submit"]').disabled);assert(get('[data-field-research="401"]').disabled);assert(get('[data-field-reward="5031"]').disabled);});
run('document.getElementById("feature-body").replaceChildren(lifePage({field_talents:{available:false,reason:"当前地图尚无有效位置"}}));');
check('Missing map state gives a reason with no speculative mutation button',()=>{assert(!get('[data-field-talent="submit"]'));assert(w.document.body.textContent.includes('当前地图尚无有效位置'));});
check('No DOM runtime errors or real requests',()=>assert.deepEqual(errors,[]));
process.stdout.write(JSON.stringify({passed:checks.length,checks},null,2)+'\n');
})().catch(e=>{process.stderr.write(e.stack+'\n');process.exitCode=1;});
