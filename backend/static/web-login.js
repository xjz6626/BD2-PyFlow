'use strict';

// This page holds provider credentials only in memory while handing them to the
// same-origin Python service. No token, email or verification code is persisted
// in localStorage/sessionStorage, URLs, diagnostic messages or console logs.
(() => {
  const byId = id => document.getElementById(id);
  const names = {google:'Google',apple:'Apple',email:'邮箱验证码',guest:'访客'};
  const icons = {google:'G',apple:'A',email:'@',guest:'◇'};
  const fallbackDescriptions = {
    google:'选择原游戏账号绑定的 Google 账号',
    apple:'使用原游戏账号绑定的 Apple 账号',
    email:'接收官方邮件中的六位验证码',
    guest:'创建新的访客授权，不能恢复已有访客账号'
  };
  const ui = {config:null,busy:false,activating:false,verifying:false,attempt:null,verified:null,
    generation:0,pollTimer:null,countdownTimer:null,resendAt:0,email:'',firebase:null,
    firebaseFailure:false,pollFailures:0,accounts:[],accountsReady:false,accountsLoading:false,
    accountsEpoch:0,accountEpoch:null,reconnecting:false,managing:false,selectedAccount:null,actualAccount:null,pendingSelection:null,
    firebaseEpoch:0,firebaseAttempt:null,logRows:[],logsLoading:false,logsReady:false};
  let firebaseSerial=0;
  const logStages={authorization_started:'开始授权',validation_started:'开始验证',validation_failed:'验证未通过',
    authorization_verified:'账号身份已验证',activation_completed:'已连接账号',activation_failed:'账号连接未完成',
    authorization_cancelled:'本次授权已取消',request_started:'发出官方请求',request_completed:'收到官方响应',request_failed:'官方请求失败',
    popup_opened:'已发起授权窗口',popup_received:'已收到弹窗结果',popup_failed:'弹窗授权未完成',
    popup_closed_waiting:'窗口结束，等待结果',popup_recovered:'已接收迟到授权结果',popup_result_missing:'授权结果未传回',
    credentials_submitted:'已提交本机验证',email_sent:'官方已确认发送邮件'};
  const logEndpoints={firebase_config:'官方身份组件配置',firebase_domains:'授权来源检查',firebase_lookup:'Firebase 身份核验',
    firebase_refresh:'Firebase 授权续期',neon_account:'NEON 身份交换',neon_webtoken:'NEON 游戏授权交换',
    neon_firebase:'NEON Firebase 游戏授权',neon_email_login:'NEON 邮箱游戏授权',
    neon_guest:'NEON 访客授权',neon_email_send:'官方邮箱验证码发送',neon_email_verify:'官方邮箱验证码核验',
    game_version:'游戏版本检查',game_login:'游戏角色只读登录',account_save:'本机账号保存',local_request:'本机授权参数与状态检查'};
  const logCodes=new Set(('authorization_expired authorization_rejected authorization_endpoint_unavailable rate_limited network_error invalid_response invalid_destination unexpected_redirect '+
    'protocol_missing firebase_config_changed firebase_config_missing invalid_identity provider_mismatch refresh_identity_mismatch identity_changed '+
    'invalid_code neon_rejected invalid_web_token missing_access_token invalid_email email_not_sent version_check_failed game_connection_failed '+
    'role_required game_login_rejected game_identity_missing age_verification_required account_busy account_context_invalid account_corrupt account_missing '+
    'identity_mismatch invalid_note invalid_owner invalid_store reauthorization_needed protected_storage internal_error '+
    'attempt_expired attempt_used auth_unavailable browser_required email_cooldown email_send_required guest_confirmation invalid_content_paths '+
    'invalid_provider invalid_request local_configuration_only not_verified origin_not_allowed '+
    'auth/popup-blocked auth/popup-closed-by-user auth/cancelled-popup-request auth/unauthorized-domain auth/operation-not-allowed '+
    'auth/network-request-failed auth/web-storage-unsupported auth/too-many-requests auth/account-exists-with-different-credential auth/user-disabled '+
    'auth/invalid-api-key auth/app-not-authorized auth/invalid-credential auth/credential-already-in-use').split(' '));
  const officialLogCodes=new Set(('INVALID_ID_TOKEN TOKEN_EXPIRED USER_DISABLED USER_NOT_FOUND INVALID_REFRESH_TOKEN INVALID_GRANT INVALID_API_KEY '+
    'API_KEY_INVALID API_KEY_EXPIRED API_KEY_HTTP_REFERRER_BLOCKED API_KEY_SERVICE_BLOCKED API_KEY_IP_ADDRESS_BLOCKED PERMISSION_DENIED '+
    'INVALID_ARGUMENT TOO_MANY_ATTEMPTS_TRY_LATER QUOTA_EXCEEDED OPERATION_NOT_ALLOWED PROJECT_NOT_FOUND CONFIGURATION_NOT_FOUND '+
    'MISSING_REFRESH_TOKEN CREDENTIAL_TOO_OLD_LOGIN_AGAIN PIN_CODE_NOT_MATCHED_ERROR PIN_CODE_NOT_FOUND_ERROR LIMIT_EXCEEDED_ERROR '+
    'INVALID_TOKEN INVALID_APP_ID INVALID_APP_KEY INVALID_APP_SECRET INVALID_PARAMETER INVALID_PROVIDER UNAUTHORIZED FORBIDDEN FAIL UNKNOWN').split(' '));
  let csrf = document.querySelector('meta[name="bd2-csrf"]')?.content || '';

  function show(id,visible=true) { byId(id)?.classList.toggle('hidden',!visible); }
  function messageText(value,fallback) {
    if (typeof value !== 'string') return fallback;
    const valueClean = value.replace(/[\u0000-\u0008\u000b-\u001f\u007f]/g,'').slice(0,600);
    if (!valueClean || /(?:access_token|refresh_token|user_key|session_cookie|authorization\s*:|bearer\s|traceback|eyJ[A-Za-z0-9_-]{20}|[A-Za-z0-9+/_=-]{100,})/i.test(valueClean)) return fallback;
    return valueClean;
  }
  function notice(value='') {
    byId('auth-notice').textContent = value;
    show('auth-notice',!!value);
  }
  function failureMessage(error) {
    const code = error?.code;
    const known = {
      'auth/popup-blocked':'浏览器阻止了授权弹窗。请允许当前登录页面打开弹窗，然后重新选择登录方式。',
      'auth/popup-closed-by-user':'授权窗口已结束，但页面尚未收到身份验证结果。',
      'auth/popup-result-missing':'Google／Apple 授权窗口已结束，但验证结果未传回本页。即使已在提供方登录，也尚未连接游戏账号。请在普通浏览器窗口用 localhost 重新授权，并检查官方身份服务的网络连接、弹窗许可及拦截扩展；不要重复创建账号。',
      'auth/web-storage-unsupported':'浏览器阻止了官方授权组件所需的存储。请使用普通浏览器窗口，并检查当前站点的存储与拦截设置后重新授权。',
      'auth/cancelled-popup-request':'上一次授权弹窗已取消。请只保留一个授权窗口后重试。',
      'auth/unauthorized-domain':'当前访问地址未获官方授权。请在运行服务的电脑使用 http://localhost:'+(location.port||'8772')+'/login 登录；其他设备上的 localhost 指向该设备自身。邮箱验证码仍可在当前页面使用。',
      'auth/operation-not-allowed':'官方授权服务尚未开放此登录方式。请使用该账号原先绑定的其他方式，或稍后重试。',
      'auth/network-request-failed':'无法连接官方身份授权服务。请检查网络、代理与证书后重试；未连接新账号。',
      'auth/too-many-requests':'官方授权服务限制了请求频率。请稍后再试，不要连续提交。',
      'auth/account-exists-with-different-credential':'此邮箱已关联其他授权方式，请使用原先绑定的登录方式。',
      'auth/user-disabled':'此身份账号已被身份提供方停用。请在对应官方账号页面处理后重试。',
      'auth/invalid-api-key':'官方身份授权配置不可用。请重新检查登录环境或更新项目。',
      'auth/app-not-authorized':'当前授权配置未获官方许可。请重新检查登录环境或更新项目。',
      'auth/invalid-credential':'本次身份授权已失效，请重新打开授权窗口。',
      'auth/credential-already-in-use':'此身份已关联另一个账号，请使用原先绑定的登录方式。',
      'network':'无法连接本机服务，未确认本次请求的结果。请恢复连接后重新查询，避免重复提交。',
      'invalid-response':'服务返回了无法识别的结果。请更新项目并重新检查登录环境。'
    };
    return (known[code] || error?.publicMessage || '本次授权没有完成。请重新选择登录方式；原账号连接未改变。')+traceLabel(error?.traceId);
  }
  function traceLabel(trace) {return typeof trace==='string'&&/^[a-f0-9]{24}$/.test(trace)?' 诊断编号：'+trace+'。详见下方授权诊断日志。':'';}
  function publicFailure(code,message) {
    const result = new Error('Web login operation failed');
    result.code = code;
    if (message) result.publicMessage = message;
    return result;
  }
  async function request(path,data,signal) {
    let response;
    try {
      response = await fetch(path,{cache:'no-store',credentials:'same-origin',redirect:'error',signal,
        ...(data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-BD2-CSRF':csrf},body:JSON.stringify(data)})});
    } catch (_) { throw publicFailure('network'); }
    let body;
    try { body = await response.json(); }
    catch (_) { throw publicFailure('invalid-response'); }
    if (!body || typeof body !== 'object' || Array.isArray(body)) throw publicFailure('invalid-response');
    if (!response.ok) {
      const error=publicFailure(typeof body.code==='string'?body.code:'server',messageText(body.message||body.error,'请求被服务拒绝。请检查当前任务和登录环境后重试。'));
      if(typeof body.trace_id==='string'&&/^[a-f0-9]{24}$/.test(body.trace_id)) error.traceId=body.trace_id;
      if(path!=='/api/auth/logs') loadAuthLogs();
      throw error;
    }
    return body;
  }
  function normalizeLog(row) {
    if(!row||typeof row!=='object'||typeof row.stage!=='string'||typeof row.provider!=='string'||!Object.hasOwn(logStages,row.stage)||!Object.hasOwn({...names,environment:''},row.provider))return null;
    if(typeof row.trace_id!=='string'||!/^[a-f0-9]{24}$/.test(row.trace_id)||!Number.isSafeInteger(row.timestamp)||row.timestamp<0||row.timestamp>=1e14)return null;
    const result={timestamp:row.timestamp,trace_id:row.trace_id,provider:row.provider,stage:row.stage};
    if(typeof row.endpoint==='string'&&Object.hasOwn(logEndpoints,row.endpoint))result.endpoint=row.endpoint;
    if(logCodes.has(row.code))result.code=row.code;
    if(typeof row.official_code==='string')result.official_code=officialLogCodes.has(row.official_code)||/^-?\d{1,8}$/.test(row.official_code)?row.official_code:'UNKNOWN';
    if(Number.isInteger(row.http_status)&&row.http_status>=100&&row.http_status<=599)result.http_status=row.http_status;
    if(Number.isInteger(row.duration_ms)&&row.duration_ms>=0&&row.duration_ms<=3600000)result.duration_ms=row.duration_ms;
    return result;
  }
  async function loadAuthLogs() {
    if(ui.logsLoading)return;
    ui.logsLoading=true;byId('auth-logs-refresh').disabled=true;
    try {
      const value=await request('/api/auth/logs');
      if(!Array.isArray(value.logs))throw publicFailure('invalid-response');
      ui.logRows=value.logs.map(normalizeLog).filter(Boolean).slice(-120);ui.logsReady=true;
      const list=byId('auth-logs-list');list.replaceChildren();
      for(const row of [...ui.logRows].reverse()) {
        const failed=['validation_failed','activation_failed','request_failed','popup_failed','popup_result_missing'].includes(row.stage);
        const item=element('li',undefined,failed?'auth-log-failed':'');
        item.append(element('time',new Date(row.timestamp).toLocaleString()),element('strong',logStages[row.stage]+(row.endpoint?' · '+logEndpoints[row.endpoint]:'')));
        const details=[row.http_status?'HTTP '+row.http_status:'',row.official_code?'官方代码 '+row.official_code:'',row.code?'诊断码 '+row.code:'',row.duration_ms!==undefined?row.duration_ms+' ms':''].filter(Boolean);
        if(details.length)item.append(element('code',details.join(' · ')));
        item.append(element('span',(names[row.provider]||'环境检查')+' · 诊断编号 '+row.trace_id,'auth-log-trace'));list.append(item);
      }
      byId('auth-logs-status').textContent=(ui.logRows.length?'已读取最近 '+ui.logRows.length+' 条脱敏日志。':'尚无授权日志。开始一次授权后会自动记录。')+
        (value.persistent===false?' 本机文件写入失败，当前仅保留内存记录；请检查用户目录权限或磁盘空间。':' 已启用本机持久化。')+
        (value.scope==='current_browser'?' 当前仅显示本浏览器的记录。':'');
      if(value.available===false)byId('auth-logs-status').textContent='本机授权组件尚未准备，暂不能记录授权日志；请先检查“环境与版本”。';
      byId('auth-logs-export').disabled=false;
      return true;
    } catch(_) {byId('auth-logs-status').textContent='无法刷新授权日志，请检查本机服务和网页访问权限后点击“刷新日志”。';return false;}
    finally {ui.logsLoading=false;byId('auth-logs-refresh').disabled=false;}
  }
  async function exportAuthLogs() {
    if(!await loadAuthLogs()||!ui.logsReady)return;
    const url=URL.createObjectURL(new Blob([JSON.stringify({schema:1,logs:ui.logRows},null,2)],{type:'application/json'}));
    const link=document.createElement('a');link.href=url;link.download='bd2-authorization-diagnostics.json';document.body.append(link);link.click();link.remove();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  function phase(title,message='') {
    byId('auth-phase').textContent = title;
    byId('auth-status').textContent = message;
    show('auth-progress-section');
  }
  function badge(text,style='') {
    byId('auth-badge').textContent = text;
    byId('auth-badge').className = 'badge'+(style?' '+style:'');
  }
  function element(tag,text,className) {
    const node=document.createElement(tag);
    if (text!==undefined) node.textContent=text;
    if (className) node.className=className;
    return node;
  }
  function renderAccount(id,account,emptyText='尚未连接游戏账号。') {
    const container=typeof id==='string'?byId(id):id;
    container.replaceChildren();
    if (!account) { container.append(element('p',emptyText)); return; }
    container.append(element('strong',messageText(account.nickname,'未提供昵称')));
    const fields=element('dl');
    const owner=String(account.owner_index??'');
    for (const [label,value] of [['账号标识',/^\d{1,30}$/.test(owner)?owner:'未提供'],['登录方式',names[account.provider]||'已有本机会话']]) {
      fields.append(element('dt',label),element('dd',value));
    }
    container.append(fields);
  }
  function sameAccount(left,right) {
    if (!left||!right) return false;
    if (left.id && right.id && String(left.id)===String(right.id)) return true;
    const owner=String(left.owner_index??'');
    return /^\d{1,30}$/.test(owner) && owner===String(right.owner_index??'');
  }
  function accountNotice(value='') {
    byId('auth-accounts-notice').textContent=value;
    show('auth-accounts-notice',!!value);
  }
  function invalidateAccounts() {ui.accountsEpoch++;ui.accountsLoading=false;}
  function renderAccountState() {
    renderAccount('auth-selected',ui.pendingSelection||ui.selectedAccount,'尚未选择已保存账号。');
    renderAccount('auth-actual',ui.actualAccount);
    renderAccount('auth-connected',ui.actualAccount||ui.selectedAccount);
    byId('auth-connected-title').textContent=ui.actualAccount?'当前游戏已连接账号':ui.selectedAccount?'当前已保存账号':'游戏连接状态';
    byId('auth-session-status').textContent=ui.actualAccount?'游戏会话已连接。需要刷新游戏会话时可直接重新登录游戏。':ui.selectedAccount?.needs_reauthorization?'官方账号授权已失效，请使用该账号原先绑定的方式更新授权，然后登录游戏。':ui.selectedAccount?'账号授权仍保存在本机；当前只是游戏会话未连接。点击“登录游戏”即可复用保存的授权，无需重新选择登录方式。':'尚无已保存账号。请先在左侧完成一次账号授权。';
    byId('auth-game-login').textContent=ui.reconnecting?'正在登录游戏…':ui.actualAccount?'重新登录游戏':'登录游戏';
    byId('auth-selected-status').textContent=ui.pendingSelection?'正在准备此账号；验证后仍需点击“使用此账号”，实际连接才会切换。':'';
  }
  function renderSavedAccounts() {
    renderAccountState();
    const list=byId('auth-accounts-list');list.replaceChildren();
    if (!ui.accounts.length) {
      list.append(element('p',ui.accountsReady?'尚无已保存账号。请在上方选择游戏账号绑定的登录方式，验证后点击“使用此账号”。':'尚未读取到账号清单，请点击“刷新账号”重试。','help'));
    }
    for (const account of ui.accounts) {
      const card=element('section',undefined,'auth-saved-card');card.dataset.accountId=account.id;
      const flags=element('div',undefined,'auth-account-flags');
      if (sameAccount(account,ui.pendingSelection||ui.selectedAccount)) flags.append(element('span',ui.pendingSelection?'已选 · 待确认':'已选中','badge purple'));
      if (sameAccount(account,ui.actualAccount)) flags.append(element('span','实际已连接','badge green'));
      if (account.needs_reauthorization) flags.append(element('span','需重新授权','badge amber'));
      const summary=element('div',undefined,'auth-account');renderAccount(summary,account);
      const noteForm=element('form',undefined,'auth-account-note');
      const noteLabel=element('label','本地备注（最多 80 字）','form-label');
      const input=element('input');input.type='text';input.maxLength=80;input.value=messageText(account.note,'').slice(0,80);input.dataset.accountControl='note';
      input.autocomplete='off';input.setAttribute('aria-label',messageText(account.nickname,'此账号')+'的本地备注');noteLabel.append(input);
      const save=element('button','保存备注','button small secondary');save.type='submit';save.dataset.accountAction='note';
      noteForm.append(noteLabel,save);noteForm.addEventListener('submit',event=>{event.preventDefault();saveNote(account,input.value);});
      const actions=element('div',undefined,'auth-buttons');
      const selected=sameAccount(account,ui.selectedAccount);
      const connect=element('button',selected?(sameAccount(account,ui.actualAccount)?'重新登录游戏':'登录游戏'):'验证并切换','button small primary');connect.type='button';connect.dataset.accountAction='switch';connect.dataset.reauthorization=account.needs_reauthorization?'true':'false';connect.addEventListener('click',()=>selected?reconnectGame():switchAccount(account));
      const renew=element('button','更新授权','button small secondary');renew.type='button';renew.dataset.accountAction='renew';renew.addEventListener('click',()=>renewAccount(account));
      const remove=element('button','移除本机记录','button small secondary auth-remove');remove.type='button';remove.dataset.accountAction='remove';remove.addEventListener('click',()=>removeAccount(account));
      actions.append(connect,renew,remove);card.append(flags,summary,noteForm,actions);list.append(card);
    }
    updateControls();
  }
  async function loadAccounts() {
    const epoch=++ui.accountsEpoch;ui.accountsLoading=true;accountNotice();updateControls();
    try {
      const result=await request('/api/auth/accounts');
      if (epoch!==ui.accountsEpoch) return;
      if (!Array.isArray(result.accounts)) throw publicFailure('invalid-response');
      ui.accounts=result.accounts.filter(account=>account && typeof account==='object' && typeof account.id==='string' && account.id.length>0 && account.id.length<=160).map(account=>({
        id:account.id,nickname:account.nickname,owner_index:account.owner_index,provider:account.provider,
        note:account.note,selected:account.selected===true,connected:account.connected===true,needs_reauthorization:account.needs_reauthorization===true
      }));
      const resolve=(value,flag)=>{
        if (value && typeof value==='object') return ui.accounts.find(account=>sameAccount(account,value))||{nickname:value.nickname,owner_index:value.owner_index,provider:value.provider};
        if (value!==undefined && value!==null) return ui.accounts.find(account=>account.id===String(value))||null;
        return value===undefined?ui.accounts.find(account=>account[flag])||null:null;
      };
      ui.selectedAccount=resolve(result.selected,'selected');ui.actualAccount=resolve(result.actual,'connected');ui.accountsReady=true;
      ui.accountEpoch=Number.isSafeInteger(result.account_epoch)?result.account_epoch:null;
      renderSavedAccounts();
      return true;
    } catch (error) {
      if (epoch===ui.accountsEpoch) {accountNotice('账号清单未能刷新。'+failureMessage(error));if (!ui.accountsReady) renderSavedAccounts();}
      return false;
    } finally {if (epoch===ui.accountsEpoch) {ui.accountsLoading=false;updateControls();}}
  }
  async function saveNote(account,value) {
    if (ui.busy||ui.managing||ui.accountsLoading) return;
    const note=value.trim();
    if (note.length>80) {accountNotice('备注最多 80 字，请缩短后保存。');return;}
    ui.managing=true;invalidateAccounts();accountNotice();updateControls();
    try {await request('/api/auth/accounts/note',{id:account.id,note});const refreshed=await loadAccounts();accountNotice(refreshed?'本地备注已保存。':'备注已保存，但账号清单暂未刷新，请点击“刷新账号”重新检查。');}
    catch(error) {accountNotice('备注未保存。'+failureMessage(error));}
    finally {ui.managing=false;updateControls();}
  }
  async function removeAccount(account) {
    if (ui.busy||ui.managing||ui.accountsLoading) return;
    if (!window.confirm('移除“'+messageText(account.nickname,'此账号')+'”的本机授权记录？不会注销或删除官方游戏账号；再次使用需要重新授权。')) return;
    if (sameAccount(account,ui.pendingSelection)) {startGeneration();show('auth-progress-section',false);}
    ui.managing=true;invalidateAccounts();accountNotice();updateControls();
    try {await request('/api/auth/accounts/remove',{id:account.id});const refreshed=await loadAccounts();accountNotice(refreshed?'已移除本机账号记录。':'移除请求已完成，但账号清单暂未刷新，请点击“刷新账号”重新检查。');}
    catch(error) {accountNotice('账号记录未移除。'+failureMessage(error));}
    finally {ui.managing=false;updateControls();}
  }
  async function switchAccount(account) {
    if (ui.busy||ui.managing||ui.accountsLoading||account.needs_reauthorization) return;
    const generation=startGeneration();ui.pendingSelection=account;ui.busy=true;notice();renderSavedAccounts();updateControls();
    show('auth-email-form',false);show('auth-guest-section',false);phase('正在验证已保存账号','正在恢复官方授权并只读核实账号身份。实际连接将在你确认后切换。');
    try {
      const result=await request('/api/auth/accounts/switch',{id:account.id});
      if (generation!==ui.generation) {discardAttempt(result.attempt);return;}
      if (typeof result.attempt!=='string'||!result.attempt) throw publicFailure('invalid-response');
      ui.attempt=result.attempt;ui.verifying=true;await pollAttempt(generation);
    } catch(error) {
      if (generation===ui.generation) {notice(failureMessage(error));phase('账号恢复未完成','请更新此账号的授权后重试。原账号的实际连接未改变。');}
    } finally {if (generation===ui.generation) {ui.busy=ui.verifying;updateControls();}}
  }
  async function reconnectGame() {
    if(ui.busy||ui.managing||ui.accountsLoading||!ui.selectedAccount||ui.selectedAccount.needs_reauthorization||ui.accountEpoch===null)return;
    const selected=ui.selectedAccount,epoch=ui.accountEpoch,generation=startGeneration();
    ui.reconnecting=true;ui.busy=true;ui.verifying=true;notice();renderSavedAccounts();
    phase('正在登录游戏','正在复用本机保存的账号授权并读取角色身份，无需重新打开第三方授权窗口。');
    try{
      const result=await request('/api/auth/reconnect',{id:selected.id,account_epoch:epoch});
      if(generation!==ui.generation){discardAttempt(result.attempt);return;}
      if(typeof result.attempt!=='string'||!result.attempt)throw publicFailure('invalid-response');
      ui.attempt=result.attempt;await pollAttempt(generation);
    }catch(error){
      if(generation===ui.generation){ui.reconnecting=false;ui.verifying=false;ui.busy=false;notice(failureMessage(error));phase('游戏连接未完成','保存的账号仍在本机。请查看错误原因，网络或服务繁忙时可重试游戏连接；只有授权失效才需要更新账号授权。');await loadAccounts();}
    }finally{if(generation===ui.generation){ui.busy=ui.verifying;updateControls();}}
  }
  async function renewAccount(account) {
    if (ui.busy||ui.managing||ui.accountsLoading) return;
    startGeneration();show('auth-progress-section',false);
    if (account.provider==='guest') {
      notice('新的访客授权无法找回这个访客身份。请使用此游戏账号已绑定的 Google、Apple 或邮箱登录；没有绑定方式时需先通过官方客户端处理。');return;
    }
    if (account.provider==='email'&&enabled('email')) await selectProvider('email');
    else byId('auth-providers').querySelector('[data-provider="'+(Object.hasOwn(names,account.provider)?account.provider:'google')+'"]')?.focus();
    notice('请在上方登录入口使用“'+messageText(account.nickname,'此账号')+'”原先绑定的身份重新授权，核对账号标识后再连接。同一游戏账号会更新原记录。');
  }
  function provider(id) { return ui.config?.providers?.find(item=>item.id===id); }
  function enabled(id) {
    const item=provider(id);
    if (!ui.config?.available || !item || item.enabled===false) return false;
    if (id==='email') return true;
    if (!ui.firebase || ui.firebaseFailure) return false;
    return !(['google','apple'].includes(id) && ui.config.origin_allowed===false);
  }
  function updateControls() {
    const locked=ui.busy||ui.managing;
    for (const button of byId('auth-providers').querySelectorAll('[data-provider]')) button.disabled=locked||!enabled(button.dataset.provider);
    byId('auth-email-send').disabled=locked||!enabled('email')||Date.now()<ui.resendAt;
    byId('auth-email-verify').disabled=locked||!ui.attempt||!/^\d{6}$/.test(byId('auth-email-code').value.trim());
    byId('auth-email-edit').disabled=locked;
    byId('auth-guest-start').disabled=locked||!enabled('guest')||!byId('auth-guest-confirm').checked;
    byId('auth-activate').disabled=locked||!ui.verified||!ui.attempt;
    byId('auth-cancel').disabled=ui.activating||ui.managing;
    byId('auth-reload').disabled=locked;
    byId('auth-poll-retry').disabled=locked;
    byId('auth-role-cancel').disabled=ui.activating||ui.managing;
    byId('auth-accounts-refresh').disabled=locked||ui.accountsLoading;
    byId('auth-game-login').disabled=locked||ui.accountsLoading||!ui.selectedAccount||ui.selectedAccount.needs_reauthorization||ui.accountEpoch===null;
    for (const control of byId('auth-accounts-list').querySelectorAll('button,input')) control.disabled=locked||ui.accountsLoading||(control.dataset.accountAction==='switch'&&control.dataset.reauthorization==='true');
  }
  function renderProviders() {
    const list=byId('auth-providers');list.replaceChildren();
    for (const item of ui.config?.providers||[]) {
      if (!Object.hasOwn(names,item.id)) continue;
      const button=element('button',undefined,'auth-provider');
      button.type='button';button.dataset.provider=item.id;
      const copy=element('span',undefined,'auth-provider-copy');
      copy.append(element('strong',names[item.id]),element('small',messageText(item.enabled===false?item.reason:item.description,fallbackDescriptions[item.id])));
      button.append(element('span',icons[item.id],'auth-provider-icon'),copy,element('span','›','auth-provider-arrow'));
      button.addEventListener('click',()=>selectProvider(item.id));
      list.append(button);
    }
    if (!list.children.length) list.append(element('p','当前没有可用的登录方式。请重新检查登录环境。','help'));
    updateControls();
  }
  function discardAttempt(ident) {
    if (ident) request('/api/auth/cancel',{attempt:ident}).catch(()=>{});
  }
  function startGeneration() {
    ui.firebaseAttempt?.cancel?.();
    const previous=ui.attempt;
    invalidateAccounts();ui.pendingSelection=null;renderSavedAccounts();
    ui.generation++;clearTimeout(ui.pollTimer);ui.pollTimer=null;
    ui.attempt=null;ui.verified=null;ui.pollFailures=0;ui.verifying=false;ui.reconnecting=false;
    show('auth-role-section',false);
    show('auth-verified-section',false);show('auth-success-section',false);show('auth-poll-retry',false);
    discardAttempt(previous);
    return ui.generation;
  }
  async function initializeFirebase(config) {
    const [appApi,authApi]=await Promise.all([
      import('https://www.gstatic.com/firebasejs/9.21.0/firebase-app.js'),
      import('https://www.gstatic.com/firebasejs/9.21.0/firebase-auth.js')
    ]);
    // A fresh app prevents a cancelled/late popup from becoming another
    // attempt's identity. No identity from auth.currentUser is used as fallback.
    const app=appApi.initializeApp(config,'bd2-pyflow-login-'+Date.now()+'-'+(++firebaseSerial));
    const auth=authApi.getAuth(app);
    try { await authApi.setPersistence(auth,authApi.inMemoryPersistence); }
    catch(error) {await appApi.deleteApp(app);throw error;}
    return {api:authApi,auth,deleteApp:()=>appApi.deleteApp(app)};
  }
  async function clearFirebase(context) {
    if (!context || context.released) return;
    context.released=true;context.cancel?.();
    try {await context.api.signOut(context.auth);} catch (_) {}
    try {await context.deleteApp();} catch (_) {}
  }
  async function prepareFirebase(config) {
    const epoch=++ui.firebaseEpoch;
    let context;
    try {context=await initializeFirebase(config);}
    catch(error) {if(epoch===ui.firebaseEpoch){ui.firebaseFailure=true;updateControls();}throw error;}
    if(epoch!==ui.firebaseEpoch) {await clearFirebase(context);return;}
    const previous=ui.firebase;ui.firebase=context;ui.firebaseFailure=false;
    await clearFirebase(previous);updateControls();
  }
  function authEvent(attempt,stage,code='') {
    if (!attempt) return Promise.resolve();
    const allowed=['auth/popup-blocked','auth/popup-closed-by-user','auth/cancelled-popup-request',
      'auth/unauthorized-domain','auth/operation-not-allowed','auth/network-request-failed',
      'auth/web-storage-unsupported','auth/too-many-requests','auth/account-exists-with-different-credential',
      'auth/user-disabled','auth/invalid-api-key','auth/app-not-authorized','auth/invalid-credential',
      'auth/credential-already-in-use'];
    if(!allowed.includes(code)) code='';
    const controller=new AbortController();
    const timer=setTimeout(()=>controller.abort(),1500);
    return request('/api/auth/client-event',{attempt,stage,code},controller.signal)
      .catch(()=>{}).finally(()=>{clearTimeout(timer);if(['popup_failed','popup_result_missing'].includes(stage))loadAuthLogs();});
  }
  function popupResult(context,method,id,generation) {
    const {api,auth}=context;
    const initialUser=auth.currentUser;
    let freshUser=null,unwatch=()=>{},timer=null,settleUser,abort;
    const cancelled=Symbol('cancelled');
    const userResult=new Promise(resolve=>{settleUser=resolve;});
    const cancellation=new Promise(resolve=>{abort=()=>resolve(cancelled);});
    context.cancel=()=>{unwatch();clearTimeout(timer);abort();};
    unwatch=api.onAuthStateChanged(auth,user=>{
      if(generation!==ui.generation || context.released || !user || user===initialUser) return;
      if(!Array.isArray(user.providerData) || !user.providerData.some(item=>item.providerId===id+'.com')) return;
      freshUser=user;settleUser({user});
    });
    // Attach a rejection handler immediately: the backend begin request and
    // provider popup run together, without losing the originating click.
    let popup;
    try {popup=api.signInWithPopup(auth,method);} catch(error) {popup=Promise.reject(error);}
    const result=Promise.resolve(popup).then(credential=>({credential}),error=>({error}));
    return async attempt=>{
      try {
        const outcome=await Promise.race([result,cancellation]);
        if(outcome===cancelled) return null;
        if(!outcome.error) {authEvent(attempt,'popup_received');return outcome.credential;}
        const code=outcome.error?.code;
        if(code!=='auth/popup-closed-by-user') {await authEvent(attempt,'popup_failed',code);throw outcome.error;}
        authEvent(attempt,'popup_closed_waiting',code);
        phase('正在等待授权返回','授权窗口已结束，身份验证可能仍在返回中。请等待最多 15 秒；也可以取消本次授权。');
        const timeout=new Promise(resolve=>{timer=setTimeout(()=>resolve(null),15000);});
        const recovered=freshUser?{user:freshUser}:await Promise.race([userResult,timeout,cancellation]);
        if(recovered===cancelled) return null;
        if(recovered) {authEvent(attempt,'popup_recovered');return recovered;}
        await authEvent(attempt,'popup_result_missing','auth/popup-closed-by-user');
        throw publicFailure('auth/popup-result-missing');
      } finally {unwatch();clearTimeout(timer);}
    };
  }
  async function loadConfig() {
    if (ui.busy||ui.managing) return;
    ui.config=null;updateControls();
    notice();badge('正在检查登录环境');byId('auth-reload').disabled=true;
    try {
      const config=await request('/api/auth/config');
      ui.config=config;
      if (typeof config.csrf==='string' && config.csrf) csrf=config.csrf;
      if (!ui.accountsReady) {ui.actualAccount=config.connected||null;renderAccountState();}
      ui.firebaseFailure=false;
      renderProviders();
      if (config.origin_allowed===false) {
        byId('auth-origin').textContent='Google 与 Apple 需要官方允许的网页来源。请在运行服务的电脑使用 http://localhost:'+(location.port||'8772')+'/login；其他设备上的 localhost 指向该设备自身。邮箱验证码可在当前页面使用。';
        show('auth-origin');
      } else show('auth-origin',false);
      if (!config.available) { badge('登录环境待准备','amber');notice(messageText(config.message,'登录环境尚未准备好。请检查服务端登录配置后重新检查。'));return; }
      badge(config.connected?'已有账号连接':ui.selectedAccount?'账号已保存 · 可登录游戏':'请选择登录方式',config.connected?'green':'');
      if (config.message) notice(messageText(config.message,'')+traceLabel(config.trace_id));
      if (config.firebase && typeof config.firebase==='object') {
        try { await prepareFirebase(config.firebase); }
        catch (_) { ui.firebaseFailure=true;notice('身份授权组件加载失败。请检查是否能够访问 Google 的静态资源和官方身份服务后重新检查；邮箱验证码仍可使用。'); }
      } else ui.firebaseFailure=true;
    } catch (error) { badge('环境检查未完成','amber');notice(failureMessage(error)); }
    finally { updateControls(); }
  }
  async function selectProvider(id) {
    if (ui.busy||ui.managing||!enabled(id)) return;
    notice();
    if (id==='email'||id==='guest') {
      startGeneration();ui.busy=false;
      show('auth-progress-section',false);show('auth-email-form',id==='email');show('auth-guest-section',id==='guest');
      byId('auth-guest-confirm').checked=false;
      byId('auth-email').readOnly=false;show('auth-email-code-section',false);show('auth-email-edit',false);
      if (id==='email') byId('auth-email').focus();
      updateControls();return;
    }
    await beginFirebase(id);
  }
  async function beginFirebase(id) {
    if (ui.busy||ui.managing||!enabled(id)||(id==='guest'&&!byId('auth-guest-confirm').checked)) return;
    const generation=startGeneration();ui.busy=true;notice();updateControls();
    show('auth-email-form',false);show('auth-guest-section',false);
    phase('准备'+names[id]+'授权','请在授权窗口中选择游戏原先绑定的身份。');
    const context=ui.firebase;ui.firebase=null;ui.firebaseAttempt=context;
    // Prewarm a separate, empty context for a future attempt, including when
    // the current popup is cancelled while its network request is in flight.
    prepareFirebase(ui.config.firebase).catch(()=>{});
    try {
      const {api,auth}=context;
      let receive;
      if(id!=='guest') {
        const method=id==='google'?new api.GoogleAuthProvider():new api.OAuthProvider('apple.com');
        if(id==='google') method.setCustomParameters({prompt:'select_account'});
        else {method.addScope('email');method.addScope('name');}
        receive=popupResult(context,method,id,generation);
      }
      const begun=await request('/api/auth/begin',{provider:id,...(id==='guest'?{confirm_new_guest:true}:{})});
      if (generation!==ui.generation) { discardAttempt(begun.attempt);return; }
      if (typeof begun.attempt!=='string'||!begun.attempt) throw publicFailure('invalid-response');
      ui.attempt=begun.attempt;
      let credential;
      if (id==='guest') credential=await api.signInAnonymously(auth);
      else {authEvent(ui.attempt,'popup_opened');credential=await receive(ui.attempt);}
      if (generation!==ui.generation || !credential) return;
      phase('正在验证账号','正在交换官方授权并读取账号身份，不执行签到、领奖或日常。');
      const idToken=await credential.user.getIdToken();
      if (generation!==ui.generation) return;
      await request('/api/auth/complete',{attempt:ui.attempt,id_token:idToken,refresh_token:credential.user.refreshToken});
      authEvent(ui.attempt,'credentials_submitted');
      if (generation!==ui.generation) return;
      ui.verifying=true;
      await clearFirebase(context);
      await pollAttempt(generation);
    } catch (error) {
      if (generation===ui.generation) {
        notice(failureMessage(error));
        if (error?.code==='network' && ui.attempt) {
          ui.verifying=false;phase('授权结果待确认','请先重新查询本次结果，避免重复提交授权。');show('auth-poll-retry');
        } else {
          phase('本次授权未完成','原账号连接未改变。可以取消或重新选择登录方式。');discardAttempt(ui.attempt);ui.attempt=null;
        }
      }
    } finally {
      await clearFirebase(context);
      if(ui.firebaseAttempt===context) ui.firebaseAttempt=null;
      if (generation===ui.generation) {ui.busy=ui.verifying;updateControls();}
    }
  }
  function updateCountdown() {
    const seconds=Math.max(0,Math.ceil((ui.resendAt-Date.now())/1000));
    byId('auth-email-countdown').textContent=seconds?seconds+' 秒后可重新发送':'未收到邮件时可以重新发送，请同时检查垃圾邮件。';
    byId('auth-email-send').textContent=ui.email?'重新发送验证码':'发送验证码';
    if (!seconds) {clearInterval(ui.countdownTimer);ui.countdownTimer=null;}
    updateControls();
  }
  async function sendEmail(event) {
    event?.preventDefault();
    if (ui.busy||ui.managing||!enabled('email')||Date.now()<ui.resendAt) return;
    const email=byId('auth-email').value.trim();
    if (!email||!byId('auth-email').checkValidity()) {byId('auth-email').reportValidity();return;}
    const generation=startGeneration();ui.busy=true;notice();phase('正在请求验证码','验证码由官方发送，请等待本次发送结果。');updateControls();
    try {
      const response=await request('/api/auth/email/send',{email,language:'cn'});
      if (generation!==ui.generation) {discardAttempt(response.attempt);return;}
      if (typeof response.attempt!=='string'||!response.attempt) throw publicFailure('invalid-response');
      ui.attempt=response.attempt;ui.email=email;
      const delay=Number(response.resend_after);
      ui.resendAt=Date.now()+Math.max(30,Math.min(600,Number.isFinite(delay)?delay:60))*1000;
      clearInterval(ui.countdownTimer);ui.countdownTimer=setInterval(updateCountdown,1000);
      byId('auth-email').readOnly=true;byId('auth-email-code').value='';show('auth-email-code-section');show('auth-email-edit');
      phase('等待输入邮件验证码','请输入本次邮件中的六位验证码。不会自动提交或重复发送。');
      updateCountdown();byId('auth-email-code').focus();
    } catch (error) {if(generation===ui.generation){notice(failureMessage(error));phase('验证码发送未完成','未确认发送成功；请检查提示后再试。');}}
    finally {if(generation===ui.generation){ui.busy=false;updateControls();}}
  }
  async function verifyEmail() {
    const code=byId('auth-email-code').value.trim();
    if (ui.busy||ui.managing||!ui.attempt||!/^\d{6}$/.test(code)) return;
    const generation=ui.generation;ui.busy=true;notice();phase('正在验证邮箱账号','正在交换官方授权并读取账号身份，不执行签到、领奖或日常。');updateControls();
    try {
      await request('/api/auth/email/complete',{attempt:ui.attempt,code});
      byId('auth-email-code').value='';
      if(generation===ui.generation) {ui.verifying=true;await pollAttempt(generation);}
    } catch (error) {if(generation===ui.generation){notice(failureMessage(error));phase('邮箱授权未完成','验证码错误或过期时，请按提示重试或重新发送。');}}
    finally {if(generation===ui.generation){ui.busy=ui.verifying;updateControls();}}
  }
  async function pollAttempt(generation=ui.generation) {
    if (generation!==ui.generation||!ui.attempt) return;
    clearTimeout(ui.pollTimer);ui.pollTimer=null;
    const attempt=ui.attempt;
    try {
      const result=await request('/api/auth/attempt/'+encodeURIComponent(attempt));
      if (generation!==ui.generation||ui.attempt!==attempt) return;
      loadAuthLogs();
      ui.pollFailures=0;show('auth-poll-retry',false);
      if(result.state==='connected'){
        if(!ui.reconnecting||!sameAccount(result.account,ui.selectedAccount))throw publicFailure('invalid-response');
        ui.busy=false;ui.verifying=false;ui.reconnecting=false;ui.attempt=null;ui.verified=null;
        ui.actualAccount=result.account;ui.selectedAccount=result.account;ui.pendingSelection=null;renderSavedAccounts();
        show('auth-progress-section',false);show('auth-success-section');badge('游戏已连接','green');
        byId('auth-success-message').textContent='已使用本机保存的账号授权登录游戏，未执行签到、领奖或日常。';
        await loadAccounts();updateControls();return;
      }
      if (result.state==='role_required') {
        ui.busy=false;ui.verifying=false;ui.verified=null;
        byId('auth-email-code').value='';
        byId('auth-role-message').textContent=messageText(result.message,'官方确认本次授权身份尚无游戏角色。请先确认是否使用了原账号绑定的身份。');
        show('auth-role-section');show('auth-verified-section',false);
        phase(messageText(result.phase,'尚无已有游戏角色'),'首次注册包含地区与年龄验证，请在官方完成后重新授权。已有账号请取消并选择原绑定方式。');
        badge('需要官方首次注册','amber');updateControls();return;
      }
      if (result.state==='verified') {
        if (!result.account||typeof result.account!=='object') throw publicFailure('invalid-response');
        ui.verified=result.account;ui.busy=false;ui.verifying=false;
        show('auth-role-section',false);
        ui.pendingSelection=result.account;renderSavedAccounts();
        renderAccount('auth-verified',result.account);show('auth-verified-section');
        phase('账号身份已验证',messageText(result.message,'请确认账号摘要，再点击“使用此账号”。'));badge('等待确认账号','purple');
        byId('auth-email-code').value='';updateControls();return;
      }
      if (result.state==='failed') {
        show('auth-role-section',false);
        ui.busy=false;ui.verifying=false;notice(messageText(result.message,'本次官方授权未通过。请重新选择登录方式；原账号连接未改变。')+traceLabel(result.trace_id));
        phase(ui.reconnecting?'游戏连接未完成':'账号验证未通过',ui.reconnecting?'已保存账号没有被删除。请根据错误检查网络或服务状态；只有账号授权失效时才需要更新授权。':'没有连接新账号。请根据提示更新授权或检查网络。');ui.reconnecting=false;await loadAccounts();updateControls();return;
      }
      if (!['working','pending','queued'].includes(result.state)) throw publicFailure('invalid-response');
      show('auth-role-section',false);
      phase(messageText(result.phase,'正在验证账号'),messageText(result.message,'请等待官方授权和只读身份验证完成。'));
      ui.busy=true;updateControls();ui.pollTimer=setTimeout(()=>pollAttempt(generation),1000);
    } catch (error) {
      if (generation!==ui.generation||ui.attempt!==attempt) return;
      ui.pollFailures++;
      if (ui.pollFailures<3 && error?.code==='network') ui.pollTimer=setTimeout(()=>pollAttempt(generation),1800);
      else {ui.busy=false;ui.verifying=false;notice(failureMessage(error));phase('暂时无法确认结果','请重新查询本次结果，避免重复提交授权。');show('auth-poll-retry');updateControls();}
    }
  }
  async function activate() {
    if(ui.busy||ui.managing||!ui.attempt||!ui.verified) return;
    const generation=ui.generation;ui.busy=true;ui.activating=true;notice();updateControls();
    try {
      const result=await request('/api/auth/activate',{attempt:ui.attempt});
      if(generation!==ui.generation) return;
      if(result.connected!==true) throw publicFailure('invalid-response');
      invalidateAccounts();ui.actualAccount=result.account||ui.verified;ui.selectedAccount=ui.actualAccount;ui.pendingSelection=null;renderSavedAccounts();
      show('auth-verified-section',false);show('auth-progress-section',false);show('auth-success-section');
      badge('账号已连接','green');ui.attempt=null;ui.verified=null;
      byId('auth-email-code').value='';show('auth-email-form',false);show('auth-guest-section',false);
      await loadAccounts();
    } catch(error) {if(generation===ui.generation) notice(failureMessage(error));}
    finally {if(generation===ui.generation){ui.busy=false;ui.activating=false;updateControls();}}
  }
  async function cancel() {
    if(ui.activating||ui.managing) return;
    const previous=ui.attempt;
    ui.attempt=null;ui.generation++;clearTimeout(ui.pollTimer);ui.pollTimer=null;
    const generation=ui.generation;
    ui.verified=null;ui.busy=false;ui.pollFailures=0;ui.verifying=false;ui.reconnecting=false;
    show('auth-role-section',false);
    invalidateAccounts();ui.pendingSelection=null;renderSavedAccounts();
    byId('auth-email-code').value='';byId('auth-email').readOnly=false;byId('auth-guest-confirm').checked=false;
    show('auth-verified-section',false);show('auth-progress-section',false);show('auth-poll-retry',false);show('auth-email-code-section',false);show('auth-email-edit',false);
    notice('本次授权已取消，原账号连接未改变。');updateControls();
    const clear=clearFirebase(ui.firebaseAttempt);
    if(previous){try{await request('/api/auth/cancel',{attempt:previous});}catch(_){if(generation===ui.generation)notice('页面已停止本次授权。服务端撤销结果暂未确认；未连接新账号，授权会话到期后失效。');}}
    await clear;
    if(generation===ui.generation) await loadAccounts();
    return generation;
  }
  byId('auth-reload').addEventListener('click',loadConfig);
  byId('auth-email-form').addEventListener('submit',sendEmail);
  byId('auth-email-code').addEventListener('input',()=>{byId('auth-email-code').value=byId('auth-email-code').value.replace(/\D/g,'').slice(0,6);updateControls();});
  byId('auth-email-verify').addEventListener('click',verifyEmail);
  byId('auth-email-code').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();verifyEmail();}});
  byId('auth-email-edit').addEventListener('click',async()=>{const generation=await cancel();if(generation===ui.generation){show('auth-email-form');byId('auth-email').focus();}});
  byId('auth-guest-confirm').addEventListener('change',updateControls);
  byId('auth-guest-start').addEventListener('click',()=>beginFirebase('guest'));
  byId('auth-cancel').addEventListener('click',cancel);
  byId('auth-poll-retry').addEventListener('click',()=>{ui.pollFailures=0;ui.busy=true;ui.verifying=true;notice();updateControls();pollAttempt();});
  byId('auth-activate').addEventListener('click',activate);
  byId('auth-game-login').addEventListener('click',reconnectGame);
  byId('auth-role-cancel').addEventListener('click',async()=>{const generation=await cancel();if(generation===ui.generation)byId('auth-providers').querySelector('button:not([disabled])')?.focus();});
  byId('auth-accounts-refresh').addEventListener('click',loadAccounts);
  byId('auth-logs-refresh').addEventListener('click',loadAuthLogs);
  byId('auth-logs-export').addEventListener('click',exportAuthLogs);
  loadConfig();
  loadAccounts();
  loadAuthLogs();
})();
