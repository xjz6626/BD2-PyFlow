'use strict';
// UI interactions are offline: prepare is captured and settings use a mock server.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),{JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM(fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8'),{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink}),w=dom.window,ctx=dom.getInternalVMContext(),run=s=>vm.runInContext(s,ctx),tick=()=>new Promise(r=>setImmediate(r));
w.fetch=async()=>{throw Error('Unexpected request');};w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};w.HTMLDialogElement.prototype.close=function(){this.open=false;};
run(fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8').replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,''));
for(const file of ['game-icons.js','assistant.js','shop-refinement.js','asset-plans.js'])run(fs.readFileSync(path.join(root,'backend/static',file),'utf8'));
run("state.login={authenticated:true};state.settings={};state.meta={operations:{},features:[]};state.page='equipment';state.active=null;state.reconciliation=false;state.submitting=false;state.submissionUnknown=false;state.panels={equipment:{inventory:{items:[{type:8,item_id:7,item_count:'100',item_unique_id:'700',name:'史莱姆'}]}}};var sent=[];prepare=async(kind,name,parameters)=>{sent.push({kind,name,parameters});};");
const get=s=>w.document.querySelector(s),all=s=>[...w.document.querySelectorAll(s)],set=(s,v,event='input')=>{const e=get(s);assert(e,s);e.value=v;e.dispatchEvent(new w.Event(event,{bubbles:true}));},captured=()=>JSON.parse(run('JSON.stringify(sent)')),check=(label,f)=>{f();checks.push(label);};
const equipment={inven_index:'9007199254740993',name:'测试专武',base_info:{level:0},_equipment:{fingerprint:'a'.repeat(64),score:0},_main_option:{available:true,equipment:'9007199254740993',expected:'a'.repeat(64),current:1,group_id:100,choices:[{id:1,name:'攻击力',display_value:'30'},{id:2,name:'暴击伤害',display_value:'50%'}],reason:'直接切换，无费用'}};
(async()=>{
run('var gear='+JSON.stringify(equipment)+';mainOptionDialog(gear);');
check('Exclusive switch exposes actual choices without spending',()=>{assert.equal(all('[data-main-option="target"] option').length,2);assert.equal(captured().length,0);});
set('[data-main-option="target"]','2','change');get('[data-main-option="submit"]').click();await tick();
check('Exclusive switch freezes exact int64 and target',()=>{const s=captured().at(-1);assert.equal(s.name,'equip_main_option');assert.equal(s.parameters.equipment,equipment.inven_index);assert.equal(s.parameters.id,2);});
run('economySalvageDialog([gear],false);');
check('Economic salvage defaults to zero material and gold budgets',()=>{assert.equal(get('[data-asset-gold-budget]').value,'0');assert.equal(get('[data-asset-budget="8:7"]').value,'0');});
get('[data-equipment-economy="submit"]').click();await tick();
check('Economic salvage submits bounded fixed equipment set',()=>{const s=captured().at(-1);assert.equal(s.name,'equipment_economy');assert.deepEqual(s.parameters.ids,[equipment.inven_index]);assert.equal(s.parameters.include_exclusive,false);assert.equal(s.parameters.gold_budget,'0');});
const data={inventory:{items:[{type:8,item_id:7,item_count:'100',item_unique_id:'700',name:'史莱姆'}]},growth_options:{expected:'c'.repeat(64),note:'按当前设计表',characters:[{index:'9007199254740994',name:'角色甲',unique:1,level:20,max_level:20,talent_level:1,talent_max:5,imprint_max:[]}],costumes:[{index:'9007199254740995',id:101,name:'服装甲',unique:1,level:0,max_level:5,burst:0,burst_max:2,nodes:[{id:1,kind:1,grade:1,active:false,previous:[],cost:{'8:7':2}}]}]}};
run('var data='+JSON.stringify(data)+';document.getElementById("feature-body").replaceChildren(growthPlanPanel(data));');
check('Growth plan requires a queued target and preserves zero budgets',()=>{assert(get('[data-growth-plan="submit"]').disabled);assert.equal(captured().length,2);});
set('[data-growth-plan="kind"]','costume','change');set('[data-growth-plan="target"]','2');get('[data-growth-plan="add"]').click();await tick();set('[data-asset-budget="8:7"]','5');get('[data-growth-plan="submit"]').click();await tick();
check('Growth plan queues explicit costume target with material cap',()=>{const s=captured().at(-1);assert.equal(s.name,'growth_plan');assert.deepEqual(s.parameters.actions,[{kind:'costume',costume:'9007199254740995',target:'2'}]);assert.equal(s.parameters.material_budget['8:7'],'5');assert.equal(s.parameters.expected,'c'.repeat(64));});
const loadout={loadout_options:{expected:'e'.repeat(64),slots:['武器','盔甲','头盔','饰品','手套'],characters:[{index:'11',name:'角色甲',unique:1,equipment:['0','0','0','0','0']}],equipment:[{index:'9007199254740993',name:'闲置武器',slot:0,exclusive:0,owner:'0',level:9},{index:'9007199254740996',name:'他人武器',slot:0,exclusive:0,owner:'22',level:9}]}};
run('var loadout='+JSON.stringify(loadout)+';document.getElementById("feature-body").replaceChildren(loadoutPlanPanel(loadout));');
check('Loadout defaults forbid transfer and filter worn gear',()=>{assert(!get('[data-loadout="transfer"]').checked);assert.equal(all('[data-loadout-slot="0"] option').length,2);});
set('[data-loadout-slot="0"]','9007199254740993','change');get('[data-loadout="add"]').click();await tick();get('[data-loadout="submit"]').click();await tick();
check('Loadout submits all five slots with exact strings',()=>{const s=captured().at(-1);assert.equal(s.name,'inventory_loadout');assert.deepEqual(s.parameters.loadouts,[{character:'11',equipment:['9007199254740993','0','0','0','0']}]);assert.equal(s.parameters.allow_transfer,false);});
get('[data-loadout="transfer"]').click();check('Changing transfer authorization clears reviewed queue',()=>{assert(get('[data-loadout="submit"]').disabled);assert.equal(all('[data-loadout-slot="0"] option').length,3);});
const stored={};let rejectSave=false;
w.fetch=async(url,options)=>{
  assert.equal(url,'/api/settings/crafting-targets');
  assert.equal(options.method,'POST');
  if(rejectSave)return {ok:false,json:async()=>({error:'保存失败'})};
  Object.assign(stored,JSON.parse(options.body));
  return {ok:true,json:async()=>({...stored})};
};
const guideRecipes=[
  [325,'通用','毒蛇之手',3,1],
  [301,'物理','恶龙魔剑',3,0],[308,'物理','神王银臂',3,0],
  [313,'物理','不屈甲胄',2,0],[319,'物理','杀戮头盔',2,0],[315,'物理','不死黄金甲',2,0],[321,'物理','死亡头盔',2,0],
  [304,'魔法','旅行之神挚友',3,0],[311,'魔法','背叛枷锁',3,0],
  [316,'魔法','魔兽庇佑',2,0],[322,'魔法','智慧光辉',2,0],[318,'魔法','业火长袍',2,0],[324,'魔法','银河王冠',2,0]
].map(([id,school,name,_,owned])=>({id,school,name,min_stars:3,owned,cost:{'8:603':5},recycle_gold:163829,
  worker:{index:'9007199254740993',name:'铁匠',level:5}}));
const guide={inventory:{items:[],characters:[],equipment:[],costumes:[]},crafting_options:{expected:'a'.repeat(64),ancient_crystal:{
  crystal:'8:603',stock:{'8:603':23},recipes:guideRecipes,batch_limit:100
}}};
run('var guide='+JSON.stringify(guide)+';var showGuide=()=>document.getElementById("feature-body").replaceChildren(equipmentPage(guide));showGuide();');
const control=k=>'[data-ancient-craft="'+k+'"]',target=id=>'[data-ancient-target="'+id+'"]';
check('Crystal planning displays exactly the thirteen individually editable recipes',()=>{
  assert.equal(all('[data-ancient-target]').length,13);
  assert.equal(get(control('profile')),null);
  assert(all('[data-ancient-target]').every(input=>input.value==='0'));
  assert(get(control('submit')).disabled);
  assert.match(get(target(325)).closest('tr').textContent,/毒蛇之手3 星/);
  assert.match(get(target(324)).closest('tr').textContent,/银河王冠3 星/);
  assert.equal(get(control('batch-size')).value,'1');
  assert(get(control('finish')).checked);
  assert.doesNotMatch(get('#feature-body').textContent,/制作与递归炼金计划/);
});
set(target(325),'1');
check('A target already in inventory does not trigger a craft',()=>{assert(get(control('submit')).disabled);});
set(target(325),'2');set(target(316),'3');
check('Independent targets account for qualifying stock and display each deficit',()=>{
  assert.equal(get('[data-ancient-gap="325"]').textContent,'1');
  assert.equal(get('[data-ancient-gap="316"]').textContent,'3');
  assert(!get(control('submit')).disabled);
});
const beforeGoals=captured().length;
set(control('batch-size'),'101');
check('Invalid batch size blocks crafting',()=>assert(get(control('submit')).disabled));
set(control('batch-size'),'5');
get(control('submit')).click();
check('Continuous crafting preview discloses crystal and low-quality recycling and sends nothing',()=>{
  assert.equal(captured().length,beforeGoals);
  assert.match(get('#operation-content').textContent,/满级回收预计金币.*163,829/);
  assert.match(get('#operation-content').textContent,/每批最多 5 件/);
  assert.match(get('#operation-content').textContent,/整批筛选后再判断是否达标.*最终件数可能超过目标/);
  assert.match(get('#operation-content').textContent,/23 个远古水晶.*低于 3 星.*强化到 \+9 再分解.*金币不足时保留/);
  assert.match(get('#operation-content').textContent,/自动炼金补足.*原料和催化剂/);
  assert.match(get('#operation-content').textContent,/升满级并精炼到至少 18 分/);
  assert.match(get('#operation-content').textContent,/精炼每批最多 100 次，未达标时会继续下一批/);
});
get(control('confirm')).click();await tick();
check('Crafting confirmation freezes the ordered recipes and absolute targets',()=>{
  const s=captured().at(-1);assert.equal(s.name,'target_crafting');
  assert.deepEqual(s.parameters,{expected:'a'.repeat(64),batch_size:5,finish_gear:true,goals:[
    {recipe:325,target:2,character:'9007199254740993'},{recipe:316,target:3,character:'9007199254740993'}
  ]});
  assert.deepEqual(stored,{325:2,316:3});
  assert.match(get(control('save-status')).textContent,/已按账号保存/);
});
run('guide.crafting_options.ancient_crystal.recipes[0].owned=2;showGuide();');
check('Resync keeps the entered targets and updates the qualified count',()=>{
  assert.equal(get(target(325)).value,'2');
  assert.equal(get('[data-ancient-gap="325"]').textContent,'0');
  assert.equal(get(control('batch-size')).value,'5');
});
set(target(316),'-1');
check('Invalid target does not carry a destructive authorization',()=>assert(get(control('submit')).disabled));
set(target(316),'3');
rejectSave=true;set(target(316),'4');await tick();
check('Failed autosave gives an inline retry and retains the edited target',()=>{
  assert.match(get(control('save-status')).textContent,/保存失败/);
  assert(!get(control('retry-save')).classList.contains('hidden'));
  assert.equal(get(target(316)).value,'4');assert.equal(stored[316],3);
});
rejectSave=false;get(control('retry-save')).click();await tick();
run('state.settings.crafting_targets='+JSON.stringify(stored)+';resetAccountSelections();showGuide();');
check('Reload restores saved target counts from the account settings',()=>assert.equal(get(target(316)).value,'4'));
run('guide.crafting_options.ancient_crystal.stock["8:603"]=4;showGuide();');
check('Water crystal shortage disables crafting before preview',()=>{
  assert(get(control('submit')).disabled);assert.match(get(control('summary')).textContent,/水晶不足/);
});
run('state.settings={};resetAccountSelections();showGuide();');
check('Switching account clears the last account’s target counts',()=>assert.equal(get(target(316)).value,'0'));
const monster={monster_equipment:{expected:'b'.repeat(64),materials:{'8:3001':'专用材料','8:10':'精炼粉末'},rows:[
  {id:'21',name:'魔兽甲',level:7,max_level:9,action:'upgrade',cost:{'8:3001':6}},
  {id:'22',name:'魔兽乙',level:0,max_level:9,action:'break',rewards:{'8:10':720}},
  {id:'23',name:'魔兽丙',level:0,max_level:9,action:'keep',reason:'材料不足，保留受保护或预设装备'}
]}};
run('var monster='+JSON.stringify(monster)+';document.getElementById("feature-body").replaceChildren(monsterEquipmentPanel(monster));');
get('[data-monster-equipment="open"]').click();
check('Monster gear previews fully funded, shortage and protected actions independently',()=>{
  const txt=get('#operation-content').textContent;
  assert.match(txt,/魔兽甲.*强化到 \+9.*专用材料 × 6/);
  assert.match(txt,/魔兽乙.*材料不足，分解.*精炼粉末 × 720/);
  assert.match(txt,/魔兽丙.*材料不足，保留受保护/);
});
get('[data-monster-equipment="confirm"]').click();await tick();
check('Monster gear sends only the reviewed snapshot binding',()=>{
  const s=captured().at(-1);assert.equal(s.name,'monster_equipment');assert.deepEqual(s.parameters,{expected:'b'.repeat(64)});
});
const dispatch={manage_available:true,server_time:'2000',responses:{DispatchInfo:{dispatch_info:[{id:2,end_time:'1000'},{id:3,end_time:'3000'}]}},characters:[{index:'9007199254740993',name:'派遣角色',level:4,catalyst_per_dispatch:2,options:[{id:1,name:'可派遣',state:'ready'},{id:2,name:'已完成',state:'claimable',end_time:'1000'},{id:3,name:'仍在派遣',state:'running',end_time:'3000'},{id:4,name:'未确认',state:'missing_state'}]}]};
run('var dispatch='+JSON.stringify(dispatch)+';document.getElementById("feature-body").replaceChildren(dispatchPage(dispatch));');
check('Dispatch management starts with zero catalyst authorization and no automatic reward claim',()=>{assert.equal(get('[data-dispatch-manage="budget"]').value,'0');assert(!get('[data-dispatch-manage="restart"]').checked);assert(get('[data-dispatch-target="2"]').disabled);assert(get('[data-dispatch-target="3"]').disabled);assert(get('[data-dispatch-target="4"]').disabled);});
get('[data-dispatch-target="1"]').click();check('Positive catalyst cost remains blocked until explicit budget',()=>assert(get('[data-dispatch-manage="submit"]').disabled));
set('[data-dispatch-manage="budget"]','2');set('[data-dispatch-manage="reserve"]','10');get('[data-dispatch-manage="submit"]').click();await tick();
check('Dispatch management freezes exact targets and catalyst reserve',()=>{const r=captured().at(-1);assert.equal(r.name,'dispatch_manage');assert.equal(r.parameters.character,'9007199254740993');assert.deepEqual(r.parameters.ids,['1']);assert.equal(r.parameters.max_catalyst,'2');assert.equal(r.parameters.reserve_catalyst,'10');assert.equal(r.parameters.restart_completed,false);});
get('[data-dispatch-manage="restart"]').click();
check('Enabling restart only enables completed targets, preserving running exclusions',()=>{assert(!get('[data-dispatch-target="2"]').disabled);assert(get('[data-dispatch-target="3"]').disabled);assert(!get('[data-dispatch-target="1"]').checked);});
get('[data-dispatch-target="1"]').click();get('[data-dispatch-target="2"]').click();set('[data-dispatch-manage="budget"]','4');get('[data-dispatch-manage="submit"]').click();await tick();
check('Restart submits only the reviewed completed and ready targets',()=>{const r=captured().at(-1);assert.deepEqual(r.parameters.ids,['1','2']);assert.equal(r.parameters.restart_completed,true);assert.equal(r.parameters.max_catalyst,'4');});
check('No DOM runtime errors or real requests',()=>assert.deepEqual(errors,[]));

run('document.getElementById("feature-body").replaceChildren(characterHealingPanel({healing_characters:[{index:"9007199254740999",name:"莎赫拉查德"}]}));');
get('[data-char-heal="preview"]').click();
check('Manual revival confirms the selected character and talent catalyst',()=>{
  assert.match(get('#operation-content').textContent,/莎赫拉查德.*天赋神药/);
});
get('[data-capture-confirm]').click();await tick();
check('Manual revival submits the exact selected inventory index',()=>{
  const s=captured().at(-1);assert.equal(s.name,'char_heal');assert.deepEqual(s.parameters,{ids:['9007199254740999']});
});
process.stdout.write(JSON.stringify({passed:checks.length,checks},null,2)+'\n');
})().catch(e=>{process.stderr.write(e.stack+'\n');process.exitCode=1;});
