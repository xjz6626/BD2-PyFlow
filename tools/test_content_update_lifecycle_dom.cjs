'use strict';
// Local HTTP fixtures only: verify the actual UI across a service restart.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const template=fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8');
const source=fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8')
  .replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,'')
  .replace('location.reload();','window.__reloads++;'); // Observe only the browser reload side effect.
const job={id:'a'.repeat(16),name:'content_update',label:'一键版本更新',state:'restarting'};
let fixture={service_instance:'old',active:null,jobs:[job],login:{authenticated:true},
  content_adapter:{deployment:{pending:true}},panels:{},synchronization:{}};
let failRead=false,posts=0;
const errors=[],checks=[];
function browser(instance,persisted){
  const sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
  const dom=new JSDOM(template,{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink});
  const w=dom.window,ctx=dom.getInternalVMContext(),run=s=>vm.runInContext(s,ctx);
  w.__reloads=0;
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  if(persisted)w.sessionStorage.setItem('bd2-content-update-job',persisted);
  w.fetch=async(url,options={})=>{
    let data;
    if(url==='/api/run'){posts++;data={...job,state:'running'};}
    else if(url==='/api/state'){if(failRead)throw Error('restart disconnect');data=fixture;}
    else throw Error('Unexpected fixture route '+url);
    return {ok:true,json:async()=>data};
  };
  run(source);
  run(`state.meta={service_instance:${JSON.stringify(instance)},features:[]};state.page='system';
    renderOverview=renderInventory=renderRelationships=renderHistory=renderFeature=renderRunning=()=>{};queueSync=async()=>{};`);
  return {dom,w,run,get:s=>w.document.querySelector(s)};
}
function check(label,fn){fn();checks.push(label);}
(async()=>{
  const old=browser('old');
  await old.run("prepare('workflow','content_update',{})");
  check('Handoff is displayed without an unfinished operation popup',()=>{
    assert(!old.get('#reward-dialog').open);
    assert(!old.get('#taskbar').classList.contains('hidden'));
    assert(old.get('#taskbar').textContent.includes('自动重启'));
    assert(old.get('#login').disabled);
    assert.equal(old.w.sessionStorage.getItem('bd2-content-update-job'),job.id);
  });
  await old.run("prepare('workflow','content_update',{})");
  check('Duplicate click during restart never submits another update',()=>assert.equal(posts,1));
  failRead=true;await old.run('poll()');
  check('Expected disconnect explains automatic reconnect',()=>assert(old.get('#notice').textContent.includes('自动重新连接')));
  failRead=false;fixture={...fixture,service_instance:'new'};await old.run('poll()');
  check('Changed process requests a page reload for fresh CSRF and metadata',()=>assert.equal(old.w.__reloads,1));
  const current=browser('new',old.w.sessionStorage.getItem('bd2-content-update-job'));
  fixture={...fixture,jobs:[{...job,state:'succeeded',result:{validation:'新版数据已启用、服务已自动重启并通过加载核对。'}}],content_adapter:{deployment:{pending:false}}};
  await current.run('poll()');
  check('Completed update survives reload and displays the confirmed result',()=>{
    assert(current.get('#reward-dialog').open);
    assert.equal(current.get('#reward-title').textContent,'操作完成');
    assert(current.get('#reward-content').textContent.includes('通过加载核对'));
    assert(!current.get('#reward-content').textContent.includes('没有可展示的新增物品'));
    assert.equal(current.w.sessionStorage.getItem('bd2-content-update-job'),null);
    assert(!current.get('#login').disabled);
  });
  check('No DOM errors or additional submissions',()=>{assert.deepEqual(errors,[]);assert.equal(posts,1);});
  old.dom.window.close();current.dom.window.close();
  console.log(JSON.stringify({passed:checks.length,checks,game_requests_sent:0},null,2));
})().catch(e=>{console.error(e);process.exitCode=1;});
