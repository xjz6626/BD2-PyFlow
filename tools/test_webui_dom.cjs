/* Offline DOM interaction checks, NOT browser/visual acceptance.
 * Uses ignored, pinned jsdom and explicitly identified HTTP fixtures. Synthetic
 * cases below validate UI contracts only, never current account eligibility. No browser
 * automation, game requests, real execution requests, or external assets.
 * /api/run below is a local mock; no real HTTP requests leave this process.
 */
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const {createHash}=require('node:crypto');
const root=path.resolve(__dirname,'..');
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const directory=path.resolve(root,process.argv[2]||'local-validation/2026-11-16/webui-usability/current-dom-fixtures');
const meta=JSON.parse(fs.readFileSync(path.join(directory,'meta.private.json'),'utf8'));
const fixture=JSON.parse(fs.readFileSync(path.join(directory,'current-ui-state.private.json'),'utf8'));
const fullJobs=new Map(fixture.jobs.map(j=>[j.id,j]));
fixture.jobs=fixture.jobs.map(j=>j.result?{...j,result_available:true,result:Object.fromEntries(Object.entries(j.result).filter(([k])=>['validation','message','route','battle_result','change_vp','turns','events'].includes(k)))}:j);
fixture.login={authenticated:true,logged_in_at:'offline-fixture'};
fixture.reconciliation_required=false;fixture.arena_pending=false;fixture.active=null;
fixture.recovery=null;fixture.daily_recovery=null;
assert(fixture.snapshot,'Current HTTP snapshot is required; never silently substitute an old fixture.');
const iconManifest=JSON.parse(fs.readFileSync(path.join(root,'backend/static/game-icons/manifest.json'),'utf8'));
const artworkManifest=JSON.parse(fs.readFileSync(path.join(root,'backend/static/game-icons/artwork-manifest.json'),'utf8'));
const growthMetadata=JSON.parse(fs.readFileSync(path.join(root,'backend/static/game-icons/growth-catalog.json'),'utf8'));
const rosterCharacters=fixture.panels.growth.inventory.characters.filter(c=>growthMetadata.characters[c.id]?.is_temporary!==true);
const virtualConsole=new VirtualConsole(),errors=[],requests=[];
let failNextRun=false;
virtualConsole.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM(fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8'),{
  url:'http://127.0.0.1:8772/',runScripts:'outside-only',pretendToBeVisual:true,virtualConsole});
const w=dom.window;
const intervals=[];
w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
w.HTMLDialogElement.prototype.close=function(){this.open=false;};
w.setInterval=fn=>{intervals.push(fn);return intervals.length;};
w.fetch=async(url,options={})=>{
  requests.push({url,body:options.body?JSON.parse(options.body):null});
  if(url==='/api/run'&&failNextRun){failNextRun=false;throw Error('synthetic ambiguous local transport');}
  let data;
  if(url==='/api/meta')data=meta;
  else if(url==='/api/state')data=fixture;
  else if(url.startsWith('/api/jobs/'))data=fullJobs.get(decodeURIComponent(url.slice('/api/jobs/'.length)));
  else if(url==='/static/game-icons/manifest.json')data=iconManifest;
  else if(url==='/static/game-icons/artwork-manifest.json')data=artworkManifest;
  else if(url==='/static/game-icons/growth-catalog.json')data=growthMetadata;
  else if(url.startsWith('/api/names'))data={items:[],total:0};
  else if(url==='/api/sync')data={state:'cached'};
  else if(url==='/api/recovery/abandon'){
    fixture.abandonment=null;
    fixture.reconciliation_required=false;
    data={message:'已放弃旧操作并解锁。'};
  }
  else if(url==='/api/run'){
    const v=JSON.parse(options.body),id='offline-'+requests.length;
    data={id,name:v.name,state:'succeeded',label:meta.operations[v.name]||v.name,
      started_at:'2026-11-16T11:00:00+08:00',result:{validation:'离线模拟回执'},
      requests:[{prefix:'001-mock',path:'/OfflineOnly',http_status:200,error_type:0,decoded:true,elapsed_ms:15,request_seq:'9007199254740993'}],
      rewards:[{type:4,id:0,count:'100',_name:{kind:'currency',id:'4',display_name:'金币'}}]};
    fixture.jobs.unshift(data);fixture.active=null;
  } else if(url==='/api/settings')data=JSON.parse(options.body);
  else throw Error('Unexpected offline test request: '+url);
  return {ok:true,json:async()=>data};
};
const context=dom.getInternalVMContext();
const run=code=>vm.runInContext(code,context);
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const provenancePath=path.join(directory,'fixture-provenance.private.json');
const report={type:'offline DOM interactions, no visual QA or live account acceptance',
  fixture:{directory:path.relative(root,directory).replaceAll('\\','/'),
    sha256:createHash('sha256').update(fs.readFileSync(path.join(directory,'current-ui-state.private.json'))).digest('hex'),
    provenance:fs.existsSync(provenancePath)?JSON.parse(fs.readFileSync(provenancePath,'utf8')):null},
  checks:[],synthetic_cases:[],resource_mutations:0};
