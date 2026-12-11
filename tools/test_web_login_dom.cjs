'use strict';
// Synthetic offline UI contracts only. No real provider windows, credentials,
// HTTP traffic, email delivery or game operations are used by this test.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
let jsdom;
try {jsdom=require.resolve('jsdom',{paths:[root,path.join(root,'local-validation/2026-11-16/ui-test')]});}
catch (_) {throw Error('DOM tests require jsdom. Install the development dependency before running this script.');}
const {JSDOM,VirtualConsole}=require(jsdom);
const html=fs.readFileSync(path.join(root,'backend/templates/web-login.html'),'utf8').replace('{{ csrf }}','unit-csrf');
const source=fs.readFileSync(path.join(root,'backend/static/web-login.js'),'utf8')
  .replace("import('https://www.gstatic.com/firebasejs/9.21.0/firebase-app.js')",'Promise.resolve(window.__firebaseApp)')
  .replace("import('https://www.gstatic.com/firebasejs/9.21.0/firebase-auth.js')",'Promise.resolve(window.__firebaseAuth)');
const all=[];
const tick=async()=>{for(let i=0;i<16;i++)await Promise.resolve();await new Promise(resolve=>setImmediate(resolve));};
function browser(options={}) {
  const errors=[],calls=[],providerCalls=[],popupContexts=[],firebaseApps=[],downloads=[],timers=new Map(),intervals=new Map();let nextTimer=0,attempt=0;
  const sink=new VirtualConsole();sink.on('jsdomError',error=>errors.push(error.message));
  const dom=new JSDOM(html,{url:options.remote?'http://192.0.2.10:8772/login':'http://localhost:8772/login',runScripts:'outside-only',virtualConsole:sink});
  const w=dom.window;
  w.Blob=class{constructor(parts){this.text=parts.join('');}};
  w.URL.createObjectURL=blob=>{downloads.push(blob.text);return 'blob:http://localhost/offline-test';};w.URL.revokeObjectURL=()=>{};
  w.HTMLAnchorElement.prototype.click=function(){if(this.download)return;};
  const config={available:true,providers:['google','apple','email','guest'].map(id=>({id,enabled:true})),
    firebase:{apiKey:'unit-public-key',appId:'unit-public-app',authDomain:'unit-official.invalid'},origin_allowed:!options.remote,
    connected:{owner_index:'41',nickname:'原账号',provider:'email'},...options.config};
  const account={owner_index:'42',nickname:'验证账号',provider:'google'};
  let savedAccounts=JSON.parse(JSON.stringify(options.accounts||[
    {id:'saved-a',owner_index:'41',nickname:'原账号',provider:'email',note:'日常账号'},
    {id:'saved-b',...account,note:'备用账号'}
  ]));
  let selected=Object.hasOwn(options,'selected')?options.selected:'saved-a';
  let actual=Object.hasOwn(options,'actual')?options.actual:'saved-a';
  let pendingAccount=null,accountReads=0,accountEpoch=1,reconnectPending=false;
  const result=()=>{if(options.attemptResult)return options.attemptResult;if(reconnectPending){actual=selected;return{state:'connected',account:pendingAccount};}return{state:'verified',account:pendingAccount||account};};
  const credential={user:{getIdToken:async()=>'unit-private-id-token',refreshToken:'unit-private-refresh-token',providerData:[{providerId:'google.com'}]}};
  w.setTimeout=fn=>{const id=++nextTimer;timers.set(id,fn);return id;};w.clearTimeout=id=>timers.delete(id);
  w.setInterval=fn=>{const id=++nextTimer;intervals.set(id,fn);return id;};w.clearInterval=id=>intervals.delete(id);
  w.__firebaseApp={initializeApp:(config,name)=>{const app={name,auth:{listeners:new Set(),currentUser:options.staleUser||null}};firebaseApps.push(app);return app;},deleteApp:async app=>{app.deleted=true;}};
  w.__firebaseAuth={getAuth:app=>app.auth,inMemoryPersistence:'memory',setPersistence:async(auth,kind)=>providerCalls.push(['persistence',kind]),
    onAuthStateChanged:(auth,callback)=>{auth.listeners.add(callback);Promise.resolve().then(()=>{if(auth.listeners.has(callback))callback(auth.currentUser);});return()=>auth.listeners.delete(callback);},
    GoogleAuthProvider:class{constructor(){this.kind='google';}setCustomParameters(value){this.params=value;}},
    OAuthProvider:class{constructor(id){this.kind='apple';this.scopes=[];assert.equal(id,'apple.com');}addScope(scope){this.scopes.push(scope);}},
    signInWithPopup:async(auth,provider)=>{popupContexts.push(auth);providerCalls.push(['popup',provider.kind,provider.params||provider.scopes]);if(options.popupUserBeforeError){auth.currentUser=options.popupUserBeforeError;for(const cb of auth.listeners)cb(auth.currentUser);}if(options.popupError)throw {code:options.popupError,message:'unit-private-id-token'};return options.popupPromise?await options.popupPromise:credential;},
    signInAnonymously:async()=>{providerCalls.push(['anonymous']);return credential;},
    signOut:async()=>providerCalls.push(['signOut'])};
  if(options.firebaseFails)w.__firebaseApp={getApps:()=>{throw Error('unit-private-id-token');}};
  const response=(body,status=200)=>({ok:status>=200&&status<300,status,json:async()=>body});
  w.confirm=message=>{calls.push({confirm:message});return options.confirmRemoval===true;};
  w.fetch=async(url,args={})=>{
    const data=args.body?JSON.parse(args.body):null;calls.push({url,data,args});
    if(url==='/api/auth/config')return response(config);
    if(url==='/api/auth/logs'){
      if(options.logsFailure)throw Error('unit-private-log-error');
      return response({schema:1,logs:options.logs||[],persistent:options.logsPersistent!==false,scope:'local_service'});
    }
    if(url==='/api/auth/accounts'){
      accountReads++;
      const snapshot={accounts:savedAccounts.map(row=>({...row,selected:row.id===selected,connected:row.id===actual})),selected,actual,account_epoch:accountEpoch};
      if(options.accountsResponder)return await options.accountsResponder(accountReads,snapshot,response);
      return response(snapshot);
    }
    if(url==='/api/auth/reconnect'){
      assert.equal(data.id,selected);assert.equal(data.account_epoch,accountEpoch);
      pendingAccount=savedAccounts.find(row=>row.id===selected);assert(pendingAccount);reconnectPending=true;
      return response({attempt:'unit-reconnect-'+(++attempt),state:'working'});
    }
    if(url==='/api/auth/accounts/switch'){
      if(options.switchFailure)return response({message:'保存的授权已经失效，请使用原登录方式更新授权。'},401);
      pendingAccount=savedAccounts.find(row=>row.id===data.id);assert(pendingAccount);
      return response({attempt:'unit-saved-'+(++attempt),state:'working'});
    }
    if(url==='/api/auth/accounts/note'){
      if(options.notePromise)await options.notePromise;
      const row=savedAccounts.find(row=>row.id===data.id);assert(row);row.note=data.note;return response({updated:true});
    }
    if(url==='/api/auth/accounts/remove'){
      if(options.removeFailure)return response({message:'此账号还有待核对操作，请先返回控制台处理。'},409);
      savedAccounts=savedAccounts.filter(row=>row.id!==data.id);if(selected===data.id)selected=null;if(actual===data.id)actual=null;
      return response({removed:true});
    }
    if(url==='/api/auth/begin'){if(options.beginPromise)await options.beginPromise;if(options.beginFailure)return response({code:'rate_limited',message:'点击过于频繁，请稍后重试。'},400);return response({attempt:'unit-attempt-'+(++attempt),expires_in:300});}
    if(url==='/api/auth/client-event'){if(options.diagnosticFailure)throw Error('unit-private-transport-error');return response({recorded:true});}
    if(url==='/api/auth/complete')return response({attempt:data.attempt,state:'working'});
    if(url.startsWith('/api/auth/attempt/'))return options.pollPromise?await options.pollPromise:response(result());
    if(url==='/api/auth/email/send')return response({attempt:'unit-email-'+(++attempt),resend_after:60});
    if(url==='/api/auth/email/complete')return options.codeFailure?response({message:'验证码不匹配，请检查本次邮件。'},400):response({attempt:data.attempt,state:'working'});
    if(url==='/api/auth/activate'){
      if(options.activateFailure)return response({message:'当前任务执行中，请等待完成后再连接账号。'},409);
      const connected=pendingAccount||account;
      let saved=savedAccounts.find(row=>row.owner_index===connected.owner_index);
      if(!saved){saved={...connected,id:'saved-new'};savedAccounts.push(saved);}
      selected=saved.id;actual=saved.id;config.connected=connected;
      return response({connected:true,account:connected});
    }
    if(url==='/api/auth/cancel')return response({cancelled:true});
    throw Error('Unexpected synthetic endpoint '+url);
  };
  vm.runInContext(source,dom.getInternalVMContext());
  const find=id=>w.document.getElementById(id);
  const click=async id=>{find(id).click();await tick();};
  const choose=async id=>{w.document.querySelector('[data-provider="'+id+'"]').click();await tick();};
  const checkClean=()=>{
    assert(!w.document.documentElement.outerHTML.includes('unit-private'));
    assert.equal(w.localStorage.length,0);assert.equal(w.sessionStorage.length,0);
    assert.deepEqual(errors,[]);
    for(const call of calls.filter(row=>row.url)){
      assert(call.url.startsWith('/api/auth/'));
      assert(!call.url.includes('unit-private'));
      assert.equal(call.args.credentials,'same-origin');assert.equal(call.args.redirect,'error');
      if(call.data)assert.equal(call.args.headers['X-BD2-CSRF'],'unit-csrf');
    }
  };
  return{dom,w,options,calls,providerCalls,find,click,choose,checkClean,credential,firebaseApps,popupContexts,downloads,
    emitUser:async(index,user)=>{const auth=popupContexts[index];auth.currentUser=user;for(const cb of auth.listeners)cb(user);await tick();},
    accountAction:async(id,action)=>{w.document.querySelector('[data-account-id="'+id+'"] [data-account-action="'+action+'"]').click();await tick();},
    hidden:id=>find(id).classList.contains('hidden'),
    nextTimer:async()=>{const pair=timers.entries().next().value;if(pair){timers.delete(pair[0]);pair[1]();await tick();}},
    close:()=>dom.window.close()};
}
async function scenario(name,fn){await fn();all.push(name);}
(async()=>{
  await scenario('Opening the page only reads configuration and saved accounts and preloads memory-only Firebase',async()=>{
    const b=browser();await tick();assert.deepEqual(b.calls.map(row=>row.url).sort(),['/api/auth/accounts','/api/auth/config','/api/auth/logs']);
    assert.equal(b.w.document.querySelectorAll('[data-provider]').length,4);assert(b.providerCalls.every(row=>row[0]==='persistence'));
    assert(b.find('auth-connected').textContent.includes('原账号'));b.checkClean();b.close();
  });
  await scenario('Google authorization verifies identity and waits for explicit activation',async()=>{
    const b=browser();await tick();await b.choose('google');
    assert.deepEqual(JSON.parse(JSON.stringify(b.providerCalls.find(row=>row[0]==='popup'))),['popup','google',{prompt:'select_account'}]);
    assert(!b.hidden('auth-verified-section'));assert(b.hidden('auth-success-section'));
    assert.equal(b.calls.filter(row=>row.url==='/api/auth/activate').length,0);
    assert(b.find('auth-connected').textContent.includes('原账号'));
    const complete=b.calls.find(row=>row.url==='/api/auth/complete');assert.equal(complete.data.id_token,'unit-private-id-token');assert.equal(complete.data.refresh_token,'unit-private-refresh-token');
    assert(b.providerCalls.some(row=>row[0]==='signOut'));await b.click('auth-activate');
    assert(!b.hidden('auth-success-section'));assert(b.find('auth-connected').textContent.includes('验证账号'));b.checkClean();b.close();
  });
  await scenario('Apple uses the official Apple provider with email and name scopes',async()=>{
    const b=browser();await tick();await b.choose('apple');assert.deepEqual(b.providerCalls.find(row=>row[0]==='popup'),['popup','apple',['email','name']]);b.checkClean();b.close();
  });
  await scenario('Email delivery is explicit, rate limited in the UI, and verification uses only the entered code',async()=>{
    const b=browser();await tick();await b.choose('email');assert.equal(b.calls.filter(row=>row.url.includes('/email/')).length,0);
    b.find('auth-email').value='unit@example.invalid';b.find('auth-email-form').dispatchEvent(new b.w.Event('submit',{cancelable:true}));await tick();
    assert.equal(b.calls.filter(row=>row.url==='/api/auth/email/send').length,1);assert(b.find('auth-email-send').disabled);assert(b.find('auth-email').readOnly);
    b.find('auth-email-code').value='12a3456';b.find('auth-email-code').dispatchEvent(new b.w.Event('input'));assert.equal(b.find('auth-email-code').value,'123456');
    await b.click('auth-email-verify');assert.equal(b.calls.find(row=>row.url==='/api/auth/email/complete').data.code,'123456');assert(!b.hidden('auth-verified-section'));assert.equal(b.find('auth-email-code').value,'');b.checkClean();b.close();
  });
  await scenario('Wrong email codes show an authored error and allow a corrected code',async()=>{
    const options={codeFailure:true};const b=browser(options);await tick();await b.choose('email');b.find('auth-email').value='unit@example.invalid';
    b.find('auth-email-form').dispatchEvent(new b.w.Event('submit',{cancelable:true}));await tick();b.find('auth-email-code').value='123456';b.find('auth-email-code').dispatchEvent(new b.w.Event('input'));
    await b.click('auth-email-verify');assert(b.find('auth-notice').textContent.includes('验证码不匹配'));assert(!b.find('auth-email-verify').disabled);
    options.codeFailure=false;await b.click('auth-email-verify');assert(!b.hidden('auth-verified-section'));b.checkClean();b.close();
  });
  await scenario('Guest requires a separate explicit confirmation and never calls role registration',async()=>{
    const b=browser();await tick();await b.choose('guest');assert(b.find('auth-guest-start').disabled);assert(!b.providerCalls.some(row=>row[0]==='anonymous'));
    b.find('auth-guest-confirm').checked=true;b.find('auth-guest-confirm').dispatchEvent(new b.w.Event('change'));await b.click('auth-guest-start');
    assert(b.providerCalls.some(row=>row[0]==='anonymous'));assert.equal(b.calls.find(row=>row.url==='/api/auth/begin').data.confirm_new_guest,true);
    assert(!b.calls.some(row=>/join|register/i.test(row.url)));b.checkClean();b.close();
  });
  await scenario('Remote origins explain OAuth restrictions while retaining email login',async()=>{
    const b=browser({remote:true});await tick();assert(!b.hidden('auth-origin'));
    assert(b.w.document.querySelector('[data-provider="google"]').disabled);assert(b.w.document.querySelector('[data-provider="apple"]').disabled);
    assert(!b.w.document.querySelector('[data-provider="email"]').disabled);assert(b.find('auth-origin').textContent.includes('其他设备上的 localhost'));b.checkClean();b.close();
  });
  await scenario('Blocked or closed popups never display raw provider exceptions',async()=>{
    for(const code of ['auth/popup-blocked','auth/popup-closed-by-user','auth/unauthorized-domain','auth/operation-not-allowed']){
      const b=browser({popupError:code});await tick();await b.choose('google');if(code==='auth/popup-closed-by-user')await b.nextTimer();assert(!b.hidden('auth-notice'));assert(b.hidden('auth-verified-section'));
      assert(!b.calls.some(row=>row.url==='/api/auth/complete'));b.checkClean();b.close();
    }
  });
  await scenario('Popup starts during the click without waiting for the backend begin response',async()=>{
    let finish;const beginPromise=new Promise(resolve=>finish=resolve);const b=browser({beginPromise});await tick();await b.choose('google');
    assert.equal(b.popupContexts.length,1);assert(!b.calls.some(row=>row.url==='/api/auth/complete'));
    finish();await tick();assert(!b.hidden('auth-verified-section'));b.checkClean();b.close();
  });
  await scenario('A fresh identity received before a popup-close rejection still completes verification once',async()=>{
    for(const provider of ['google','apple']){
      const user={providerData:[{providerId:provider+'.com'}],getIdToken:async()=>'unit-private-id-token',refreshToken:'unit-private-refresh-token'};
      const b=browser({popupError:'auth/popup-closed-by-user',popupUserBeforeError:user});await tick();await b.choose(provider);
      assert(!b.hidden('auth-verified-section'));assert.equal(b.calls.filter(row=>row.url==='/api/auth/complete').length,1);
      assert(b.calls.some(row=>row.url==='/api/auth/client-event'&&row.data.stage==='popup_recovered'));
      assert(!b.calls.some(row=>row.url==='/api/auth/activate'));b.checkClean();b.close();
    }
  });
  await scenario('A late fresh identity recovers after the popup closes without another provider request',async()=>{
    const b=browser({popupError:'auth/popup-closed-by-user'});await tick();await b.choose('google');
    assert(b.find('auth-phase').textContent.includes('等待授权返回'));assert(!b.calls.some(row=>row.url==='/api/auth/cancel'));
    assert(b.w.document.querySelector('[data-provider="google"]').disabled);await b.choose('google');assert.equal(b.popupContexts.length,1);
    await b.emitUser(0,b.credential.user);assert(!b.hidden('auth-verified-section'));
    assert.equal(b.calls.filter(row=>row.url==='/api/auth/complete').length,1);b.checkClean();b.close();
  });
  await scenario('A missing result times out with an accurate handoff error and safe diagnostic events',async()=>{
    const b=browser({popupError:'auth/popup-closed-by-user'});await tick();await b.choose('google');await b.nextTimer();
    assert(b.find('auth-notice').textContent.includes('验证结果未传回'));assert(!b.find('auth-notice').textContent.includes('授权窗口已关闭，本次'));
    assert(b.calls.some(row=>row.url==='/api/auth/client-event'&&row.data.stage==='popup_result_missing'));
    assert(b.calls.some(row=>row.url==='/api/auth/cancel'));assert(!b.calls.some(row=>row.url==='/api/auth/complete'));
    await b.emitUser(0,b.credential.user);assert(b.hidden('auth-verified-section'));b.checkClean();b.close();
  });
  await scenario('A pre-existing Firebase currentUser and a different provider never recover a failed popup',async()=>{
    for(const options of [{staleUser:{providerData:[{providerId:'google.com'}]}},{popupUserBeforeError:{providerData:[{providerId:'apple.com'}]}}]){
      const b=browser({...options,popupError:'auth/popup-closed-by-user'});await tick();await b.choose('google');await b.nextTimer();
      assert(!b.calls.some(row=>row.url==='/api/auth/complete'));assert(b.hidden('auth-verified-section'));b.checkClean();b.close();
    }
  });
  await scenario('Cancelling result recovery isolates a late identity from the next popup',async()=>{
    const options={popupError:'auth/popup-closed-by-user'};const b=browser(options);await tick();await b.choose('google');await b.click('auth-cancel');
    await b.choose('google');assert.notEqual(b.popupContexts[0],b.popupContexts[1]);
    await b.emitUser(0,b.credential.user);assert(!b.calls.some(row=>row.url==='/api/auth/complete'));
    await b.emitUser(1,b.credential.user);assert.equal(b.calls.filter(row=>row.url==='/api/auth/complete').length,1);
    assert(b.calls.find(row=>row.url==='/api/auth/complete').data.attempt.endsWith('-2'));b.checkClean();b.close();
  });
  await scenario('A backend rejection retires only its own Firebase context and ignores late provider callbacks',async()=>{
    const options={beginFailure:true,popupError:'auth/popup-closed-by-user'};const b=browser(options);await tick();await b.choose('google');
    await b.emitUser(0,b.credential.user);assert(!b.calls.some(row=>row.url==='/api/auth/complete'));assert(b.firebaseApps[0].deleted);
    options.beginFailure=false;delete options.popupError;await b.choose('google');assert(!b.hidden('auth-verified-section'));
    assert(b.firebaseApps.length>=3);b.checkClean();b.close();
  });
  await scenario('Unknown provider error codes and messages are never sent to the diagnostic endpoint',async()=>{
    const b=browser({popupError:'unit-private-provider-error'});await tick();await b.choose('google');
    const events=b.calls.filter(row=>row.url==='/api/auth/client-event');assert(events.length>0);
    assert(events.every(row=>!JSON.stringify(row.data).includes('unit-private')));b.checkClean();b.close();
  });
  await scenario('Diagnostic transport errors never fail a successful login or expose raw errors',async()=>{
    const b=browser({diagnosticFailure:true});await tick();await b.choose('google');
    assert(!b.hidden('auth-verified-section'));assert.equal(b.calls.filter(row=>row.url==='/api/auth/complete').length,1);b.checkClean();b.close();
  });
  await scenario('Authorization logs show the failing endpoint status official code and trace and export only safe fields',async()=>{
    const row={timestamp:1795233600000,trace_id:'a'.repeat(24),provider:'google',stage:'request_failed',endpoint:'neon_account',http_status:403,official_code:'INVALID_TOKEN',code:'authorization_rejected',duration_ms:230};
    const b=browser({logs:[row]});await tick();
    const text=b.find('auth-logs-list').textContent;assert(text.includes('NEON 身份交换'));assert(text.includes('HTTP 403'));assert(text.includes('INVALID_TOKEN'));assert(text.includes(row.trace_id));
    assert(b.find('auth-logs-status').textContent.includes('本机持久化'));await b.click('auth-logs-export');
    assert.equal(b.downloads.length,1);assert.deepEqual(JSON.parse(b.downloads[0]),{schema:1,logs:[row]});b.checkClean();b.close();
  });
  await scenario('Failed verification refreshes diagnostics and supplies its non-secret trace identifier',async()=>{
    const trace='b'.repeat(24);const b=browser({attemptResult:{state:'failed',message:'NEON 身份交换被官方拒绝（HTTP 403）。',trace_id:trace}});await tick();
    const reads=b.calls.filter(row=>row.url==='/api/auth/logs').length;await b.choose('google');
    assert(b.find('auth-notice').textContent.includes(trace));assert(b.find('auth-notice').textContent.includes('下方授权诊断日志'));
    assert(b.calls.filter(row=>row.url==='/api/auth/logs').length>reads);assert(!b.calls.some(row=>row.url==='/api/auth/activate'));b.checkClean();b.close();
  });
  await scenario('Native game authorization logs retain endpoint failures without treating the outer wrapper as success',async()=>{
    const row={timestamp:1795233600000,trace_id:'d'.repeat(24),provider:'google',stage:'request_failed',endpoint:'neon_firebase',
      http_status:404,official_code:'FAIL',code:'authorization_endpoint_unavailable'};
    const b=browser({logs:[row],attemptResult:{state:'failed',message:'游戏授权接口不可用，请检查项目接口适配。',trace_id:row.trace_id}});await tick();
    await b.choose('google');assert(b.find('auth-logs-list').textContent.includes('NEON Firebase 游戏授权'));
    assert(b.find('auth-logs-list').textContent.includes('HTTP 404'));assert(b.find('auth-logs-list').textContent.includes('FAIL'));
    assert(b.find('auth-notice').textContent.includes('接口适配'));assert(b.hidden('auth-verified-section'));
    await b.click('auth-logs-export');assert.deepEqual(JSON.parse(b.downloads[0]).logs,[row]);
    assert.equal(b.calls.filter(item=>item.url==='/api/auth/complete').length,1);assert(!b.calls.some(item=>item.url==='/api/auth/activate'));b.checkClean();b.close();
  });
  await scenario('Malformed and sensitive log fields cannot reach the visible log or its export',async()=>{
    const base={timestamp:1795233600000,trace_id:'c'.repeat(24),provider:'google',stage:'request_failed'};
    const b=browser({logs:[{...base,endpoint:'unit-private-endpoint',code:'unit-private-error',official_code:'unit-private-token',body:'unit-private-body',browser_hash:'unit-private-browser'},
      {...base,stage:'unit-private-stage'},{...base,trace_id:'unit-private-trace'},{...base,provider:'unit-private-provider'},{...base,stage:['request_failed']} ]});await tick();
    assert.equal(b.find('auth-logs-list').children.length,1);assert(b.find('auth-logs-list').textContent.includes('UNKNOWN'));
    await b.click('auth-logs-export');assert(!b.downloads[0].includes('unit-private'));assert(!b.downloads[0].includes('browser_hash'));b.checkClean();b.close();
  });
  await scenario('A disk logging failure warns about memory-only diagnostics while preserving login',async()=>{
    const b=browser({logsPersistent:false});await tick();assert(b.find('auth-logs-status').textContent.includes('文件写入失败'));
    await b.choose('google');assert(!b.hidden('auth-verified-section'));b.checkClean();b.close();
  });
  await scenario('A failed diagnostic read cannot block login or export a misleading stale snapshot',async()=>{
    const options={};const b=browser(options);await tick();options.logsFailure=true;
    await b.click('auth-logs-refresh');assert(b.find('auth-logs-status').textContent.includes('无法刷新'));
    await b.click('auth-logs-export');assert.equal(b.downloads.length,0);await b.choose('google');
    assert(!b.hidden('auth-verified-section'));b.checkClean();b.close();
  });
  await scenario('Firebase loading failure leaves email functional and exposes no exception details',async()=>{
    const b=browser({firebaseFails:true});await tick();assert(b.w.document.querySelector('[data-provider="google"]').disabled);assert(!b.w.document.querySelector('[data-provider="email"]').disabled);
    assert(b.find('auth-notice').textContent.includes('邮箱验证码仍可使用'));b.checkClean();b.close();
  });
  await scenario('Activation rejected by a running task retains the verified account for retry',async()=>{
    const options={activateFailure:true};const b=browser(options);await tick();await b.choose('google');await b.click('auth-activate');
    assert(b.find('auth-notice').textContent.includes('当前任务执行中'));assert(!b.hidden('auth-verified-section'));assert(!b.find('auth-activate').disabled);assert(b.find('auth-connected').textContent.includes('原账号'));
    options.activateFailure=false;await b.click('auth-activate');assert(!b.hidden('auth-success-section'));b.checkClean();b.close();
  });
  await scenario('Cancellation prevents a delayed provider response from submitting credentials',async()=>{
    let resolve;const popupPromise=new Promise(done=>resolve=done);const b=browser({popupPromise});await tick();await b.choose('google');
    await b.click('auth-cancel');resolve(b.credential);await tick();assert(!b.calls.some(row=>row.url==='/api/auth/complete'));assert(b.hidden('auth-verified-section'));assert(b.find('auth-connected').textContent.includes('原账号'));b.checkClean();b.close();
  });
  await scenario('A delayed verification response cannot restore a cancelled identity',async()=>{
    let resolve;const pollPromise=new Promise(done=>resolve=done);const b=browser({pollPromise});await tick();await b.choose('google');await b.click('auth-cancel');
    resolve({ok:true,json:async()=>({state:'verified',account:{owner_index:'99',nickname:'迟到账号'}})});await tick();
    assert(b.hidden('auth-verified-section'));assert(!b.find('auth-connected').textContent.includes('迟到账号'));b.checkClean();b.close();
  });
  await scenario('Pending verification blocks duplicate submissions until a definitive result',async()=>{
    const options={attemptResult:{state:'working',phase:'只读验证中'}};const b=browser(options);await tick();await b.choose('google');
    assert(b.w.document.querySelector('[data-provider="google"]').disabled);await b.choose('google');assert.equal(b.calls.filter(row=>row.url==='/api/auth/begin').length,1);
    options.attemptResult={state:'verified',account:{owner_index:'42',nickname:'验证账号',provider:'google'}};await b.nextTimer();assert(!b.find('auth-activate').disabled);b.checkClean();b.close();
  });
  await scenario('Unavailable environments never offer a pretend successful login',async()=>{
    const b=browser({config:{available:false,message:'登录协议参数未准备，请先完成环境配置。'}});await tick();
    assert([...b.w.document.querySelectorAll('[data-provider]')].every(button=>button.disabled));assert(b.find('auth-notice').textContent.includes('登录协议参数未准备'));assert(!b.providerCalls.length);b.checkClean();b.close();
  });
  await scenario('Server text resembling sensitive payloads is replaced before rendering',async()=>{
    const b=browser({attemptResult:{state:'failed',message:'access_token=unit-private-id-token'}});await tick();await b.choose('google');
    assert(!b.find('auth-notice').textContent.includes('access_token'));b.checkClean();b.close();
  });
  await scenario('Saved-account summaries distinguish selection from the actual connection',async()=>{
    const b=browser({selected:'saved-b',actual:'saved-a'});await tick();
    assert(b.find('auth-selected').textContent.includes('验证账号'));assert(b.find('auth-actual').textContent.includes('原账号'));
    assert(b.w.document.querySelector('[data-account-id="saved-b"]').textContent.includes('已选中'));
    assert(b.w.document.querySelector('[data-account-id="saved-a"]').textContent.includes('实际已连接'));b.checkClean();b.close();
  });
  await scenario('A new installation has a usable empty-account guide without fabricating a connection',async()=>{
    const b=browser({accounts:[],selected:null,actual:null,config:{connected:null}});await tick();
    assert(b.find('auth-accounts-list').textContent.includes('尚无已保存账号'));assert(b.find('auth-actual').textContent.includes('尚未连接'));
    assert.equal(b.w.document.querySelectorAll('[data-provider]').length,4);assert(!b.calls.some(row=>row.data));b.checkClean();b.close();
  });
  await scenario('A saved account with an expired game session has a direct game-login button without another provider flow',async()=>{
    const b=browser({actual:null,config:{connected:null}});await tick();
    assert.equal(b.find('auth-game-login').textContent,'登录游戏');assert(!b.find('auth-game-login').disabled);
    assert(b.find('auth-connected').textContent.includes('原账号'));assert(b.find('auth-session-status').textContent.includes('授权仍保存在本机'));
    await b.click('auth-game-login');assert(!b.hidden('auth-success-section'));assert(b.find('auth-actual').textContent.includes('原账号'));
    assert.equal(b.calls.filter(row=>row.url==='/api/auth/reconnect').length,1);
    assert(!b.calls.some(row=>row.url==='/api/auth/begin'||row.url==='/api/auth/activate'));
    assert(!b.providerCalls.some(row=>row[0]==='popup'||row[0]==='anonymous'));b.checkClean();b.close();
  });
  await scenario('Game reconnection works even when the browser provider SDK cannot load',async()=>{
    const b=browser({firebaseFails:true,actual:null,config:{connected:null}});await tick();
    assert(!b.find('auth-game-login').disabled);await b.click('auth-game-login');
    assert(!b.hidden('auth-success-section'));assert(!b.providerCalls.some(row=>row[0]==='popup'));b.checkClean();b.close();
  });
  await scenario('A connected saved account can refresh its game session through the account-card button',async()=>{
    const b=browser();await tick();assert.equal(b.find('auth-game-login').textContent,'重新登录游戏');
    await b.accountAction('saved-a','switch');assert(!b.hidden('auth-success-section'));
    assert.equal(b.calls.filter(row=>row.url==='/api/auth/reconnect').length,1);b.checkClean();b.close();
  });
  await scenario('Known revoked account authorization disables game reconnection without deleting the saved account',async()=>{
    const b=browser({accounts:[{id:'saved-a',owner_index:'41',nickname:'原账号',provider:'google',needs_reauthorization:true}],actual:null,config:{connected:null}});await tick();
    assert(b.find('auth-game-login').disabled);assert(b.find('auth-session-status').textContent.includes('授权已失效'));
    assert(b.find('auth-connected').textContent.includes('原账号'));b.checkClean();b.close();
  });
  await scenario('A transient game-login failure explains retry without automatically starting another provider authorization',async()=>{
    const b=browser({actual:null,attemptResult:{state:'failed',code:'network',message:'网络暂时不可用，请稍后重试游戏连接。'}});await tick();
    await b.click('auth-game-login');assert(b.find('auth-status').textContent.includes('只有账号授权失效'));
    assert(!b.find('auth-game-login').disabled);assert(!b.calls.some(row=>row.url==='/api/auth/begin'));b.checkClean();b.close();
  });
  await scenario('Switching a saved account waits for read-only verification and explicit activation',async()=>{
    const b=browser();await tick();await b.accountAction('saved-b','switch');
    assert.equal(b.calls.filter(row=>row.url==='/api/auth/accounts/switch').length,1);
    assert(!b.hidden('auth-verified-section'));assert(b.find('auth-selected').textContent.includes('验证账号'));
    assert(b.find('auth-actual').textContent.includes('原账号'));assert(!b.calls.some(row=>row.url==='/api/auth/activate'));
    assert(!b.providerCalls.some(row=>row[0]==='popup'));await b.click('auth-activate');
    assert(b.find('auth-actual').textContent.includes('验证账号'));assert(b.find('auth-selected').textContent.includes('验证账号'));assert.equal(b.find('auth-selected-status').textContent,'');
    b.checkClean();b.close();
  });
  await scenario('An expired saved credential retains the actual connection and explains renewal',async()=>{
    const b=browser({switchFailure:true});await tick();await b.accountAction('saved-b','switch');
    assert(b.find('auth-notice').textContent.includes('授权已经失效'));assert(b.find('auth-actual').textContent.includes('原账号'));
    assert(b.hidden('auth-verified-section'));await b.accountAction('saved-b','renew');assert(b.find('auth-notice').textContent.includes('原先绑定的身份'));
    assert(!b.calls.some(row=>row.url==='/api/auth/activate'));b.checkClean();b.close();
  });
  await scenario('Known reauthorization requirements disable restore and lead email accounts to the existing entry',async()=>{
    const accounts=[{id:'saved-a',owner_index:'41',nickname:'原账号',provider:'email',needs_reauthorization:true}];
    const b=browser({accounts});await tick();assert(b.w.document.querySelector('[data-account-action="switch"]').disabled);
    await b.accountAction('saved-a','renew');assert(!b.hidden('auth-email-form'));assert(!b.calls.some(row=>row.url==='/api/auth/email/send'));b.checkClean();b.close();
  });
  await scenario('Notes enforce the 80-character limit and update only the requested saved identity',async()=>{
    const b=browser();await tick();let card=b.w.document.querySelector('[data-account-id="saved-b"]');
    let input=card.querySelector('input');assert.equal(input.maxLength,80);input.value='长'.repeat(81);
    card.querySelector('form').dispatchEvent(new b.w.Event('submit',{cancelable:true}));await tick();
    assert(!b.calls.some(row=>row.url==='/api/auth/accounts/note'));assert(b.find('auth-accounts-notice').textContent.includes('最多 80'));
    input.value='我的备用账号';card.querySelector('form').dispatchEvent(new b.w.Event('submit',{cancelable:true}));await tick();
    const saved=b.calls.find(row=>row.url==='/api/auth/accounts/note');assert.deepEqual(saved.data,{id:'saved-b',note:'我的备用账号'});
    assert.equal(b.w.document.querySelector('[data-account-id="saved-b"] input').value,'我的备用账号');assert(b.find('auth-actual').textContent.includes('原账号'));b.checkClean();b.close();
  });
  await scenario('Removing a saved account requires confirmation and preserves the other account',async()=>{
    const options={};const b=browser(options);await tick();await b.accountAction('saved-b','remove');
    assert(!b.calls.some(row=>row.url==='/api/auth/accounts/remove'));assert.equal(b.w.document.querySelectorAll('[data-account-id]').length,2);
    options.confirmRemoval=true;await b.accountAction('saved-b','remove');
    assert.equal(b.calls.filter(row=>row.url==='/api/auth/accounts/remove').length,1);assert(!b.w.document.querySelector('[data-account-id="saved-b"]'));
    assert(b.find('auth-actual').textContent.includes('原账号'));assert(b.calls.find(row=>row.confirm).confirm.includes('不会注销'));b.checkClean();b.close();
  });
  await scenario('A recovery lock rejection preserves the local record and supplies the existing recovery route',async()=>{
    const b=browser({confirmRemoval:true,removeFailure:true});await tick();await b.accountAction('saved-a','remove');
    assert(b.find('auth-accounts-notice').textContent.includes('待核对操作'));assert(b.w.document.querySelector('[data-account-id="saved-a"]'));
    assert(b.find('auth-actual').textContent.includes('原账号'));b.checkClean();b.close();
  });
  await scenario('An in-flight note mutation blocks duplicate mutation and new provider submissions',async()=>{
    let finish;const notePromise=new Promise(resolve=>finish=resolve);const b=browser({notePromise});await tick();
    const form=b.w.document.querySelector('[data-account-id="saved-b"] form');form.dispatchEvent(new b.w.Event('submit',{cancelable:true}));await tick();
    form.dispatchEvent(new b.w.Event('submit',{cancelable:true}));await tick();await b.choose('google');
    assert.equal(b.calls.filter(row=>row.url==='/api/auth/accounts/note').length,1);assert(!b.calls.some(row=>row.url==='/api/auth/begin'));
    finish();await tick();assert(!b.w.document.querySelector('[data-provider="google"]').disabled);b.checkClean();b.close();
  });
  await scenario('A delayed pre-switch account list cannot overwrite a newly activated identity',async()=>{
    let deliverOld;
    const b=browser({accountsResponder:async(count,snapshot,response)=>count===1?await new Promise(resolve=>{deliverOld=()=>resolve(response(snapshot));}):response(snapshot)});
    await tick();await b.choose('google');await b.click('auth-activate');assert(b.find('auth-actual').textContent.includes('验证账号'));
    deliverOld();await tick();assert(b.find('auth-actual').textContent.includes('验证账号'));assert(!b.find('auth-actual').textContent.includes('原账号'));b.checkClean();b.close();
  });
  await scenario('Repeated saved-account clicks cannot queue multiple in-flight verification attempts',async()=>{
    const options={attemptResult:{state:'working',phase:'只读校验中'}};const b=browser(options);await tick();
    await b.accountAction('saved-b','switch');await b.accountAction('saved-b','switch');assert.equal(b.calls.filter(row=>row.url==='/api/auth/accounts/switch').length,1);
    assert(b.find('auth-actual').textContent.includes('原账号'));await b.click('auth-cancel');assert(b.find('auth-selected').textContent.includes('原账号'));
    b.checkClean();b.close();
  });
  await scenario('Removing the currently verified candidate invalidates its activation controls',async()=>{
    const b=browser({confirmRemoval:true});await tick();await b.accountAction('saved-b','switch');assert(!b.hidden('auth-verified-section'));
    await b.accountAction('saved-b','remove');assert(b.hidden('auth-verified-section'));assert(b.find('auth-activate').disabled);
    assert(!b.calls.some(row=>row.url==='/api/auth/activate'));assert(b.find('auth-actual').textContent.includes('原账号'));b.checkClean();b.close();
  });
  await scenario('Renewing an old guest identity explains binding limits without creating a new guest or role',async()=>{
    const b=browser({accounts:[{id:'saved-a',owner_index:'41',nickname:'访客原账号',provider:'guest',needs_reauthorization:true}]});await tick();
    await b.accountAction('saved-a','renew');assert(b.find('auth-notice').textContent.includes('无法找回这个访客身份'));
    assert(!b.providerCalls.some(row=>row[0]==='anonymous'));assert(!b.calls.some(row=>row.url&&/join|register/.test(row.url)));b.checkClean();b.close();
  });
  await scenario('The selected and only local account can be removed with confirmation',async()=>{
    const b=browser({confirmRemoval:true,accounts:[{id:'saved-a',owner_index:'41',nickname:'原账号',provider:'email'}]});await tick();
    await b.accountAction('saved-a','remove');assert.equal(b.calls.filter(row=>row.url==='/api/auth/accounts/remove').length,1);
    assert(b.find('auth-accounts-list').textContent.includes('尚无已保存账号'));assert(b.find('auth-actual').textContent.includes('尚未连接'));b.checkClean();b.close();
  });
  await scenario('Renewing another saved account clears an older verified candidate before choosing a provider',async()=>{
    const b=browser();await tick();await b.choose('google');assert(!b.hidden('auth-verified-section'));
    await b.accountAction('saved-a','renew');assert(b.hidden('auth-verified-section'));assert(b.find('auth-activate').disabled);assert(!b.hidden('auth-email-form'));
    assert(b.calls.some(row=>row.url==='/api/auth/cancel'));b.checkClean();b.close();
  });
  await scenario('An identity without a game role explains official registration and never submits role creation',async()=>{
    for(const provider of ['google','guest']){
      const b=browser({attemptResult:{state:'role_required',phase:'身份尚无角色',message:'本次身份没有游戏角色。'}});await tick();await b.choose(provider);
      if(provider==='guest'){
        b.find('auth-guest-confirm').checked=true;b.find('auth-guest-confirm').dispatchEvent(new b.w.Event('change'));await b.click('auth-guest-start');
      }
      assert(!b.hidden('auth-role-section'));assert(b.find('auth-role-section').textContent.includes('地区与年龄验证'));
      assert(b.find('auth-role-section').textContent.includes('新身份不能找回原来的角色'));assert(b.hidden('auth-verified-section'));assert(b.find('auth-activate').disabled);
      assert(!b.find('auth-role-create'));assert(!b.find('auth-role-confirm'));assert(!b.calls.some(row=>row.url&&/role\/create|join|register/.test(row.url)));
      assert(!source.includes('/api/auth/role/create'));assert(b.find('auth-actual').textContent.includes('原账号'));b.checkClean();b.close();
    }
  });
  await scenario('A role-required identity can be cancelled and a different original login selected',async()=>{
    const options={attemptResult:{state:'role_required'}};const b=browser(options);await tick();await b.choose('google');await b.click('auth-role-cancel');
    assert(b.hidden('auth-role-section'));assert(b.calls.some(row=>row.url==='/api/auth/cancel'));assert(b.find('auth-actual').textContent.includes('原账号'));
    options.attemptResult={state:'verified',account:{owner_index:'42',nickname:'验证账号',provider:'email'}};
    await b.choose('email');assert(!b.hidden('auth-email-form'));assert(b.hidden('auth-role-section'));assert(!b.calls.some(row=>row.url&&/role\/create/.test(row.url)));b.checkClean();b.close();
  });
  await scenario('A cancelled delayed no-role response cannot restore the official registration panel',async()=>{
    let deliver;const pollPromise=new Promise(resolve=>deliver=resolve);const b=browser({pollPromise});await tick();await b.choose('google');await b.click('auth-cancel');
    deliver({ok:true,json:async()=>({state:'role_required',message:'不应显示的迟到状态'})});await tick();
    assert(b.hidden('auth-role-section'));assert(!b.w.document.body.textContent.includes('不应显示的迟到状态'));assert(b.find('auth-actual').textContent.includes('原账号'));b.checkClean();b.close();
  });
  await scenario('No-role messages are sanitized and age verification failures never offer a pretend registration',async()=>{
    const options={attemptResult:{state:'role_required',message:'refresh_token=unit-private-refresh-token'}};const b=browser(options);await tick();await b.choose('google');
    assert(!b.find('auth-role-message').textContent.includes('refresh_token'));await b.click('auth-role-cancel');
    options.attemptResult={state:'failed',code:'needs_age_verification',message:'请在官方客户端完成地区与年龄验证，然后重新授权。'};
    await b.choose('google');assert(b.find('auth-notice').textContent.includes('年龄验证'));assert(b.hidden('auth-role-section'));assert(b.hidden('auth-verified-section'));
    assert(!b.calls.some(row=>row.url&&/role\/create/.test(row.url)));b.checkClean();b.close();
  });
  console.log(JSON.stringify({passed:all.length,checks:all,game_requests_sent:0,provider_requests_sent:0,email_messages_sent:0},null,2));
})().catch(error=>{console.error(error);process.exitCode=1;});
