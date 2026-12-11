'use strict';
const $ = id => document.getElementById(id);
const state = {meta:null, snapshot:null, panels:{}, settings:{}, page:'overview', jobs:[], active:null, route:null, inventory:'characters', namesOffset:0, namesTotal:0, intent:null, giftTarget:null};
const csrf = document.querySelector('meta[name="bd2-csrf"]').content;
const pageNames = {overview:'账号概览',inventory:'角色与库存',relationships:'好感度与约会',interfaces:'接口工具',names:'名称字典',history:'操作记录'};
const reasons = {'Quick counseling is locked or friendship is at its current cap':'快速咨询尚未解锁，或已达当前好感上限',
 'This costume has already been counseled today':'今天已咨询过该服装','No known current counseling AP; refresh login for stacked AP':'没有可用咨询次数；刷新登录可读取累积次数',
 'dating AP exhausted':'当前免费约会次数不足，可堆叠次数尚未实时确认','no available next message or meeting':'当前剧情已全部读完',
 'next dialogue':'可继续聊天','unclaimed message gift':'有未领取的聊天礼物','pre-chat finished':'前置聊天已完成，可进入章节',
 'first meeting':'可以首次认识','Friendship is at its current cap':'已达当前好感上限',
 'Dating purchase count exceeds daily allowance':'超出今日可购买次数','Insufficient selected currency; no fallback purchase':'所选货币余额不足',
 'Special story is locked or already cleared':'特殊剧情未解锁或已经完成','Fresh login wallet is required for this payment':'当前支付钱包未实时确认，未发送购买请求'};
