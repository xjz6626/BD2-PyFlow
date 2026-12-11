/* Synthetic, offline DOM interactions only. No browser, game, or HTTP calls. */
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM('<!doctype html><html><head><meta name="bd2-csrf" content="offline"></head><body><div id="notice"></div><main id="warehouse"></main><dialog id="operation-dialog"><div id="operation-content"></div></dialog></body></html>',{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink});
const w=dom.window,ctx=dom.getInternalVMContext(),run=code=>vm.runInContext(code,ctx),tick=()=>new Promise(resolve=>setImmediate(resolve));
w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};w.HTMLDialogElement.prototype.close=function(){this.open=false;};
w.fetch=async()=>{throw Error('Unexpected real fetch in offline warehouse test');};
const app=fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8'),withoutInit=app.replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,'');
assert.notEqual(app,withoutInit);run(withoutInit);run(fs.readFileSync(path.join(root,'backend/static/assistant.js'),'utf8'));
const equip=(index,grade,options={})=>({inven_index:String(index),base_info:{id:10000+grade,level:options.level??0},use_char:options.owner||'0',lock_flag:options.lock?1:0,keep_flag:options.keep?1:0,
  _name:{display_name:options.name||'模拟装备 '+index},_equipment:{supported:true,slot:options.slot??0,slot_name:['武器','身体防具','头部防具','饰品','手部防具'][options.slot??0],grade,rarity:{1:'N',2:'R',3:'SR',4:'UR'}[grade],stars:options.exclusive?0:options.stars??1,exclusive_star:!!options.exclusive,quality_name:'普通',exclusive_character_id:options.exclusive?100:0,exclusive_character:options.exclusive?'模拟专武角色':null,score:options.score??0,score_complete:options.score!=null,max_level:9,fingerprint:options.fingerprint??'a'.repeat(64)}});