const check=(name,fn)=>{try{fn();report.checks.push(name);}catch(e){e.message=name+': '+e.message;throw e;}};
const syntheticCheck=(name,fn)=>{check('[synthetic] '+name,fn);report.synthetic_cases.push(name);};
const featureButton=label=>[...w.document.querySelectorAll('#feature-body button')].find(b=>b.textContent===label);
const sentOperations=()=>requests.filter(r=>r.url==='/api/run');
function syntheticPanel(feature,panel){
  // Copy the panel map so these cases never mutate the input HTTP fixture.
  run(`state.panels={...state.panels,[${JSON.stringify(feature)}]:${JSON.stringify(panel)}};
    state.syncStatus={...state.syncStatus,[${JSON.stringify(feature)}]:{state:'succeeded'}};
    state.login={authenticated:true};state.active=null;state.reconciliation=false;
    state.submitting=false;state.submissionUnknown=false;state.recovery=null;
    go(${JSON.stringify(feature)});renderFeature(true)`);
}
async function checkDispatchContracts(){
  const missing={available:false,status:'missing_state',reason:'催化剂实时余额与扣费后余额来源未确认。',missing_state:['wallet.12.current_balance','wallet.12.post_balance_source']};
  const panel={feature:'dispatch',queried_at:'synthetic',stale:false,server_time:2000,
    responses:{DispatchInfo:{dispatch_info:[{id:103,end_time:3000},{id:104,end_time:1000}]}},eligibility:missing,
    characters:[{index:'9007199254740993',name:'模拟派遣角色甲',level:2,catalyst_per_dispatch:3,eligibility:missing,
      options:[{id:101,name:'模拟候选甲',level:2,state:'ready',eligibility:missing},
        {id:102,name:'模拟候选乙',level:2,state:'ready',eligibility:missing},
        {id:103,name:'模拟进行中',level:1,state:'running',end_time:3000,eligibility:{available:false,reason:'同一对象仍在派遣中。'}},
        {id:104,name:'模拟待领取',level:1,state:'claimable',end_time:1000,eligibility:{available:false,reason:'请先领取已完成派遣。'}}]},
      {index:'9007199254740995',name:'模拟派遣角色乙',level:3,catalyst_per_dispatch:5,eligibility:missing,
        options:[{id:201,name:'模拟角色乙专属候选',level:3,state:'ready',eligibility:missing}]}]};
  syntheticPanel('dispatch',panel);
  syntheticCheck('Dispatch displays exact wallet gap, character cost, running and unclaimed reasons',()=>{
    const text=w.document.querySelector('#feature-body').textContent;
    assert(text.includes(missing.reason));assert(text.includes('每次催化剂 3'));
    assert(text.includes('派遣中'));assert(text.includes('已完成待领取'));
    assert(!text.includes('当前场景解锁证据'));
    assert.deepEqual([...w.document.querySelectorAll('#feature-body .task-choice input')].map(e=>e.value),['101','102','103','104']);
  });
  const before=sentOperations().length;
  featureButton('开始所选派遣').click();
  syntheticCheck('Missing wallet keeps dispatch start disabled and sends no operation',()=>{
    assert(featureButton('开始所选派遣').disabled);assert.equal(sentOperations().length,before);
    assert(w.document.querySelector('#feature-body input[value="103"]').disabled);
    assert(w.document.querySelector('#feature-body input[value="104"]').disabled);
  });
  const character=w.document.querySelector('#feature-body select');character.value='9007199254740995';character.dispatchEvent(new w.Event('change'));
  syntheticCheck('Changing dispatch character replaces candidates and shows its own cost',()=>{
    assert.deepEqual([...w.document.querySelectorAll('#feature-body .task-choice input')].map(e=>e.value),['201']);
    assert(w.document.querySelector('#feature-body').textContent.includes('模拟角色乙专属候选'));
    assert(!w.document.querySelector('#feature-body').textContent.includes('模拟候选甲'));
    assert(character.selectedOptions[0].textContent.includes('每次催化剂 5'));
  });
  // A hypothetical zero-cost design validates the supported UI contract. This
  // is not evidence that any current client dispatch is free or can be started.
  const zero=JSON.parse(JSON.stringify(panel));zero.responses.DispatchInfo.dispatch_info=[];
  zero.eligibility={available:true,status:'available',reason:'模拟零费用资格已确认'};
  zero.characters=[{...zero.characters[0],catalyst_per_dispatch:0,eligibility:zero.eligibility,
    options:[{...zero.characters[0].options[0],eligibility:zero.eligibility}]}];
  syntheticPanel('dispatch',zero);
  syntheticCheck('An available dispatch still requires explicit target selection',()=>assert(featureButton('开始所选派遣').disabled));
  w.document.querySelector('#feature-body .task-choice input').click();
  syntheticCheck('Hypothetical zero-cost selected dispatch displays exact cost and enables start',()=>{
    assert(!featureButton('开始所选派遣').disabled);
    assert(w.document.querySelector('#feature-body').textContent.includes('本次预计消耗：催化剂 0'));
  });
  const enabled=featureButton('开始所选派遣'),zeroBefore=sentOperations().length;
  enabled.click();enabled.click();await tick();await tick();
  syntheticCheck('Dispatch mock sends one selected target and preserves exact int64 character',()=>{
    assert.equal(sentOperations().length,zeroBefore+1);
    const body=sentOperations().at(-1).body;assert.equal(body.name,'dispatch_start');
    assert.equal(body.parameters.character,'9007199254740993');assert.deepEqual(body.parameters.ids,['101']);
  });
  w.document.querySelector('#reward-dialog').close();
}
async function checkArenaContracts(){
  const panel={feature:'arena',queried_at:'synthetic',stale:false,resources:[],
    responses:{PvpBattleUserInfo:{base_info:{vp:1234,win_count:2,lose_count:1}},ChargeCostInfo:{cost:[{type:15,count:99}]}},
    eligibility:{available:true,status:'available',available_free_tickets:11,reason:'模拟当前资格已确认',expected_cost:[{name:'免费竞技场券',count:1}]}};
  const before=sentOperations().length;
  const cases=[['missing_state','资格数据待补查','缺少当前战队有效状态'],['unsupported','当前机制未支持','当前对手机制尚未支持'],['unavailable','当前条件不足','当前免费竞技场券不足'],['reconciliation_required','当前对局待核对','原对局提交结果待核对']];
  for(const [status,label,reason] of cases){
    const gate={...panel.eligibility,available:false,status,reason,missing_state:status==='missing_state'?['arena.deck.current']:[]};
    syntheticPanel('arena',{...panel,eligibility:gate});
    featureButton('按所选倍率挑战一场').click();
    syntheticCheck('Arena '+status+' uses backend reason and cannot start despite raw balances',()=>{
      const text=w.document.querySelector('#feature-body').textContent;
      assert(text.includes(label));assert(text.includes(reason));assert(featureButton('按所选倍率挑战一场').disabled);
      if(status==='missing_state')assert(text.includes('需要补查：arena.deck.current'));
    });
  }
  syntheticPanel('arena',{...panel,eligibility:undefined});
  syntheticCheck('Arena without backend eligibility remains disabled',()=>assert(featureButton('按所选倍率挑战一场').disabled));
  syntheticPanel('arena',{...panel,stale:true});
  syntheticCheck('Stale arena snapshot overrides a previously available gate',()=>{
    assert(featureButton('按所选倍率挑战一场').disabled);assert(w.document.querySelector('#feature-body').textContent.includes('资格快照已失效'));
  });
  syntheticPanel('arena',panel);run("state.syncStatus.arena={state:'failed',error:'模拟竞技场同步失败'};renderFeature(true)");
  syntheticCheck('Arena sync failure keeps displayed score and disables start',()=>{
    assert(featureButton('按所选倍率挑战一场').disabled);assert(w.document.querySelector('#feature-body').textContent.includes('当前 VP 1234'));
    assert(w.document.querySelector('#feature-freshness').textContent.includes('模拟竞技场同步失败'));
  });
  syntheticPanel('arena',panel);
  syntheticCheck('Current available arena gate enables one-match action with stated cost',()=>{
    assert(!featureButton('按所选倍率挑战一场').disabled);assert(w.document.querySelector('#feature-body').textContent.includes('预计 11 场 · 每场 1 倍'));
    assert.equal(sentOperations().length,before);
  });
  const boosted={...panel,arena_options:{max_multiplier:40,available_free_tickets:11,available_persistent_tickets:8,match_conditions_available:true},
    rank_progress:{label:'白金I · 下一段 红宝石III：1900 VP（还差 83 分）'}};
  syntheticPanel('arena',boosted);
  const arenaInput=key=>w.document.querySelector('[data-arena="'+key+'"]');
  const input=(key,value)=>{const e=arenaInput(key);e.value=String(value);e.dispatchEvent(new w.Event('input',{bubbles:true}));};
  syntheticCheck('Arena defaults to zero persistent budget with rank beside VP',()=>{
    assert.equal(arenaInput('persistent-budget').value,'0');assert.equal(arenaInput('persistent-slider').value,'0');
    assert(arenaInput('rank').textContent.includes('当前 VP 1234 · 白金I · 下一段 红宝石III：1900 VP（还差 83 分）'));
  });
  input('multiplier',4);
  syntheticCheck('Arena fixed multiplier preserves remainder tickets',()=>{
    assert(arenaInput('plan').textContent.includes('预计 2 场 · 每场 4 倍'));
    assert(arenaInput('plan').textContent.includes('免费券 8 张、持久券 0 张'));
    assert(arenaInput('plan').textContent.includes('余票 3 张'));
  });
  input('persistent-slider',3);
  syntheticCheck('Arena slider updates input and mixed payment preview',()=>{
    assert.equal(arenaInput('persistent-budget').value,'3');
    assert(arenaInput('plan').textContent.includes('预计 3 场 · 每场 4 倍'));
    assert(arenaInput('plan').textContent.includes('免费券 11 张、持久券 1 张'));
    assert(arenaInput('plan').textContent.includes('余票 2 张'));
  });
  input('persistent-budget',5);
  syntheticCheck('Arena numeric budget updates slider without sending requests',()=>{
    assert.equal(arenaInput('persistent-slider').value,'5');
    assert(arenaInput('plan').textContent.includes('预计 4 场 · 每场 4 倍'));
    assert.equal(sentOperations().length,before);
  });
  for(const [key,value] of [['persistent-budget',9],['persistent-budget',-1],['multiplier',0],['multiplier',41],['multiplier',1.5]]){
    input('multiplier',4);input('persistent-budget',5);input(key,value);
    syntheticCheck('Arena invalid '+key+' '+value+' disables both actions',()=>{
      assert(arenaInput('single').disabled);assert(arenaInput('batch').disabled);
    });
  }
  run('arenaSelection.tickets=2;arenaSelection.persistent_tickets=4');
  syntheticPanel('arena',{...boosted,arena_options:{...boosted.arena_options,available_free_tickets:0},
    eligibility:{...panel.eligibility,available:false,status:'unavailable',reason:'免费券为零',match_conditions_available:true}});
  syntheticCheck('Arena explicit paid budget can enable a free-empty account',()=>{
    assert(!arenaInput('batch').disabled);assert(arenaInput('plan').textContent.includes('预计 2 场 · 每场 2 倍'));
    assert(arenaInput('plan').textContent.includes('免费券 0 张、持久券 4 张'));
  });
  const batchBefore=sentOperations().length;arenaInput('batch').click();await tick();await tick();
  syntheticCheck('Arena one-click sends selected boost and fixed paid budget once',()=>{
    const sent=sentOperations().slice(batchBefore);assert.equal(sent.length,1);
    assert.equal(sent[0].body.kind,'workflow');assert.equal(sent[0].body.name,'arena_batch');
    assert.deepEqual(sent[0].body.parameters,{tickets:2,persistent_tickets:4});
  });
  w.document.querySelector('#reward-dialog').close();
  run('arenaSelection.tickets=1;arenaSelection.persistent_tickets=0');
  for(const label of ['结算已确认，仅退出当前对局','仅补查当前对局结果']){
    syntheticPanel('arena',panel);
    run(`state.reconciliation=true;state.recovery={operation:'arena',label:'核对竞技场状态',action:'arena_check',can_resume:true,resume_label:${JSON.stringify(label)}};renderFeature(true);renderRunning()`);
    syntheticCheck('Arena recovery renders backend stage label: '+label,()=>{
      assert(featureButton(label));assert(w.document.querySelector('#running-detail').textContent.includes(label));
      assert(!w.document.querySelector('#running-detail').textContent.includes('继续当前对局'));
      assert(featureButton('按所选倍率挑战一场').disabled);
    });
    const previous=sentOperations().length;
    [...w.document.querySelectorAll('#running-detail button')].find(b=>b.textContent===label).click();await tick();await tick();
    syntheticCheck('Arena staged recovery submits only resume: '+label,()=>{
      const sent=sentOperations().slice(previous);assert.equal(sent.length,1);
      assert.equal(sent[0].body.kind,'action');assert.equal(sent[0].body.name,'arena_resume');assert.deepEqual(sent[0].body.parameters,{});
    });
    w.document.querySelector('#reward-dialog').close();
  }
  syntheticPanel('arena',panel);
  run("state.reconciliation=true;state.recovery={operation:'arena',label:'核对竞技场状态',action:'arena_check',can_resume:false};renderFeature(true);renderRunning()");
  const previous=sentOperations().length;featureButton('核对当前对局状态').click();await tick();await tick();
  syntheticCheck('Unknown arena outcome offers read-only reconciliation without a new match',()=>{
    const sent=sentOperations().slice(previous);assert.equal(sent.length,1);
    assert.equal(sent[0].body.kind,'action');assert.equal(sent[0].body.name,'arena_check');
  });
  w.document.querySelector('#reward-dialog').close();
}
async function checkDailyContinuation(){
  const recovery={job_id:'synthetic-original-daily-job',label:'继续剩余日常步骤',can_resume:true,
    reason:'模拟上次日常中断，沿用原计划继续。',summary:{completed:3,skipped:1,pending:2,free_rice_spent:7,free_rice_budget:15}};
  run(`state.dailyRecovery=${JSON.stringify(recovery)};state.reconciliation=false;state.recovery=null;go('routine');renderFeature(true)`);
  syntheticCheck('Daily continuation displays completed skipped remaining and actual budget usage',()=>{
    const text=w.document.querySelector('#feature-body').textContent;
    assert(text.includes(recovery.reason));assert(text.includes('已完成 3 · 已跳过 1 · 剩余 2'));assert(text.includes('免费米饭实际消耗 7 / 15'));
    assert(!featureButton(recovery.label).disabled);
  });
  const previous=sentOperations().length;featureButton(recovery.label).click();await tick();await tick();
  syntheticCheck('Daily continuation resumes the original job instead of creating a new daily run',()=>{
    const sent=sentOperations().slice(previous);assert.equal(sent.length,1);
    assert.equal(sent[0].body.kind,'action');assert.equal(sent[0].body.name,'daily_resume');
    assert.equal(sent[0].body.parameters.job_id,recovery.job_id);assert.deepEqual(Object.keys(sent[0].body.parameters),['job_id']);
  });
  w.document.querySelector('#reward-dialog').close();
  run(`state.dailyRecovery={...${JSON.stringify(recovery)},can_resume:false,reason:'模拟先核对已提交步骤'};renderFeature(true)`);
  const locked=sentOperations().length;featureButton(recovery.label).click();
  syntheticCheck('Locked daily continuation preserves its reason and cannot resubmit',()=>{
    assert(featureButton(recovery.label).disabled);assert(w.document.querySelector('#feature-body').textContent.includes('模拟先核对已提交步骤'));
    assert.equal(sentOperations().length,locked);
  });
  run('state.dailyRecovery=null;renderFeature(true)');
}
async function checkGrowthFilters(){
  run("growthSelection.character=null;growthSelection.characterSearch='';growthSelection.costumeSearch='';growthSelection.characterFilters=growthDefaultFilters();growthSelection.costumeFilters=growthDefaultFilters();growthSelection.characterSort='default';growthSelection.costumeSort='default';go('growth')");
  const inv={...fixture.panels.growth.inventory,characters:rosterCharacters},before=requests.filter(r=>r.url==='/api/run').length;
  const cards=()=>[...w.document.querySelectorAll('#feature-body .growth-card')];
  const ids=()=>cards().map(e=>e.dataset.invenIndex);
  const open=()=>w.document.querySelector('[data-growth-filter-open]').click();
  const apply=()=>w.document.querySelector('[data-growth-filter-apply]').click();
  const cancel=()=>[...w.document.querySelectorAll('#operation-content button')].find(b=>b.textContent==='取消').click();
  const range=(min,max)=>{w.document.querySelector('#operation-content input[aria-label^="最低"]').value=String(min);w.document.querySelector('#operation-content input[aria-label^="最高"]').value=String(max);};
  open();
  check('Game-style filter dialog includes five elements and held star rarities',()=>{assert.equal(w.document.querySelectorAll('[data-growth-element]').length,5);assert.deepEqual([...w.document.querySelectorAll('[data-growth-rarity]')].map(e=>Number(e.dataset.growthRarity)),[5,4,3]);});
  w.document.querySelector('[data-growth-element="0"]').click();w.document.querySelector('[data-growth-element="1"]').click();
  check('Element selection is multi-select and stays draft until applied',()=>{assert.equal(w.document.querySelectorAll('[data-growth-element][aria-pressed=true]').length,2);assert.equal(cards().length,inv.characters.length);});
  w.document.querySelector('[data-growth-rarity="5"]').click();range(1,60);apply();
  const expected=inv.characters.filter(c=>[0,1].includes(growthMetadata.characters[c.id].element)&&growthMetadata.characters[c.id].rarity===5&&c.level>=1&&c.level<=60).map(c=>c.inven_index);
  check('Elements use OR within a group and AND with rarity level and name',()=>{assert.deepEqual(ids(),expected);assert(expected.length>0);assert.equal(w.document.querySelectorAll('.growth-filter-tag').length,3);assert(w.document.querySelector('.growth-count').textContent.includes(' / '+inv.characters.length));});
  const order=w.document.querySelector('select[aria-label="角色排序"]');order.value='level_desc';order.dispatchEvent(new w.Event('change'));
  check('Level sorting is numeric descending on the filtered subset',()=>{const levels=ids().map(id=>inv.characters.find(c=>c.inven_index===id).level);assert.deepEqual(levels,[...levels].sort((a,b)=>b-a));assert.equal(ids().length,expected.length);});
  const beforeCancel=ids();open();w.document.querySelector('[data-growth-element="4"]').click();cancel();
  check('Cancelling filter edits preserves the committed result',()=>assert.deepEqual(ids(),beforeCancel));
  open();range(80,20);apply();
  check('Inverted level range is rejected without changing the roster',()=>{assert(w.document.querySelector('#operation-dialog').open);assert(w.document.querySelector('.growth-filter-error').textContent.includes('不能高于'));assert.deepEqual(ids(),beforeCancel);});
  w.document.querySelector('[data-growth-filter-reset]').click();apply();
  check('Reset and apply clears all filter groups without resetting sort',()=>{assert.equal(cards().length,inv.characters.length);assert.equal(w.document.querySelectorAll('.growth-filter-tag').length,0);assert.equal(w.document.querySelector('select[aria-label="角色排序"]').value,'level_desc');});
  const rarityOrder=w.document.querySelector('select[aria-label="角色排序"]');rarityOrder.value='rarity_asc';rarityOrder.dispatchEvent(new w.Event('change'));
  check('Rarity sorting uses design-table stars instead of level or awakening',()=>{const stars=ids().map(id=>growthMetadata.characters[inv.characters.find(c=>c.inven_index===id).id].rarity);assert.deepEqual(stars,[...stars].sort((a,b)=>a-b));});
  for(const direction of ['desc','asc']){
    const selector=w.document.querySelector('select[aria-label="角色排序"]');selector.value='obtained_'+direction;selector.dispatchEvent(new w.Event('change'));
    check('Character obtained order '+direction+' follows exact inventory sequence',()=>{const expected=inv.characters.map(c=>c.inven_index).sort((a,b)=>a===b?0:(BigInt(a)<BigInt(b)?-1:1)*(direction==='asc'?1:-1));assert.deepEqual(ids(),expected);});
  }
  check('Obtained sorting preserves adjacent int64 values and leaves unknown indices last',()=>{
    const expression=`(()=>{const rows=[{inven_index:'9007199254740993',level:1},{inven_index:'10',level:100},{inven_index:'9007199254740992',level:100},{inven_index:'2',level:1},{inven_index:'invalid',level:1}];const original=rows.map(c=>c.inven_index);return {ascending:growthFilteredRows(rows,growthDefaultFilters(),'obtained_asc','character').map(c=>c.inven_index),descending:growthFilteredRows(rows,growthDefaultFilters(),'obtained_desc','character').map(c=>c.inven_index),original:rows.map(c=>c.inven_index),before:original};})()`;
    const r=JSON.parse(JSON.stringify(run(expression)));assert.deepEqual(r.ascending,['2','10','9007199254740992','9007199254740993','invalid']);assert.deepEqual(r.descending,['9007199254740993','9007199254740992','10','2','invalid']);assert.deepEqual(r.original,r.before);
  });
  check('Water element zero stays distinct from missing metadata',()=>{const character=inv.characters.find(c=>growthMetadata.characters[c.id].element===0);const expression=`growthFilteredRows([${JSON.stringify(character)},{id:'unknown',inven_index:'missing',level:1,_name:{display_name:'未知'}}],{elements:[0],rarities:[],minLevel:'',maxLevel:''},'default','character').map(c=>c.inven_index)`;assert.deepEqual(Array.from(run(expression)),[character.inven_index]);});
  open();w.document.querySelector('[data-growth-element="0"]').click();apply();
  const target=inv.characters.find(c=>growthMetadata.characters[c.id].element===0&&inv.costumes.some(v=>v._name.useUniqueCharId===c._name.uniqueCharId&&(v.level??0)===0));assert(target);
  const search=w.document.querySelector('#feature-body input[type=search]');search.value=target._name.display_name;search.dispatchEvent(new w.Event('input'));
  cards().find(c=>c.dataset.invenIndex===target.inven_index).click();
  const owned=inv.costumes.filter(c=>c._name.useUniqueCharId===target._name.uniqueCharId);
  check('Entering a character keeps all their outfits visible independent of character filters',()=>{assert.equal(cards().length,owned.length);assert(w.document.querySelector('select[aria-label="服装排序"]'));assert.equal(w.document.querySelectorAll('.growth-filter-tag').length,0);});
  open();range(0,2);apply();
  check('Costume filtering uses its own strengthening range including zero',()=>{assert.deepEqual(ids(),owned.filter(c=>(c.level??0)>=0&&(c.level??0)<=2).map(c=>c.inven_index));assert(ids().length>0);});
  check('Costume obtained order works both directions with strengthening filters retained',()=>{
    for(const direction of ['desc','asc']){
      const selector=w.document.querySelector('select[aria-label="服装排序"]');selector.value='obtained_'+direction;selector.dispatchEvent(new w.Event('change'));
      const expected=owned.filter(c=>(c.level??0)>=0&&(c.level??0)<=2).map(c=>c.inven_index).sort((a,b)=>a===b?0:(BigInt(a)<BigInt(b)?-1:1)*(direction==='asc'?1:-1));assert.deepEqual(ids(),expected);assert.equal(w.document.querySelectorAll('.growth-filter-tag').length,1);
    }
  });
  w.document.querySelector('[data-growth-back]').click();
  check('Returning preserves character filters search and sorting separately',()=>{assert.equal(w.document.querySelector('#feature-body input[type=search]').value,target._name.display_name);assert.equal(w.document.querySelector('select[aria-label="角色排序"]').value,'obtained_asc');assert(w.document.querySelector('.growth-active-filters').textContent.includes('水'));assert.equal(requests.filter(r=>r.url==='/api/run').length,before);});
  w.document.querySelector('[data-growth-filter-clear]').click();
  check('Clear filters retains the independent name search',()=>{assert(!w.document.querySelector('.growth-active-filters'));assert.equal(w.document.querySelector('#feature-body input[type=search]').value,target._name.display_name);});
  run("growthSelection.character=null;growthSelection.characterSearch='';growthSelection.costumeSearch='';growthSelection.characterFilters=growthDefaultFilters();growthSelection.costumeFilters=growthDefaultFilters();growthSelection.characterSort='default';growthSelection.costumeSort='default';renderFeature(true)");
}
async function checkGrowthTemporaryCharacters(){
  run("growthSelection.character=null;growthSelection.characterSearch='';growthSelection.characterFilters=growthDefaultFilters();growthSelection.characterSort='default';go('growth')");
  const inventory=fixture.panels.growth.inventory,records=inventory.characters.filter(c=>c._name.display_name==='威廉明娜');
  const permanent=records.find(c=>!growthMetadata.characters[c.id].is_temporary),temporary=records.find(c=>growthMetadata.characters[c.id].is_temporary);
  check('Wilhelmina plot copy is excluded while her permanent character card remains',()=>{
    assert(permanent);assert(temporary);assert.equal(records.length,2);
    const cards=[...w.document.querySelectorAll('#feature-body .growth-card')].filter(c=>c.querySelector('.growth-card-name').textContent==='威廉明娜');
    assert.equal(cards.length,1);assert.equal(cards[0].dataset.invenIndex,permanent.inven_index);assert.equal(inventory.characters.length,91);assert.equal(w.document.querySelectorAll('#feature-body .growth-card').length,rosterCharacters.length);
  });
  [...w.document.querySelectorAll('#feature-body .growth-card')].find(c=>c.dataset.invenIndex===permanent.inven_index).click();
  check('The permanent Wilhelmina card still opens all three held costumes',()=>{
    const expected=inventory.costumes.filter(c=>c._name.useUniqueCharId===permanent._name.uniqueCharId).map(c=>c.inven_index).sort();
    assert.equal(expected.length,3);assert.deepEqual([...w.document.querySelectorAll('#feature-body .growth-card')].map(c=>c.dataset.invenIndex).sort(),expected);
  });
  run(`growthSelection.character=${JSON.stringify(temporary.inven_index)};renderFeature(true)`);
  check('An old selection of the hidden plot copy safely returns to the permanent roster',()=>{assert.equal(run('growthSelection.character'),null);assert(!w.document.querySelector('[data-growth-back]'));assert([...w.document.querySelectorAll('.growth-card')].some(c=>c.dataset.invenIndex===permanent.inven_index));});
  check('Temporary filtering preserves same-name permanent records unknown metadata and original inventory',()=>{
    const expression=`(()=>{const rows=[{id:${JSON.stringify(permanent.id)},inven_index:'real',_name:{display_name:'同名角色'}},{id:${JSON.stringify(temporary.id)},inven_index:'plot',_name:{display_name:'同名角色'}},{id:'unknown-permanent',inven_index:'other',_name:{display_name:'同名角色'}}];return {ids:growthRosterCharacters(rows).map(c=>c.inven_index),raw:rows.map(c=>c.inven_index)};})()`;
    const result=JSON.parse(JSON.stringify(run(expression)));assert.deepEqual(result.ids,['real','other']);assert.deepEqual(result.raw,['real','plot','other']);
  });
}
async function checkEventContracts(){
  if(!meta.features.some(f=>f.id==='activities'))return;
  const panel={feature:'activities',queried_at:'synthetic',responses:{},hubs:[{name:'模拟活动',playing:false,play_end_time:'1000',end_time:'2000'}],
    stories:[{uid:'9007199254740993',name:'模拟已完成剧情',complete:true,available:false,start_time:'1',end_time:'2000'},
      {uid:'9007199254740995',name:'模拟可推进剧情',complete:false,available:true,start_time:'1',end_time:'2000'}],
    missions:[{event_id:'12',group_id:3,id:1,event_name:'模拟任务组',name:'模拟任务',value:1,target:1,claimable:true}],
    rewards:[{name:'模拟签到',day:2,reward:'模拟道具',count:3,claimed:true}],
    shops:[{uid:'9007199254740997',name:'模拟商店',end_time:'2000',products:[{group_id:22,id:33,sale_group:0,name:'模拟商品',price:{name:'模拟代币',count:3},bought:1,remaining:2,stock:7,max_count:2,available:true}]}],
    minigames:[{uid:'9007199254740999',kind:'roulette',end_time:'2000',cost:{name:'模拟转盘券',count:2},stock:8,free:1,tries:4,max_count:4,available:true}],
    combat:{supported:true,reason:'离线模拟战斗资格',stages:[
      {uid:'9007199254741001',group_id:1,id:11,name:'普通战斗 · 11',power:1000,cost:1,available:true,complete:false,challenges:[0],challenge_count:3,challenge_goals:['在战斗中获胜','胜利且全员生存','在8回合内获胜']},
      {uid:'9007199254741003',group_id:2,id:1,name:'挑战战斗 · 1',power:5000,cost:1,available:false,reason:'请先通关前置关卡',challenges:[],challenge_count:3}],
      hunts:[{id:77,season:20,name:'模拟魔兽',level:5,highest_damage:'1234567890123',daily_damage:'9999',available:true,end_time:'2000',
        teams:[{team:1,count:1},{team:2,count:2},{team:3,count:2}],costume_ban:[101],burst_ban:[102]}]}};
  const tab=id=>w.document.querySelector('[data-event-tab="'+id+'"]');
  syntheticPanel('activities',panel);tab('stories').click();
  syntheticCheck('Activities expose all seven native tabs and exchange-period wording',()=>{
    assert.equal(w.document.querySelectorAll('[data-event-tab]').length,7);
    assert(w.document.querySelector('#feature-body').textContent.includes('游玩已结束 · 兑换期'));
    const buttons=w.document.querySelectorAll('.event-story button');assert(buttons[0].disabled);assert(!buttons[1].disabled);
  });
  const before=sentOperations().length;
  w.document.querySelectorAll('.event-story button')[0].click();
  syntheticCheck('Already completed event story never submits again',()=>assert.equal(sentOperations().length,before));
  w.document.querySelectorAll('.event-story button')[1].click();await tick();await tick();
  syntheticCheck('Event story preserves exact schedule int64 and submits once',()=>{
    assert.equal(sentOperations().length,before+1);assert.equal(sentOperations().at(-1).body.name,'event_story');
    assert.equal(sentOperations().at(-1).body.parameters.uid,'9007199254740995');
  });w.document.querySelector('#reward-dialog').close();
  syntheticPanel('activities',panel);tab('battles').click();
  syntheticCheck('Battle cards retain group name challenges cost and locked stage reason',()=>{
    const cards=w.document.querySelectorAll('.event-battle');assert.equal(cards.length,2);
    assert(cards[0].textContent.includes('普通战斗'));assert(cards[0].textContent.includes('在8回合内获胜'));
    assert(!cards[0].querySelector('button').disabled);assert(cards[1].querySelector('button').disabled);
  });
  w.document.querySelector('.event-battle button').click();await tick();await tick();
  syntheticCheck('One event battle sends exact schedule and stage without result override',()=>{
    const b=sentOperations().at(-1).body;assert.equal(b.name,'event_battle');assert.deepEqual(b.parameters,{uid:'9007199254741001',id:11});
  });w.document.querySelector('#reward-dialog').close();
  for(const [label,practice] of [['练习一场',true],['正式挑战一场',false]]){
    syntheticPanel('activities',panel);tab('hunts').click();
    syntheticCheck('Monster hunt displays team relay bans and exact large damage before '+label,()=>{
      const text=w.document.querySelector('.monster-hunt').textContent;assert(text.includes('第 3 队 2 人'));assert(text.includes('1234567890123'));assert(text.includes('本期禁用服装：101'));
    });
    featureButton(label).click();await tick();await tick();
    syntheticCheck('Monster hunt '+label+' sends the correct boolean mode and season',()=>{
      const b=sentOperations().at(-1).body;assert.equal(b.name,'monster_hunt');assert.deepEqual(b.parameters,{id:77,season:20,practice});
    });w.document.querySelector('#reward-dialog').close();
  }
  syntheticPanel('activities',{...panel,combat:{...panel.combat,supported:false,errors:['模拟宿主未就绪']}});tab('battles').click();
  syntheticCheck('Unavailable combat runtime disables battle submission and retains other tabs',()=>{
    assert([...w.document.querySelectorAll('.event-battle button')].every(b=>b.disabled));assert(tab('shops'));assert(w.document.querySelector('#feature-body').textContent.includes('模拟宿主未就绪'));
  });
  syntheticPanel('activities',panel);tab('missions').click();
  syntheticCheck('Activity mission tab shows real progress and claimable group',()=>{
    assert.equal(tab('missions').getAttribute('aria-selected'),'true');assert(w.document.querySelector('[data-event-content]').textContent.includes('1 / 1'));
    assert(!featureButton('领取本组达标任务').disabled);
  });
  tab('rewards').click();syntheticCheck('Event rewards show day reward and recorded claim status',()=>{
    const text=w.document.querySelector('[data-event-content]').textContent;assert(text.includes('模拟签到'));assert(text.includes('模拟道具 × 3'));assert(text.includes('已领取'));
  });
  tab('shops').click();let qty=w.document.querySelector('.event-product input');qty.value='3';qty.dispatchEvent(new w.Event('input'));
  syntheticCheck('Shop quantity beyond limit is disabled and total cost stays explicit',()=>{
    assert(w.document.querySelector('[data-shop-buy]').disabled);assert.equal(w.document.querySelector('[data-shop-cost]').textContent,'合计消耗 模拟代币 × 9');
  });
  qty.value='2';qty.dispatchEvent(new w.Event('input'));w.document.querySelector('[data-shop-buy]').click();await tick();await tick();
  syntheticCheck('Shop purchase sends selected quantity and exact product identity',()=>{
    const b=sentOperations().at(-1).body;assert.equal(b.name,'event_shop_buy');assert.deepEqual(b.parameters,{uid:'9007199254740997',group_id:22,id:33,sale_group:0,count:'2'});
  });w.document.querySelector('#reward-dialog').close();
  syntheticPanel('activities',panel);tab('minigames').click();featureButton('免费转动一次').click();await tick();await tick();
  syntheticCheck('Free roulette sends exactly one free draw and no paid substitution',()=>{
    const b=sentOperations().at(-1).body;assert.equal(b.name,'event_mini');assert.equal(b.parameters.mini_action,'free');assert.equal(b.parameters.count,1);
  });w.document.querySelector('#reward-dialog').close();
  syntheticPanel('activities',panel);tab('minigames').click();qty=w.document.querySelector('[data-event-content] input');qty.value='4';qty.dispatchEvent(new w.Event('input'));featureButton('使用活动道具转动').click();await tick();await tick();
  syntheticCheck('Paid roulette sends the bounded explicitly selected draw count',()=>{
    const b=sentOperations().at(-1).body;assert.equal(b.parameters.mini_action,'paid');assert.equal(b.parameters.count,'4');
  });w.document.querySelector('#reward-dialog').close();
  const puzzle={uid:'71',kind:'puzzle',end_time:'2000',cost:{name:'模拟拼图券',count:1},stock:2,columns:2,clear_count:1,max_count:2,available:true,can_renew:false,
    cells:[{id:99,value:'棕',opened:true,reward:'字块'},{id:105,value:'色',opened:false,reward:'模拟金币'},{id:107,value:'尘',opened:false,reward:'字块'}]};
  syntheticPanel('activities',{...panel,minigames:[puzzle]});tab('minigames').click();
  syntheticCheck('Puzzle renders server cell IDs and blocks opened cells and premature renewal',()=>{
    assert(w.document.querySelector('[data-puzzle-cell="99"]').disabled);assert(!w.document.querySelector('[data-puzzle-cell="105"]').disabled);
    assert(featureButton('领取完本轮后换下一板').disabled);
  });
  w.document.querySelector('[data-puzzle-cell="105"]').click();await tick();await tick();
  syntheticCheck('Puzzle click sends the actual reward cell ID',()=>assert.equal(sentOperations().at(-1).body.parameters.cell,105));w.document.querySelector('#reward-dialog').close();
  syntheticPanel('activities',{...panel,minigames:[{...puzzle,kind:'bingo',cells:[{id:0,value:3,opened:true},{id:1,value:4,opened:false}]}]});tab('minigames').click();
  syntheticCheck('Bingo uses a read-only board and explicit random-open actions',()=>{
    assert.equal(w.document.querySelectorAll('[data-mini-kind="bingo"] button').length,0);assert(featureButton('随机开启一格'));assert(featureButton('随机开启 2 格'));
  });
  syntheticPanel('activities',panel);
  run("state.reconciliation=true;state.recovery={action:'combat_check',label:'核对活动原局',can_resume:true,resume_action:'combat_resume',resume_label:'继续原活动战斗'};renderRunning()");
  [...w.document.querySelectorAll('#running-detail button')].find(b=>b.textContent==='继续原活动战斗').click();await tick();await tick();
  syntheticCheck('Event combat recovery submits its own resume action instead of arena resume',()=>{
    const b=sentOperations().at(-1).body;assert.equal(b.kind,'action');assert.equal(b.name,'combat_resume');assert.deepEqual(b.parameters,{});
  });w.document.querySelector('#reward-dialog').close();
  for(const mode of ['logged_out','pending']){
    syntheticPanel('activities',panel);run(mode==='logged_out'?"state.login={authenticated:false};renderFeature(true)":"state.reconciliation=true;renderFeature(true)");
    for(const id of ['stories','battles','hunts','missions','rewards','shops','minigames']){
      tab(id).click();syntheticCheck('Activities '+mode+' blocks changes in '+id,()=>{
        const enabled=[...w.document.querySelectorAll('[data-event-content] button')].filter(b=>!b.closest('.pager')&&!b.disabled).map(b=>b.textContent);
        assert.deepEqual(enabled,[],mode+' '+id+' has enabled actions');
      });
    }
  }
  syntheticPanel('growth',fixture.panels.growth);
  syntheticCheck('Costume enhancement badges include +0 and +5 without adding them to character cards',()=>{
    for(const level of [0,5]){const e=run(`growthCard({inven_index:'x',level:${level},_name:{display_name:'模拟服装'}},{kind:'costume',id:'101'},'costume',()=>{})`);assert.equal(e.querySelector('.growth-card-enhance').textContent,'+'+level);}
    const e=run("growthCard({inven_index:'x',level:100,_name:{display_name:'模拟角色'}},{kind:'character',id:'10'},'character',()=>{})");assert(!e.querySelector('.growth-card-enhance'));
  });
  const pool={group_id:211,name:'模拟卡池',free:false,ticket_options:[],rates:[{name:'模拟五星',rate:0.03,description:'仅当前池'}],rate_source:'模拟公示'};
  syntheticPanel('gacha',{pools:[pool],history:{rows:[{time:'1000',pool:'模拟卡池',count:1,rewards:{}}],next_cursor:'9007199254740993',has_more:true,
    statistics:[{name:'模拟累计',total:100,counts:[{name:'模拟五星',count:4,rate:0.04}]}]}});
  featureButton('查看概率').click();syntheticCheck('Gacha dialog displays current pool public rates separately from historical statistics',()=>{
    assert(w.document.querySelector('#operation-content').textContent.includes('3.0000%'));assert(w.document.querySelector('#feature-body').textContent.includes('4.00%'));
    assert(w.document.querySelector('#feature-body').textContent.includes('历史占比不代表当前卡池公示概率'));
  });w.document.querySelector('#operation-dialog').close();
  featureButton('加载更早记录').click();await tick();await tick();
  syntheticCheck('Gacha history sends exact read-only cursor without a reward popup',()=>{
    const b=sentOperations().at(-1).body;assert.equal(b.name,'gacha_history');assert.equal(b.parameters.cursor,'9007199254740993');assert(!w.document.querySelector('#reward-dialog').open);
  });
}
async function checkCachedTemplate(){
  const html=fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8')
    .replace(/\s*<script src="\/static\/game-icons.js" defer><\/script>/,'')
    .replace(/\s*<link rel="stylesheet" href="\/static\/game-icons.css">/,'');
  const legacy=new JSDOM(html,{url:'http://127.0.0.1:8772/#growth',runScripts:'outside-only',pretendToBeVisual:true,virtualConsole});
  try{
    const lw=legacy.window,lc=legacy.getInternalVMContext(),localRequests=[];
    lw.setInterval=()=>1;
    lw.fetch=async url=>{localRequests.push(url);const data=url==='/api/meta'?meta:url==='/api/state'?fixture:url==='/api/sync'?{state:'cached'}:url==='/static/game-icons/manifest.json'?iconManifest:url==='/static/game-icons/artwork-manifest.json'?artworkManifest:url==='/static/game-icons/growth-catalog.json'?growthMetadata:null;if(!data)throw Error('Unexpected legacy test request '+url);return {ok:true,json:async()=>data};};
    const append=lw.document.head.append.bind(lw.document.head);
    lw.document.head.append=(...nodes)=>{
      append(...nodes);
      for(const e of nodes)if(e.tagName==='SCRIPT'&&e.getAttribute('src')==='/static/game-icons.js'){
        new vm.Script(fs.readFileSync(path.join(root,'backend/static/game-icons.js'),'utf8')).runInContext(lc);
        e.dispatchEvent(new lw.Event('load'));
      }
    };
    for(const file of ['assistant.js','app.js'])new vm.Script(fs.readFileSync(path.join(root,'backend/static',file),'utf8')).runInContext(lc);
    for(let i=0;i<7;i++)await tick();
    check('Cached old HTML loads icon script and CSS without a server restart',()=>{assert(lw.document.querySelector('script[src="/static/game-icons.js"]'));assert(lw.document.querySelector('link[href="/static/game-icons.css"]'));assert(lw.document.querySelector('#feature-body .growth-card .game-icon img'));assert(lw.document.querySelector('#feature-body .growth-card .game-artwork img'));assert.equal(lw.document.querySelector('#notice').textContent,'');});
    check('Cached-template bootstrap uses local reads and a background sync only',()=>{assert(localRequests.includes('/api/sync'));assert(localRequests.every(x=>['/api/meta','/api/state','/api/sync','/static/game-icons/manifest.json','/static/game-icons/artwork-manifest.json','/static/game-icons/growth-catalog.json'].includes(x)));});
  }finally{legacy.window.close();}
}
async function main(){
  const scripts=[...w.document.querySelectorAll('script[src]')].map(e=>e.getAttribute('src')).filter(src=>/^\/static\/[a-z0-9-]+\.js$/.test(src));
  assert(scripts.includes('/static/assistant.js')&&scripts.includes('/static/app.js'),'Current template scripts are required');
  for(const src of scripts){const file=src.slice('/static/'.length);new vm.Script(fs.readFileSync(path.join(root,'backend/static',file),'utf8'),{filename:file}).runInContext(context);}
  for(let i=0;i<5;i++)await tick();
  intervals.forEach(fn=>fn());await tick();
  check('Opening UI performs local reads and background sync without login or user operation',()=>{assert(requests.some(r=>r.url==='/api/sync'));assert(requests.every(r=>['/api/meta','/api/state','/api/sync','/static/game-icons/manifest.json','/static/game-icons/artwork-manifest.json','/static/game-icons/growth-catalog.json'].includes(r.url)));});
  check('Gold and free diamond use distinct real icons',()=>{const a=run("gameIcon({kind:'currency',id:4})"),b=run("gameIcon({kind:'currency',id:3})");assert(a.querySelector('img'));assert(b.querySelector('img'));assert.notEqual(a.querySelector('img').src,b.querySelector('img').src);});
  check('Equipment and resource namespaces do not collide',()=>{assert.deepEqual(Array.from(run("gameIconKeys({_name:{kind:'equipment',id:'10001'},inven_index:'9007199254740993'})")),['equipment:10001']);assert.deepEqual(Array.from(run("gameIconKeys({_name:{kind:'resource',id:'10001'},item_unique_id:'9007199254740993'})")),['resource:10001']);});
  check('Owned character uses its current costume before default art',()=>{const keys=Array.from(run("gameIconKeys({_name:{kind:'character',id:'10'},costume_id:102})"));assert.deepEqual(keys,['costume:102','character:10']);assert.equal(run("gameIcon({_name:{kind:'character',id:'10'},costume_id:102}).dataset.iconKey"),'costume:102');});
  check('Held costume skin has priority over default design',()=>{assert.deepEqual(Array.from(run("gameIconKeys({_name:{kind:'costume',id:'101'},design_id:102})")),['costume_design:102','costume:101']);});
  check('Currency item type selects art instead of zero item ID',()=>assert.equal(run("gameIcon({_name:{kind:'currency',id:'0',item_type:4}}).dataset.iconKey"),'currency:4'));
  check('Unknown icon has a stable fallback without a broken image',()=>{const e=run("gameIcon({kind:'resource',id:'missing',name:'未提供图标'})");assert(e.classList.contains('is-fallback'));assert(!e.querySelector('img'));assert(e.querySelector('svg'));});
  check('Image load failure falls back once without another request',()=>{const e=run("gameIcon({kind:'currency',id:4})");e.querySelector('img').dispatchEvent(new w.Event('error'));assert(!e.querySelector('img'));assert(e.classList.contains('is-fallback'));});
  check('Image URL is restricted to the local hashed artwork cache',()=>{run("gameIconManifest.entries['resource:unsafe']='unsafe';gameIconManifest.sprites.unsafe={file:'https://example.com/a.webp'}");const e=run("gameIcon({kind:'resource',id:'unsafe'})");assert(!e.querySelector('img'));});
  for(const f of meta.features){
    run(`go(${JSON.stringify(f.id)})`);
    check('Feature page '+f.id,()=>{assert.equal(w.document.querySelector('#page-'+(f.id==='relationships'?'relationships':'assistant')).classList.contains('hidden'),false);assert(!w.document.querySelector('#feature-body').textContent.includes('undefined'));});
  }
  check('Every registered feature has a navigation icon',()=>assert.equal(w.document.querySelectorAll('#feature-nav svg').length,meta.features.length));
  run("go('rewards')");
  check('Pass cards preserve current eligibility and disable rewards with no current claim',()=>{
    const panel=[...w.document.querySelectorAll('#feature-body .feature-panel')].find(p=>p.querySelector('h2')?.textContent==='通行证任务与奖励');
    assert(panel,'The pass section must remain independently identifiable');
    const cards=[...panel.querySelectorAll('.cards > .card')],passes=fixture.panels.rewards.passes||[];
    assert.equal(cards.length,passes.length);
    passes.forEach((pass,i)=>{assert.equal(cards[i].querySelector('h3').textContent,pass.name);if(pass.reason)assert(cards[i].textContent.includes(pass.reason));assert.equal(cards[i].querySelector('button').disabled,!pass.claimable?.length);});
  });
  run("go('gacha')");
  check('Actual banner title is displayed instead of product button text',()=>assert(w.document.querySelector('#feature-body').textContent.includes(fixture.panels.gacha.pools[0].name)));
  const ticketSelect=w.document.querySelector('#feature-body .pool-card select');
  const ticketButton=[...w.document.querySelectorAll('#feature-body .pool-card button')].find(b=>b.textContent==='券单抽');
  assert(ticketButton&&!ticketButton.disabled);
  const beforePull=requests.filter(r=>r.url==='/api/run').length;
  ticketButton.click();ticketButton.click();await tick();await tick();
  check('Direct gacha execution pins the explicitly selected ticket type',()=>{const r=requests.findLast(r=>r.url==='/api/run');assert.equal(r.body.name,'pull');assert.equal(r.body.parameters.ticket_id,ticketSelect.value);assert.equal(r.body.parameters.mode,'ticket1');});
  check('Rapid double click submits one operation without request preview',()=>{assert.equal(requests.filter(r=>r.url==='/api/run').length-beforePull,1);assert(!requests.some(r=>r.url==='/api/prepare'||r.url==='/api/execute'));assert(!w.document.querySelector('#preview-dialog'));});
  check('Actual reward receipt opens a simple popup with item count and art',()=>{assert(w.document.querySelector('#reward-dialog').open);assert(w.document.querySelector('#reward-content').textContent.includes('金币'));assert(w.document.querySelector('#reward-content').textContent.includes('100'));assert(w.document.querySelector('#reward-content img'));});
  check('Detailed request logs keep HTTP code business code time and exact seq',()=>{const text=w.document.querySelector('#history-list').textContent;assert(text.includes('/OfflineOnly'));assert(text.includes('200'));assert(text.includes('15 ms'));assert(text.includes('9007199254740993'));});
  w.document.querySelector('#reward-dialog').close();
  const afterPopup=requests.length;await run('poll()');
  check('Polling does not reopen old reward popups',()=>assert(!w.document.querySelector('#reward-dialog').open));
  for(const route of meta.routes){
    run(`selectRoute(state.meta.routes.find(r=>r.name===${JSON.stringify(route.name)}))`);
    check('Route form '+route.name,()=>assert(w.document.querySelector('#route-form')));
    if(route.mode!=='query')check('Unsafe raw submit disabled '+route.name,()=>assert(w.document.querySelector('#route-form button[type=submit]').disabled));
  }
  run("go('routine')");
  const choices=[...w.document.querySelectorAll('#feature-body .task-choice input')];
  choices.forEach(c=>{c.checked=c.dataset.dailyStep==='mail';});
  [...w.document.querySelectorAll('#feature-body button')].find(b=>b.textContent==='保存日常配置').click();await tick();
  check('Daily configuration saves selected steps and bounded rice budget',()=>{const r=requests.findLast(r=>r.url==='/api/settings');assert.deepEqual(r.body.daily.steps,['mail']);assert.equal(Number(r.body.daily.rice_budget),40);assert.equal(r.body.daily.hunt_group_id,2);});
  check('Daily checklist exposes the audit panel and explicit manual gaps',()=>{assert(w.document.querySelector('#feature-body').textContent.includes('日常／周常补漏'));assert(w.document.querySelector('#feature-body').textContent.includes('需手动'));assert(w.document.querySelector('#feature-body').textContent.includes('一键做日常'));});
  run("go('growth')");
  check('Growth starts with permanent character cards containing only portrait artwork and name',()=>{const cards=w.document.querySelectorAll('#feature-body .growth-card');assert.equal(cards.length,rosterCharacters.length);assert(!w.document.querySelector('#feature-body .growth-grid table'));assert.equal(w.document.querySelectorAll('#feature-body .growth-toolbar select').length,1);assert(w.document.querySelector('select[aria-label="角色排序"]'));const c=cards[0];assert.equal(c.children.length,3);assert(c.querySelector('.game-artwork img'));assert(c.querySelector('.growth-card-icon img'));assert(c.querySelector('.growth-card-name').textContent);assert.equal(c.querySelectorAll('button').length,0);if(fixture.panels.growth.growth_options)assert(w.document.querySelector('[data-growth-plan="submit"]'));});
  check('Every held costume belongs to exactly one permanent character group',()=>{const grouped=Array.from(run('growthRosterCharacters(state.panels.growth.inventory.characters).flatMap(c=>growthCostumes(c,state.panels.growth.inventory.costumes).map(v=>v.inven_index))'));assert.deepEqual(grouped.sort(),fixture.panels.growth.inventory.costumes.map(c=>c.inven_index).sort());assert.equal(new Set(grouped).size,grouped.length);});
  const growthBeforeBrowse=requests.filter(r=>r.url==='/api/run').length;
  w.document.querySelector('#feature-body .growth-card').click();
  check('Clicking a character shows exactly their owned costume cards',()=>{const id=run('growthSelection.character'),character=fixture.panels.growth.inventory.characters.find(c=>c.inven_index===id),expected=fixture.panels.growth.inventory.costumes.filter(c=>String(c._name.useUniqueCharId)===String(character._name.uniqueCharId)).map(c=>c.inven_index).sort();assert(expected.length);assert.deepEqual([...w.document.querySelectorAll('#feature-body .growth-card')].map(c=>c.dataset.invenIndex).sort(),expected);assert([...w.document.querySelectorAll('#feature-body .growth-card')].every(c=>c.dataset.growthKind==='costume'));assert(!w.document.querySelector('#feature-body .growth-grid table'));});
  check('Unworn costumes use design-table owner relations while exact int64 links stay distinct',()=>{const ids=Array.from(run(`growthCostumes({inven_index:'9007199254740993',_name:{uniqueCharId:'1'}},[
    {inven_index:'a',use_char:'9007199254740993'},
    {inven_index:'b',use_char:'9007199254740992'},
    {inven_index:'c',use_char:'0',_name:{useUniqueCharId:'1'}},
    {inven_index:'d',use_char:'0',_name:{useUniqueCharId:'2'}}
  ]).map(c=>c.inven_index)`));assert.deepEqual(ids,['a','c']);});
  check('Costume artwork honors explicit design before default art',()=>{const key=Object.keys(artworkManifest.entries).find(k=>k.startsWith('costume_design:')),id=key.split(':')[1],e=run(`gameArtwork({_name:{kind:'costume',id:'missing'},design_id:${JSON.stringify(id)}})`);assert.equal(e.dataset.artworkKey,key);assert(e.querySelector('img'));});
  check('Missing illustration keeps the card name and uses a stable silhouette',()=>{const e=run("growthCard({_name:{display_name:'立绘暂缺角色'},inven_index:'x'},{_name:{kind:'character',id:'missing'}},'character',()=>{})");assert.equal(e.querySelector('.growth-card-name').textContent,'立绘暂缺角色');assert(e.querySelector('.game-artwork.is-fallback svg'));assert(!e.querySelector('.game-artwork img'));});
  check('Illustration load failure removes the broken image without fallback requests',()=>{const art=run("gameArtwork({_name:{kind:'costume',id:'101'}})");assert(art.querySelector('img'));art.querySelector('img').dispatchEvent(new w.Event('error'));assert(art.classList.contains('is-fallback'));assert(!art.querySelector('img'));});
  const selectedGrowthCharacter=run('growthSelection.character');
  w.document.querySelector('#feature-body .growth-card').click();
  check('Clicking a costume opens its own art and potential dialog',()=>{assert(w.document.querySelector('#operation-dialog').open);assert(w.document.querySelector('#operation-content .game-artwork img'));assert(w.document.querySelector('#operation-content').textContent.includes('所属角色'));assert(!w.document.querySelector('#operation-content select:not([multiple])'));});
  w.document.querySelector('#operation-dialog').close();
  const growthSearch=w.document.querySelector('#feature-body input[type=search]');growthSearch.value='不存在的服装 Offline';growthSearch.dispatchEvent(new w.Event('input'));
  check('Costume search stays inside the selected character',()=>{assert.equal(w.document.querySelectorAll('#feature-body .growth-card').length,0);assert.equal(run('growthSelection.character'),selectedGrowthCharacter);assert(w.document.querySelector('#feature-body').textContent.includes('没有匹配的名称'));});
  w.document.querySelector('[data-growth-back]').click();
  check('Back returns to the character grid without an execution request',()=>{assert.equal(w.document.querySelectorAll('#feature-body .growth-card').length,rosterCharacters.length);assert.equal(requests.filter(r=>r.url==='/api/run').length,growthBeforeBrowse);});
  w.document.querySelector('#feature-body .growth-card').click();
  w.document.querySelector('[data-growth-upgrade]').click();
  const amount=w.document.querySelector('#operation-content .material-row input');
  amount.value='1';amount.dispatchEvent(new w.Event('input',{bubbles:true}));
  [...w.document.querySelectorAll('#operation-content button')].find(b=>b.textContent==='执行升级').click();await tick();await tick();
  check('Growth directly executes for selected character with owned material by exact index',()=>{const r=requests.findLast(r=>r.url==='/api/run');assert.equal(r.body.name,'grow');assert.equal(r.body.parameters.character,selectedGrowthCharacter);assert.equal(typeof r.body.parameters.character,'string');assert.equal(Object.keys(r.body.parameters.materials).length,1);assert(w.document.querySelector('#reward-dialog').open);});
  w.document.querySelector('#reward-dialog').close();
  const potentialCostume=fixture.panels.growth.inventory.costumes.find(c=>(fixture.panels.growth.potential[c.inven_index]||[]).some(n=>!n.active));
  const potentialCharacter=fixture.panels.growth.inventory.characters.find(c=>String(c._name.uniqueCharId)===String(potentialCostume._name.useUniqueCharId));
  run(`growthSelection.character=${JSON.stringify(potentialCharacter.inven_index)};growthSelection.costumeSearch='';renderFeature(true)`);
  [...w.document.querySelectorAll('#feature-body .growth-card')].find(c=>c.dataset.invenIndex===potentialCostume.inven_index).click();
  const potentialOption=w.document.querySelector('#operation-content select[multiple] option');potentialOption.selected=true;
  const potentialAmount=w.document.querySelector('#operation-content .material-row input');potentialAmount.value='1';potentialAmount.dispatchEvent(new w.Event('input',{bubbles:true}));
  [...w.document.querySelectorAll('#operation-content button')].find(b=>b.textContent==='激活所选潜能').click();await tick();await tick();
  check('Costume potential submits the exact parent character costume node and material',()=>{const r=requests.findLast(r=>r.url==='/api/run');assert.equal(r.body.name,'nodes');assert.equal(r.body.parameters.character,potentialCharacter.inven_index);assert.equal(r.body.parameters.costume,potentialCostume.inven_index);assert.deepEqual(r.body.parameters.ids,[potentialOption.value]);assert.equal(Object.keys(r.body.parameters.materials).length,1);assert(!w.document.querySelector('#operation-dialog').open);});
  w.document.querySelector('#reward-dialog').close();
  run("{const e=state.panels.equipment.inventory.equipment[0];e.inven_index='9007199254740993';e.use_char='0';e.lock_flag=0;e.keep_flag=0;e._equipment={...e._equipment,supported:true,fingerprint:'a'.repeat(64)};equipmentView.includeExclusive=true;equipmentView.search='9007199254740993';go('equipment');}");
  check('Equipment workshop renders real equipment art in cards',()=>assert(w.document.querySelector('#feature-body .equipment-card .game-icon img')));
  const equipmentCheckbox=w.document.querySelector('#feature-body [data-equipment-select="9007199254740993"]');equipmentCheckbox.checked=true;equipmentCheckbox.dispatchEvent(new w.Event('change'));
  [...w.document.querySelectorAll('#feature-body button')].find(b=>b.textContent==='分解所选').click();await tick();
  check('Equipment dismantle opens a fixed-list preview',()=>assert(w.document.querySelector('#operation-dialog').open));
  w.document.querySelector('[data-equipment-confirm]').click();await tick();await tick();
  syntheticCheck('Equipment selection preserves an int64 beyond JS safe integer',()=>{const r=requests.findLast(r=>r.url==='/api/run');assert.equal(r.body.name,'equipment_salvage');assert.equal(r.body.parameters.ids[0],'9007199254740993');assert.equal(r.body.parameters.expected['9007199254740993'],'a'.repeat(64));});
  w.document.querySelector('#reward-dialog').close();
  check('Equipment includes five slots exclusive tab rarity and costume configuration',()=>{assert.equal(w.document.querySelectorAll('[aria-label="装备分类"] [role=tab]').length,7);const text=w.document.querySelector('#feature-body').textContent;assert(w.document.querySelector('[aria-label="稀有度"]'));assert(text.includes('按服装查看与配置'));assert(text.includes('同角色各服装共享'));});
  run("equipmentView.search='';renderFeature(true)");
  const exclusive=w.document.querySelector('[aria-label="装备分类"] [data-category="exclusive"]');exclusive.click();
  check('Exclusive equipment category names its character owner',()=>{const text=w.document.querySelector('#feature-body').textContent;assert(text.includes('专武 · '));});
  run("go('adventure')");
  check('Adventure uses four horizontal tabs and shows daily gold experience bonus',()=>{assert.equal(w.document.querySelectorAll('.adventure-tabs [role=tab]').length,4);assert(!w.document.querySelector('#feature-body select'));const text=w.document.querySelector('.bonus-strip').textContent;assert(text.includes('金币'));assert(text.includes('经验'));});
  w.document.querySelector('.adventure-tabs [data-category="金币"]').click();
  check('Gold dungeon filter shows three actual difficulty entries',()=>assert.equal([...w.document.querySelectorAll('#feature-body .cards .card')].filter(c=>[...c.querySelectorAll('button')].some(b=>b.textContent==='扫荡')).length,3));
  w.document.querySelector('.adventure-tabs [data-category="属性石"]').click();
  check('Stone tab lists all five current inventory counts',()=>assert.equal(w.document.querySelectorAll('.stone-inventory .reward-item').length,5));
  check('Free and stacked balances show current game terminology, provenance and planned payment',()=>{
    const text=w.document.querySelector('#feature-body').textContent,resources=fixture.panels.adventure.resources;
    assert(resources.length);for(const resource of resources){assert(text.includes(resource.name));assert(text.includes(resource.stack_name));assert(text.includes(resource.stack_source));assert(text.includes(resource.expiry));}
    assert(text.includes('本次预计消耗：免费'));
  });
  run("state.syncStatus.adventure={state:'failed',error:'合成同步失败'};renderFeature(true)");
  check('Failed synchronization keeps data visible and disables sweep',()=>{assert(w.document.querySelector('.stone-inventory'));assert([...w.document.querySelectorAll('#feature-body button')].filter(b=>b.textContent==='扫荡').every(b=>b.disabled));assert(w.document.querySelector('#feature-freshness').textContent.includes('同步失败'));});
  run("state.syncStatus.adventure={state:'succeeded'};go('dispatch')");
  check('Dispatch displays catalyst and requires an explicit supported selection and budget',()=>{
    const text=w.document.querySelector('#feature-body').textContent,panel=fixture.panels.dispatch;assert(text.includes('催化剂'));
    if(panel.manage_available){
      assert(w.document.querySelector('[data-dispatch-manage="submit"]').disabled);
      assert.equal(w.document.querySelector('[data-dispatch-manage="budget"]').value,'0');
      assert(!w.document.querySelector('[data-dispatch-manage="restart"]').checked);
      assert(text.includes('执行前和执行后均刷新真实催化剂余额'));
      const targets=[...w.document.querySelectorAll('[data-dispatch-target]')],options=panel.characters?.[0]?.options||[];
      assert.equal(targets.length,options.length);options.forEach((option,i)=>{assert.equal(targets[i].value,String(option.id));assert.equal(targets[i].disabled,option.state!=='ready');});
    }else{
      const reason=panel.characters?.[0]?.eligibility?.reason||panel.eligibility?.reason;if(reason)assert(text.includes(reason));assert(featureButton('开始所选派遣').disabled);
    }
  });
  run("go('gacha')");
  check('Exhausted free banner pulls are disabled without a paid fallback',()=>{const buttons=[...w.document.querySelectorAll('.pool-card button')].filter(b=>b.textContent.includes('免费'));assert(buttons.length);assert(buttons.every(b=>b.disabled));});
  check('Zero request validation never shows establishing connection',()=>{const e=run("requestLog({state:'failed',failure_category:'local_validation',request_status:'本地校验未通过／未发送请求',requests:[]})");assert(e.textContent.includes('本地校验未通过／未发送请求'));assert(!e.textContent.includes('正在建立连接'));});
  run("showResult({state:'failed',error:'合成后续失败',evidence:'offline-only',requests:[],rewards:[{type:4,id:0,count:'1',_name:{kind:'currency',id:'4',display_name:'金币'}}],result:{resource_changes:[{name:'免费竞技场券',before:52,after:51,delta:-1}]}})");
  check('Failed later step preserves earlier rewards and top-level resume resource changes',()=>{const text=w.document.querySelector('#reward-content').textContent;assert(text.includes('金币'));assert(text.includes('52'));assert(text.includes('51'));assert(text.includes('-1'));});
  w.document.querySelector('#reward-dialog').close();
  run("state.login={authenticated:false};renderFeature(true)");
  check('Game actions are disabled before explicit login',()=>assert([...w.document.querySelectorAll('#feature-body .cards button')].filter(b=>b.textContent!=='查看概率').every(b=>b.disabled)));
  run("state.active='progress-test';state.jobs.unshift({id:state.active,state:'running',phase:'EquipInfo',progress:{step:'目标打造 2/5 · 本批 8 件',done:2,total:5},requests:[{path:'/EquipInfo'},{path:'/AlchemyBatch'}]});renderRunning()");
  check('Running progress keeps activity and batch details while hiding request names',()=>{
    const bar=w.document.querySelector('#running-detail');
    assert.equal(bar.querySelector('progress').value,2);assert.equal(bar.querySelector('progress').max,5);
    assert.equal(bar.querySelector('.running-activity').textContent,'目标打造 2/5 · 本批 8 件');
    assert.doesNotMatch(bar.textContent,/EquipInfo|AlchemyBatch/);
    const summary=bar.querySelector('.running-summary');
    assert.equal(summary.querySelector('button').textContent,'完成当前步骤后停止');
    assert.equal(summary.nextElementSibling,bar.querySelector('progress'));
  });
  run("state.jobs[0].progress.step='同步 /AlchemyBatch';renderRunning()");
  check('Technical progress names use readable labels',()=>{
    assert.equal(w.document.querySelector('#running-detail .running-activity').textContent,'同步 批量炼金');
  });
  run("delete state.jobs[0].progress;renderRunning()");
  check('Running tasks without counts show indeterminate progress',()=>{
    const bar=w.document.querySelector('#running-detail');
    assert.equal(bar.querySelector('progress').position,-1);
    assert.equal(bar.querySelector('.running-activity').textContent,'装备库存');
  });
  run("state.jobs.shift();state.active=null");
  run("state.login={authenticated:true};state.reconciliation=true;state.recovery={operation:'arena',label:'核对竞技场状态',action:'arena_check',can_resume:true};renderRunning()");
  check('Pending arena exposes resume and reconciliation actions',()=>assert(w.document.querySelector('#running-detail').textContent.includes('继续当前对局')));
  run("state.recovery={operation:'hunt',label:'核对副本扫荡状态',action:'hunt_check',can_resume:false};renderRunning()");
  check('Hunt pending never exposes arena recovery',()=>{const text=w.document.querySelector('#running-detail').textContent;assert(text.includes('核对副本扫荡状态'));assert(!text.includes('竞技场'));assert(!text.includes('继续当前对局'));});
  const badJob={id:'synthetic-abandoned',state:'failed',error:'流程未完成；已停止后续步骤，请核对当前状态。',label:'模拟失败',requests:[]};
  const offer={token:'a'.repeat(64),jobs:[badJob.id]};
  run(`state.abandonment=${JSON.stringify(offer)};state.jobs.unshift(${JSON.stringify(badJob)});renderHistory();renderRunning();showResult(state.jobs[0]);`);
  const discard=scope=>w.document.querySelector(scope+' [data-abandon-recovery]');
  check('The same abandon action is available in the error dialog, history and recovery bar',()=>{
    assert(discard('#reward-dialog'));assert(discard('#history-list'));assert(discard('#running-detail'));
  });
  w.confirm=()=>false;
  discard('#reward-dialog').click();await tick();
  check('Cancelling the warning leaves the pending operation in place',()=>{
    assert.equal(requests.filter(r=>r.url==='/api/recovery/abandon').length,0);
    assert(run('state.reconciliation'));
  });
  const priorSends=sentOperations().length;
  w.confirm=()=>true;
  discard('#reward-dialog').click();await tick();await tick();
  check('Abandoning uses a case-bound local action and refreshes controls without replay',()=>{
    assert.deepEqual(requests.filter(r=>r.url==='/api/recovery/abandon').at(-1).body,{confirm:true,token:offer.token});
    assert.equal(sentOperations().length,priorSends);
    assert(!run('state.reconciliation'));
    assert(!w.document.querySelector('#reward-dialog').open);
  });
  fixture.jobs=fixture.jobs.filter(j=>j.id!==badJob.id);
  run("state.reconciliation=false;state.recovery=null");
  failNextRun=true;
  const beforeUnknown=requests.filter(r=>r.url==='/api/run').length;
  await run("prepare('workflow','hunt',{group_id:2,id:21,count:1})");
  await run("prepare('workflow','hunt',{group_id:2,id:21,count:1})");
  check('Ambiguous local submission blocks repeat and asks for current task check',()=>{assert.equal(requests.filter(r=>r.url==='/api/run').length,beforeUnknown+1);assert(run('state.submissionUnknown'));assert(w.document.querySelector('#running-detail').textContent.includes('核对本地任务状态'));});
  [...w.document.querySelectorAll('#running-detail button')].find(b=>b.textContent==='核对本地任务状态').click();await tick();await tick();
  check('Current task reconciliation sends reads without replaying the operation',()=>{assert(!run('state.submissionUnknown'));assert.equal(requests.filter(r=>r.url==='/api/run').length,beforeUnknown+1);});
  await checkDispatchContracts();
  await checkArenaContracts();
  await checkDailyContinuation();
  await checkGrowthFilters();
  await checkGrowthTemporaryCharacters();
  await checkEventContracts();
  await checkCachedTemplate();
  check('All operation submissions used the offline mock only',()=>assert(!requests.some(r=>r.url.startsWith('http')||r.url==='/api/execute')));
  check('No JavaScript DOM errors',()=>assert.deepEqual(errors,[]));
  report.count=report.checks.length;
  fs.writeFileSync(path.join(directory,'dom-validation.private.json'),JSON.stringify(report,null,2));
  console.log(JSON.stringify({checks:report.count,synthetic_cases:report.synthetic_cases.length,feature_pages:meta.features.length,route_forms:meta.routes.length,errors:errors.length,resource_mutations:0,live_acceptance:false}));
  dom.window.close();
}
main().catch(e=>{console.error(e);dom.window.close();process.exitCode=1;});
