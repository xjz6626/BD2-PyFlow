/* Isolated explicit one-chain exploration UI. No HTTP or game connections. */
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM('<!doctype html><head><meta name="bd2-csrf" content="offline"></head><body><div id="notice"></div><main id="fixture"></main></body>',{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink});
const w=dom.window,ctx=dom.getInternalVMContext(),run=s=>vm.runInContext(s,ctx),tick=()=>new Promise(r=>setImmediate(r));
w.fetch=async()=>{throw Error('Unexpected HTTP');};
run(fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8').replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,''));
run(fs.readFileSync(path.join(root,'backend/static/assistant.js'),'utf8'));
const check=(label,fn)=>{fn();checks.push(label);},get=s=>w.document.querySelector(s);
run(`state.meta={features:[],operations:{},daily_steps:[],daily_defaults:{}};state.login={authenticated:true};state.active=null;state.reconciliation=false;state.settings={daily:{}};state.syncStatus={};state.panels={};state.page='routine';globalThis.sent=[];prepare=async(...args)=>sent.push(args);queueSync=async(...args)=>sent.push(['sync',...args]);gameIconKeys=()=>[];gameIcon=()=>node('span');
globalThis.panel={queried_at:'2026-11-18T12:00:00+08:00',stale:false,exploration:{note:'只执行所选根任务；可能切换任务卡带地图。',quests:[
 {quest_id:100041,pack_id:1,name:'真实战斗任务',pack_name:'卡带一',available:true,expected:'a'.repeat(64),stage_count:3,battle_count:1,reason:'固定单链，链尾停止'},
 {quest_id:100001,pack_id:1,name:'已有进度',pack_name:'卡带一',available:true,expected:'b'.repeat(64),stage_count:2,battle_count:0,accepted:true,current_quest_id:100003,reason:'续接当前链'},
 {quest_id:100171,pack_id:2,name:'其他任务',pack_name:'卡带二',available:false,expected:'',stage_count:0,battle_count:0,reason:'已有其他任务进行中'}
]}};state.panels.routine=panel;function render(){document.getElementById('fixture').replaceChildren(explorationQuestPanel(panel));}render();`);
(async()=>{
check('No task is chosen or submitted by default',()=>{assert.equal(get('[data-exploration="quest"]').value,'');assert(get('[data-exploration="execute"]').disabled);assert.equal(run('sent.length'),0);});
check('Offered accepted phase and actual battle count are visible',()=>{const text=get('[data-exploration="quest"]').textContent;assert(text.includes('可接取 · 真实战斗任务'));assert(text.includes('含1战斗'));assert(text.includes('进行中 · 已有进度'));});
check('Unavailable roots remain explained and cannot be selected normally',()=>{const e=get('option[value="100171"]');assert(e.disabled);assert(e.textContent.includes('已有其他任务进行中'));});
get('[data-exploration="quest"]').value='100041';get('[data-exploration="quest"]').dispatchEvent(new w.Event('change'));
check('Choosing one task only enables a bounded explicit preview',()=>{assert(!get('[data-exploration="execute"]').disabled);assert(get('[data-exploration="selection"]').textContent.includes('根任务 #100041'));assert.equal(run('sent.length'),0);});
get('[data-exploration="execute"]').click();await tick();
check('One click prepares exactly one root pack and server snapshot',()=>{const sent=JSON.parse(run('JSON.stringify(sent)'));assert.equal(sent.length,1);assert.deepEqual(sent[0],['workflow','exploration_quest',{quest_id:100041,pack_id:1,expected:'a'.repeat(64)}]);});
get('[data-exploration="quest"]').value='100001';get('[data-exploration="quest"]').dispatchEvent(new w.Event('change'));
check('An accepted root displays its actual remaining stage',()=>assert(get('[data-exploration="selection"]').textContent.includes('当前阶段 #100003')));
get('[data-exploration="execute"]').click();await tick();
check('Accepted task uses the original root rather than an invented new quest',()=>{const sent=JSON.parse(run('JSON.stringify(sent.at(-1))'));assert.equal(sent[2].quest_id,100001);assert.equal(sent[2].expected,'b'.repeat(64));});
for(const [name,change,reset]of [
 ['stale cached board','panel.stale=true','panel.stale=false'],
 ['sync still running',"state.syncStatus.routine={state:'running'}",'state.syncStatus={}'],
 ['sync failed',"state.syncStatus.routine={state:'failed'}",'state.syncStatus={}'],
 ['a newer panel replaced this snapshot','state.panels.routine={...panel}','state.panels.routine=panel'],
 ['busy job',"state.active='running'",'state.active=null'],
 ['unresolved original action','state.reconciliation=true','state.reconciliation=false'],
 ['unauthenticated account','state.login.authenticated=false','state.login.authenticated=true']
]){
 run(change+';render();');get('[data-exploration="quest"]').value='100041';get('[data-exploration="quest"]').dispatchEvent(new w.Event('change'));
 check(name+' disables execution',()=>assert(get('[data-exploration="execute"]').disabled));run(reset+';render();');
}
run('panel.stale=true;render();');get('[data-exploration="quest"]').value='100041';get('[data-exploration="execute"]').disabled=false;get('[data-exploration="execute"]').click();await tick();
check('Click guard rejects a stale snapshot even if DOM disabled is bypassed',()=>assert.equal(run('sent.length'),2));
run('panel.stale=false;render();');get('[data-exploration="refresh"]').click();await tick();
check('Refresh requests only the routine snapshot',()=>assert.deepEqual(JSON.parse(run('JSON.stringify(sent.at(-1))')),['sync','routine',true]));
run('panel.exploration.quests=[];render();');
check('Empty current board has no hidden execution button',()=>{assert(!get('[data-exploration="execute"]'));assert(get('#fixture').textContent.includes('没有可展示的探索任务'));});
check('Recent result belongs to the routine page and preview uses game labels',()=>{assert.equal(run("operationFeature('exploration_quest')"),'routine');const names=JSON.parse(run("JSON.stringify(previewNames({quest_id:100041,pack_id:1,expected:'a'}))"));assert.equal(names['探索根任务 ID'],100041);assert.equal(names['卡带 ID'],1);});
check('No DOM errors occurred',()=>assert.deepEqual(errors,[]));
console.log(JSON.stringify({checks:checks.length,errors:errors.length,synthetic:true,http_requests:0,game_requests:0,browser_visual_qa:false}));
})().catch(e=>{console.error(e.stack);process.exitCode=1;});