const base=[equip('9007199254740993',2),equip('9007199254740994',3,{score:25,level:9,stars:2,name:'乙装备'}),equip('9007199254740995',4,{score:60,level:9,stars:3,slot:1,name:'甲装备'}),equip('9007199254740996',2,{exclusive:true}),equip('9007199254740997',2,{lock:true}),equip('9007199254740998',3,{keep:true,slot:3}),equip('9007199254740999',3,{owner:'123',slot:4}),equip('9007199254741000',3,{level:3,stars:0})];
run(`state.meta={features:[],routes:[],operations:{}};state.page='equipment';state.panels={};state.syncStatus={};state.login={authenticated:true};state.active=null;state.submitting=false;state.submissionUnknown=false;state.reconciliation=false;
gameIconKeys=()=>[];gameIcon=(e)=>node('span',{class:'game-icon'},node('img',{alt:named(e)}));entityLabel=(e,id,sub)=>node('span',{class:'entity-label'},[gameIcon(e),named(e),sub||'']);
globalThis.captured=[];prepare=async(kind,name,parameters)=>{captured.push({kind,name,parameters});};
globalThis.inv={equipment:${JSON.stringify(base)},characters:[{inven_index:'123',name:'模拟穿戴角色'}],items:[],costumes:[]};
globalThis.renderWarehouse=()=>{$('warehouse').replaceChildren(equipmentWarehouse(inv));};renderFeature=renderWarehouse;renderWarehouse();`);
const check=(name,fn)=>{try{fn();checks.push(name);}catch(e){e.message=name+': '+e.message+' DOM errors: '+errors.join('; ');throw e;}},cards=()=>[...w.document.querySelectorAll('.equipment-card')],ids=()=>cards().map(e=>e.dataset.invenIndex),get=selector=>w.document.querySelector(selector);
const change=(selector,value,event='change')=>{const e=get(selector);e.value=String(value);e.dispatchEvent(new w.Event(event,{bubbles:true}));};
const filter=(key,value)=>change(`[data-equipment-filter="${key}"]`,value,['minLevel','maxLevel','minScore','maxScore'].includes(key)?'input':'change');
const reset=()=>{run('equipmentView.search="";equipmentView.sort="obtained_desc";equipmentView.filters=equipmentDefaultFilters();equipmentView.includeExclusive=false;equipmentView.page=0;equipmentCategory="all";equipmentSelection.clear();renderWarehouse();');};
const captured=()=>JSON.parse(run('JSON.stringify(captured)'));
(async()=>{
check('Warehouse uses equipment cards and seven category tabs',()=>{assert.equal(cards().length,8);assert.equal(w.document.querySelectorAll('[role=tab]').length,7);assert(!get('#warehouse table'));});
check('Rarity score stars and exclusive frame have separate positions and labels',()=>{const c=cards().find(e=>e.dataset.invenIndex==='9007199254740995');assert.equal(c.querySelector('.equipment-rarity').textContent,'UR');assert.equal(c.querySelector('.equipment-score').textContent,'评分 60');assert.equal(c.querySelector('.equipment-stars').textContent,'★★★');assert(get('.equipment-card.exclusive .equipment-exclusive-name').textContent.includes('模拟专武角色'));assert(get('.equipment-card-art img'));});
check('Incomplete rank has no fabricated full score',()=>{assert.equal(cards().find(e=>e.dataset.invenIndex==='9007199254740993').querySelector('.equipment-score').textContent,'未评分');});
check('Acquisition order preserves adjacent int64 values',()=>{change('[aria-label="装备排序"]','obtained_desc');assert.equal(ids().at(-1),'9007199254740993');change('[aria-label="装备排序"]','obtained_asc');assert.deepEqual(ids().slice(0,2),['9007199254740993','9007199254740994']);});
for(const sort of ['score_asc','score_desc']){change('[aria-label="装备排序"]',sort);check(sort+' keeps unknown scores last',()=>{assert.equal(ids().slice(0,2).includes('9007199254740993'),false);assert.equal(ids().at(-1),'9007199254740993');});}
change('[aria-label="装备排序"]','score_asc');check('Ascending score uses the real score',()=>assert.equal(ids()[0],'9007199254740994'));
change('[aria-label="装备排序"]','rarity_desc');check('Rarity descending places UR first',()=>assert.equal(cards()[0].dataset.equipmentGrade,'4'));
change('[aria-label="装备排序"]','stars_desc');check('Stars descending uses normal quality and leaves exclusive separate',()=>assert.equal(ids()[0],'9007199254740995'));
change('[aria-label="装备排序"]','level_asc');check('Level sorting is numeric',()=>assert.equal(cards()[0].querySelector('.equipment-card-meta').textContent.includes('+0'),true));
filter('rarity','3');check('Rarity filter excludes R and UR',()=>assert(cards().every(c=>c.dataset.equipmentGrade==='3')));
filter('stars','2');check('Rarity and star filters combine',()=>assert.deepEqual(ids(),['9007199254740994']));
filter('minLevel','9');filter('maxScore','24');check('Score and level filters combine',()=>assert.equal(cards().length,0));
filter('maxScore','25');check('Score bound is inclusive',()=>assert.deepEqual(ids(),['9007199254740994']));
reset();filter('minScore','0');check('Score range excludes all incomplete ranks',()=>assert.deepEqual(new Set(ids()),new Set(['9007199254740994','9007199254740995'])));
reset();filter('minLevel','8');filter('maxLevel','2');check('Reversed range shows no candidates and disables filtered processing',()=>{assert.equal(cards().length,0);assert(get('[data-equipment-upgrade]').disabled);assert(get('#warehouse').textContent.includes('筛选范围无效'));});
reset();get('[data-category="1"]').click();check('Body slot category contains only body armour',()=>assert.deepEqual(ids(),['9007199254740995']));
get('[data-category="exclusive"]').click();check('Exclusive category names the character',()=>{assert.deepEqual(ids(),['9007199254740996']);assert(get('.equipment-exclusive-name'));});
reset();filter('status','available');check('Available filter excludes equipped locked protected records including string zero handling',()=>assert.equal(cards().length,5));
reset();for(const id of ['9007199254740997','9007199254740998','9007199254740999','9007199254740996'])check('Protected or default-exclusive '+id+' cannot be selected',()=>assert(get(`[data-equipment-select="${id}"]`).disabled));
get('[data-equipment-select-all]').click();check('Select all only includes eligible normal equipment',()=>assert.equal(run('equipmentSelection.size'),4));
check('Mixed R and SR selection cannot use SR-only upgrade action',()=>assert(get('[data-equipment-selected-upgrade]').disabled));
get('[data-category="1"]').click();check('Hidden selections are retained when category changes',()=>assert.equal(run('equipmentSelection.size'),4));
reset();const include=get('[data-equipment-include-exclusive]');include.checked=true;include.dispatchEvent(new w.Event('change'));
check('Exclusive equipment requires explicit opt in',()=>assert(!get('[data-equipment-select="9007199254740996"]').disabled));
const exclusiveCheck=get('[data-equipment-select="9007199254740996"]');exclusiveCheck.checked=true;exclusiveCheck.dispatchEvent(new w.Event('change'));include.checked=false;include.dispatchEvent(new w.Event('change'));
check('Turning exclusive opt in off removes selected exclusive gear',()=>assert.equal(run('equipmentSelection.size'),0));
reset();get('[data-category="1"]').click();get('[data-equipment-rare]').click();
check('R one click previews whole warehouse but sends nothing before confirm',()=>{assert.equal(captured().length,0);assert(get('#operation-dialog').open);assert.equal(get('#operation-content tbody').children.length,1);assert(get('#operation-content').textContent.includes('模拟装备 9007199254740993'));});
run(`inv.equipment.push(${JSON.stringify(equip('9007199254742000',2))});`);
get('[data-equipment-confirm]').click();await tick();
check('R confirmation freezes exact int64 IDs and fingerprints excluding new drops',()=>{const r=captured().at(-1);assert.equal(r.name,'equipment_salvage');assert.equal(r.parameters.mode,'r');assert.deepEqual(r.parameters.ids,['9007199254740993']);assert.deepEqual(Object.keys(r.parameters.expected),['9007199254740993']);assert.equal(r.parameters.include_exclusive,false);});
reset();filter('stars','3');get('[data-equipment-upgrade]').click();check('Filtered SR and above preview targets max level and displays resource warning',()=>{assert.equal(get('#operation-content tbody').children.length,1);assert(get('#operation-content').textContent.includes('→ +9'));assert(get('#operation-content').textContent.includes('金币'));});
get('[data-equipment-confirm]').click();await tick();
check('Filtered SR and above submits only the matching fixed equipment',()=>{assert.deepEqual(captured().at(-1).parameters.ids,['9007199254740995']);assert.equal(captured().at(-1).parameters.mode,'upgrade');});
reset();get('[data-equipment-select="9007199254740993"]').click();get('[data-equipment-selected-break]').click();get('[data-equipment-confirm]').click();await tick();
check('Manual dismantle uses the same preview and backend fixed plan',()=>assert.equal(captured().at(-1).parameters.mode,'selected'));
reset();get('[data-equipment-select="9007199254740994"]').click();get('[data-equipment-selected-upgrade]').click();get('[data-equipment-confirm]').click();await tick();
check('Selected SR upgrade uses the fixed full-level action',()=>assert.equal(captured().at(-1).parameters.mode,'upgrade'));
reset();get('[data-inven-index="9007199254740995"] .equipment-card-art').click();
check('Equipment details preserve lock refining and upgrade controls',()=>{const text=get('#operation-content').textContent;for(const word of ['锁定','强化级别精炼','强化','评分 60'])assert(text.includes(word));});
run(`
  $('operation-dialog').close();
  globalThis.cleanupData={inventory:inv,equipment_cleanup:{materials:{'8:10':'精炼粉末','8:16':'精炼石','8:17':'精炼水晶'},equipment:{}}};
  for(const [id,grade] of [['9007199254740993',2],['9007199254740994',3],['9007199254740995',4]]){
    cleanupData.equipment_cleanup.equipment[id]={grade,options:{
      cleanup_max:{level:9,gold:grade*1000,rewards:{'8:10':100+grade}},
      cleanup_efficient:{level:7,gold:grade*100,rewards:{'8:10':70+grade}},
      cleanup_direct:{level:0,gold:0,rewards:{'8:10':30+grade}}
    }};
  }
  cleanupData.equipment_cleanup.equipment['9007199254740996']={reason:'专武或魔兽装备'};
  globalThis.drawCleanup=()=>$('warehouse').replaceChildren(equipmentCleanupPanel(cleanupData));
  drawCleanup();
`);
const cleanupOpen='[data-equipment-cleanup="open"]',cleanupMode='[data-equipment-cleanup="mode"]',cleanupScope='[data-equipment-cleanup="scope"]';
const cleanupTotal='[data-equipment-cleanup="totals"]',cleanupConfirm='[data-equipment-cleanup="confirm"]',cleanupExclusive='[data-equipment-cleanup="exclusive"]';
const cleanupIds=()=>[...w.document.querySelectorAll('[data-equipment-cleanup-id]')].map(r=>r.dataset.equipmentCleanupId);
const beforeCleanup=captured().length;
get(cleanupOpen).click();
check('One-click cleanup defaults to N/R, up to +9, with a preview only',()=>{
  assert.equal(captured().length,beforeCleanup);
  assert.equal(get(cleanupMode).value,'cleanup_max');
  assert.equal(get(cleanupScope).value,'2');
  assert.deepEqual(cleanupIds(),['9007199254740993']);
  assert.match(get(cleanupTotal).textContent,/2,000.*精炼粉末 × 102/);
});
change(cleanupScope,'4');change(cleanupMode,'cleanup_efficient');
check('Expanded scope keeps protected gear out and updates the +7 reward and cost',()=>{
  assert.deepEqual(cleanupIds(),['9007199254740993','9007199254740994','9007199254740995']);
  assert.match(get(cleanupTotal).textContent,/900.*精炼粉末 × 219/);
});
get('[data-equipment-cleanup-id="9007199254740993"]').click();
change(cleanupMode,'cleanup_direct');
check('Direct salvage is free and respects deselected gear across mode changes',()=>{
  assert.equal(get('[data-equipment-cleanup-id="9007199254740993"]').checked,false);
  assert.match(get(cleanupTotal).textContent,/2 \/ 3 件 · 预计金币 0.*精炼粉末 × 67/);
});
get(cleanupConfirm).click();await tick();
check('Confirmation freezes exact large IDs, fingerprints, scope and gold estimate',()=>{
  const request=captured().at(-1);assert.equal(request.name,'equipment_salvage');
  assert.deepEqual(request.parameters.ids,['9007199254740994','9007199254740995']);
  assert.deepEqual(Object.keys(request.parameters.expected),request.parameters.ids);
  assert.equal(request.parameters.mode,'cleanup_direct');assert.equal(request.parameters.max_grade,'4');
  assert.equal(request.parameters.gold_estimate,0);assert.equal(request.parameters.include_exclusive,false);
});
run(`
  inv.equipment.push(${JSON.stringify(equip('9007199254742010',4,{exclusive:true}))});
  cleanupData.equipment_cleanup.equipment['9007199254742010']={grade:4,exclusive_duplicate:true,options:{
    cleanup_max:{level:9,gold:4000,rewards:{'8:10':115}},
    cleanup_direct:{level:0,gold:0,rewards:{'8:10':40}}
  }};
  drawCleanup();
`);
get(cleanupOpen).click();
check('Duplicate exclusive recovery is off by default',()=>{
  assert.equal(get(cleanupExclusive).checked,false);
  assert.deepEqual(cleanupIds(),['9007199254740993']);
});
const beforeExclusive=captured().length;
get(cleanupExclusive).click();
check('Exclusive opt-in adds an eligible UR copy outside ordinary rarity scope and preserves the best',()=>{
  assert.equal(captured().length,beforeExclusive);
  assert.equal(get(cleanupScope).value,'2');
  assert.deepEqual(cleanupIds(),['9007199254740993','9007199254742010']);
  assert.match(get(cleanupTotal).textContent,/重复专武 1 件/);
  assert.match(get('#operation-content').textContent,/重复专武/);
});
get(cleanupExclusive).click();
check('Switching opt-in off removes the duplicate from the preview and totals',()=>{
  assert.deepEqual(cleanupIds(),['9007199254740993']);
  assert.doesNotMatch(get(cleanupTotal).textContent,/重复专武/);
});
get(cleanupExclusive).click();change(cleanupMode,'cleanup_direct');
get('[data-equipment-cleanup-id="9007199254740993"]').click();
get(cleanupConfirm).click();await tick();
check('A confirmed duplicate submits only the reviewed exact ID with explicit opt-in',()=>{
  const request=captured().at(-1).parameters;
  assert.deepEqual(request.ids,['9007199254742010']);
  assert.deepEqual(Object.keys(request.expected),request.ids);
  assert.equal(request.max_grade,'2');assert.equal(request.include_exclusive,true);assert.equal(request.gold_estimate,0);
});
run('cleanupData.refinement_candidate={equipment:"1"};drawCleanup();');
check('An unresolved refinement candidate disables one-click cleanup',()=>assert(get(cleanupOpen).disabled));
run(`inv.equipment=${JSON.stringify([equip('100',4),equip('101',4)])};
  inv.equipment[1]._equipment.monster_hunt=true;`);
reset();get('[data-equipment-select="101"]').click();
check('Monster equipment is excluded from both warehouse full-upgrade controls',()=>{
  assert(get('[data-equipment-selected-upgrade]').disabled);
  get('[data-equipment-upgrade]').click();
  const rows=[...get('#operation-content').querySelectorAll('tbody tr')];
  assert.equal(rows.length,1);
  assert.match(rows[0].textContent,/模拟装备 100/);
  assert.doesNotMatch(rows[0].textContent,/模拟装备 101/);
});
run("$('operation-dialog').close();");
run(`inv.equipment=${JSON.stringify([equip('100',4),equip('101',4),equip('102',4)])};
  for(const [i,name,family,quality] of [[0,'同名防具',17,0],[1,'中间一件',20,0],[2,'传说同名防具',17,3]]){
    inv.equipment[i]._name={display_name:name};Object.assign(inv.equipment[i]._equipment,{family,quality});
  }`);
reset();change('[aria-label="装备排序"]','name');
check('Name sorting keeps different qualities in the same equipment family together',()=>{
  const shown=ids();
  assert.equal(Math.abs(shown.indexOf('100')-shown.indexOf('102')),1);
});
run(`inv.equipment=${JSON.stringify(Array.from({length:105},(_,i)=>equip(String(1000+i),3,{score:i,stars:1})))};equipmentSelection.clear();equipmentView.page=0;renderWarehouse();`);
check('Warehouse paginates large inventories',()=>{assert.equal(cards().length,48);assert(get('.pager').textContent.includes('1 / 3'));});
get('[data-equipment-select-all]').click();check('Select all filtered includes equipment on other pages',()=>assert.equal(run('equipmentSelection.size'),105));
[...w.document.querySelectorAll('.pager button')].find(b=>b.textContent==='下一页').click();check('Selections persist across pages',()=>{assert.equal(w.document.querySelectorAll('.equipment-card input:checked').length,48);assert(get('.pager').textContent.includes('2 / 3'));});
run('state.active="busy";renderWarehouse();');check('Active job disables all salvage operations',()=>{for(const selector of ['[data-equipment-rare]','[data-equipment-upgrade]','[data-equipment-selected-break]','[data-equipment-select-all]'])assert(get(selector).disabled);});
run('state.active=null;inv.equipment=[];renderWarehouse();');check('Empty inventory remains usable',()=>assert(get('#warehouse').textContent.includes('没有符合条件')));
check('No DOM errors or network calls occurred',()=>assert.deepEqual(errors,[]));
console.log(JSON.stringify({checks:checks.length,errors:errors.length,synthetic:true,game_requests:0,resource_mutations:0,browser_visual_qa:false}));
})().catch(error=>{console.error(error.stack);process.exitCode=1;});