const tr = value => reasons[value] || value || '';
function taskActivityLabel(value) {
  if(!value)return '';
  const label=value.replace(/\/?[A-Za-z][A-Za-z0-9_]*/g,word=>{
    const route=state.meta?.routes?.find(r=>r.name===word||r.path===word);
    if(route&&route.label!==route.name)return route.label;
    if(route||word.startsWith('/')||/^[A-Z][a-z0-9]+[A-Z]/.test(word))return '当前操作';
    return word;
  });
  return label!=='当前操作'&&/[\u3400-\u9fff]/.test(label)?label:'';
}
function node(tag, attrs={}, children=[]) {
  const e=document.createElement(tag);
  for (const [key,value] of Object.entries(attrs)) {
    if (key==='text') e.textContent=value;
    else if (key==='class') e.className=value;
    else if (key.startsWith('on')) e.addEventListener(key.slice(2),value);
    else if (value!==false && value!=null) e.setAttribute(key,value===true?'':value);
  }
  for (const child of Array.isArray(children)?children:[children]) if(child!=null) e.append(child instanceof Node?child:document.createTextNode(String(child)));
  return e;
}
function button(label,fn,attrs={}) {return node('button',{class:'button small',text:label,onclick:fn,...attrs});}
function badge(text,cls='') {return node('span',{class:'badge '+cls,text});}
function empty(text) {return node('div',{class:'empty',text});}
function notice(message) {$('notice').textContent=message;$('notice').classList.toggle('hidden',!message);}
async function api(path,data) {
  let response,body;
  try{
    response=await fetch(path,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-BD2-CSRF':csrf,'X-BD2-Account-Epoch':String(state.accountEpoch??state.meta?.account_epoch??0)},body:JSON.stringify(data)});
    body=await response.json();
  }catch(_){const error=new Error(data===undefined?'读取本地服务失败，请检查服务状态。':'本地提交响应未确认；请先核对任务状态，勿重复点击。');error.outcomeUnknown=data!==undefined;throw error;}
  const responseEpoch=response.headers?.get?.('X-BD2-Account-Epoch');
  const responseInstance=response.headers?.get?.('X-BD2-Service-Instance');
  const sameInstance=!responseInstance||!state.meta?.service_instance||responseInstance===state.meta.service_instance;
  if(sameInstance&&responseEpoch!==null&&responseEpoch!==undefined&&Number(responseEpoch)<Number(state.accountEpoch||0))throw new Error('账号已切换，已丢弃旧账号的响应，请重新查询。');
  if(!response.ok) {const error=new Error(body.error || '请求未完成');error.code=body.code;if(/^[a-f0-9]{24}$/.test(body.trace_id||''))error.traceId=body.trace_id;throw error;}
  return body;
}
function renderGameLoginControls() {
  const locked=!!state.active||!!state.backgroundActive||!!state.queuedQueries||!!state.authBusy||!!state.reconnecting||!!state.restartPending;
  $('login').disabled=locked;
  $('login').textContent=state.reconnecting||state.authBusy?'正在连接游戏…':!state.login?.selected?'添加账号':state.login.needs_reauthorization?'更新账号授权':state.login.authenticated?'重新登录游戏':'登录游戏';
  $('refresh').disabled=locked||!state.login?.authenticated;
  $('connection').textContent=state.login?.authenticated?'游戏已连接 · 角色 '+(state.login.owner_index||'当前账号'):state.login?.needs_reauthorization?'账号授权失效 · 请更新授权':state.login?.selected?'账号已保存 · 游戏未连接':'尚未添加账号';
  $('connection').className='badge'+(state.login?.authenticated?' green':'');
}
async function loginGame() {
  if(state.active||state.backgroundActive||state.queuedQueries||state.authBusy||state.reconnecting||state.restartPending)return;
  if(!state.login?.selected||state.login.needs_reauthorization){location.assign('/login');return;}
  const selected=state.login.selected,epoch=state.accountEpoch;
  state.reconnecting=true;renderGameLoginControls();
  notice('正在使用本机保存的账号授权登录游戏，无需重新打开 Google／Apple 授权窗口。');
  try {
    const started=await api('/api/auth/reconnect',{id:selected,account_epoch:epoch});
    if(typeof started.attempt!=='string'||!started.attempt)throw new Error('连接请求结果未确认，请查询当前状态，不要重复提交。');
    const deadline=Date.now()+600000;
    while(Date.now()<deadline){
      // Attempt status is browser-bound and contains no panel data. A
      // reconnect itself advances the epoch, so read this status separately
      // from the normal API guard that discards old gameplay responses.
      const response=await fetch('/api/auth/attempt/'+encodeURIComponent(started.attempt),{cache:'no-store',credentials:'same-origin',redirect:'error'});
      const result=await response.json();
      if(!response.ok||result.state==='failed')throw new Error((result.error||result.message||'游戏连接未完成，请查看账号管理中的诊断日志。')+(/^[a-f0-9]{24}$/.test(result.trace_id||'')?' 诊断编号：'+result.trace_id:''));
      if(state.login?.selected!==selected)throw new Error('所选账号已经改变，请查看当前账号的游戏连接状态。');
      if(result.state==='connected'){
        if(result.account?.id!==selected)throw new Error('连接结果与所选账号不一致，请刷新状态。');
        await poll();notice('已使用保存的账号授权登录游戏，未执行签到、领奖或日常。');return;
      }
      if(result.state!=='working'&&result.state!=='pending')throw new Error('游戏连接结果未确认，请查询当前状态，不要重复提交。');
      await new Promise(resolve=>setTimeout(resolve,1000));
    }
    throw new Error('等待游戏连接结果超时，请查询当前状态或查看授权诊断日志；不会自动重复登录。');
  }catch(error){await poll();notice((error.message||'暂时无法确认游戏连接结果，请查询当前状态。')+(error.traceId?' 诊断编号：'+error.traceId:''));}
  finally{state.reconnecting=false;renderGameLoginControls();}
}
function guarded(fn) {return async(...args)=>{try{await fn(...args);}catch(e){notice(e.message);}};}
function go(page) {
  state.page=page;
  const feature=state.meta?.features.find(f=>f.id===page&&page!=='relationships');
  document.querySelectorAll('.page').forEach(e=>e.classList.toggle('hidden',e.id!=='page-'+(feature?'assistant':page)));
  document.querySelectorAll('.nav').forEach(e=>e.classList.toggle('active',e.dataset.page===page));
  $('crumb').textContent=feature?.label||pageNames[page];
  document.body.classList.remove('nav-open');
  history.replaceState(null,'','#'+page);
  if(feature)renderFeature(true);
  if(feature||['relationships','overview','inventory'].includes(page))queueSync(feature?page:page==='relationships'?'relationships':'account');
  if(page==='names') searchNames();
}
function pretty(value) {return JSON.stringify(value,null,2);}
const resultJobs=new Set();
try{const pending=sessionStorage.getItem('bd2-content-update-job');if(/^[0-9a-f]{16}$/.test(pending||''))resultJobs.add(pending);}catch(_){}
const jobResultCache=new Map();
async function fullJob(job){
  if(job.result_available&&!jobResultCache.has(job.id)){
    const detail=await api('/api/jobs/'+encodeURIComponent(job.id));
    jobResultCache.set(job.id,detail.result||{});
  }
  return {...job,result:jobResultCache.get(job.id)||job.result||{}};
}
async function prepare(kind,name,parameters={}) {
  if(state.active||state.restartPending||state.submitting||state.submissionUnknown)return;
  state.submitting=true;
  notice('');
  try {
    const job=await api('/api/run',{kind,name,parameters});
    resultJobs.add(job.id);state.active=job.id;
    if(kind==='workflow'&&['content_update','content_activate','content_rollback'].includes(name)){
      try{sessionStorage.setItem('bd2-content-update-job',job.id);}catch(_){}
    }
    await poll();
  } catch(e){if(e.outcomeUnknown)state.submissionUnknown=true;notice(e.message);}
  finally {state.submitting=false;renderFeature(true);renderRelationships();renderRunning();}
}
function requestLog(job){
  const rows=job.requests||[];
  if(!rows.length)return empty(job.request_status||(job.state==='running'?'正在进行本地准备与校验；尚未发送业务请求':'本地校验未通过／未发送请求'));
  return node('div',{class:'table-scroll request-log'},table(['步骤','请求','状态','HTTP','业务码','耗时','序号'],rows.map(r=>[
    r.prefix||'—',r.path,r.status==='pending'?'发送中':r.decoded?'已解码':r.diagnosis||r.status,
    r.http_status??'—',r.error_type??'—',r.elapsed_ms!=null?r.elapsed_ms+' ms':'—',String(r.request_seq??'—')])));
}
function abandonRecoveryButton(job=null){
  const current=state.abandonment;
  if(!current||(job&&!current.jobs.includes(job.id)))return null;
  return button('放弃所有旧操作并解锁',guarded(async()=>{
    if(state.active||state.abandoningRecovery||state.abandonment?.token!==current.token)return;
    if(!window.confirm('放弃当前账号所有待核对或可续跑的旧操作？已生效的游戏结果和原记录会保留。后续操作会重新读取当前状态。'))return;
    state.abandoningRecovery=true;
    try{
      const result=await api('/api/recovery/abandon',{confirm:true,token:current.token});
      state.abandonment=null;
      const dialog=$('reward-dialog');
      if(dialog?.open)dialog.close();
      await poll();
      notice(result.message);
    }finally{state.abandoningRecovery=false;}
  }),{class:'button small danger',disabled:!!state.active||state.abandoningRecovery||state.restartPending,
      'data-abandon-recovery':true});
}
function showResult(job){
  const dialog=$('reward-dialog');if(!dialog)return;
  $('reward-title').textContent=job.state==='succeeded'?'操作完成':'操作未完成';
  $('reward-content').replaceChildren(node('p',{text:job.error||job.result?.validation||'已收到服务器响应'}));
  const abandon=job.error&&abandonRecoveryButton(job);
  if(abandon)$('reward-content').append(abandon);
  const rewards=job.rewards||[];
  if(rewards.length){
    const cards=rewards.map(r=>node('div',{class:'reward-item'},[
      gameIcon(r),node('div',{},[node('strong',{text:named(r)}),node('span',{text:'× '+r.count})])
    ]));
    $('reward-content').append(node('div',{class:'reward-grid'},cards));
  }
  else if(!job.name?.startsWith('content_'))$('reward-content').append(node('p',{class:'help',text:'本次响应没有可展示的新增物品。详细进度见操作记录。'}));
  const changes=job.result?.data?.resource_changes||job.result?.resource_changes||[];
  if(changes.length)$('reward-content').append(table(['实际资源变化','执行前','执行后','变化'],changes.map(r=>[r.name,r.before,r.after,r.delta])));
  $('reward-content').append(node('p',{class:'help',text:'证据目录：'+(job.evidence||'未发送请求')}),requestLog(job));
  dialog.showModal();
}
function table(headers,rows) {
  return node('table',{},[node('thead',{},node('tr',{},headers.map(h=>node('th',{text:h})))),node('tbody',{},rows.map(row=>node('tr',{},row.map(c=>node('td',{},c instanceof Node?c:String(c??'—'))))))]);
}
function labelCell(name,id,sub='',record=null) {const copy=node('div',{class:'entity-copy'},[node('strong',{text:name}),node('small',{text:(sub?sub+' · ':'')+'ID '+id})]);return record?node('div',{class:'entity-label'},[gameIcon(record),copy]):copy;}
function renderOverview() {
  const s=state.snapshot;
  const coverage=state.meta.catalog;
  const resolved=coverage.reduce((a,r)=>a+r.resolved,0);
  const metrics=[['已持有角色',s?s.characters.length:'—',s?'来自当前 CharInfo':'等待当前账号查询'],
    ['已持有服装',s?s.costumes.length:'—','持有记录与配置 ID 分开显示'],
    ['当前抓包接口',state.meta.captured_routes,'另有旧归档 '+state.meta.archived_routes+' 条／源码 '+state.meta.source_routes+' 条'],
    ['已解析名称',resolved.toLocaleString(),'客户端设计表 · '+coverage.length+' 种命名空间']];
  $('metrics').replaceChildren(...metrics.map(([label,n,note])=>node('div',{class:'metric'},[node('span',{text:label}),node('strong',{text:n}),node('small',{text:note})])));
  if(!s){
    if(state.jobs.length){$('snapshot-time').textContent='需要重新查询';$('balances').className='empty';$('balances').replaceChildren(empty('暂无有效快照，请重新查询当前状态。'));}
    return;
  }
  const sync=state.syncStatus?.[state.page==='relationships'?'relationships':'account'];
  $('snapshot-time').textContent=(sync?.state==='failed'?'后台同步失败 · 旧快照 · ':sync?.state==='running'?'后台同步中 · ':'缓存快照 · ')+new Date(s.queried_at).toLocaleTimeString('zh-CN')+' 查询';
  $('balances').className='balances-grid';
  $('balances').replaceChildren(...s.balances.map(b=>node('div',{class:'balance'},[gameIcon({kind:'currency',id:b.type,name:b.name}),node('div',{class:'balance-copy'},[node('span',{text:b.name}),node('strong',{text:Number(b.count).toLocaleString()})])])));
  if(!s.wallet_current)$('balances').append(node('p',{class:'help',text:'钱包为登录时快照，之后可能已有变化；操作复用当前登录态，实时数量以库存查询与奖励回执为准。'}));
  $('connection').textContent='已有当前快照';$('connection').className='badge green';
}
function useInventoryDialog(r){
  operationDialog('使用 · '+named(r),close=>{
    const options=r._use.choices||[], isBox=r._use.kind==='box';
    const max=Math.min(100,Number(r.item_count)), count=numberInput(1,1,max);
    const select=node('select',{'aria-label':'选择要兑换的服装'},[node('option',{value:'',text:'请选择服装'}),
      ...options.map(c=>node('option',{value:c.id,text:c.name}))]);
    const submit=button('确认使用',guarded(async()=>{
      const params={index:r.item_unique_id,type:r.type,id:r.item_id,count:isBox?count.value:1,choice:isBox?0:select.value};
      close();await flow('inventory_use',params);
    }),{'data-use-inventory':'preview',class:'button primary'});
    const draw=()=>{submit.disabled=busy()||(isBox?!count.checkValidity()||!Number.isInteger(Number(count.value)):!select.value);};
    count.oninput=draw;select.onchange=draw;draw();
    return node('div',{},[node('p',{text:'当前持有 '+r.item_count}),isBox?field('开箱数量',count):field('兑换服装',select),submit]);
  });
}
function renderInventory() {
  const rows=state.snapshot?.[state.inventory];
  if(!rows){$('inventory-table').replaceChildren(empty('尚无当前账号数据，请先查询当前状态。'));$('inventory-foot').textContent='';return;}
  const q=$('inventory-search').value.toLocaleLowerCase();
  const filtered=rows.filter(r=>(r._name?.display_name+' '+r.id+' '+r.item_id+' '+r.inven_index+' '+r.item_unique_id).toLocaleLowerCase().includes(q));
  const isItem=state.inventory==='items';
  $('inventory-table').replaceChildren(table(['名称','配置 ID','库存索引',isItem?'数量':'等级',isItem?'保护':'其他','操作'],filtered.slice(0,150).map(r=>[
    entityLabel(r,r.id??r.item_id??0,r._name?.kind_label),
    node('code',{text:String(r.id??r.item_id??0)}),node('code',{text:r.inven_index??r.item_unique_id??'—'}),
    isItem?(r.item_count??0):(r.level??0),isItem?(r.keep_flag?'已保护':'—'):(state.inventory==='costumes'?'突破 '+(r.burst_level??0):'经验 '+(r.exp??0)),
    isItem?node('div',{class:'actions'},[cmd(r.keep_flag?'取消保护':'保护道具','item_keep',{ids:[r.item_unique_id]}),
      ...(r._use&&!r.keep_flag?[button(r._use.kind==='box'?'打开箱子':'使用选择券',()=>useInventoryDialog(r),
        {disabled:busy(),'data-use-inventory':'open'})]:[])]):button('前往养成',()=>go('growth'))])));
  $('inventory-foot').textContent=`共 ${filtered.length} 条${filtered.length>150?'，当前显示前 150 条；输入名称缩小范围':''} · 库存索引原样保留，使用字符串避免精度丢失`;
}
function renderRelationships() {
  const s=state.snapshot;if(!s){$('friendship-cards').replaceChildren(empty('查询当前账号后显示可用对象。'));$('dating-cards').replaceChildren();$('story-cards').replaceChildren();$('partner-cards').replaceChildren();$('relationship-balances').replaceChildren();$('buy-open').disabled=true;return;}
  const relationshipBusy=busy();
  $('buy-open').disabled=s.dating_purchase_remaining<=0||relationshipBusy||!s.wallet_current;
  $('buy-open').title=s.wallet_current?'':'当前支付钱包未实时确认，禁止按旧快照购买。';
  $('buy-open').textContent='购买约会次数（今日余 '+s.dating_purchase_remaining+'）';
  $('relationship-balances').replaceChildren(...s.balances.filter(b=>[41,42,71,72].includes(b.type)).map(b=>node('span',{class:'pill'},[gameIcon({kind:'currency',id:b.type,name:b.name},'small'),b.name,node('strong',{text:b.count})])));
  $('friendship-cards').replaceChildren(...s.friendship.map(r=>node('article',{class:'card'},[
    node('div',{class:'card-head'},[gameIcon({kind:'costume',id:r.costume_id,name:r.name},'large'),node('div',{},[node('h3',{text:r.name}),node('small',{text:'好感服装 ID '+r.costume_id})])]),
    node('div',{class:'level'},[node('span',{text:'Lv. '+r.level+' / '+r.max_level}),node('span',{text:r.exp+' 经验'})]),
    node('progress',{value:r.level,max:r.max_level,'aria-label':'好感等级'}),
    node('div',{class:'reason',text:r.normal?'可以普通咨询':tr(r.normal_blocked)}),
    node('div',{class:'buttons'},[
      button('普通咨询',guarded(()=>prepare('action','counsel',{friendship_id:r.costume_id})),{disabled:!r.normal||relationshipBusy}),
      button('快速咨询',guarded(()=>prepare('action','counsel',{friendship_id:r.costume_id,quick:true})),{disabled:!r.quick||relationshipBusy,title:tr(r.quick_blocked)}),
      button('送礼',()=>openGift(r),{disabled:!s.gifts.length||r.level>=r.max_level||relationshipBusy})])
  ])));
  if(!s.friendship.length)$('friendship-cards').append(empty('当前未持有已开放好感度的服装。'));
  $('dating-cards').replaceChildren(...s.dating.map(r=>node('article',{class:'card'},[
    node('div',{class:'card-head'},[gameIcon({kind:'costume',id:r.costume_id,name:r.name},'large'),node('div',{},[node('h3',{text:r.name}),node('small',{text:'约会组 '+r.group_id+' · 服装 '+r.costume_id})])]),
    node('div',{class:'reason',text:tr(r.reason)}),
    button('继续约会 · 最多 1 章',guarded(()=>prepare('action','dating',{group_id:r.group_id,episodes:1})),{disabled:['done','blocked'].includes(r.next)||relationshipBusy}),
    node('small',{text:' 下一步：'+(state.meta.routes.find(x=>x.name===r.next)?.label||r.next)})
  ])));
  $('story-cards').replaceChildren(...s.special_stories_available.map(r=>node('article',{class:'card'},[
    node('h3',{text:r.name}),node('small',{text:'特殊剧情 '+r.group_id+' / '+r.episode_id}),node('div',{class:'buttons'},[
      button('完成并领取',guarded(()=>prepare('action','story',{group_id:r.group_id,episode_id:r.episode_id})),{disabled:relationshipBusy})])
  ])));
  if(!s.special_stories_available.length)$('story-cards').append(empty('没有已解锁且未领取的特殊剧情。'));
  $('partner-cards').replaceChildren(...s.partner_rewards.map(r=>node('article',{class:'card'},[
    node('h3',{text:r.label}),node('small',{text:r.name==='CharPartnerReward'?'伙伴阶段奖励':'伙伴故事奖励'}),
    node('div',{class:'buttons'},[button('领取并核对',guarded(()=>prepare('action','partner_claim',{route:r.name,...r.parameters})),{disabled:relationshipBusy})])
  ])));
  if(!s.partner_rewards.length)$('partner-cards').append(empty('当前没有符合条件的旧伙伴奖励。'));
}
function openGift(target) {
  state.giftTarget=target.costume_id;$('gift-title').textContent='送给 '+target.name;
  $('gift-item').replaceChildren(...state.snapshot.gifts.filter(r=>!r.protected&&r.count>0).map(r=>node('option',{value:r.inven_index,text:r.name+' × '+r.count+'（库存 '+r.inven_index+'）'})));
  $('gift-prepare').disabled=!$('gift-item').options.length;$('gift-count').value='1';$('gift-dialog').showModal();
}
function openBuy() {
  if(!state.snapshot){notice('先查询当前账号，再选择支付方式。');return;}
  $('buy-price').replaceChildren(...state.snapshot.purchase_options.map(r=>node('option',{value:r.index,text:r.name+' · '+r.count+' / 次（每日上限 '+r.daily_limit+'）'})));
  $('buy-count').value='1';$('buy-dialog').showModal();
}
function renderRoutes() {
  const q=$('route-search').value.toLowerCase(),module=$('route-module').value;
  const routes=state.meta.routes.filter(r=>(!module||r.module===module)&&(r.name+' '+r.label).toLowerCase().includes(q));
  $('route-list').replaceChildren(...routes.map(r=>node('button',{class:'route'+(state.route?.name===r.name?' selected':''),onclick:()=>selectRoute(r)},[
    node('strong',{text:r.label}),node('small',{text:r.path+' · '+(r.mode==='query'?'只读':r.mode==='managed'?'业务入口':'变更')})])));
  if(!routes.length)$('route-list').append(empty('没有匹配的接口。'));
}
const typeLabel = f=>f.message?'结构化对象'+(f.repeated?'列表':''):f.repeated?'可添加多项':f.type===8?'是／否':[3,4,6,16,18].includes(f.type)?'64 位整数（保留完整数字）':f.type===9?'文本':f.type===12?'Base64 字节':'数值';
function selectRoute(r) {
  state.route=r;renderRoutes();
  const form=node('form',{id:'route-form',onsubmit:guarded(async e=>{e.preventDefault();await prepare('route',r.name,readRouteFields(r));})});
  for(const f of r.fields) {
    const control=routeControl(f,'param-'+f.name,r.defaults[f.name]);
    form.append(node('div',{class:'form-label'},[node('label',{for:'param-'+f.name,text:f.label+(f.label!==f.name?' · '+f.name:'')}),control,node('small',{text:typeLabel(f)})]));
  }
  if(!r.fields.length)form.append(node('p',{class:'help',text:'无需业务参数。seq 由传输层分配。'}));
  form.append(button(r.mode!=='query'?'使用对应业务入口':'立即执行',()=>{},{class:'button primary',type:'submit',disabled:r.mode!=='query'||!!state.active||!state.login?.authenticated}));
  $('route-detail').replaceChildren(node('div',{class:'route-top'},[node('div',{},[node('h2',{text:r.label}),node('div',{class:'path',text:'PUT '+r.path})]),badge(r.mode==='query'?'只读查询':r.mode==='managed'?'业务入口':'状态变更',r.mode==='query'?'green':'amber')]),
    node('div',{class:'route-meta'},[badge(r.captured?'当前抓包':r.archived?'旧归档 · '+r.captured_versions.join(' / '):'源码逆向','purple'),badge(r.module_label)]),
    node('p',{text:r.note||(r.mode==='query'?'读取当前服务器数据，返回 ID 会按明确的消息类型补充名称。':'底层接口会改变账号状态。需要手动提供当前有效参数；响应成功不等于完整流程后查。')}),
    form,node('details',{},[node('summary',{text:'协议与字段来源'}),node('pre',{text:pretty({request:r.request,response:r.response,source_tokens:r.source_tokens,capture_pairs:r.capture_pairs,fields:r.fields,preconditions:r.preconditions})})]));
  const recent=state.jobs.find(j=>j.name===r.name&&j.state==='succeeded'&&(j.result?.response||j.result?.route));
  if(recent)guarded(async()=>renderRouteResult(await fullJob(recent)))();
}
function renderRouteResult(job) {
  if(state.route?.name!==job.name)return;
  document.getElementById('route-result')?.remove();
  const response=job.result.response;
  const output=node('section',{id:'route-result',class:'query-result'},[
    node('div',{class:'section-heading'},[node('h2',{text:'服务器返回'}),badge('业务成功','green')]),
    node('p',{text:job.result.validation})]);
  const list=Object.values(response).find(v=>Array.isArray(v)&&v.some(x=>x?._name));
  if(list){
    output.append(node('p',{class:'help',text:`共 ${list.length} 条，显示前 ${Math.min(25,list.length)} 条命名记录。`}),
      table(['名称','ID／库存索引','数量／等级'],list.slice(0,25).map(r=>[
        entityLabel(r,r.id??r.item_id??r.base_info?.id??0),
        node('code',{text:r.inven_index??r.item_unique_id??'—'}),r.item_count??r.level??r.base_info?.level??'—'])));
  }
  output.append(node('details',{},[node('summary',{text:'查看完整响应（保留原始 ID，附中文名称）'}),node('pre',{text:pretty(response)})]));
  $('route-detail').append(output);
}
function readRouteFields(r) {
  const params={};
  for(const f of r.fields){
    const control=$('param-'+f.name);
    if(control.readValue){const value=control.readValue();if(value!==undefined)params[f.name]=value;continue;}
    const raw=$('param-'+f.name).value.trim();if(raw==='')continue;
    if(f.repeated||f.message){try{params[f.name]=JSON.parse(raw);}catch{throw Error(f.label+' 不是有效 JSON');}}
    else if(f.type===8)params[f.name]=raw==='true';
    else if([3,4,6,16,18].includes(f.type)||[9,12].includes(f.type))params[f.name]=raw;
    else {if(!Number.isFinite(Number(raw)))throw Error(f.label+' 必须是数字');params[f.name]=Number(raw);}
  }
  return params;
}
let namesSequence=0;
async function searchNames() {
  if(!state.meta)return;
  const seq=++namesSequence;
  try {
    const p=new URLSearchParams({q:$('name-search').value,kind:$('name-kind').value,offset:state.namesOffset,limit:50});
    const r=await api('/api/names?'+p);if(seq!==namesSequence)return;
    state.namesTotal=r.total;
    $('names-table').replaceChildren(table(['实际名称','类型','配置 ID','来源'],r.items.map(x=>[
      node('div',{},[entityLabel(x,x.id),...(!x.resolved?[badge('没有名称文本','amber')]:[])]),x.kind_label,
      node('code',{text:x.id}),node('div',{},[node('code',{text:x.source_table}),node('small',{text:x.text_table+' #'+x.text_id+' · '+(x.language||'无文本')})])])));
    $('names-total').textContent=`共 ${r.total.toLocaleString()} 条 · ${r.total?state.namesOffset+1:0}–${Math.min(state.namesOffset+50,r.total)}`;
    $('names-prev').disabled=state.namesOffset===0;$('names-next').disabled=state.namesOffset+50>=r.total;
  }catch(e){notice(e.message);}
}
function renderHistory() {
  $('history-list').replaceChildren(...state.jobs.map(j=>{
    const result=jobResultCache.has(j.id)?{...jobResultCache.get(j.id)}:j.result?{...j.result}:{};
    if(result.snapshot)result.snapshot='当前快照已更新，见账号概览';
    const detailText=()=>pretty({...(j.state==='failed'?{error_type:j.error_type,reconciliation_required:j.reconciliation_required}:{}),evidence:j.evidence,...result});
    const output=node('pre',{text:detailText()});
    const detail=node('details',{},[node('summary',{text:'查看结果与证据目录'}),output]);
    let loading=false;
    detail.addEventListener('toggle',guarded(async()=>{
      if(!detail.open||loading||!j.result_available||jobResultCache.has(j.id))return;
      loading=true;output.textContent='正在读取本地完整结果…';
      try{const full=await fullJob(j);output.textContent=pretty({evidence:j.evidence,...full.result});}
      catch(e){output.textContent='读取失败：'+e.message;throw e;}
      finally{loading=false;}
    }));
    return node('article',{class:'panel log-row'},[
      node('div',{class:'log-head'},[node('div',{},[node('h3',{text:j.label}),node('small',{class:'muted',text:new Date(j.started_at).toLocaleString('zh-CN')})]),
        badge(j.result?.daily_summary?.status==='completed_with_skips'?'已结束 · 有步骤跳过':{running:'执行中',restarting:'正在重启并核对加载',succeeded:'成功',failed:'未完成',stopped:'已停止'}[j.state],j.state==='succeeded'?'green':j.state==='failed'?'amber':'purple')]),
      node('p',{text:j.result?.validation||''}),...(j.error?[node('div',{class:'error',text:tr(j.error)})]:[]),
      j.abandoned_at?badge('已放弃旧操作'):abandonRecoveryButton(j),
      ...(j.name==='exploration_quest'&&j.state==='failed'&&!j.resolved_by&&/^[0-9a-f]{16}$/.test(j.id)&&j.evidence?[node('div',{class:'actions'},[
        button('核对并继续本次探索',guarded(()=>prepare('action','exploration_quest_resume',{job_id:j.id})),
          {disabled:!!state.active||state.submitting||!state.login?.authenticated,'data-exploration-resume-job':j.id})
      ])]:[]),
      ...(j.steps?.length?[node('div',{class:'step-log'},j.steps.map(s=>node('div',{text:({completed:'✓ 已完成 ',skipped:'↷ 已跳过 ',blocked:'需补查 ',uncertain:'待核对 ',running:'执行中 '}[s.status]||'› ')+s.step+' · '+s.done+'/'+s.total})))]:[]),
      ...((j.result?.daily_summary||j.daily_summary)?[structured(j.result?.daily_summary||j.daily_summary)]:[]),
      node('details',{open:j.state==='failed'},[node('summary',{text:'详细请求日志'}),requestLog(j)]),
      detail]);
  }));
  if(!state.jobs.length)$('history-list').append(node('div',{class:'panel'},empty('本进程还没有在线任务。离线名称查询不记为游戏操作。')));
}
let lastFinished=null;
let lastPollAt=0;
let pollSequence=0, appliedPollSequence=0;
const syncInFlight=new Map();
async function queueSync(feature,force=false){
  if(!state.login?.authenticated||state.active||state.restartPending||syncInFlight.has(feature))return;
  const epoch=state.accountEpoch,requestId=Symbol(feature);
  syncInFlight.set(feature,requestId);
  try{const value=await api('/api/sync',{feature,force});if(epoch===state.accountEpoch&&value.state==='running')state.syncStatus={...state.syncStatus,[feature]:{state:'running'}};}
  catch(e){if(epoch===state.accountEpoch)state.syncStatus={...state.syncStatus,[feature]:{state:'failed',error:e.message}};}
  finally{if(syncInFlight.get(feature)===requestId)syncInFlight.delete(feature);}
}
async function poll() {
  lastPollAt=Date.now();
  const sequence=++pollSequence;
  try {
    const data=await api('/api/state');
    if(data.service_instance&&state.meta?.service_instance&&data.service_instance!==state.meta.service_instance){
      notice('服务已重启，正在加载新版页面…');location.reload();return false;
    }
    if(sequence<appliedPollSequence||Number(data.account_epoch||0)<Number(state.accountEpoch||0))return false;
    appliedPollSequence=sequence;
    if(state.accountEpoch!==undefined&&state.accountEpoch!==data.account_epoch){
      state.intent=null;state.giftTarget=null;
      state.submissionUnknown=false;
      syncInFlight.clear();jobResultCache.clear();resultJobs.clear();
      document.querySelectorAll('dialog[open]').forEach(dialog=>dialog.close());
      $('operation-content')?.replaceChildren();
      if(typeof resetAccountSelections==='function')resetAccountSelections();
      notice(state.reconnecting&&data.login?.selected===state.login?.selected?'游戏会话已更新，已清除旧会话的操作预览。':'账号已切换，已清除旧账号的操作预览。');
    }
    state.accountEpoch=data.account_epoch;
    state.snapshot=data.snapshot;state.jobs=data.jobs;state.active=data.active;state.panels=data.panels||{};state.settings=data.settings||{};state.reconciliation=data.reconciliation_required;state.arenaPending=!!data.arena_pending;state.missionsPending=!!data.missions_pending;state.login=data.login||{authenticated:false};state.contentAdapter=data.content_adapter||{};
    state.recovery=data.recovery;state.dailyRecovery=data.daily_recovery;state.abandonment=data.abandonment;
    state.syncStatus=data.synchronization||{};state.backgroundActive=data.background_active;
    state.authBusy=!!data.auth_busy;state.queuedQueries=!!data.queued_queries;
    state.restartPending=!!state.contentAdapter.deployment?.pending;
    $('taskbar').classList.toggle('hidden',!state.active&&!state.restartPending);
    const taskLabel=taskActivityLabel(state.jobs.find(j=>j.id===state.active)?.label)||'任务';
    $('taskbar').textContent=state.restartPending?'正在自动重启并核对新版加载，页面会自动重新连接。':state.active?'正在执行：'+taskLabel+'。请等待完成，避免在游戏或其他脚本中同时操作。':'';
    renderGameLoginControls();
    const finished=state.jobs.find(j=>!['running','restarting'].includes(j.state));
    if(finished&&finished.id!==lastFinished){
      const own=resultJobs.delete(finished.id);
      if(own){try{if(sessionStorage.getItem('bd2-content-update-job')===finished.id)sessionStorage.removeItem('bd2-content-update-job');}catch(_){}}
      if(own&&!['panel','status','gacha_history'].includes(finished.name))showResult(await fullJob(finished));
      lastFinished=finished.id;
      if(own&&finished.state==='failed')notice(tr(finished.error)+(finished.reconciliation_required?' 请使用对应操作的核对入口，变更已暂停。':''));
      else if(own){notice('');if(finished.result?.response||finished.result?.route)renderRouteResult(await fullJob(finished));}
      if(own&&finished.name!=='gacha_history'&&(['overview','inventory'].includes(state.page)||state.meta.features.some(f=>f.id===state.page)))queueSync(['overview','inventory'].includes(state.page)?'account':state.page,true);
    }
    renderOverview();renderInventory();renderRelationships();renderHistory();
    renderFeature();renderRunning();
    const feature=state.meta?.features.find(f=>f.id===state.page);
    const syncKey=feature?state.page:['overview','inventory'].includes(state.page)?'account':null;
    if(syncKey&&Date.now()/1000-(state.syncStatus[syncKey]?.completed_at||0)>30&&!document.hidden)queueSync(syncKey);
    renderGameLoginControls();
    return true;
  }catch(e){notice(state.restartPending?'正在自动重启并加载新版数据，页面会自动重新连接…':e.message);return false;}
}
function debounce(fn,delay=220){let t;return()=>{clearTimeout(t);t=setTimeout(fn,delay);};}
async function ensureIconUI(){
  // Existing Flask processes may retain an older Jinja template. Load optional
  // new static UI assets without restarting or clearing a pending battle state.
  if(!document.querySelector('link[href="/static/game-icons.css"]'))document.head.append(node('link',{rel:'stylesheet',href:'/static/game-icons.css'}));
  if(typeof loadGameIcons!=='function')await new Promise((resolve,reject)=>{
    const script=node('script',{src:'/static/game-icons.js',onload:resolve,onerror:()=>reject(Error('图标组件加载失败，请刷新页面或检查本机静态文件。'))});
    document.head.append(script);
  });
}
async function init() {
  await ensureIconUI();
  document.querySelectorAll('[data-page]').forEach(e=>e.addEventListener('click',()=>go(e.dataset.page)));
  document.querySelectorAll('[data-go]').forEach(e=>e.addEventListener('click',()=>go(e.dataset.go)));
  document.querySelectorAll('[data-action]').forEach(e=>e.addEventListener('click',guarded(()=>prepare('action',e.dataset.action))));
  $('refresh').addEventListener('click',guarded(()=>prepare('action','status')));
  $('login').textContent='账号／登录';
  $('login').addEventListener('click',loginGame);
  
  $('buy-open').addEventListener('click',openBuy);
  $('buy-prepare').addEventListener('click',guarded(async()=>{$('buy-dialog').close();await prepare('action','buy',{count:$('buy-count').value,price_index:$('buy-price').value});}));
  $('gift-prepare').addEventListener('click',guarded(async()=>{$('gift-dialog').close();await prepare('action','gift',{friendship_id:state.giftTarget,inventory_index:$('gift-item').value,count:$('gift-count').value});}));
  $('inventory-search').addEventListener('input',renderInventory);
  document.querySelectorAll('#inventory-tabs button').forEach(b=>b.addEventListener('click',()=>{state.inventory=b.dataset.kind;document.querySelectorAll('#inventory-tabs button').forEach(x=>x.classList.toggle('selected',x===b));renderInventory();}));
  $('route-search').addEventListener('input',renderRoutes);$('route-module').addEventListener('change',renderRoutes);
  $('name-search').addEventListener('input',debounce(()=>{state.namesOffset=0;searchNames();}));$('name-kind').addEventListener('change',()=>{state.namesOffset=0;searchNames();});
  $('names-prev').addEventListener('click',()=>{state.namesOffset=Math.max(0,state.namesOffset-50);searchNames();});$('names-next').addEventListener('click',()=>{state.namesOffset+=50;searchNames();});
  [state.meta]=await Promise.all([api('/api/meta'),loadGameIcons()]);
  setupFeatures();
  $('coverage-label').textContent=state.meta.captured_routes+' 条当前抓包 + '+state.meta.archived_routes+' 条旧归档 + '+state.meta.source_routes+' 条源码逆向接口';
  const modules=[...new Map(state.meta.routes.map(r=>[r.module,r.module_label])).entries()];
  $('route-module').append(...modules.map(([id,label])=>node('option',{value:id,text:label})));
  $('name-kind').append(...state.meta.catalog.map(k=>node('option',{value:k.kind,text:k.label+'（'+k.total+'）'})));
  $('catalog-coverage').append(table(['类型','记录','名称已解析','未提供名称'],state.meta.catalog.map(k=>[k.label,k.total,k.resolved,k.unresolved])));
  renderRoutes();selectRoute(state.meta.routes.find(r=>r.name==='CharInfo'));
  await poll();go(location.hash.slice(1) in pageNames||state.meta.features.some(f=>f.id===location.hash.slice(1))?location.hash.slice(1):'overview');
  setInterval(()=>{if(!document.hidden&&(state.active||state.restartPending||state.backgroundActive||Object.values(state.syncStatus||{}).some(s=>s.state==='running')||Date.now()-lastPollAt>=30000))poll();},1800);
  window.addEventListener('focus',()=>{if(Date.now()-lastPollAt>3000)poll();});
}
init().catch(e=>notice(e.message));
