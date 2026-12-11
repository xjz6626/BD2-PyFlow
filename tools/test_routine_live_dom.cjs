/* Render the freshly queried routine/rewards panels only. No browser or network. */
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),directory=path.resolve(root,process.argv[2]||'local-validation/2026-11-17/wiki-audit/fixtures');
const fixture=JSON.parse(fs.readFileSync(path.join(directory,'current-ui-state.private.json'),'utf8'));
const meta=JSON.parse(fs.readFileSync(path.join(directory,'meta.private.json'),'utf8'));
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM('<head><meta name="bd2-csrf" content="offline"></head><body><div id="notice"></div><main id="fixture"></main></body>',{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink});
const w=dom.window,ctx=dom.getInternalVMContext(),run=s=>vm.runInContext(s,ctx),get=s=>w.document.querySelector(s),check=(n,f)=>{f();checks.push(n);};
function taskPages(){
 const box=get('[data-audit="tasks"]');let text='';
 // Shared tables paginate at forty rows; inspect all real pages, rather than
 // requiring every event task to appear in the first screen.
 for(let i=0;i<200;i++){
  text+='\n'+box.textContent;
  const pager=box.querySelector('.pager');if(!pager)break;
  const progress=pager.querySelector('p').textContent.match(/第 (\d+) \/ (\d+) 页/);assert(progress);
  if(progress[1]===progress[2])break;
  [...pager.querySelectorAll('button')].find(b=>b.textContent==='下一页').click();
 }
 return text;
}
w.fetch=async()=>{throw Error('Unexpected HTTP request');};
run(fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8').replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,''));
run(fs.readFileSync(path.join(root,'backend/static/assistant.js'),'utf8'));
run(`state.meta=${JSON.stringify(meta)};state.settings=${JSON.stringify(fixture.settings)};state.panels=${JSON.stringify(fixture.panels)};state.login={authenticated:true};state.active=null;state.syncStatus={};gameIconKeys=()=>[];gameIcon=()=>node('span');globalThis.submits=0;api=prepare=()=>{submits++;throw Error('Unexpected submit');};`);
for(const feature of ['routine','rewards']){
 const panel=fixture.panels[feature];assert.equal(fixture.synchronization[feature].state,'succeeded');assert(panel.checklist.audit);
 run(`document.getElementById('fixture').replaceChildren(${feature==='routine'?'routinePage':'rewardsPage'}(state.panels.${feature}));`);
 check(feature+' shows every live period count',()=>{const t=get('[data-audit="periods"]').textContent;for(const p of panel.checklist.audit.periods)assert(t.includes('已领取 '+p.claimed+' / '+p.total));});
 check(feature+' shows all currently unreceived tasks across pages',()=>{const t=taskPages();for(const r of panel.checklist.items.filter(r=>r.status!=='claimed'))assert(t.includes(r.name));});
 check(feature+' keeps received tasks available under the filter',()=>{get('[data-audit="only-open"]').click();const t=taskPages();for(const r of panel.checklist.items)assert(t.includes(r.name));});
 check(feature+' preserves source references and formal terminology',()=>{assert.equal(get('[data-audit="terms"]').querySelectorAll('a').length,4);for(const term of ['强化级别精炼','属性精炼','末日之书'])assert(get('[data-audit="terms"]').textContent.includes(term));});
 check(feature+' never executes during rendering',()=>assert.equal(run('submits'),0));
}
check('Both live panels render without DOM errors',()=>assert.deepEqual(errors,[]));
console.log(JSON.stringify({checks:checks.length,errors:errors.length,read_only_fixture:true,queried_at:fixture.panels.routine.queried_at,game_requests:0,browser_visual_qa:false}));
