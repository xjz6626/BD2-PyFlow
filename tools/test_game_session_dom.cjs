'use strict';
// Actual console code with controlled local responses; no live authorization.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const checks=[];
async function scenario(name,work){
  const errors=[],calls=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
  const dom=new JSDOM(fs.readFileSync(path.join(root,'backend/templates/index.html'),'utf8'),{url:'http://localhost:8772/',runScripts:'outside-only',virtualConsole:sink});
  const w=dom.window,ctx=dom.getInternalVMContext(),run=s=>vm.runInContext(s,ctx);
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  const source=fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8')
    .replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,'')
    .replace("location.assign('/login');","window.__accountNavigation='/login';");
  run(source);
  run("state.meta={service_instance:'unit-service',features:[]};state.page='history';state.accountEpoch=4;state.login={selected:'saved-a',actual:null,authenticated:false};state.syncStatus={};renderOverview=renderInventory=renderRelationships=renderHistory=renderFeature=renderRunning=()=>{};");
  let server={service_instance:'unit-service',account_epoch:4,login:{selected:'saved-a',actual:null,authenticated:false},jobs:[],panels:{},settings:{},synchronization:{},content_adapter:{}};
  const options={};
  const response=(body,status=200)=>({ok:status>=200&&status<300,headers:{get:name=>name==='X-BD2-Account-Epoch'?String(server.account_epoch):name==='X-BD2-Service-Instance'?'unit-service':null},json:async()=>body});
  w.fetch=async(url,args={})=>{
    calls.push({url,data:args.body?JSON.parse(args.body):undefined});
    if(url==='/api/auth/reconnect'){
      if(options.startPromise)await options.startPromise;
      if(options.rejectStart)return response({error:'所选账号或游戏会话已改变，请刷新状态。'},409);
      return response({attempt:'unit-reconnect',state:'working'},202);
    }
    if(url==='/api/auth/attempt/unit-reconnect'){
      if(options.failure)return response({state:'failed',message:options.failure,trace_id:'a'.repeat(24)});
      server={...server,account_epoch:5,login:{...server.login,actual:'saved-a',authenticated:true}};
      return response({state:'connected',account:{id:options.wrongIdentity?'saved-b':'saved-a'}});
    }
    if(url==='/api/state')return response(server);
    throw new Error('Unexpected local test endpoint');
  };
  const b={w,run,calls,options,setServer:value=>{server={...server,...value};},find:id=>w.document.getElementById(id)};
  try{await work(b);assert.deepEqual(errors,[]);checks.push(name);}finally{dom.window.close();}
}
(async()=>{
  await scenario('Saved authorization has a game-login button and a separate account-management link',async b=>{
    b.run('renderGameLoginControls()');assert.equal(b.find('login').textContent,'登录游戏');assert(!b.find('login').disabled);
    assert(b.find('connection').textContent.includes('账号已保存'));assert.equal(b.find('accounts').getAttribute('href'),'/login');assert.equal(b.calls.length,0);
  });
  await scenario('One explicit click reconnects the selected game identity without another provider login or activation click',async b=>{
    await b.run('loginGame()');assert.equal(b.calls.filter(r=>r.url==='/api/auth/reconnect').length,1);
    assert.deepEqual(b.calls[0].data,{id:'saved-a',account_epoch:4});assert.equal(b.run('state.login.actual'),'saved-a');
    assert.equal(b.find('login').textContent,'重新登录游戏');assert(b.find('notice').textContent.includes('未执行签到'));
    assert(!b.calls.some(r=>/begin|activate|email/.test(r.url)));
  });
  await scenario('An existing game session keeps the explicit relogin entry',async b=>{
    b.run('state.login.authenticated=true;renderGameLoginControls()');assert.equal(b.find('login').textContent,'重新登录游戏');
  });
  await scenario('No saved account opens account management without sending a game request',async b=>{
    b.run('state.login={selected:null,authenticated:false}');await b.run('loginGame()');
    assert.equal(b.w.__accountNavigation,'/login');assert.equal(b.calls.length,0);
  });
  await scenario('Only a known revoked account authorization directs the user to authorize again',async b=>{
    b.run('state.login.needs_reauthorization=true;renderGameLoginControls()');assert.equal(b.find('login').textContent,'更新账号授权');
    await b.run('loginGame()');assert.equal(b.w.__accountNavigation,'/login');assert.equal(b.calls.length,0);
  });
  await scenario('Active jobs background reads authorization and deployments block relogin',async b=>{
    for(const key of ['active','backgroundActive','queuedQueries','authBusy','restartPending']){
      b.run('state.'+key+'=true;renderGameLoginControls()');assert(b.find('login').disabled);await b.run('loginGame()');b.run('state.'+key+'=false');
    }
    assert.equal(b.calls.length,0);
  });
  await scenario('Repeated clicks while a reconnect submission is pending send one request',async b=>{
    let release;b.options.startPromise=new Promise(resolve=>release=resolve);
    const first=b.run('loginGame()');await Promise.resolve();await b.run('loginGame()');
    assert.equal(b.calls.filter(r=>r.url==='/api/auth/reconnect').length,1);assert(b.find('login').disabled);release();await first;
  });
  await scenario('A temporary network failure preserves saved authorization and permits a later game reconnect',async b=>{
    b.options.failure='网络暂时不可用，请稍后重试游戏连接。';await b.run('loginGame()');
    assert.equal(b.run('state.login.selected'),'saved-a');assert.equal(b.find('login').textContent,'登录游戏');assert(!b.find('login').disabled);
    assert(b.find('notice').textContent.includes('网络暂时不可用'));assert.equal(b.calls.filter(r=>r.url==='/api/auth/reconnect').length,1);
  });
  await scenario('A confirmed revoked authorization updates controls after the failed game reconnect',async b=>{
    b.options.failure='账号授权已失效，请更新原账号授权。';b.setServer({login:{selected:'saved-a',actual:null,authenticated:false,needs_reauthorization:true}});
    await b.run('loginGame()');assert.equal(b.find('login').textContent,'更新账号授权');assert.equal(b.run('state.login.selected'),'saved-a');
  });
  await scenario('Mismatched reconnect results are never advertised as a successful login',async b=>{
    b.options.wrongIdentity=true;await b.run('loginGame()');assert(b.find('notice').textContent.includes('不一致'));
    assert(!b.find('notice').textContent.includes('已使用保存的账号授权登录游戏'));
  });
  await scenario('A stale selection rejection is not automatically resubmitted',async b=>{
    b.options.rejectStart=true;await b.run('loginGame()');assert.equal(b.calls.filter(r=>r.url==='/api/auth/reconnect').length,1);
    assert(b.find('notice').textContent.includes('会话已改变'));
  });
  console.log(JSON.stringify({passed:checks.length,checks,game_requests_sent:0},null,2));
})().catch(e=>{console.error(e);process.exitCode=1;});
