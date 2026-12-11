'use strict';
// Offline DOM contract: explicit original job only, never a game request.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const html=fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8');
const dom=new JSDOM(html,{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink});
const run=s=>vm.runInContext(s,dom.getInternalVMContext()),w=dom.window;
w.fetch=async()=>{throw Error('Unexpected network request');};
run(fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8').replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,''));
for(const match of html.matchAll(/<script src="\/static\/([^"]+)" defer><\/script>/g))if(match[1]!=='app.js')run(fs.readFileSync(path.join(root,'backend/static',match[1]),'utf8'));
const job={id:'b6c987a048bc7fc3',name:'exploration_quest',label:'探索',state:'failed',started_at:'2026-11-18T06:07:55+08:00',evidence:'exact-original-job'};
run('state.login={authenticated:true};state.active=null;state.submitting=false;var sent=[];prepare=async(kind,name,parameters={})=>sent.push({kind,name,parameters});');
const button=()=>w.document.querySelector('[data-exploration-resume-job]');
function render(value=job){run('state.jobs=['+JSON.stringify(value)+'];renderHistory();');}
(async()=>{
  render();assert(button());assert.equal(button().getAttribute('data-exploration-resume-job'),job.id);
  button().click();await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(JSON.parse(run('JSON.stringify(sent)')),[{kind:'action',name:'exploration_quest_resume',parameters:{job_id:job.id}}]);
  run('state.login.authenticated=false;renderHistory();');assert(button().disabled);
  run('state.login.authenticated=true;state.active="other";renderHistory();');assert(button().disabled);
  run('state.active=null;state.submitting=true;renderHistory();');assert(button().disabled);
  run('state.submitting=false;');
  for(const update of [{name:'daily_explore'},{state:'succeeded'},{state:'running'},{id:'../source'},{evidence:''},{resolved_by:'c'.repeat(16)}]){render({...job,...update});assert(!button());}
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({checks:11,http_requests:0,game_requests:0,explicit_original_job:true}));
})().catch(error=>{console.error(error);process.exitCode=1;});
