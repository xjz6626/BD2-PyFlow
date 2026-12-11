'use strict';
// Offline DOM checks only. All commands below are local stubs, with no HTTP/game requests.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),{JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM(fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8'),{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink});
const w=dom.window,ctx=dom.getInternalVMContext(),run=s=>vm.runInContext(s,ctx);
w.fetch=async()=>{throw Error('Unexpected HTTP request');};
run(fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8').replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,''));
for(const file of ['assistant.js','system-tools.js'])run(fs.readFileSync(path.join(root,'backend/static',file),'utf8'));
run("state.login={authenticated:false};state.active=null;state.reconciliation=false;state.syncStatus={};state.submitting=false;state.submissionUnknown=false;state.jobs=[];state.meta={features:[],operations:{}};var sent=[];prepare=async(kind,name,parameters)=>sent.push({kind,name,parameters});function draw(info){document.getElementById('feature-body').replaceChildren(contentAdapterPanel(info));}");
const get=s=>w.document.querySelector(s),check=(label,f)=>{f();checks.push(label);},tick=()=>new Promise(r=>setImmediate(r));
const report={id:'a'.repeat(16),status:'ready',ready:true,versions:{app_version:'2.38.11',bundle_version:'101'},changes:[{table:'GachaGroupTable',before:10,after:11,added:1,changed:0,removed:0,examples:[{id:'11',name:'新池'}]}],blockers:[]};
(async()=>{
run('draw({})');check('Update and diagnostic scan available without game login',()=>{assert(!get('[data-content-adapter="scan"]').disabled);assert(!get('[data-content-adapter="update"]').disabled);});
get('[data-content-adapter="scan"]').click();await tick();check('Scan sends no browser-supplied version or path',()=>assert.equal(run('JSON.stringify(sent[0])'),JSON.stringify({kind:'workflow',name:'content_scan',parameters:{}})));
run('draw('+JSON.stringify({latest:report})+')');check('New content names and counts are displayed',()=>assert(get('#feature-body').textContent.includes('新池')));
get('[data-content-adapter="activate"]').click();await tick();check('Activation pins the generated candidate ID',()=>assert.equal(run('sent[1].parameters.candidate'),'a'.repeat(16)));
get('[data-content-adapter="update"]').click();await tick();check('Main update requests scan apply and restart together',()=>assert.equal(run('JSON.stringify(sent[2])'),JSON.stringify({kind:'workflow',name:'content_update',parameters:{}})));
for(const [stateKey,value] of [['reconciliation',true],['dailyRecovery',{job_id:'old'}],['backgroundActive','query']]){
 run('state.'+stateKey+'='+JSON.stringify(value)+';draw('+JSON.stringify({latest:report})+')');check('Switch blocked by '+stateKey,()=>assert(get('[data-content-adapter="activate"]').disabled));
 run('state.'+stateKey+'=null');
}
run('draw('+JSON.stringify({latest:{...report,ready:false,status:'review_required',blockers:['新玩法需要适配']}})+')');
check('Unadapted update shows exact blocker and disables activation',()=>{assert(get('[data-content-adapter="activate"]').disabled);assert(get('#feature-body').textContent.includes('新玩法需要适配'));});
check('Unadapted candidate is explicitly not enabled',()=>assert(get('#feature-body').textContent.includes('此候选尚未启用')));
run('draw('+JSON.stringify({latest:{...report,official_versions:{app_version:'2.39.10',bundle_version:'20261118162058'}},active:report.id,restart_required:true})+')');
check('Official versions and pending restart are distinct',()=>{assert(get('#feature-body').textContent.includes('官方客户端 2.39.10'));assert(get('#feature-body').textContent.includes('已选中此候选，等待重启'));});
run('draw('+JSON.stringify({latest:report,active:report.id,can_rollback:true,restart_required:true})+')');check('Pending selected candidate can finish automatic restart',()=>{assert(get('[data-content-adapter="rollback"]'));assert(!get('[data-content-adapter="activate"]').disabled);assert(get('[data-content-adapter="restart"]').textContent.includes('自动完成重启'));});
run('draw('+JSON.stringify({latest:report,deployment:{pending:true,validation:'正在自动重启'}})+')');check('Restart handoff blocks duplicate updates and scans',()=>{assert(get('[data-content-adapter="update"]').disabled);assert(get('[data-content-adapter="activate"]').disabled);assert(get('[data-content-adapter="scan"]').disabled);});
run('state.meta.features=[{id:"system",label:"账号与系统",description:"",routes:[],query:true}];state.page="system";state.panels={};state.contentAdapter={};renderFeature(true)');
check('System tools render before game login or panel synchronization',()=>assert(get('[data-content-adapter="scan"]')));
run('activityTab="minigames";document.getElementById("feature-body").replaceChildren(activitiesPage({minigames:[],unsupported_minigames:[{uid:1776,name:"塔罗战术宾果",reason:"战斗流程尚未适配",end_time:"1795000000000"}]}))');
check('Tactics bingo is visible and has no unsupported execution button',()=>{const el=get('[data-event-content]');assert(el.textContent.includes('塔罗战术宾果'));assert(el.textContent.includes('尚未适配'));assert.equal(el.querySelectorAll('button').length,0);});
run('activityTab="missions";document.getElementById("feature-body").replaceChildren(activitiesPage({missions:[{event_id:"3108",group_id:3108,id:31081,event_name:"Cheer On！助力任务",name:"新任务",value:null,target:5,claimable:false,complete:false,reason:"服务器尚未返回进度"}]}))');
check('Unreported event tasks display unknown progress and disable group claims',()=>{const el=get('[data-event-content]');assert(el.textContent.includes('待同步 / 5'));assert([...el.querySelectorAll('button')].find(b=>b.textContent==='领取本组达标任务').disabled);});
check('No DOM runtime error',()=>assert.deepEqual(errors,[]));
process.stdout.write(JSON.stringify({passed:checks.length,checks},null,2)+'\n');
})().catch(e=>{process.stderr.write(e.stack+'\n');process.exitCode=1;});
