'use strict';
// Original UI implementation. Navigation, per-feature settings, and task feedback
// were informed by mementomori-helper; no source code or assets are copied.
const iconPaths={
  bot:'M8 3h8v3H8z M5 8h14v12H5z M9 12v2 M15 12v2 M9 17h6 M2 12h3 M19 12h3',
  sparkles:'m12 2 3 7 7 3-7 3-3 7-3-7-7-3 7-3z M20 2v4 M18 4h4',
  users:'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M17 4a4 4 0 0 1 0 7 M22 21v-2a4 4 0 0 0-3-4',
  shield:'M12 2 3 6v6c0 5 9 10 9 10s9-5 9-10V6z M8 12l3 3 5-6',
  compass:'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20 M16 8l-3 5-5 3 3-5z',
  mountain:'m2 21 8-17 5 10 3-5 5 12z M7 10l3 2 2-2',
  gift:'M3 9h18v4H3z M5 13v8h14v-8 M12 9v12 M12 9S3 8 5 4s7 5 7 5 9-1 7-5-7 5-7 5',
  swords:'m3 3 3 1 12 12-2 2L4 6z M15 15l6 6 M15 20l5-5 M21 3l-3 1-5 5 M3 21l6-6 M4 15l5 5',
  heart:'M20 5a5 5 0 0 0-8 1 5 5 0 0 0-8-1C-1 10 7 18 12 21c5-3 13-11 8-16z',
  flag:'M5 22V3c5-4 9 4 15 0v12c-6 4-10-4-15 0',
  leaf:'M21 3C6 1 0 12 7 18c6 6 16-2 14-15z M4 22 16 9',
  settings:'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 2v3 M12 19v3 M2 12h3 M19 12h3 M5 5l2 2 M17 17l2 2 M5 19l2-2 M17 7l2-2'
};
function icon(name){const e=document.createElementNS('http://www.w3.org/2000/svg','svg');e.setAttribute('viewBox','0 0 24 24');e.setAttribute('fill','none');e.setAttribute('stroke','currentColor');e.setAttribute('stroke-width','1.6');e.setAttribute('stroke-linecap','round');e.setAttribute('stroke-linejoin','round');e.setAttribute('aria-hidden','true');const p=document.createElementNS(e.namespaceURI,'path');p.setAttribute('d',iconPaths[name]||iconPaths.sparkles);e.append(p);return e;}
let featureStamp='';
const equipmentSelection=new Set();
const arenaSelection={tickets:1,persistent_tickets:0};
const busy=()=>!!state.active||state.restartPending||state.submitting||state.submissionUnknown||state.reconciliation||!state.login?.authenticated||state.syncStatus?.[state.page]?.state==='failed';
const flow=(name,p={})=>prepare('workflow',name,p);
const cmd=(label,name,params={},attrs={})=>button(label,guarded(()=>flow(name,params)),{disabled:busy(),...attrs});
function section(title,children){return node('article',{class:'panel feature-panel'},[node('div',{class:'panel-heading'},node('h2',{text:title})),node('div',{class:'panel-body'},children)]);}
function field(label,control){
  if(control.iconRows?.some(r=>gameIconKeys(control.iconValue(r)).length)){
    const preview=node('span');
    const update=()=>{const row=control.iconRows.find(r=>String(control.iconValueId(r))===control.value);preview.replaceChildren(gameIcon(row?control.iconValue(row):{}));};
    control.addEventListener('change',update);update();
    return node('label',{class:'form-label'},[label,node('div',{class:'icon-select'},[preview,control])]);
  }
  return node('label',{class:'form-label'},[label,control]);
}
function numberInput(value=1,min=1,max=100){return node('input',{type:'number',value,min,max,required:true});}
function selectOptions(rows,labelFn,valueFn,iconFn=r=>r){const e=node('select',{},rows.map(r=>node('option',{value:String(valueFn(r)),text:labelFn(r)})));e.iconRows=rows;e.iconValue=iconFn;e.iconValueId=valueFn;return e;}
function named(r){return r._name?.display_name||r.name||'名称未解析';}
function response(d,name,fieldName){return d?.responses?.[name]?.[fieldName]||[];}
function previewNames(v){
  const labels={products:'固定兑换清单',reserves:'货币预留',expected:'状态快照',quest_id:'探索根任务 ID',pack_id:'卡带 ID',map_id:'地图 ID',object_id:'固定调查点 ID',catalyst_budget:'本次催化剂预算',reserve_catalyst:'催化剂保留量',candidate_expected:'候选快照',main_locks:'主属性锁定',sub_locks:'副属性锁定',gold_budget:'金币预算',material_budget:'材料预算',targets:'目标词条',is_confirm:'采用新属性',group_id:'组 ID',id:'关卡／配置 ID',count:'次数',steps:'日常步骤',mode:'抽卡方式',character:'角色库存索引',equipment:'装备库存索引',costume:'服装库存索引',materials:'所选材料及数量',ids:'所选项目',tickets:'竞技场券倍率',persistent_tickets:'持久竞技场券预算',rice_mode:'米饭消耗方式',rice_budget:'免费米饭预算',hunt_group_id:'米饭副本组',hunt_id:'米饭副本',torch_mode:'火把消耗方式',torch_budget:'免费火把预算',torch_auto:'按最少属性石自动选本',torch_group_id:'火把副本组',torch_hunt_id:'火把副本',arena_mode:'竞技场消耗方式',arena_ticket_budget:'免费竞技场券预算',arena_tickets:'日常竞技场倍率',dating_buy_deco:'装饰币购买约会次数',target_score:'目标分数',target_level:'强化目标等级',attempts:'最多精炼次数',locked:'锁定',feature:'功能页',pass_id:'通行证 ID',event_id:'活动 ID'};
  return Object.fromEntries(Object.entries(v).map(([k,x])=>[labels[k]||k,k==='steps'?x.map(s=>state.meta.operations[s]||state.meta.daily_steps?.find(r=>r.id===s)?.label||s):k.endsWith('_mode')?({all:'全部免费资源',budget:'指定免费资源预算'}[x]||x):x]));
}
function setupFeatures(){
  $('feature-nav').replaceChildren(...state.meta.features.map(f=>node('button',{class:'nav','data-page':f.id,onclick:()=>go(f.id)},[icon(f.icon),f.label])));
  $('feature-grid').replaceChildren(...state.meta.features.map(f=>node('button',{class:'feature-tile',onclick:()=>go(f.id)},[node('span',{class:'tile-icon'},icon(f.icon)),node('div',{},[node('strong',{text:f.label}),node('small',{text:f.description})]),node('span',{text:'↗'})])));
  $('feature-refresh').onclick=guarded(()=>queueSync(state.page,true));
  $('nav-toggle').onclick=()=>document.body.classList.toggle('nav-open');
}
function renderRunning(){
  const j=state.jobs.find(j=>j.id===state.active),box=$('running-detail');
  box.classList.toggle('hidden',!j&&!state.reconciliation&&!state.submissionUnknown);
  if(!j&&state.submissionUnknown){box.replaceChildren(node('strong',{text:'提交响应未确认。当前禁止再次提交，请先核对本地任务；不会自动重发。'}),button('核对本地任务状态',guarded(async()=>{if(await poll()){state.submissionUnknown=false;renderFeature(true);renderRelationships();renderRunning();notice('已读取当前任务状态；请查看操作记录确认原提交结果。未重发任何操作。');}})));return;}
  if(!j&&state.reconciliation){const r=state.recovery,abandon=abandonRecoveryButton();box.replaceChildren(node('strong',{text:'有变更结果需要核对，后续变更已暂停。'}),button('查看操作记录',()=>go('history')),...(r?.action?[button(r.label,guarded(()=>prepare('action',r.action)),{disabled:!!state.active||!state.login?.authenticated})]:[node('span',{text:r?.label||'请查看本次操作证据；暂不能自动核对。'})]),...(r?.can_resume?[button(r.resume_label||'继续当前对局',guarded(()=>prepare('action',r.resume_action||'arena_resume')),{disabled:!state.login?.authenticated})]:[]),...(['permanent','exploration_battle'].includes(r?.operation)&&r.can_cancel===true?[button(r.cancel_label||'放弃原场（不结算胜利）',guarded(()=>prepare('action',r.cancel_action||'permanent_cancel')),{disabled:!!state.active||state.submitting||!state.login?.authenticated,'data-permanent-cancel':'true'}),node('span',{class:'help',text:r.cancel_reason||'仅放弃当前原场，不结算胜利；保留原记录。'})]:[]),...(abandon?[abandon]:[]));return;}
  if(!j)return;
  const p=j.progress;
  const activity=taskActivityLabel(p?.step)||taskActivityLabel(j.phase)||taskActivityLabel(j.label)||'正在处理任务';
  const progress=node('progress',{'aria-label':'任务进度',...(p?{value:p.done,max:Math.max(1,p.total)}:{})});
  const stop=button(j.stop_requested?'已请求停止':'完成当前步骤后停止',guarded(async()=>{const r=await api('/api/stop',{});notice(r.message);}),{disabled:!!j.stop_requested});
  const summary=node('div',{class:'running-summary'},[node('span',{class:'running-activity',text:activity}),stop]);
  box.replaceChildren(node('div',{class:'running-progress'},[summary,progress]));
}
function renderFeature(force=false){
  const f=state.meta?.features.find(f=>f.id===state.page&&f.id!=='relationships');if(!f)return;
  const d=state.panels[f.id];
  const sync=state.syncStatus?.[f.id];
  const stamp=JSON.stringify([f.id,d?.queried_at,d?.stale,state.active,state.reconciliation,state.login,f.id==='equipment'?null:state.settings,state.dailyRecovery,sync,f.id==='system'?state.contentAdapter:null]);
  if(!force&&featureStamp===stamp)return;featureStamp=stamp;
  $('feature-title').textContent=f.label;$('feature-description').textContent=f.description;
  $('feature-refresh').disabled=!!state.active||!state.login?.authenticated||!f.query;
  $('feature-freshness').replaceChildren(badge(sync?.state==='running'?'后台同步中':sync?.state==='failed'?'同步失败 · 当前数量未确认':d?(d.stale?'旧快照 · 后台按需更新':'缓存快照 · 按需同步'):'等待后台查询',sync?.state==='failed'||d?.stale?'amber':d?'green':''),node('span',{text:sync?.error||(d?'读取于 '+new Date(d.queried_at).toLocaleString('zh-CN'):'登录后自动查询本页所需状态。')}));
  const body=$('feature-body');body.replaceChildren();
  if(f.id==='routine')body.append(routinePage(d));
  else if(f.id==='system')body.append(systemPage(d));
  else if(!d)body.append(node('div',{class:'panel welcome'},[node('span',{class:'tile-icon'},icon(f.icon)),node('h2',{text:'读取'+f.label+'的当前状态'}),node('p',{text:!state.login?.authenticated?'请先点击右上角登录。':sync?.state==='failed'?'后台同步失败，当前状态尚未确认；请查看调试证据后重试查询。':'正在按需后台同步；已有缓存会优先展示。'}),button('同步本页',guarded(()=>queueSync(f.id,true)),{disabled:!state.login?.authenticated,class:'button primary'})]));
  else if(f.id==='gacha')body.append(gachaPage(d));
  else if(f.id==='growth')body.append(growthPage(d));
  else if(f.id==='equipment')body.append(equipmentPage(d));
  else if(f.id==='shops')body.append(shopsPage(d));
  else if(f.id==='dispatch')body.append(dispatchPage(d));
  else if(f.id==='adventure')body.append(adventurePage(d));
  else if(f.id==='rewards')body.append(rewardsPage(d));
  else if(f.id==='activities')body.append(activitiesPage(d));
  else if(f.id==='arena')body.append(arenaPage(d));
  else if(f.id==='permanent')body.append(permanentCombatPage(d));
  else if(f.id==='life')body.append(lifePage(d));
  else body.append(genericPanel(d));
  if(sync?.evidence)body.append(node('details',{class:'query-block'},[node('summary',{text:'后台同步调试记录（不属于用户操作或奖励）'}),node('p',{text:sync.evidence}),requestLog({state:sync.state,requests:sync.requests||[],request_status:sync.request_count===0?'本次使用缓存／未发送游戏请求':sync.error})]));
  $('feature-routes').replaceChildren(...f.routes.map(n=>{const r=state.meta.routes.find(r=>r.name===n);return button(r.label+' · '+n,()=>{go('interfaces');$('route-module').value=r.module;$('route-search').value='';selectRoute(r);},{title:r.mode==='query'?'只读查询':r.mode==='managed'?'业务入口':'状态变更'});}));
  const recent=state.jobs.find(j=>j.state==='succeeded'&&j.result?.data&&j.name!=='panel');
  if(recent&&operationFeature(recent.name)===f.id){const result=section('最近执行结果',rewardView(recent.result.data));body.append(result);}
}
function operationFeature(name){
  if(name==='monster_equipment'||name==='target_crafting')return 'equipment';
  if(name==='char_heal')return 'growth';
  if(/^(colosseum_|castle_|tower_battle$|roguelike_|totalwar_team$|totalwar_equipment$|totalwar_battle$)/.test(name))return 'permanent';
  if(name.startsWith('fishing_')||['life_world_choose','pack_jam_claim'].includes(name))return 'life';
  return {pack_story_clear:'adventure',pack_story_quick:'adventure',event_board_play:'activities',costume_all_rounder:'growth',
    exploration_quest:'routine',field_talent:'life',field_research:'life',field_research_talent:'life',field_reward:'life',crafting_plan:'equipment',dispatch_manage:'dispatch',arcade_play:'routine',daily_arcade:'routine',growth_plan:'growth',inventory_loadout:'equipment',version_check:'system',equip_main_option:'equipment',equipment_economy:'equipment',shop_buy:'shops',equip_refine:'equipment',equip_refine_auto:'equipment',equip_refine_confirm:'equipment',pull:'gacha',free_all:'gacha',gacha_history:'gacha',grow:'growth',nodes:'growth',craft:'equipment',equip_lock:'equipment',smelt:'equipment',dismantle:'equipment',upgrade_break:'equipment',equipment_salvage:'equipment',equip_upgrade:'equipment',equip_use:'equipment',dispatch_claim:'dispatch',dispatch_start:'dispatch',hunt:'adventure',arena:'arena',arena_batch:'arena',arena_resume:'arena',routine:'routine',mail:'routine',cafeteria:'routine',statue:'routine',tower:'routine',event_story:'activities',event_shop_buy:'activities',event_mini:'activities',event_battle:'activities',event_sweep:'activities',monster_hunt:'activities',combat_resume:'activities',daily:'rewards',weekly:'rewards',events:'rewards',passes:'rewards',pass:'rewards',event:'rewards',attendance:'rewards',totalwar:'guild'}[name];
}
const missionStatus={claimed:'已领取',claimable:'可领取',pending:'未达标',locked:'未开放'};
const missionSupport={automatic:'日常已支持',partial:'部分支持',targeted:'需要选择目标',manual:'需游戏内完成',unknown:'条件未适配'};
function explorationQuestPanel(d){
  const exploration=d?.exploration,rows=exploration?.quests||[];
  const fresh=()=>!!d?.queried_at&&!d.stale&&!['running','failed'].includes(state.syncStatus?.routine?.state)&&(!state.panels.routine||state.panels.routine===d);
  const select=node('select',{'data-exploration':'quest','aria-label':'选择一条探索根任务'},[
    node('option',{value:'',text:'请选择本次要执行的一条探索任务'}),
    ...rows.map(r=>node('option',{value:String(r.quest_id),disabled:!r.available,
      text:(r.accepted?'进行中 · ':'可接取 · ')+r.name+' · '+r.pack_name+' · '+r.stage_count+'阶段'+(r.battle_count?' · 含'+r.battle_count+'战斗':'')+(!r.available?' · '+r.reason:'')}))]);
  const info=node('p',{class:'help','data-exploration':'selection'});
  const execute=button('执行所选一条探索链',guarded(async()=>{
    const row=rows.find(r=>String(r.quest_id)===select.value);
    if(!fresh()||!row?.available||busy()){notice('请先同步当前公告板并明确选择一条可用探索。');return;}
    await prepare('workflow','exploration_quest',{quest_id:row.quest_id,pack_id:row.pack_id,expected:row.expected});
  }),{'data-exploration':'execute',disabled:true});
  function draw(){
    const row=rows.find(r=>String(r.quest_id)===select.value);
    execute.disabled=busy()||!fresh()||!row?.available;
    info.textContent=!fresh()?'当前公告板需要重新同步，执行入口暂不可用。':row?
      row.reason+(row.accepted?' 当前阶段 #'+row.current_quest_id+'，将接续该链。':' 将接取根任务 #'+row.quest_id+'。'):
      '不会自动选择或连续清空公告板；选中后仅打开这一条任务链的操作预览。';
  }
  select.addEventListener('change',draw);draw();
  return section('手动探索：选择一条任务链',[
    node('p',{class:'help',text:exploration?.note||'按当前真实公告板选择一条探索，日周常已达标也可以执行。'}),
    button('同步当前探索公告板',guarded(()=>queueSync('routine',true)),{disabled:!!state.active||!state.login?.authenticated,'data-exploration':'refresh'}),
    ...(rows.length?[field('探索任务',select),info,execute]:[empty('当前公告板没有可展示的探索任务；同步后按服务器最新状态显示。')])
  ]);
}
function routineAuditPanel(d){
  const c=d?.checklist,a=c?.audit;
  if(!a)return section('日常／周常补漏',empty('同步本页后显示服务器当前任务、阶段奖励与玩法覆盖情况；部分项目需手动完成。'));
  const onlyOpen=node('input',{type:'checkbox',checked:true,'data-audit':'only-open'}),body=node('div',{'data-audit':'tasks'});
  const rows=c.items||[];
  function draw(){
    const shown=rows.filter(r=>!onlyOpen.checked||r.status!=='claimed');
    body.replaceChildren(shown.length?searchableTable(['任务','周期','进度／剩余','状态','完成方式','入口'],shown.map(r=>[
      labelCell(r.name,r.id),r.category,r.value+' / '+(r.target??'?')+(r.remaining!=null?' · 还差 '+r.remaining:''),
      badge(missionStatus[r.status]||r.status,r.status==='claimed'?'green':r.status==='claimable'?'purple':''),
      node('span',{},[badge(missionSupport[r.support]||'条件未适配'),node('small',{class:'help',text:r.guidance||r.automation})]),
      r.feature?button('查看功能',()=>go(r.feature),{'data-audit-feature':r.feature}):'游戏内确认'
    ])):empty('当前显示范围内没有未领取任务。请继续检查下方玩法覆盖提醒。'));
  }
  onlyOpen.addEventListener('change',draw);draw();
  const periods=(a.periods||[]).map(p=>node('article',{class:'card'},[
    node('h3',{text:p.name+'任务'}),node('p',{text:'已领取 '+p.claimed+' / '+p.total+' · 可领取 '+p.claimable+' · 未达标 '+p.pending+' · 需手动或选目标 '+p.needs_manual}),
    node('p',{class:'help',text:'服务器下次重置：'+(Number(p.reset)>0?new Date(Number(p.reset)).toLocaleString('zh-CN'):'尚未确认')}),
    ...(p.sections||[]).map(s=>node('p',{text:'阶段 '+s.target+' 项 · '+Math.min(s.value,s.target)+' / '+s.target+' · '+(missionStatus[s.status]||s.status)+' · '+s.reward.name+' × '+s.reward.count})),
    cmd('领取'+p.name+'任务及阶段奖励',p.id)
  ]));
  return section('日常／周常补漏',[
    node('p',{class:'help',text:a.note}),node('div',{class:'cards','data-audit':'periods'},periods),
    node('label',{class:'daily-option'},[onlyOpen,'只看未领取（含未达标）']),body,
    ...(d?.arcade?[section('街机：真实游玩',[
      node('p',{class:'help',text:d.arcade.note}),
      ...(d.arcade.games||[]).map(r=>node('div',{class:'panel'},[
        node('h3',{text:r.name}),node('p',{text:r.reason}),
        cmd('完成一局普通第一关','arcade_play',{uid:r.uid},{disabled:busy()||!r.available,'data-arcade-play':r.uid})
      ])),...(!(d.arcade.games||[]).length?[empty('当前菜单没有可用的温泉连连看日程。')]:[])
    ])]:[]),
    ...(d?.routine_tasks?[node('details',{'data-audit':'task-actions',open:true},[
      node('summary',{text:'补漏任务执行入口'}),
      table(['项目','当前进度','说明','操作'],(d.routine_tasks.tasks||[]).map(r=>[
        r.label,r.value+' / '+r.target+(r.remaining?' · 还差 '+r.remaining:''),
        r.reason,cmd(r.id==='daily_room_like'?'选择执行增加人气':r.id==='daily_explore'?'执行每周探索':'检查并补齐',r.id,{},{'data-routine-action':r.id})])),
      ...(d.routine_tasks.manual_conditions||[]).map(r=>node('p',{class:'help',text:r.label+'：'+r.reason}))
    ])]:[]),
    ...(d?.exploration?[explorationQuestPanel(d)]:[]),
    node('details',{'data-audit':'coverage'},[node('summary',{text:'周期玩法覆盖与待手动项目'}),searchableTable(['玩法','覆盖','说明'],(a.coverage||[]).map(r=>[button(r.name,()=>go(r.feature)),missionSupport[r.support],r.detail]))]),
    node('details',{'data-audit':'terms'},[node('summary',{text:'游戏术语对照与攻略依据'}),searchableTable(['俗称／旧称','客户端正式名称','区别'],(a.terms||[]).map(r=>[r.spoken,r.official,r.note])),
      node('p',{class:'help',text:'攻略用于提供设置建议；具体次数、资格、重置时间与奖励按当前设计表和服务器状态。'}),
      ...(a.sources||[]).map(r=>node('p',{},[node('a',{href:r.url,target:'_blank',rel:'noopener noreferrer',text:'GameKee · '+r.title}),' · 更新 '+r.updated]))])
  ]);
}
function routinePage(d){
  const defaults={steps:[],hunt_group_id:2,hunt_id:1,rice_mode:'all',rice_budget:40,torch_mode:'all',torch_budget:0,torch_auto:true,torch_group_id:2,torch_hunt_id:0,arena_mode:'all',arena_ticket_budget:0,arena_tickets:1,dating_buy_deco:false,...state.meta.daily_defaults};
  const config={...defaults,...state.settings.daily};
  const rewardIds=new Set(['mail','dispatch_claim','cafeteria','fishing_claim','statue','tower','attendance','totalwar','relationship_claim','daily','weekly','events','daily_event_rewards','passes']);
  const hints={fishing_claim:'最后领取捕鱼装置累计收益；默认保留鱼，可在下方开启本次渔笼自动出售',daily_hunt:'默认耗尽免费米饭，金币本为默认目标；可在下方改设置',daily_torch:'默认耗尽免费火把，自动选择属性石库存最少的属性副本',arena:'默认耗尽免费竞技场券，倍率在下方设置；不使用持久券',daily_dating:'使用全部免费与累积约会次数；遇到阻塞剧情的聊天礼物会立即领取并继续',daily_friendship:'使用全部免费与累积好感次数，自动选择当前可咨询的持有对象',free_all:'仅基础免费次数，不用券或钻石',cafeteria:'领取累计收益、熟客互动和已达标熟客笔记；收益不足累计时间也会检查熟客奖励',statue:'最后查询并领取当前可领的女神像许愿奖励',tower:'最后查询并领取当前可领的傲慢之塔每日奖励',
    daily_smelt:'优先选费用最低、已强化至满级的闲置普通装备，按当次费用精炼一次。无合适装备或材料不足时跳过。',
    daily_dismantle:'只分解一件未强化的闲置 N／R 装备。专武、穿戴中、锁定、保护及有标记的装备均保留。'};
  hints.daily_event_battle='普通未通关 → 困难未通关；全部通关后扫荡已完成挑战条件的最高关，共用每日免费次数';
  hints.daily_event_mini='领取前使用本步骤开始时已有的免费次数和活动道具；自动揭图、换板和结算，末尾新领道具留待下次';
  hints.daily_event_rewards='小游戏执行后再次领取新达标的活动任务奖励，再领取每日／每周／通行证';
  hints.daily_room_visit='只补当前未达标的拜访任务；从服务器推荐选择他人小屋，加载成功后核对任务进度';
  hints.daily_room_like='显式启用后按任务需要为推荐小屋增加人气；本月已点过的目标跳过，不消费货币';
  hints.daily_arcade_menu='真实读取街机菜单并上报浏览事件；不冒充完成一局街机';
  hints.daily_arcade='按未完成任务需要，真实完成一局温泉连连看普通第一关；保留原开始和结束回执并核对任务进度';
  hints.daily_explore='按当前公告板真实接取并推进对话、采集、搬物、调查与遭遇战，完成后结算；缺失场景设计时显示具体原因';
  const selected=new Set(config.steps||[]),stepInputs=new Map();
  const checks=(state.meta.daily_steps||[]).map(r=>{
    const input=node('input',{type:'checkbox',value:r.id,checked:selected.has(r.id),'data-daily-step':r.id});stepInputs.set(r.id,input);
    return {id:r.id,phase:r.phase||(rewardIds.has(r.id)?'claim':'activity'),element:node('label',{class:'task-choice'},[input,node('span',{},[node('strong',{text:r.label}),node('small',{text:hints[r.id]||(rewardIds.has(r.id)?'执行任务结束后，再查询当前资格并领取':'执行时读取当前资格')})])])};
  });
  const enabled=id=>stepInputs.get(id)?.checked===true;
  const tagged=(control,name)=>{control.setAttribute('data-daily',name);return control;};
  const mode=(initial,name)=>{const select=tagged(selectOptions([{id:'all',name:'使用全部免费数量'},{id:'budget',name:'按免费资源预算使用'}],r=>r.name,r=>r.id),name);select.value=initial==='budget'?'budget':'all';return select;};
  const hunts=d?.hunts||state.panels.adventure?.hunts||[];
  function huntOptions(kind,group,id,fallback){
    const available=hunts.filter(h=>Number(h.cost_type)===kind);
    const saved=group+':'+id;
    const rows=available.slice();
    if(id>0&&!rows.some(h=>h.group_id+':'+h.id===saved))rows.push({group_id:group,id,name:fallback});
    if(!rows.length)rows.push({group_id:group,id:id||0,name:kind===21?'金币 · 普通':'请先同步火把副本'});
    const select=selectOptions(rows,h=>h.name+(h.bonus_rate?' · 今日 +'+h.bonus_rate+'%':'')+(h.unlocked===false?' · 未解锁':''),h=>h.group_id+':'+h.id);
    select.value=rows.some(h=>h.group_id+':'+h.id===saved)?saved:(rows.find(h=>h.unlocked!==false)||rows[0]).group_id+':'+(rows.find(h=>h.unlocked!==false)||rows[0]).id;
    return select;
  }
  const riceMode=mode(config.rice_mode,'rice-mode'),rice=tagged(numberInput(config.rice_budget,0,100000),'rice-budget');
  const hunt=tagged(huntOptions(21,config.hunt_group_id,config.hunt_id,'已保存的米饭副本（执行时核验）'),'rice-hunt');
  const riceShortcuts=node('div',{class:'actions','data-daily':'hunt-shortcuts'});
  const shortcutHint=node('p',{class:'help','data-daily':'hunt-shortcut-hint',text:'快捷选择只修改本页目标；保存后供下次日常使用。'});
  for(const [kind,label] of [['gold','最高难度金币本'],['exp','最高难度经验本'],['bonus','今日加成优先']]){
    const candidates=hunts.filter(h=>h.unlocked===true&&Number(h.cost_type)===21&&Number(h.group_id)===2&&[1,2].includes(Number(h.type_group_id))&&(kind==='gold'?Number(h.type_group_id)===1:kind==='exp'?Number(h.type_group_id)===2:true));
    candidates.sort((a,b)=>(kind==='bonus'?Number(b.bonus_rate||0)-Number(a.bonus_rate||0):0)||Number(b.difficulty)-Number(a.difficulty)||Number(a.type_group_id)-Number(b.type_group_id)||Number(a.id)-Number(b.id));
    const best=candidates[0];
    riceShortcuts.append(button(label,()=>{hunt.value=best.group_id+':'+best.id;draw();shortcutHint.textContent='已选择 '+best.name+(best.bonus_rate?' · 今日 +'+best.bonus_rate+'%':' · 当前无加成')+'；未保存、未执行。';},{'data-daily-shortcut':kind,disabled:!best,title:best?'按本次同步的已解锁目标选择':'请先同步当前已解锁副本'}));
  }
  const torchMode=mode(config.torch_mode,'torch-mode'),torchBudget=tagged(numberInput(config.torch_budget,0,100000),'torch-budget');
  const torchAuto=tagged(node('input',{type:'checkbox',checked:config.torch_auto!==false}),'torch-auto');
  const torchHunt=tagged(huntOptions(32,config.torch_group_id,config.torch_hunt_id,'已保存的火把副本（执行时核验）'),'torch-hunt');
  const arenaMode=mode(config.arena_mode,'arena-mode'),arenaBudget=tagged(numberInput(config.arena_ticket_budget,0,100000),'arena-budget');
  const arenaTickets=tagged(numberInput(config.arena_tickets,1,40),'arena-multiplier');arenaTickets.step='1';
  const datingBuy=tagged(node('input',{type:'checkbox',checked:config.dating_buy_deco===true}),'dating-buy-deco');
  const fishingAutoSell=tagged(node('input',{type:'checkbox',checked:config.fishing_auto_sell===true}),'fishing-auto-sell');
  const balances=new Map((d?.resources||[]).map(r=>[Number(r.type),r.count]));
  const balance=kind=>balances.has(kind)?String(balances.get(kind)):'待同步';
  const arenaPreview=node('p',{class:'help','data-daily':'arena-plan','aria-live':'polite'});
  const validation=node('p',{class:'help','data-daily':'validation','aria-live':'polite'});
  const bounded=(control,low,high,fallback)=>control.value!==''&&Number.isSafeInteger(Number(control.value))&&Number(control.value)>=low&&Number(control.value)<=high?Number(control.value):fallback;
  const value=()=>{
    const [group,id]=hunt.value.split(':').map(Number),[torchGroup,torchId]=torchHunt.value.split(':').map(Number);
    return {steps:[...stepInputs].filter(([,input])=>input.checked).map(([id])=>id),hunt_group_id:group,hunt_id:id,rice_mode:riceMode.value,rice_budget:bounded(rice,0,100000,40),torch_mode:torchMode.value,torch_budget:bounded(torchBudget,0,100000,0),torch_auto:torchAuto.checked||(!enabled('daily_torch')&&torchId<1),torch_group_id:torchGroup,torch_hunt_id:torchId,arena_mode:arenaMode.value,arena_ticket_budget:bounded(arenaBudget,0,100000,0),arena_tickets:bounded(arenaTickets,1,40,1),dating_buy_deco:enabled('daily_dating')&&datingBuy.checked,fishing_auto_sell:enabled('fishing_claim')&&fishingAutoSell.checked};
  };
  const save=button('保存日常配置',guarded(async()=>{state.settings=await api('/api/settings',{...state.settings,routine_steps:state.settings.routine_steps||[],daily:value(),daily_events_version:1,daily_fishing_version:1,daily_equipment_version:1});notice('已保存日常配置');}),{'data-daily':'save'});
  const run=button('一键做日常',guarded(()=>flow('daily_run',value())),{class:'button primary','data-daily':'run'});
  const fillMissing=button('按未完成任务补选日常步骤',()=>{
    const added=new Set();
    for(const r of d?.checklist?.items||[])if(r.event_id==null&&r.status!=='claimed'&&r.status!=='locked')for(const id of r.suggested_steps||[])if(stepInputs.has(id)&&!stepInputs.get(id).checked){stepInputs.get(id).checked=true;added.add(id);}
    draw();notice(added.size?'已补选 '+added.size+' 个日常步骤；请检查预算后保存或执行。':'当前没有可补选的自动步骤；请查看补漏提示中的手动项目。');
  },{'data-daily':'fill-missing',disabled:!d?.checklist?.items?.length});
  function draw(){
    const riceEnabled=enabled('daily_hunt'),torchEnabled=enabled('daily_torch'),arenaEnabled=enabled('arena');
    const relationshipClaim=stepInputs.get('relationship_claim');
    for(const id of ['events','daily_event_rewards']){const input=stepInputs.get(id);if(input){input.disabled=enabled('daily_event_mini');if(input.disabled)input.checked=true;}}
    if(relationshipClaim){relationshipClaim.disabled=enabled('daily_dating')||enabled('daily_friendship');if(relationshipClaim.disabled)relationshipClaim.checked=true;}
    riceMode.disabled=!riceEnabled;hunt.disabled=!riceEnabled;rice.disabled=!riceEnabled||riceMode.value==='all';
    torchMode.disabled=!torchEnabled;torchAuto.disabled=!torchEnabled;torchBudget.disabled=!torchEnabled||torchMode.value==='all';torchHunt.disabled=!torchEnabled||torchAuto.checked;
    arenaMode.disabled=!arenaEnabled;arenaBudget.disabled=!arenaEnabled||arenaMode.value==='all';arenaTickets.disabled=!arenaEnabled;
    datingBuy.disabled=!enabled('daily_dating');fishingAutoSell.disabled=!enabled('fishing_claim');
    const errors=[];
    if(![...stepInputs.values()].some(input=>input.checked))errors.push('请至少选择一个日常步骤');
    for(const [control,label] of [[rice,'米饭预算'],[torchBudget,'火把预算'],[arenaBudget,'竞技场券预算'],[arenaTickets,'竞技场倍率']])if(!control.disabled&&(control.value===''||!Number.isSafeInteger(Number(control.value))||!control.checkValidity()))errors.push(label+'须为范围内的整数');
    if(torchEnabled&&!torchAuto.checked&&Number(torchHunt.value.split(':')[1])<1)errors.push('手选火把副本前，请先同步当前可用副本');
    const available=balances.has(15)?Number(balances.get(15)):null,boost=Number(arenaTickets.value),budget=Number(arenaBudget.value);
    if(Number.isSafeInteger(available)&&available>=0&&Number.isSafeInteger(boost)&&boost>=1&&boost<=40&&(arenaMode.value==='all'||Number.isSafeInteger(budget)&&budget>=0&&budget<=100000)){
      const authorized=arenaMode.value==='all'?available:Math.min(available,budget),count=arenaMode.value==='all'?Math.ceil(authorized/boost):Math.floor(authorized/boost),used=arenaMode.value==='all'?authorized:count*boost,tail=arenaMode.value==='all'&&count>0?authorized%boost||boost:null;
      arenaPreview.textContent='预计 '+count+' 场 · 消耗免费券 '+used+' 张'+(tail!=null?' · 最后一场 '+tail+' 倍':' · 预算内余票 '+(authorized-used)+' 张')+'；执行前重新核对。';
    }else arenaPreview.textContent='执行时重新读取免费券余额并计算场数。';
    validation.textContent=errors.join('；');save.disabled=!!state.submitting||errors.length>0;run.disabled=busy()||errors.length>0;
  }
  for(const control of [...stepInputs.values(),riceMode,rice,hunt,torchMode,torchBudget,torchAuto,torchHunt,arenaMode,arenaBudget,arenaTickets,datingBuy,fishingAutoSell]){control.addEventListener('change',draw);control.addEventListener('input',draw);}draw();
  const activityChecks=checks.filter(r=>r.phase!=='claim').map(r=>r.element),rewardChecks=checks.filter(r=>r.phase==='claim').map(r=>r.element);
  const consumption=[
    node('div',{class:'daily-resource'},[node('h3',{text:'捕鱼装置 · 最后收菜'}),node('label',{class:'daily-option'},[fishingAutoSell,node('span',{text:'领取时自动出售本次渔笼的全部鱼'})]),node('p',{class:'help',text:'默认保留鱼；开启后本次渔笼产出的鱼自动换为钓鱼币，满仓也能领取。原鱼仓内的鱼保持不变。'})]),
    node('div',{class:'daily-resource','data-daily':'event-policy'},[node('h3',{text:'活动普通／困难 · 每日免费次数'}),node('p',{class:'help',text:'当前免费活动次数：'+balance(30)}),node('p',{text:'普通未通关 → 困难未通关 → 合资格的最高关扫荡'}),node('p',{class:'help',text:'当前活动普通 15 关＋困难 15 关，每日共享 5 次免费次数，顺利通关约 6 天完成。关卡、次数和扫荡资格以当前活动设计表与服务器进度为准；当前 5／10／15 关需要全部挑战条件完成才可扫荡。失败后停止继续挑战，保留余下次数。'}),node('p',{class:'help',text:'转盘／拼图／宾果在所有领取步骤之前执行，仅消耗开始时已有的免费次数和活动道具；活动任务与其他奖励统一末尾领取，新领活动道具留待下次。新活动按当前日程识别。'})]),
    node('div',{class:'daily-resource'},[node('h3',{text:'米饭 · 默认金币本'}),node('p',{class:'help',text:'当前免费米饭：'+balance(21)}),node('div',{class:'form-grid'},[field('消耗方式',riceMode),field('免费米饭预算',rice),field('米饭副本',hunt)]),riceShortcuts,shortcutHint,node('p',{class:'help',text:'只使用免费米饭；默认全部用在金币本，可改为其他消耗米饭的副本。不购买资源，不使用累积米饭。'})]),
    node('div',{class:'daily-resource'},[node('h3',{text:'火把 · 默认补最少属性石'}),node('p',{class:'help',text:'当前免费火把：'+balance(32)}),node('div',{class:'form-grid'},[field('消耗方式',torchMode),field('免费火把预算',torchBudget)]),node('label',{class:'daily-option'},[torchAuto,node('span',{text:'自动选择属性石库存最少的属性对应副本'})]),field('手选火把副本',torchHunt),node('p',{class:'help',text:'自动模式在执行时读取属性石库存并选择已解锁副本；只使用免费火把。关闭自动选择后可手选目标。'})]),
    node('div',{class:'daily-resource'},[node('h3',{text:'竞技场 · 默认用完免费券'}),node('p',{class:'help',text:'当前免费竞技场券：'+balance(15)}),node('div',{class:'form-grid'},[field('消耗方式',arenaMode),field('免费竞技场券预算',arenaBudget),field('每场最高倍率（1～40）',arenaTickets)]),arenaPreview,node('p',{class:'help',text:'全部免费模式最后一场按余票降低倍率，确保用尽；预算模式按固定倍率，保留不足一场的余票。不使用持久券，不购买门票。'})]),
    node('div',{class:'daily-resource'},[node('h3',{text:'约会与好感度'}),node('label',{class:'daily-option'},[datingBuy,node('span',{text:'免费与累积约会次数用完后，允许用装饰币购买约会次数'})]),node('p',{class:'help',text:'约会与好感度需在上方勾选。阻塞剧情的聊天礼物会立即领取并继续，其他领取仍放在日常末尾。装饰币购买默认关闭，按客户端价格和每日限额执行，不使用钻石。当前客户端不提供好感度次数购买。没有可继续的剧情或咨询对象时，会保留未用次数并说明原因。'})])
  ];
  const rows=d?.checklist?.items||[],status={claimed:'已领取',claimable:'可领取',pending:'进行中',locked:'未开放'};
  const recovery=state.dailyRecovery;
  const resumeNodes=recovery?[section('上次日常计划',[node('p',{text:recovery.reason}),
    ...(recovery.summary?[node('p',{text:'已完成 '+recovery.summary.completed+' · 已跳过 '+recovery.summary.skipped+' · 剩余 '+recovery.summary.pending+'；免费活动次数实际消耗 '+(recovery.summary.free_event_ap_spent??0)+' / '+(recovery.summary.free_event_ap_budget??0)+'；免费米饭实际消耗 '+recovery.summary.free_rice_spent+' / '+(recovery.summary.free_rice_budget??'全部免费')+(recovery.summary.free_torch_spent!=null?'；免费火把实际消耗 '+recovery.summary.free_torch_spent+' / '+(recovery.summary.free_torch_budget??'全部免费'):'')+(recovery.summary.free_arena_tickets_spent!=null?'；免费竞技场券实际消耗 '+recovery.summary.free_arena_tickets_spent+' / '+(recovery.summary.free_arena_ticket_budget??'全部免费'):'')})]:[]),
    button(recovery.label||'继续剩余日常步骤',guarded(()=>prepare('action','daily_resume',{job_id:recovery.job_id})),{disabled:busy()||!recovery.can_resume})])]:[];
  return node('div',{},[...resumeNodes,section('每日必做 · 一键执行',[node('p',{class:'help',text:'先执行资源消耗与活动，再统一领取邮件、派遣、餐厅、末日之书和任务等奖励。默认用完免费米饭、火把、竞技场券和活动次数；可调整预算、目标副本与倍率。转盘／拼图／宾果也先执行，只使用开始时已有的免费次数和活动道具；末尾新领的活动币及其他资源留待下次日常。旧检查点续跑保留原记录顺序，不重跑已完成操作。'}),node('h3',{class:'daily-phase',text:'先执行任务'}),node('div',{class:'task-grid','data-daily-phase':'activities'},activityChecks),node('div',{class:'daily-settings'},consumption),node('h3',{class:'daily-phase',text:'最后统一领取'}),node('div',{class:'task-grid','data-daily-phase':'rewards'},rewardChecks),validation,node('div',{class:'actions'},[fillMissing,save,run])]),routineAuditPanel(d),section('通行证等级奖励',[(d?.checklist?.passes||[]).length?searchableTable(['通行证','等级','可领奖项','状态'],d.checklist.passes.map(p=>[labelCell(p.name,p.id),p.level??'—',(p.claimable||[]).length+' 项',p.reason||'有可领取奖励'])):empty('刷新清单后显示通行证领取资格')]),section('单项领取',[node('div',{class:'actions'},['mail','dispatch_claim','cafeteria','fishing_claim','statue','tower','daily','weekly','events','passes','totalwar'].map(r=>cmd(state.meta.operations[r],r,{},r==='fishing_claim'?{disabled:busy()||d?.stale||d?.fishing?.eligible!==true,title:d?.fishing?.reason||''}:r==='cafeteria'?{disabled:busy()||d?.cafeteria?.eligible!==true,title:d?.cafeteria?.reason||''}:{})))])]);
}
function gachaPage(d){
  const cards=(d.pools||[]).map(p=>{
    const tickets=selectOptions(p.ticket_options||[],t=>t.name+' · '+t.count+' 张',t=>t.id,t=>({kind:'resource',id:t.id,name:t.name}));
    const pull=(mode)=>flow('pull',{group_id:p.group_id,mode,ticket_id:tickets.value});
    const single=button('券单抽',guarded(()=>pull('ticket1'))),ten=button('券十连',guarded(()=>pull('ticket10')));
    const update=()=>{const selected=p.ticket_options?.find(t=>String(t.id)===tickets.value);single.disabled=busy()||!selected||selected.count<1||!p.single_ticket_ids?.includes(selected.id);ten.disabled=busy()||!selected||selected.count<10||!p.ten_ticket_ids?.includes(selected.id);};tickets.onchange=update;update();
    return node('article',{class:'card pool-card'},[
      node('div',{class:'card-head'},[node('span',{class:'avatar'},icon('sparkles')),node('div',{},[node('h3',{text:p.name}),node('small',{text:'卡池组 '+p.group_id})])]),
      badge(p.free?'基础免费单抽可用':'基础免费次数已用完',p.free?'green':''),
      node('div',{class:'pool-stats'},[node('div',{},['可用抽卡券',node('strong',{text:p.tickets})]),node('div',{},['当前兑换点',node('strong',{text:p.point})])]),
      field('支付券种（不足不替换）',tickets),node('small',{text:'结束 '+new Date(Number(p.end_date)).toLocaleString('zh-CN')}),
      node('div',{class:'buttons'},[cmd('免费单抽','pull',{group_id:p.group_id,mode:'free'},{disabled:busy()||!p.free}),single,ten,button('查看概率',()=>operationDialog(p.name+' · 抽取概率',()=>node('div',{},[node('p',{class:'help',text:p.rate_source||'请同步本页读取当前概率公示'}),(p.rates||[]).length?table(['类别','公示概率','说明'],p.rates.map(r=>[r.name,(Number(r.rate)*100).toFixed(4)+'%',r.description||'—'])):empty('当前设计数据没有该池概率，未使用其他卡池数据。')])))] )]);
  });
  const history=d.history||{rows:[]};
  const statistics=(history.statistics||[]).map(s=>section(s.name+' · 累计 '+s.total+' 抽',[table(['获得类别','次数','历史占比'],s.counts.map(r=>[r.name,r.count,r.rate==null?'—':(Number(r.rate)*100).toFixed(2)+'%']))]));
  const rewardNames=r=>[...(r.costume_info||[]),...(r.equip_info||[]),...(r.char_info||[]),...(r.item_info||[])].map(i=>named(i)+' × '+(i.item_count??i.count??1)).concat((r.item_auto_exchange_info||[]).map(i=>(i.original_item_name?.display_name||'重复物品 '+i.original_item_id)+' → '+(i.exchange_item_count||0)+' 兑换资源')).join('、')||'服务器未返回详情';
  return node('div',{},[node('div',{class:'actions'},[cmd('领取全部基础免费单抽','free_all',{}, {class:'button primary',disabled:busy()||!(d.pools||[]).some(p=>p.free)}),node('span',{class:'help',text:'只使用明确选择的券种；不足不改用其他券或钻石。'})]),node('div',{class:'cards'},cards),...(cards.length?[]:[empty('当前未返回可识别的开放卡池。')]),section('抽卡历史',[node('p',{class:'help',text:history.source||'只读查询服务器保留的记录'}),...(statistics.length?[node('p',{class:'help',text:'以下为服务器累计历史统计，历史占比不代表当前卡池公示概率。'}),...statistics]:[]),(history.rows||[]).length?searchableTable(['时间','卡池','次数','获得内容'],history.rows.map(r=>[new Date(Number(r.time)).toLocaleString('zh-CN'),r.pool,r.count,rewardNames(r.rewards||{})])):empty('当前没有抽卡历史'),cmd('加载更早记录','gacha_history',{cursor:history.next_cursor||'0'},{disabled:busy()||!history.has_more})])]);
}
function materialPicker(items){
  const search=node('input',{type:'search',placeholder:'按名称或 ID 筛选材料'}),list=node('div',{class:'material-list'}),chosen=new Map();
  const render=()=>{const q=search.value.toLowerCase();list.replaceChildren(...items.filter(i=>!i.keep_flag&&Number(i.item_count)>0&&(!i.expiry_time||Number(i.expiry_time)>Date.now())&&(named(i)+' '+i.item_id).toLowerCase().includes(q)).slice(0,60).map(i=>{const count=numberInput(chosen.get(i.item_unique_id)||0,0,Number(i.item_count));count.setAttribute('aria-label',named(i)+'使用数量');count.oninput=()=>{if(Number(count.value)>0)chosen.set(i.item_unique_id,count.value);else chosen.delete(i.item_unique_id);};return node('div',{class:'material-row'},[entityLabel(i,i.item_id,'持有 '+i.item_count),count]);}));};
  search.oninput=debounce(render,100);render();
  return {element:node('div',{},[search,list]),value:()=>Object.fromEntries(chosen)};
}
function operationDialog(title,build){const body=$('operation-content');body.replaceChildren(node('h2',{text:title}));const content=build(()=>{$('operation-dialog').close();});body.append(content);$('operation-dialog').showModal();}
function confirmWorkflow(title, detail, name, params){
  if(busy())return;
  operationDialog(title,close=>node('div',{},[
    node('p',{text:detail}),
    node('div',{class:'actions'},[button('取消',close),button('确认执行',guarded(async()=>{
      if(busy())return;
      close();await flow(name,params);
    }),{class:'button primary','data-capture-confirm':true})])
  ]));
}
const growthDefaultFilters=()=>({elements:[],rarities:[],minLevel:'',maxLevel:''});
const growthSelection={character:null,characterSearch:'',costumeSearch:'',characterFilters:growthDefaultFilters(),costumeFilters:growthDefaultFilters(),characterSort:'default',costumeSort:'default'};
function resetAccountSelections(){
  featureStamp='';equipmentSelection.clear();growthSelection.character=null;
  arenaSelection.tickets=1;arenaSelection.persistent_tickets=0;
  if(typeof shopView!=='undefined')shopView.selected.clear();
  if(typeof ancientCrystalView!=='undefined')ancientCrystalView=null;
}
const growthNameOrder=new Intl.Collator('zh-CN',{numeric:true,sensitivity:'base'});
function growthFilterLabels(filters){
  return [
    ...(filters.elements.length?['属性：'+filters.elements.map(id=>growthCatalog.elements.find(e=>e.id===id)?.name??'未知').join('／')]:[]),
    ...(filters.rarities.length?['稀有度：'+filters.rarities.map(n=>n+'星').join('／')]:[]),
    ...(filters.minLevel!==''||filters.maxLevel!==''?['等级：'+(filters.minLevel===''?'不限':filters.minLevel)+'～'+(filters.maxLevel===''?'不限':filters.maxLevel)]:[])
  ];
}
function growthObtainedIndex(value){
  const index=value.inven_index;
  if(typeof index==='string'&&/^-?\d+$/.test(index))return BigInt(index);
  return Number.isSafeInteger(index)?BigInt(index):null;
}
function growthRosterCharacters(characters){
  // CharDBInfo.Temporary (0x0601B5DA) is CharTable.type == 1.
  return characters.filter(c=>growthCatalog.characters[String(c.id)]?.is_temporary!==true);
}
function growthFilteredRows(rows,filters,sort,kind,query=''){
  const shown=rows.filter(c=>{
    const fact=growthCatalog.characters[String(c.id)]||{},level=Number(c.level??0);
    return named(c).toLocaleLowerCase().includes(query)&&
      (kind!=='character'||(!filters.elements.length||filters.elements.includes(fact.element))&&(!filters.rarities.length||filters.rarities.includes(fact.rarity)))&&
      (filters.minLevel===''||level>=Number(filters.minLevel))&&(filters.maxLevel===''||level<=Number(filters.maxLevel));
  });
  if(sort==='default')return shown;
  if(sort==='obtained_asc'||sort==='obtained_desc'){
    // Client comparators 0x06002F67 / 0x06014829 use InvenIndex, not IDs or names.
    const direction=sort==='obtained_asc'?1:-1;
    return shown.sort((a,b)=>{
      const av=growthObtainedIndex(a),bv=growthObtainedIndex(b);
      if(av===null||bv===null)return av===null?(bv===null?0:1):-1;
      return av===bv?0:direction*(av<bv?-1:1);
    });
  }
  const name=(a,b)=>growthNameOrder.compare(named(a),named(b));
  if(sort==='name')return shown.sort(name);
  const field=sort.startsWith('rarity')?'rarity':'level',direction=sort.endsWith('_asc')?1:-1;
  return shown.sort((a,b)=>{
    const av=field==='rarity'?growthCatalog.characters[String(a.id)]?.rarity:Number(a.level??0),bv=field==='rarity'?growthCatalog.characters[String(b.id)]?.rarity:Number(b.level??0);
    if(av==null||bv==null)return av==null?(bv==null?name(a,b):1):-1;
    return direction*(av-bv)||name(a,b);
  });
}
function growthFilterDialog(character,inv){
  const filterKey=character?'costumeFilters':'characterFilters',kind=character?'服装':'角色';
  let draft=JSON.parse(JSON.stringify(growthSelection[filterKey]));
  operationDialog('筛选'+kind,close=>{
    const body=node('div',{class:'growth-filter-dialog'});
    const render=()=>{
      const group=(title,options,key,attribute)=>{
        const buttons=[],row=node('div',{class:'growth-filter-options'});
        const update=()=>buttons.forEach(([value,b])=>b.setAttribute('aria-pressed',String(value===null?draft[key].length===0:draft[key].includes(value))));
        for(const option of [{id:null,name:'全部'},...options]){
          const b=button(option.name,()=>{draft[key]=option.id===null?[]:draft[key].includes(option.id)?draft[key].filter(v=>v!==option.id):[...draft[key],option.id];update();},{type:'button',class:'growth-filter-chip',...(option.id===null?{}:{[attribute]:option.id})});
          buttons.push([option.id,b]);row.append(b);
        }
        update();return node('fieldset',{class:'growth-filter-group'},[node('legend',{text:title}),row]);
      };
      const caps=Object.values(character?growthCatalog.costumes:growthCatalog.characters).map(c=>c.level_cap).filter(n=>Number.isFinite(n)&&n>0),max=caps.length?Math.max(...caps):null;
      const minimum=node('input',{type:'number',step:1,min:character?0:1,max,value:draft.minLevel,placeholder:'不限','aria-label':'最低'+kind+'等级'}),maximum=node('input',{type:'number',step:1,min:character?0:1,max,value:draft.maxLevel,placeholder:'不限','aria-label':'最高'+kind+'等级'});
      const error=node('p',{class:'growth-filter-error',role:'alert'});
      body.replaceChildren(
        ...(!character?[
          ...(growthCatalog.elements.length?[group('属性（可多选）',growthCatalog.elements,'elements','data-growth-element')]:[node('p',{class:'help',text:'本地属性数据暂未加载，仍可按等级筛选。'})]),
          group('稀有度（可多选）',[...new Set(inv.characters.map(c=>growthCatalog.characters[String(c.id)]?.rarity).filter(n=>Number.isInteger(n)&&n>0))].sort((a,b)=>b-a).map(n=>({id:n,name:'★'.repeat(n)})),'rarities','data-growth-rarity')
        ]:[]),
        node('fieldset',{class:'growth-filter-group'},[node('legend',{text:character?'服装强化等级':'角色等级'}),node('div',{class:'growth-level-range'},[minimum,node('span',{text:'至'}),maximum])]),
        error,node('div',{class:'growth-filter-actions'},[
          button('重置',()=>{draft=growthDefaultFilters();render();},{type:'button','data-growth-filter-reset':true}),
          button('取消',close,{type:'button'}),
          button('应用筛选',()=>{
            if(!minimum.reportValidity()||!maximum.reportValidity())return;
            if(minimum.value!==''&&maximum.value!==''&&Number(minimum.value)>Number(maximum.value)){error.textContent='最低等级不能高于最高等级。';return;}
            draft.minLevel=minimum.value;draft.maxLevel=maximum.value;growthSelection[filterKey]=draft;close();renderFeature(true);
          },{type:'button',class:'button primary','data-growth-filter-apply':true})
        ])
      );
    };
    render();return body;
  });
}
function growthCostumes(character,costumes){
  const unique=character.unique_character_id??character._name?.uniqueCharId;
  return costumes.filter(c=>{
    if(c.use_char&&String(c.use_char)!=='0')return String(c.use_char)===String(character.inven_index);
    const owner=c.unique_character_id??c._name?.useUniqueCharId;
    return unique!=null&&owner!=null&&String(unique)===String(owner);
  });
}
function growthCard(value,visual,kind,open){
  return node('button',{type:'button',class:'growth-card','data-growth-kind':kind,'data-inven-index':value.inven_index,'aria-label':named(value)+(kind==='character'?' · 查看服装':' · 查看养成'),onclick:open},[
    gameArtwork(visual),node('span',{class:'growth-card-icon'},gameIcon(visual)),...(kind==='costume'?[node('span',{class:'growth-card-enhance','aria-label':'服装加值 +'+(value.level??0),text:'+'+(value.level??0)})]:[]),node('strong',{class:'growth-card-name',text:named(value)})
  ]);
}
function growthUpgrade(character,inv,d){
  operationDialog('升级 · '+named(character),close=>{
    const m=materialPicker(inv.items),details=node('details',{class:'growth-progress'},[node('summary',{text:'觉醒进度'}),genericPanel({responses:{CharAwakeInfo:d.responses?.CharAwakeInfo}})]);
    return node('div',{},[node('p',{class:'help',text:'等级 '+(character.level||0)+' · 经验 '+(character.exp||0)}),field('明确选择消耗材料及数量',m.element),button('执行升级',guarded(async()=>{await flow('grow',{character:character.inven_index,materials:m.value()});close();}),{class:'button primary',disabled:busy()}),details]);
  });
}
function growthCostumeDialog(character,costume,inv,d){
  operationDialog(named(costume),close=>{
    const options=d.potential?.[costume.inven_index]||[],available=options.filter(n=>!n.active),m=materialPicker(inv.items);
    const nodes=node('select',{multiple:true,size:Math.min(6,Math.max(3,available.length)),'aria-label':'未激活潜能'},available.map(n=>node('option',{value:n.id,text:'潜能 '+n.id+(n.prerequisite?.length?' · 前置 '+n.prerequisite.join('、'):'')+' · '+n.costs.map(c=>c.name+' ×'+c.count).join('、')})));
    return node('div',{},[
      node('div',{class:'growth-costume-preview'},[gameArtwork(costume),node('div',{},[gameIcon(costume,'large'),node('p',{text:'所属角色：'+named(character)}),node('p',{class:'help',text:'服装等级 '+(costume.level||0)+' · 突破 '+(costume.burst_level||0)+' · 已激活潜能 '+options.filter(n=>n.active).length+' / '+options.length})])]),
      ...(available.length?[field('未激活节点（可多选，按前置顺序）',nodes),m.element,button('激活所选潜能',guarded(async()=>{await flow('nodes',{character:character.inven_index,costume:costume.inven_index,ids:Array.from(nodes.selectedOptions,o=>o.value),materials:m.value()});close();}),{class:'button primary',disabled:busy()})]:[node('p',{class:'help',text:options.length?'当前服装潜能已全部激活。':'当前表没有该服装潜能节点。'})]),
      ...((d.all_rounder||[]).map(p=>button('万能突破 · '+p.price+' 抽卡积分',()=>{
        close();confirmWorkflow('万能突破 · '+named(costume),'消耗 '+p.price+' 抽卡积分，使这件服装强化等级提升一级。',
          'costume_all_rounder',{index:costume.inven_index,costume_id:costume.id,level:costume.level||0,
          group:p.group,id:p.id,price:p.price,reset:p.reset});
      },{disabled:busy()||d.stale||!p.remaining||Number(costume.level||0)>=5,
        title:p.remaining?'将所选服装强化等级提升一级':'本期限购已用完','data-all-rounder':p.id}))),
      node('p',{class:'help',text:'角色、服装和节点对应关系会在执行前校验。'})
    ]);
  });
}
function characterHealingPanel(d){
  const injured=d.healing_characters;
  if(!injured.length)return section('角色补血',[empty('当前没有倒下的常驻角色。')]);
  const target=selectOptions(injured,c=>c.name,c=>c.index);
  return section('角色补血',[field('倒下的角色',target),button('给所选角色补血',()=>{
    const selected=injured.find(c=>String(c.index)===target.value);
    if(selected)confirmWorkflow('确认角色补血','使用当前可用的复活天赋为 '+selected.name+' 恢复生命，按天赋消耗天赋神药。',
      'char_heal',{ids:[target.value]});
  },{disabled:busy()||d.stale,'data-char-heal':'preview'})]);
}
function growthPage(d){
  const inv=d.inventory,characters=growthRosterCharacters(inv.characters),character=characters.find(c=>String(c.inven_index)===growthSelection.character);
  if(!character)growthSelection.character=null;
  const costumes=character?growthCostumes(character,inv.costumes):[],kind=character?'costume':'character',searchKey=character?'costumeSearch':'characterSearch',filterKey=character?'costumeFilters':'characterFilters',sortKey=character?'costumeSort':'characterSort',filters=growthSelection[filterKey];
  const search=node('input',{type:'search',value:growthSelection[searchKey],placeholder:character?'搜索他的服装名称':'搜索角色名称','aria-label':character?'搜索当前角色服装':'搜索角色'});
  const sort=selectOptions([{id:'default',name:'默认排序'},{id:'obtained_desc',name:'获得顺序：新→旧'},{id:'obtained_asc',name:'获得顺序：旧→新'},{id:'level_desc',name:character?'强化等级 ↓':'等级 ↓'},{id:'level_asc',name:character?'强化等级 ↑':'等级 ↑'},...(!character?[{id:'rarity_desc',name:'稀有度 ↓'},{id:'rarity_asc',name:'稀有度 ↑'}]:[]),{id:'name',name:'名称'}],r=>r.name,r=>r.id);
  sort.value=growthSelection[sortKey];sort.setAttribute('aria-label',character?'服装排序':'角色排序');
  const labels=growthFilterLabels(filters),count=node('span',{class:'growth-count',role:'status'}),grid=node('div',{class:'growth-grid','aria-label':character?named(character)+'的服装':'持有角色'});
  const draw=()=>{
    const q=search.value.trim().toLocaleLowerCase(),all=character?costumes:characters,shown=growthFilteredRows(all,filters,growthSelection[sortKey],kind,q);
    growthSelection[searchKey]=search.value;count.textContent=(q||labels.length?shown.length+' / '+all.length:shown.length)+(character?' 件服装':' 位角色');
    grid.replaceChildren(...shown.map(c=>{
      const owned=character?[]:growthCostumes(c,inv.costumes),visual=character?c:owned.find(v=>String(v.inven_index)===String(c.use_costume))||c;
      return growthCard(c,visual,kind,()=>{
        if(character)growthCostumeDialog(character,c,inv,d);
        else{growthSelection.character=String(c.inven_index);growthSelection.costumeSearch='';renderFeature(true);}
      });
    }));
    if(!shown.length)grid.append(empty(q?'没有匹配的名称。':labels.length?'没有符合筛选条件的'+(character?'服装':'角色')+'。':character?'当前角色没有持有服装。':'当前没有持有角色。'));
  };
  search.oninput=draw;sort.onchange=()=>{growthSelection[sortKey]=sort.value;draw();};draw();
  return node('div',{class:'growth-roster'},[
    ...(Array.isArray(d.healing_characters)?[characterHealingPanel(d)]:[]),
    node('div',{class:'growth-toolbar'},[
      node('div',{class:'growth-breadcrumb'},[...(character?[button('← 全部角色',()=>{growthSelection.character=null;renderFeature(true);},{class:'button secondary','data-growth-back':true}),node('h2',{text:named(character)+'的服装'})]:[node('h2',{text:'角色'})])]),
      ...(character?[button('角色升级',()=>growthUpgrade(character,inv,d),{'data-growth-upgrade':true})]:[]),node('label',{class:'growth-search'},search),
      button('筛选'+(labels.length?' · '+labels.length:''),()=>growthFilterDialog(character,{...inv,characters}),{class:'button'+(labels.length?' growth-filter-selected':''),'data-growth-filter-open':true,'aria-label':character?'筛选服装':'筛选角色'}),node('label',{class:'growth-sort'},sort),count
    ]),...(labels.length?[node('div',{class:'growth-active-filters'},[...labels.map(label=>node('span',{class:'growth-filter-tag',text:label})),button('清除筛选',()=>{growthSelection[filterKey]=growthDefaultFilters();renderFeature(true);},{'data-growth-filter-clear':true})])]:[]),grid,...(d.growth_options&&typeof growthPlanPanel==='function'?[growthPlanPanel(d)]:[])
  ]);
}
function searchableTable(headers,rows){const search=node('input',{type:'search',placeholder:'搜索名称 / ID',class:'table-search'}),box=node('div',{class:'table-scroll'}),foot=node('p',{class:'help'});let page=0;const draw=()=>{const q=search.value.toLowerCase(),match=rows.filter(r=>r.map(c=>c instanceof Node?c.textContent:String(c)).join(' ').toLowerCase().includes(q));const pages=Math.max(1,Math.ceil(match.length/40));page=Math.min(page,pages-1);box.replaceChildren(table(headers,match.slice(page*40,page*40+40)));foot.textContent=`${match.length} 条 · 第 ${page+1} / ${pages} 页`;};search.oninput=debounce(()=>{page=0;draw();});draw();return node('div',{},[search,box,node('div',{class:'pager'},[foot,button('上一页',()=>{page=Math.max(0,page-1);draw();}),button('下一页',()=>{page++;draw();})])]);}
const equipmentDefaultFilters=()=>({rarity:'all',stars:'all',exclusive:'all',status:'all',minLevel:'',maxLevel:'',minScore:'',maxScore:''});
const equipmentView={search:'',sort:'name',filters:equipmentDefaultFilters(),includeExclusive:false,page:0};
let equipmentCategory='all';
function equipmentSelectable(e,includeExclusive=false){
  const m=e._equipment||{};
  return m.supported===true&&/^[0-9a-f]{64}$/.test(m.fingerprint||'')&&!Number(e.use_char||0)&&!Number(e.lock_flag||0)&&!Number(e.keep_flag||0)&&(includeExclusive||!m.exclusive_character_id);
}
function equipmentBoundsValid(filters){
  return [['minLevel','maxLevel',9],['minScore','maxScore',100000]].every(([lo,hi,max])=>
    [lo,hi].every(k=>filters[k]===''||/^\d+$/.test(String(filters[k]))&&Number(filters[k])<=max)&&
    (filters[lo]===''||filters[hi]===''||Number(filters[lo])<=Number(filters[hi])));
}
function equipmentFilteredRows(equips,filters=equipmentView.filters,sort=equipmentView.sort,query=equipmentView.search,category=equipmentCategory){
  if(!equipmentBoundsValid(filters))return [];
  const q=query.trim().toLocaleLowerCase();
  const rows=equips.filter(e=>{
    const m=e._equipment||{},exclusive=!!m.exclusive_character_id,level=Number(e.base_info?.level||0);
    return (category==='all'||category==='exclusive'&&exclusive||String(m.slot)===category)&&
      (!q||[named(e),e.base_info?.id,e.inven_index,m.exclusive_character,e.mark].join(' ').toLocaleLowerCase().includes(q))&&
      (filters.rarity==='all'||String(m.grade)===filters.rarity)&&
      (filters.stars==='all'||!exclusive&&String(m.stars)===filters.stars)&&
      (filters.exclusive==='all'||exclusive===(filters.exclusive==='exclusive'))&&
      (filters.status==='all'||filters.status==='available'&&equipmentSelectable(e,true)||filters.status==='worn'&&Number(e.use_char||0)>0||filters.status==='locked'&&Number(e.lock_flag||0)>0||filters.status==='protected'&&Number(e.keep_flag||0)>0)&&
      (filters.minLevel===''||level>=Number(filters.minLevel))&&(filters.maxLevel===''||level<=Number(filters.maxLevel))&&
      (filters.minScore===''||m.score_complete===true&&m.score!=null&&m.score>=Number(filters.minScore))&&
      (filters.maxScore===''||m.score_complete===true&&m.score!=null&&m.score<=Number(filters.maxScore));
  });
  const obtained=(a,b,direction=1)=>{const av=growthObtainedIndex(a),bv=growthObtainedIndex(b);return av===null||bv===null?(av===null?(bv===null?0:1):-1):av===bv?0:(av<bv?-1:1)*direction;};
  const groupKey=e=>e._equipment?.family?'family:'+e._equipment.family:'name:'+named(e);
  const groupNames=new Map();
  if(sort==='name'){
    for(const e of equips){
      const key=groupKey(e),current=groupNames.get(key);
      if(!current||(e._equipment?.quality??0)<(current._equipment?.quality??0))groupNames.set(key,e);
    }
  }
  return rows.sort((a,b)=>{
    if(sort==='obtained_asc'||sort==='obtained_desc')return obtained(a,b,sort==='obtained_asc'?1:-1);
    if(sort==='name')return growthNameOrder.compare(named(groupNames.get(groupKey(a))),named(groupNames.get(groupKey(b))))||
      growthNameOrder.compare(groupKey(a),groupKey(b))||obtained(a,b,-1);
    const [key,direction]=sort.split('_'),sign=direction==='asc'?1:-1;
    const value=e=>key==='score'?(e._equipment?.score_complete?e._equipment.score:null):key==='level'?Number(e.base_info?.level||0):key==='rarity'?e._equipment?.grade:key==='stars'?(e._equipment?.exclusive_star?null:e._equipment?.stars):key==='slot'?e._equipment?.slot:null;
    const av=value(a),bv=value(b);
    return (av==null||bv==null?(av==null?(bv==null?0:1):-1):(av-bv)*sign)||obtained(a,b,-1);
  });
}
function equipmentBatchDialog(rows,mode,includeExclusive){
  if(busy())return;
  const selected=rows.slice();
  if(!selected.length){notice('没有符合条件、可处理的装备。');return;}
  const title=mode==='upgrade'?'强化满级并分解':mode==='r'?'R 级一键分解':'分解所选';
  operationDialog(title+' · '+selected.length+' 件',close=>node('div',{},[
    node('p',{class:'help',text:mode==='upgrade'?'以下装备会先强化到各自满级，再由服务器自动分解。会消耗金币及强化材料，实际次数和消耗以服务器回执为准；不足时停止。':'确认后分解以下装备，分解无法撤回。'}),
    node('p',{class:'help',text:'本次只处理下方固定名单，每批最多 100 件并核对库存；后续新获得装备不加入。穿戴、锁定、保护状态或装备属性发生变化时停止。'+(includeExclusive?'本次明确允许包含专武。':'本次保留所有专武。')}),
    node('div',{class:'equipment-preview-list'},table(['装备','稀有度／星级','强化','评分'],selected.map(e=>[
      entityLabel(e,e.base_info?.id,e._equipment.exclusive_character?'专武 · '+e._equipment.exclusive_character:e._equipment.slot_name),
      e._equipment.rarity+' · '+(e._equipment.exclusive_star?'专武★':e._equipment.stars?'★'.repeat(e._equipment.stars):'普通'),
      '+'+(e.base_info?.level||0)+(mode==='upgrade'?' → +'+e._equipment.max_level:''),e._equipment.score_complete?e._equipment.score:'未评分'
    ]))),
    node('div',{class:'actions'},[button('取消',close),button('确认'+title+' '+selected.length+' 件',guarded(async()=>{
      const parameters={mode,include_exclusive:includeExclusive,ids:selected.map(e=>String(e.inven_index)),expected:Object.fromEntries(selected.map(e=>[String(e.inven_index),e._equipment.fingerprint]))};
      close();await flow('equipment_salvage',parameters);
    }),{class:'button primary','data-equipment-confirm':true,disabled:busy()})])
  ]));
}
function equipmentDetailDialog(e,inv){
  const m=e._equipment||{},owner=inv.characters.find(c=>String(c.inven_index)===String(e.use_char));
  operationDialog(named(e),close=>node('div',{},[
    node('div',{class:'entity-label'},[gameIcon(e,'large'),node('strong',{text:(m.rarity||'未知')+' · '+m.slot_name+' · '+(m.exclusive_star?'专武★':m.stars?'★'.repeat(m.stars):m.quality_name||'普通')})]),
    node('p',{text:'强化 +'+(e.base_info?.level||0)+' / '+(m.max_level??'—')+' · '+(m.score_complete?'评分 '+m.score:'未评分（'+(m.score_reason||'请刷新装备状态')+'）')}),
    ...(m.exclusive_character?[node('p',{text:'专武 · '+m.exclusive_character})]:[]),
    node('p',{class:'help',text:[owner?'使用中 · '+named(owner):'闲置',Number(e.lock_flag)?'已锁定':'',Number(e.keep_flag)?'已保护':'',e.mark?'标记：'+e.mark:''].filter(Boolean).join(' · ')}),
    node('div',{class:'actions'},[
      button(e.lock_flag?'解锁':'锁定',guarded(async()=>{close();await flow('equip_lock',{equipment:e.inven_index,locked:!e.lock_flag});}),{disabled:busy()}),
      button('属性精炼（洗词条）',()=>attributeRefinementDialog(e),{disabled:busy()||!e._refinement?.available,title:e._refinement?.reason||'按词条锁定和资源预算精炼'}),
      ...(typeof mainOptionDialog==='function'?[button('切换专武主属性',()=>mainOptionDialog(e),{disabled:busy()||!e._main_option?.available,title:e._main_option?.reason||'同步装备后查看首条专武主属性选择','data-equip-main-option':true})]:[]),
      button('强化级别精炼',()=>smeltingDialog(e),{disabled:busy()||!e._smelting?.available||!!state.panels.equipment?.refinement_candidate,title:state.panels.equipment?.refinement_candidate?'请先处理属性精炼候选':e._smelting?.reason||'同步装备后查看费用与评分','data-equipment-smelting':true}),
      button('分解此装备',()=>{$('operation-dialog').close();equipmentBatchDialog([e],'selected',false);},
        {disabled:busy()||state.panels.equipment?.stale||!equipmentSelectable(e),'data-equipment-single-break':true}),
      button('强化',()=>operationDialog('强化 · '+named(e),done=>{const picker=materialPicker(inv.items);return node('div',{},[picker.element,button('执行强化',guarded(async()=>{const materials=picker.value();done();await flow('equip_upgrade',{equipment:e.inven_index,materials});}),{disabled:busy()})]);}))
    ]),node('p',{class:'help',text:'库存索引：'+String(e.inven_index)})
  ]));
}
function equipmentWarehouse(inv){
  const equips=inv.equipment,byId=new Map(equips.map(e=>[String(e.inven_index),e]));
  for(const id of equipmentSelection)if(!byId.has(id)||!equipmentSelectable(byId.get(id),equipmentView.includeExclusive))equipmentSelection.delete(id);
  const tabs=node('div',{class:'category-tabs',role:'tablist','aria-label':'装备分类'}),grid=node('div',{class:'equipment-grid','aria-label':'装备卡片'}),count=node('span',{role:'status',class:'help'}),selection=node('span',{class:'badge'}),hint=node('p',{class:'help'});
  const controls={},toolbar=node('div',{class:'equipment-filters'}),search=node('input',{type:'search',value:equipmentView.search,placeholder:'搜索装备／专武角色／库存索引','aria-label':'搜索装备'});
  const sort=selectOptions([['name','同名装备分组'],['obtained_desc','获得顺序：新→旧'],['obtained_asc','获得顺序：旧→新'],['rarity_desc','稀有度 ↓'],['rarity_asc','稀有度 ↑'],['stars_desc','星级 ↓'],['stars_asc','星级 ↑'],['score_desc','评分 ↓'],['score_asc','评分 ↑'],['level_desc','强化等级 ↓'],['level_asc','强化等级 ↑'],['slot_asc','装备部位']],r=>r[1],r=>r[0]);
  sort.value=equipmentView.sort;sort.setAttribute('aria-label','装备排序');
  const addSelect=(key,label,options)=>{const select=selectOptions(options,r=>r[1],r=>r[0]);select.value=equipmentView.filters[key];select.setAttribute('data-equipment-filter',key);select.setAttribute('aria-label',label);controls[key]=select;toolbar.append(field(label,select));};
  addSelect('rarity','稀有度',[['all','全部'],['1','N'],['2','R'],['3','SR'],['4','UR']]);
  addSelect('stars','星级',[['all','全部'],['0','普通（无星）'],['1','★'],['2','★★'],['3','★★★']]);
  addSelect('exclusive','装备类型',[['all','全部'],['normal','普通装备'],['exclusive','专武']]);
  addSelect('status','装备状态',[['all','全部'],['available','可分解（未穿戴／锁定／保护）'],['worn','穿戴中'],['locked','已锁定'],['protected','已保护']]);
  for(const [lo,hi,label,max] of [['minLevel','maxLevel','强化等级',9],['minScore','maxScore','评分',100000]]){
    const inputs=[lo,hi].map((key,i)=>{const input=numberInput(equipmentView.filters[key],0,max);input.required=false;input.placeholder=i?'最高':'最低';input.setAttribute('aria-label',label+(i?'上限':'下限'));input.setAttribute('data-equipment-filter',key);controls[key]=input;return input;});
    toolbar.append(field(label,node('div',{class:'equipment-range'},[inputs[0],'～',inputs[1]])));
  }
  const include=node('input',{type:'checkbox',checked:equipmentView.includeExclusive,'data-equipment-include-exclusive':true});
  const selectedRows=()=>[...equipmentSelection].map(id=>byId.get(id)).filter(Boolean);
  const selectedBreak=button('分解所选',()=>equipmentBatchDialog(selectedRows(),'selected',equipmentView.includeExclusive),{'data-equipment-selected-break':true});
  const selectedUpgrade=button('强化满级并分解所选',()=>equipmentBatchDialog(selectedRows(),'upgrade',equipmentView.includeExclusive),{'data-equipment-selected-upgrade':true});
  const selectedEconomy=typeof economySalvageDialog==='function'?button('按预算强化后分解所选',()=>economySalvageDialog(selectedRows(),equipmentView.includeExclusive),{'data-equipment-selected-economy':true}):null;
  const rare=button('R 级一键分解',()=>equipmentBatchDialog(equips.filter(e=>e._equipment?.grade===2&&equipmentSelectable(e,equipmentView.includeExclusive)),'r',equipmentView.includeExclusive),{'data-equipment-rare':true});
  const canUpgradeBreak=e=>[3,4].includes(e._equipment?.grade)&&!e._equipment?.monster_hunt&&equipmentSelectable(e,equipmentView.includeExclusive);
  const upgrade=button('SR及以上：强化满级并分解',()=>equipmentBatchDialog(shown().filter(canUpgradeBreak),'upgrade',equipmentView.includeExclusive),{'data-equipment-upgrade':true});
  const shown=()=>equipmentFilteredRows(equips),pageInfo=node('span',{class:'help'}),previous=button('上一页',()=>{equipmentView.page--;draw();}),next=button('下一页',()=>{equipmentView.page++;draw();});
  const updateSelection=()=>{
    const chosen=selectedRows();selection.textContent='已选 '+chosen.length+' 件';
    selectedBreak.disabled=busy()||!chosen.length;
    if(selectedEconomy)selectedEconomy.disabled=busy()||!chosen.length;
    selectedUpgrade.disabled=busy()||!chosen.length||chosen.some(e=>!canUpgradeBreak(e));
    selectedUpgrade.title=chosen.some(e=>!canUpgradeBreak(e))?'请选择可批量强化分解的 SR／UR 装备，魔兽装备会跳过。':'';
  };
  const draw=()=>{
    const rows=shown(),pages=Math.max(1,Math.ceil(rows.length/48));equipmentView.page=Math.max(0,Math.min(equipmentView.page,pages-1));
    for(const t of tabs.children){const active=t.dataset.category===equipmentCategory;t.classList.toggle('selected',active);t.setAttribute('aria-selected',String(active));}
    count.textContent='显示 '+rows.length+' / '+equips.length+' 件';
    const rareCount=equips.filter(e=>e._equipment?.grade===2&&equipmentSelectable(e,equipmentView.includeExclusive)).length,upgradeCount=rows.filter(canUpgradeBreak).length;
    hint.textContent=!equipmentBoundsValid(equipmentView.filters)?'筛选范围无效：最低值不能高于最高值，等级为 0–9，评分为 0–100000。':'全仓库可直接分解 R：'+rareCount+' 件；当前筛选可强化满级后分解 SR／UR：'+upgradeCount+' 件。';
    rare.disabled=busy()||!rareCount;upgrade.disabled=busy()||!upgradeCount;
    grid.replaceChildren(...rows.slice(equipmentView.page*48,(equipmentView.page+1)*48).map(e=>{
      const m=e._equipment||{},id=String(e.inven_index),exclusive=!!m.exclusive_character_id,selectable=equipmentSelectable(e,equipmentView.includeExclusive),owner=inv.characters.find(c=>String(c.inven_index)===String(e.use_char));
      const check=node('input',{type:'checkbox',checked:equipmentSelection.has(id),disabled:!selectable||busy(),'aria-label':'选择 '+named(e),'data-equipment-select':id,title:!selectable?(m.dismantle_reason||(!m.fingerprint?'请同步装备状态':exclusive?'批量操作默认保留专武':'当前不能分解')):''});
      const card=node('article',{class:'equipment-card'+(exclusive?' exclusive':'')+(equipmentSelection.has(id)?' selected':''),'data-inven-index':id,'data-equipment-grade':m.grade});
      check.onchange=()=>{check.checked?equipmentSelection.add(id):equipmentSelection.delete(id);card.classList.toggle('selected',check.checked);updateSelection();};
      card.append(button('',()=>equipmentDetailDialog(e,inv),{class:'equipment-card-art','aria-label':'查看 '+named(e)}));
      card.firstChild.append(gameIcon(e,'large'),node('span',{class:'equipment-rarity',text:m.rarity||'?' }),node('span',{class:'equipment-score',text:m.score_complete?'评分 '+m.score:'未评分',title:m.score_complete?'按游戏三段品级评分':m.score_reason||'请同步装备状态'}),node('span',{class:'equipment-stars',text:m.exclusive_star?'专武 ★':m.stars?'★'.repeat(m.stars):m.quality_name||'普通','aria-label':m.exclusive_star?'专武':(m.stars||0)+'星'}));
      card.append(node('label',{class:'equipment-card-name'},[check,node('strong',{text:named(e)})]),node('small',{class:'equipment-card-meta',text:(m.slot_name||'配置待同步')+' · +'+(e.base_info?.level||0)}),...(m.exclusive_character?[node('small',{class:'equipment-exclusive-name',text:'专武 · '+m.exclusive_character})]:[]),node('small',{class:'equipment-card-status',text:[owner?'使用中 · '+named(owner):'闲置',Number(e.lock_flag)?'已锁定':'',Number(e.keep_flag)?'已保护':'',e.mark?'标记 '+e.mark:''].filter(Boolean).join(' · ')}));
      return card;
    }));
    if(!rows.length)grid.append(empty('没有符合条件的装备。'));
    pageInfo.textContent='第 '+(equipmentView.page+1)+' / '+pages+' 页';previous.disabled=equipmentView.page<=0;next.disabled=equipmentView.page>=pages-1;updateSelection();
  };
  const changed=()=>{for(const [key,control] of Object.entries(controls))equipmentView.filters[key]=control.value;equipmentView.page=0;draw();};
  for(const control of Object.values(controls)){control.addEventListener(control.type==='number'?'input':'change',changed);}
  search.oninput=()=>{equipmentView.search=search.value;equipmentView.page=0;draw();};sort.onchange=()=>{equipmentView.sort=sort.value;equipmentView.page=0;draw();};
  include.onchange=()=>{equipmentView.includeExclusive=include.checked;for(const id of equipmentSelection)if(!equipmentSelectable(byId.get(id),include.checked))equipmentSelection.delete(id);draw();};
  for(const [id,label] of [['all','全部'],['0','武器'],['1','身体防具'],['2','头部防具'],['3','饰品'],['4','手部防具'],['exclusive','专武']])tabs.append(button(label,()=>{equipmentCategory=id;equipmentView.page=0;draw();},{role:'tab','data-category':id}));
  draw();
  return section('装备库存',[
    tabs,node('div',{class:'equipment-toolbar'},[search,sort,count]),toolbar,
    node('p',{class:'help',text:'左上角为稀有度，右上角为游戏评分，下方为星级。金色边框为专武，灰紫边框为普通装备；游戏最高稀有度标记为 UR。评分范围只匹配已解锁完整评分的装备。'}),
    node('div',{class:'equipment-batch'},[node('label',{class:'daily-option'},[include,'允许批量处理专武（默认保留）']),
      node('div',{class:'actions'},[rare,upgrade]),hint,node('p',{class:'help',text:'R 级按钮扫描全仓库。SR 及以上按当前筛选处理，强化分解会排除魔兽装备。穿戴、锁定和受保护装备自动保留。'})]),
    node('div',{class:'actions'},[selection,button('全选筛选结果',()=>{for(const e of shown())if(equipmentSelectable(e,equipmentView.includeExclusive))equipmentSelection.add(String(e.inven_index));draw();},{disabled:busy(),'data-equipment-select-all':true}),button('清空选择',()=>{equipmentSelection.clear();draw();}),selectedBreak,selectedUpgrade,...(selectedEconomy?[selectedEconomy]:[]),button('重置筛选',()=>{equipmentView.search='';equipmentView.filters=equipmentDefaultFilters();equipmentView.page=0;equipmentCategory='all';renderFeature(true);},{'data-equipment-reset':true})]),
    grid,node('div',{class:'pager'},[pageInfo,previous,next])
  ]);
}
function equipmentPage(d){
  const inv=d.inventory,equips=inv.equipment;
  const describe=e=>{const m=e._equipment||{};return (m.rarity||'等级待刷新')+' · '+(m.exclusive_star?'专武★':m.stars?'★'.repeat(m.stars):m.quality_name||'品质待刷新')+(m.tier?' · 阶 '+m.tier:'');};
  const costumes=selectOptions(inv.costumes,c=>named(c),c=>c.inven_index),configuration=node('div');
  const showCostume=()=>{
    const costume=inv.costumes.find(c=>c.inven_index===costumes.value),char=inv.characters.find(c=>c.inven_index===costume?.use_char)||inv.characters.find(c=>c.unique_character_id&&c.unique_character_id===costume?.unique_character_id);
    if(!char){configuration.replaceChildren(empty('无法从当前表关联服装与角色，请刷新装备状态。'));return;}
    const slotNames=['武器','身体防具','头部防具','饰品','手部防具'];
    const slots=slotNames.map((name,slot)=>{
      const choices=equips.filter(e=>e._equipment?.slot===slot&&(!e._equipment.exclusive_character_id||e._equipment.exclusive_character_id===char.unique_character_id)&&(!e.use_char||e.use_char==='0'||e.use_char===char.inven_index));
      const select=selectOptions([{inven_index:'0',name:'空位'},...choices],e=>named(e)+(e.base_info?' · '+describe(e)+' +'+(e.base_info.level||0):''),e=>e.inven_index);
      select.value=choices.find(e=>e.use_char===char.inven_index)?.inven_index||'0';return select;
    });
    configuration.replaceChildren(node('div',{class:'entity-label'},[gameIcon(costume,'large'),node('strong',{text:named(costume)})]),node('p',{class:'help',text:'实际穿戴归属：'+named(char)+'。当前版本同角色各服装共享这五件装备；竞技场独立装备覆盖另由竞技场战队提供。'}),node('div',{class:'form-grid'},slots.map((select,i)=>field(slotNames[i],select))),button('应用这套装备',guarded(()=>flow('equip_use',{character:char.inven_index,ids:slots.map(select=>select.value)})),{disabled:busy(),class:'button primary'}));
  };costumes.onchange=showCostume;showCostume();
  return node('div',{},[...(d.refinement_candidate?[refinementCandidatePanel(d.refinement_candidate)]:[]),equipmentCleanupPanel(d),
    ...(d.monster_equipment?[monsterEquipmentPanel(d)]:[]),
    ...(d.crafting_options?.ancient_crystal&&typeof ancientCrystalPanel==='function'?[ancientCrystalPanel(d)]:[]),
    equipmentWarehouse(inv),section('按服装查看与配置',[field('持有服装',costumes),configuration]),...(d.loadout_options&&typeof loadoutPlanPanel==='function'?[loadoutPlanPanel(d)]:[])]);
}

function monsterEquipmentPanel(d){
  const info=d.monster_equipment,rows=info.rows||[];
  const up=rows.filter(r=>r.action==='upgrade').length;
  const scrap=rows.filter(r=>r.action==='break').length;
  const disabled=()=>busy()||d.stale||!!d.refinement_candidate||!up&&!scrap;
  const describe=values=>Object.entries(values||{}).map(([k,n])=>info.materials[k]+' × '+n).join('、')||'—';
  const review=button('预览魔兽装备整理',()=>{
    if(disabled()) return;
    operationDialog('确认魔兽装备整理',close=>node('div',{},[
      node('div',{class:'table-scroll'},table(['装备','处理','消耗 / 回收'],
        rows.map(r=>[r.name+' · +'+r.level,r.action==='upgrade'?'强化到 +'+r.max_level:r.action==='break'?'材料不足，分解':r.reason,
          describe(r.action==='upgrade'?r.cost:r.rewards)]))),
      node('p',{class:'help',text:'按这份名单处理。分解后的装备无法找回。'}),
      button('确认整理魔兽装备',guarded(async()=>{
        if(disabled())return;
        close();
        await flow('monster_equipment',{expected:info.expected});
      }),{class:'button danger','data-monster-equipment':'confirm'}),
      button('取消',close)
    ]));
  },{class:'button primary',disabled:disabled(),'data-monster-equipment':'open'});
  return section('魔兽装备整理',[
    node('p',{class:'help',text:info.reason||(!rows.length?'当前没有魔兽装备。':
      '预计升满 '+up+' 件、分解 '+scrap+' 件、保留 '+(rows.length-up-scrap)+' 件。材料只够升满一部分时，优先处理 UR 和已强化较多的装备。')}),
    review
  ]);
}

function equipmentCleanupPanel(d){
  const info=d.equipment_cleanup;
  const available=Object.values(info?.equipment||{}).some(e=>e.options);
  const message=info?.reason||(!info?'同步装备工坊后可扫描全仓库。':!available?'当前仓库没有符合条件的装备。':'扫描闲置装备，预览强化金币和精炼材料，勾选确认后批量分解。');
  return section('一键整理装备',[node('p',{class:'help',text:message}),
    button('整理与分解装备',()=>equipmentCleanupDialog(d.inventory.equipment,info),{
      class:'button primary','data-equipment-cleanup':'open',disabled:busy()||!available||!!d.refinement_candidate
    })]);
}

function equipmentCleanupDialog(equipment,info){
  if(busy())return;
  const inventory=equipment.map(gear=>({gear,rule:info.equipment[String(gear.inven_index)]}));
  const protectedCount=inventory.filter(e=>!e.rule?.options).length;
  operationDialog('整理与分解装备',close=>{
    const mode=selectOptions([
      ['cleanup_max','满级回收（+9）'],['cleanup_efficient','省金回收（+7）'],['cleanup_direct','直接分解（不花金币）']
    ],r=>r[1],r=>r[0]);
    const scope=selectOptions([
      ['2','N／R'],['3','N／R／SR'],['4','N／R／SR／UR I–II']
    ],r=>r[1],r=>r[0]);
    mode.dataset.equipmentCleanup='mode';
    scope.dataset.equipmentCleanup='scope';
    const includeDuplicates=node('input',{type:'checkbox','data-equipment-cleanup':'exclusive'});
    const excluded=new Set();
    const list=node('div',{class:'table-scroll'}),totals=node('p',{'aria-live':'polite','data-equipment-cleanup':'totals'});
    const pageInfo=node('span',{class:'help'});
    let page=0;
    const pageSize=24;
    const previous=button('上一页',()=>{page--;draw();});
    const next=button('下一页',()=>{page++;draw();});
    const rewardText=rewards=>Object.entries(rewards).map(([key,count])=>info.materials[key]+' × '+count.toLocaleString('zh-CN')).join(' · ');
    const candidates=()=>inventory.filter(({rule})=>rule?.options?.[mode.value]&&
      (rule.exclusive_duplicate?includeDuplicates.checked:rule.grade<=Number(scope.value)));
    const selected=rows=>rows.filter(({gear})=>!excluded.has(String(gear.inven_index)));
    const totalGold=rows=>rows.reduce((sum,e)=>sum+e.rule.options[mode.value].gold,0);
    const confirm=button('确认并分解所选',guarded(async()=>{
      const rows=selected(candidates());
      if(busy()||!rows.length||rows.length>10000)return;
      const ids=rows.map(({gear})=>String(gear.inven_index));
      const expected=Object.fromEntries(rows.map(({gear})=>[String(gear.inven_index),gear._equipment.fingerprint]));
      const params={ids,expected,mode:mode.value,max_grade:scope.value,include_exclusive:includeDuplicates.checked,gold_estimate:totalGold(rows)};
      close();
      await flow('equipment_salvage',params);
    }),{class:'button danger','data-equipment-cleanup':'confirm'});
    function updateTotals(rows){
      const chosen=selected(rows),rewards={};
      const duplicates=chosen.filter(({rule})=>rule.exclusive_duplicate).length;
      for(const {rule} of chosen){
        for(const [key,count] of Object.entries(rule.options[mode.value].rewards))rewards[key]=(rewards[key]||0)+count;
      }
      totals.textContent='已选 '+chosen.length+' / '+rows.length+' 件'+(includeDuplicates.checked?'（重复专武 '+duplicates+' 件）':'')+
        ' · 预计金币 '+totalGold(chosen).toLocaleString('zh-CN')+
        (chosen.length?' · '+rewardText(rewards):'')+(chosen.length>10000?' · 每次最多处理 10,000 件':'');
      confirm.disabled=busy()||!chosen.length||chosen.length>10000;
    }
    function draw(){
      const rows=candidates(),pages=Math.max(1,Math.ceil(rows.length/pageSize));
      page=Math.min(page,pages-1);
      list.replaceChildren(rows.length?table(['装备','强化等级','预计金币','预计回收'],rows.slice(page*pageSize,(page+1)*pageSize).map(({gear,rule})=>{
        const id=String(gear.inven_index),name=named(gear),level=gear.base_info?.level||0,plan=rule.options[mode.value];
        const input=node('input',{type:'checkbox',checked:!excluded.has(id),'aria-label':'回收 '+name,'data-equipment-cleanup-id':id});
        input.onchange=()=>{input.checked?excluded.delete(id):excluded.add(id);updateTotals(rows);};
        const label=gear._equipment.rarity+' · '+name+(rule.exclusive_duplicate?' · 重复专武':'');
        return [node('label',{class:'daily-option'},[input,label]),
          '+'+level+(plan.level>level?' → +'+plan.level:''),plan.gold.toLocaleString('zh-CN'),rewardText(plan.rewards)];
      })):empty('当前范围没有可分解的装备。'));
      pageInfo.textContent='第 '+(page+1)+' / '+pages+' 页';
      previous.disabled=page===0;next.disabled=page+1===pages;
      updateTotals(rows);
    }
    mode.onchange=scope.onchange=includeDuplicates.onchange=()=>{page=0;draw();};
    draw();
    return node('div',{},[
      node('div',{class:'form-grid'},[field('回收方式',mode),field('普通装备稀有度',scope)]),
      node('label',{class:'daily-option'},[includeDuplicates,'专武保留一件，加入其余重复件']),
      node('p',{class:'help',text:'按角色和专武系列比较稀有度、品质、强化等级和评分，保留最优一件。勾选后其余可分解专武按所选回收方式处理，各稀有度均可纳入。'}),
      node('p',{class:'help',text:'自动保留 '+protectedCount+' 件装备。所有穿戴、锁定、保护、标记、预设与竞技场用装均保留，魔兽装备和普通 UR III／IV 也会保留。'}),
      totals,list,node('div',{class:'pager'},[pageInfo,previous,next]),
      node('p',{class:'help',text:'分解后无法找回。已达到目标等级的装备直接分解。金币以服务器实扣为准，资源不足时保留剩余装备。'}),
      node('div',{class:'actions'},[confirm,button('取消',close)])
    ]);
  });
}

function dispatchPage(d){
  if(d.manage_available&&typeof dispatchManagePanel==='function')return dispatchManagePanel(d);
  const active=response(d,'DispatchInfo','dispatch_info');
  const chars=selectOptions(d.characters||[],c=>c.name+' · 天赋 '+c.level+' · 每次催化剂 '+(c.catalyst_per_dispatch??'未确认')+(c.needs_healing?' · 执行前补血':''),c=>c.index);
  const choices=node('div',{class:'task-grid'}),details=node('p',{class:'help'}),cost=node('p');
  const start=button('开始所选派遣',guarded(()=>flow('dispatch_start',{character:chars.value,ids:[...choices.querySelectorAll('input:checked')].map(e=>e.value)})),{class:'button primary',disabled:true});
  const draw=()=>{
    const char=(d.characters||[]).find(c=>c.index===chars.value);
    const options=char?.options||[];
    const update=()=>{
      const selected=[...choices.querySelectorAll('input:checked')];
      const all=selected.every(e=>options.find(o=>String(o.id)===e.value)?.eligibility?.available===true);
      start.disabled=busy()||d.stale||!selected.length||!all;
      cost.textContent='本次预计消耗：催化剂 '+(char?.catalyst_per_dispatch==null?'未确认':char.catalyst_per_dispatch*selected.length);
    };
    choices.replaceChildren(...options.map(r=>node('label',{class:'task-choice'},[
      node('input',{type:'checkbox',value:String(r.id),disabled:r.eligibility?.available!==true,onchange:update}),
      node('span',{},[node('strong',{text:r.name+' · Lv.'+r.level}),node('small',{text:({running:'派遣中',claimable:'已完成待领取',ready:'当前天赋可选',missing_state:'状态待补查'}[r.state]||r.state)+(r.end_time?' · 结束 '+new Date(Number(r.end_time)).toLocaleString('zh-CN'):'' )}),
        ...(r.eligibility?.reason?[node('small',{text:r.eligibility.reason})]:[])])
    ])));
    details.textContent=char?.eligibility?.reason||d.eligibility?.reason||'执行前重新核对当前天赋、目标与催化剂；已在派遣或尚未领取的对象不可重复开始。';
    update();
  };
  chars.addEventListener('change',draw);draw();
  return section('当前派遣与重新派遣',[
    cmd('领取所有已完成派遣','dispatch_claim',{}, {disabled:busy()||!active.some(x=>Number(x.end_time)>0&&Number(x.end_time)<=Number(d.server_time))}),
    field('具有派遣天赋的持有角色',chars),choices,cost,start,details,
    node('p',{class:'help',text:'候选目标与费用来自当前派遣响应和客户端天赋规则；余额快照会标明来源，缺少实时催化剂时不授权扣费。'})]);
}
let adventureCategory='狩猎';
function resourceSummary(d){return section('免费与可堆叠资源',[node('div',{class:'cards'},(d.resources||[]).map(r=>node('article',{class:'card'},[
  node('div',{class:'entity-label'},[gameIcon({kind:'currency',id:r.type}),node('strong',{text:r.name+' '+r.count+' / '+r.max})]),
  ...(r.freshness?[node('p',{class:'help',text:r.source+' · 观察于 '+new Date(r.freshness.observed_at).toLocaleString('zh-CN')})]:[]),
  node('p',{text:r.recovery+(r.next_recovery_time?' · 下次 '+new Date(Number(r.next_recovery_time)).toLocaleString('zh-CN'):' · 已达当前恢复上限')}),
  node('div',{class:'entity-label'},[gameIcon({kind:'currency',id:r.stack_type}),node('strong',{text:r.stack_name+' '+(r.stack_count??'未确认')})]),
  node('p',{class:'help',text:r.stack_source+'；'+r.expiry}),node('p',{class:'help',text:'本入口仅使用当前前查确认的免费资源；可堆叠余额尚无独立 HTTP 实时查询，不按旧快照授权支付。'})
])))]);}
function packStoryPanel(d){
  const story=d.pack_story,pack=story?.selected, stage=pack?.stage;
  const quick=pack?.quick;
  const packs=story?.packs||[], kinds={main:'主线卡带',event:'活动卡带',character:'角色卡带'};
  const groups=Object.entries(kinds).map(([kind,label])=>node('optgroup',{label},
    packs.filter(r=>(r.kind||'main')===kind).map(r=>node('option',{value:r.id,text:r.name,selected:r.id===pack?.id}))));
  const selection=node('select',{'aria-label':'选择剧情卡带'},groups.filter(g=>g.children.length));
  const inspect=button('查看所选剧情',guarded(()=>flow('panel',{feature:'adventure',pack_id:selection.value})),
    {disabled:true,'data-pack-story':'inspect'});
  selection.onchange=()=>{inspect.disabled=busy()||d.stale||!selection.value||selection.value===String(pack?.id);};
  selection.onchange();
  return section('主线与活动卡带剧情',[...(packs.length?[node('div',{class:'actions'},[field('剧情卡带',selection),inspect])]:[]),
    ...(pack?[node('p',{text:'所选卡带 · '+pack.name}),
    ...(pack.difficulties?.length?[node('div',{class:'actions','aria-label':'卡带各难度通关状态'},pack.difficulties.map(level=>
      badge(level.label+' · '+(level.complete?'已通关':level.current?'当前难度':'未记录通关'),level.complete?'green':level.current?'purple':'')))]:[]),
    ...(quick?[node('div',{class:'actions'},[
      button('一键挑战困难与超困难',()=>confirmWorkflow('快速挑战卡带',
        pack.name+' · '+quick.remaining.join(' → ')+'。按敌方属性套用你保存的克制预设。',
        'pack_story_quick',{pack_id:pack.id}),
        {disabled:busy()||d.stale||!quick.available,'data-pack-story':'quick'}),
      node('span',{class:'help',text:quick.reason||quick.remaining.join(' → ')})
    ])]:[]),
    ...(stage?[node('p',{text:stage.name+' · '+stage.current+' / '+stage.target}),
      node('p',{class:'help',text:stage.reason}),
      button('预览推进当前阶段',()=>confirmWorkflow('推进卡带剧情',pack.name+' · '+stage.name,
        'pack_story_clear',{pack_id:pack.id,quest_id:stage.id,expected:stage.expected}),
        {disabled:busy()||d.stale||!stage.ready,'data-pack-story':'clear'})]:
      [empty(pack.complete?'该卡带普通剧情已通关。':'服务器未返回当前进行中的普通剧情。')])]:
    [empty(story?.reason||'刷新后显示已持有卡带和当前剧情。')]),
    ...(packs.length?[searchableTable(['卡带','已完成阶段','进度'],
      packs.map(r=>[r.name,r.cleared,r.retry?'重试中':r.complete?'已通关':'进行中']))]:[])
  ]);
}
function eventStoryCards(rows, advance, emptyText){
  if(!rows.length)return empty(emptyText);
  const date=value=>new Date(Number(value)).toLocaleString('zh-CN');
  return node('div',{class:'cards'},rows.map(r=>node('article',{class:'card event-story'},[
    node('h3',{text:r.name}),badge(r.complete?'已完成':r.available?'可推进':r.reason,r.complete?'green':r.available?'purple':''),
    node('p',{class:'help',text:'开放 '+date(r.start_time)+' · 截止 '+date(r.end_time)}),
    ...(r.rewards?.length?[node('p',{text:r.rewards.map(x=>x.name+' × '+x.count).join('、')})]:[]),
    advance(r)
  ])));
}
function eventPackStoryPanel(d){
  const story=d.event_pack_story;
  return section('限时活动剧情',[eventStoryCards(story?.stories||[],r=>
    button('预览推进本章',()=>confirmWorkflow('推进活动卡带剧情',r.name,'event_story',
      {uid:r.uid,group_id:r.group_id,id:r.id}),
      {disabled:busy()||d.stale||r.complete||!r.available,'data-event-pack-story':r.uid}),
    story?.reason||'当前没有可查看的限时活动剧情。')]);
}
function adventurePage(d){
  const list=node('div',{class:'cards'}),count=numberInput(1,1,100),tabs=node('div',{class:'category-tabs adventure-tabs',role:'tablist','aria-label':'副本类型'}),stock=node('div');
  const draw=()=>{
    for(const t of tabs.children){const active=t.dataset.category===adventureCategory;t.classList.toggle('selected',active);t.setAttribute('aria-selected',String(active));}
    stock.replaceChildren();
    if(adventureCategory==='属性石'){
      const stones=(d.stones||[]).map(r=>node('div',{class:'reward-item'},[
        gameIcon(r),node('div',{},[node('strong',{text:named(r)}),node('span',{text:Number(r.count).toLocaleString()})])
      ]));
      stock.append(section('当前属性石库存',[node('div',{class:'stone-inventory'},stones)]));
    }
    list.replaceChildren(...d.hunts.filter(h=>h.category===adventureCategory).map(h=>{
      const gate=h.eligibility,requested=Number(count.value),need=h.ap*requested;
      const enough=gate?.available===true&&Number.isInteger(requested)&&requested>=1&&requested<=gate.max_count;
      const reason=!gate?'资格模型待刷新，请先同步本页':gate.reason||(!enough?'本次次数超过当前免费资源可执行上限 '+gate.max_count:'');
      return node('article',{class:'card'},[node('div',{class:'card-head'},[gameIcon(h.reward||{}),node('div',{},[node('h3',{text:h.name}),node('small',{text:h.category+' · '+['普通','困难','超困难'][h.difficulty]})])]),...(h.bonus_rate?[badge('今日奖励 +'+h.bonus_rate+'%','green')]:[]),node('p',{text:'每次 '+h.ap+' '+(h.cost_name||'待确认资源')+' · 关卡 '+h.group_id+':'+h.id}),node('p',{text:'本次预计消耗：免费'+(h.cost_name||'资源')+' × '+need}),...(reason?[node('p',{class:'help',text:reason})]:[]),button('扫荡',guarded(()=>flow('hunt',{group_id:h.group_id,id:h.id,count:count.value})),{disabled:busy()||d.stale||!enough||state.syncStatus?.adventure?.state==='failed'})]);
    }));
  };
  for(const category of ['狩猎','金币','经验','属性石']){
    const rate=Math.max(0,...d.hunts.filter(h=>h.category===category).map(h=>h.bonus_rate||0));
    tabs.append(button(category+(rate?' · +'+rate+'%':''),()=>{adventureCategory=category;draw();},{role:'tab','data-category':category}));
  }
  const bonuses=['金币','经验'].map(c=>{const n=Math.max(0,...d.hunts.filter(h=>h.category===c).map(h=>h.bonus_rate||0));return c+(n?' +'+n+'%':' 无加成');}).join(' · ');
  draw();
  count.addEventListener('input',draw);
  return node('div',{},[...(d.pack_story?[packStoryPanel(d)]:[]),...(d.event_pack_story?[eventPackStoryPanel(d)]:[]),resourceSummary(d),section('副本扫荡',[tabs,node('div',{class:'bonus-strip',text:(d.bonus_day||'服务器当前日期')+' · '+bonuses}),field('扫荡次数',count),node('p',{class:'help',text:(d.bonus_source||'请刷新状态读取加成日程')+'。执行前后台核对恢复时钟、通关资格和当前资源；不购买资源。'})]),stock,list]);
}
let activityTab='stories';
function activitiesPage(d){
  const date=value=>new Date(Number(value)).toLocaleString('zh-CN');
  const tabs=node('div',{class:'event-tabs',role:'tablist','aria-label':'活动内容'}),content=node('div',{'data-event-content':true});
  const labels={stories:'活动剧情',battles:'普通 / 挑战战斗',hunts:'魔兽狩猎',missions:'活动任务',rewards:'活动奖励',shops:'活动商店',minigames:'活动小游戏'};
  const buttons=new Map();
  function battles(){
    const combat=d.combat||{};
    return (combat.stages||[]).length?node('div',{},[
      node('p',{class:'help',text:'按敌方属性自动选择具有净克制优势的有效普通预设，沿用预设站位、顺序和已持有装备；套用并核对后挑战。无合适预设时停止，扫荡不换队。'}),
      node('div',{class:'cards'},combat.stages.map(r=>node('article',{class:'card event-battle','data-event-battle':r.id},[
        node('h3',{text:r.name}),badge(r.complete?'已通关':r.available?'可挑战':r.reason,r.complete?'green':r.available?'purple':''),
        node('p',{text:'建议战力 '+r.power+' · 免费活动次数 × '+r.cost}),
        ...(r.enemy_elements?.length?[node('p',{text:'敌方属性：'+r.enemy_elements.map(e=>e.name+' × '+e.count).join('、')+' · 克制属性：'+(r.counter_elements||[]).join('、')})]:[]),
        ...(r.team_selection?[node('p',{class:'help',text:'自动预设 '+(r.team_selection.slot+1)+' · '+r.team_selection.name+'（执行前重新读取核对）'+(r.team_selection.unavailable_equipment_slots?' · '+r.team_selection.unavailable_equipment_slots+' 个旧装备引用按客户端视为空槽':'')})]:[]),
        ...(r.team_reason?[node('p',{class:'help',text:r.team_reason})]:[]),
        node('p',{text:'挑战奖励 '+(r.challenges||[]).length+' / '+(r.challenge_count??'—')}),
        ...(r.challenge_goals?.length?[node('ul',{},r.challenge_goals.map((goal,index)=>node('li',{text:((r.challenges||[]).includes(index)?'✓ ':'')+goal})))]:[]),
        node('p',{class:'help',text:r.reason||'本场不使用累积活动次数；结果、进度和费用会在结算后核对。'}),
        cmd(r.complete?'再次挑战一场':'挑战一场','event_battle',{uid:r.uid,id:r.id},{disabled:busy()||!r.available||!combat.supported||r.team_available===false}),
        ...(r.sweepable?[cmd('扫荡一次','event_sweep',{uid:r.uid,id:r.id,count:1},{disabled:busy()})]:[node('small',{class:'help',text:r.sweep_reason||'满足条件后可扫荡'})]),
      ])))
    ]):empty('当前没有可游玩的活动战斗日程。');
  }
  function hunts(){
    return (d.combat?.hunts||[]).length?node('div',{class:'cards'},d.combat.hunts.map(r=>node('article',{class:'card monster-hunt','data-monster-hunt':r.id},[
      node('h3',{text:r.name+' · Lv.'+(r.level??'—')}),node('p',{class:'help',text:'赛季 '+r.season+' · 截止 '+date(r.end_time)}),
      node('p',{text:'当前等级最高伤害 '+r.highest_damage+' · 今日最高 '+r.daily_damage}),
      node('p',{text:(r.teams||[]).map(t=>'第 '+t.team+' 队 '+t.count+' 人').join(' / ')||'尚未保存魔兽队伍'}),
      node('p',{class:'help',text:'沿用游戏中保存的魔兽队伍和服装队列，当前队伍倒地后按顺序接力。'}),
      ...(r.costume_ban?.length?[node('p',{class:'help',text:'本期禁用服装：'+r.costume_ban.join('、')})]:[]),
      ...(r.burst_ban?.length?[node('p',{class:'help',text:'本期禁用爆发：'+r.burst_ban.join('、')})]:[]),
      node('p',{class:'help',text:r.reason||'练习不推进正式进度；正式挑战会提交本场实际计算的伤害和结算。'}),
      node('div',{class:'actions'},[
        cmd('练习一场','monster_hunt',{id:r.id,season:r.season,practice:true},{disabled:busy()||!r.available||!d.combat?.supported}),
        cmd('正式挑战一场','monster_hunt',{id:r.id,season:r.season,practice:false},{disabled:busy()||!r.available||!d.combat?.supported}),
      ])
    ]))):empty('当前没有开放的魔兽狩猎赛季。');
  }
  function stories(){
    return eventStoryCards(d.stories||[],r=>cmd('完成本节并领取剧情奖励','event_story',{uid:r.uid},
      {disabled:busy()||d.stale||r.complete||!r.available}),'本期没有服务器已排期的活动剧情。');
  }
  function missions(){
    const groups=new Map();for(const r of d.missions||[]){const key=r.event_id+':'+r.group_id;if(!groups.has(key))groups.set(key,[]);groups.get(key).push(r);}
    return groups.size?node('div',{},[cmd('领取全部达标活动任务','events'),...[...groups.values()].map(rows=>section(rows[0].event_name,[
      searchableTable(['任务','进度','状态'],rows.map(r=>[r.name,(r.value??'待同步')+' / '+(r.target??'?'),r.complete?'已领取':r.claimable?'可领取':r.reason||'进行中'])),
      cmd('领取本组达标任务','event',{event_id:rows[0].event_id,group_id:rows[0].group_id},{disabled:busy()||!rows.some(r=>r.claimable)})
    ]))]):empty('当前没有活动任务。');
  }
  function shops(){
    return (d.shops||[]).length?node('div',{},d.shops.map(shop=>section(shop.name,[node('p',{class:'help',text:shop.reason||('兑换截止 '+date(shop.end_time))}),
      node('div',{class:'cards'},shop.products.map(p=>{
        const count=numberInput(1,1,Math.max(1,p.max_count)),cost=node('p',{'data-shop-cost':true}),buy=button('兑换',guarded(()=>flow('event_shop_buy',{uid:shop.uid,group_id:p.group_id,id:p.id,sale_group:p.sale_group,count:count.value})),{'data-shop-buy':p.id});
        const draw=()=>{const n=Number(count.value);cost.textContent='合计消耗 '+p.price.name+' × '+(Number.isSafeInteger(n)?n*p.price.count:'—');buy.disabled=busy()||!p.available||!Number.isSafeInteger(n)||n<1||n>p.max_count;};count.addEventListener('input',draw);draw();
        return node('article',{class:'card event-product'},[node('h3',{text:p.name}),node('p',{text:'单价 '+p.price.name+' × '+p.price.count}),node('p',{class:'help',text:'已购 '+p.bought+' · 剩余 '+(p.remaining??'不限')+(p.stock!=null?' · 可用 '+p.stock:' · 支付前核对当前钱包')}),field('兑换数量',count),cost,node('p',{class:'help',text:p.reason||'执行前重新核对日程、费用和限购'}),buy]);
      }))
    ]))):empty('当前没有开放兑换的活动商店。');
  }
  function minis(){
    const pending=(d.unsupported_minigames||[]).map(m=>section(m.name,[badge('尚未适配','amber'),node('p',{text:m.reason}),node('p',{class:'help',text:'截止 '+date(m.end_time)})]));
    for(const b of d.boards||[])pending.push(section(b.name,[
      node('p',{text:'当前格 '+(b.position??'起点')+' · 完成 '+b.laps+' 圈'}),
      node('p',{text:b.reason||('一次消耗 '+b.cost+' × '+b.token)}),
      button('预览走一次',()=>confirmWorkflow(b.name,'消耗 '+b.cost+' × '+b.token+'，走一次。',
        'event_board_play',{uid:b.uid,cost:b.cost,cost_type:b.cost_type,cost_id:b.cost_id}),
        {disabled:busy()||d.stale||!b.available,'data-board-play':b.uid})
    ]));
    return (d.minigames||[]).length||pending.length?node('div',{},[...pending,...(d.minigames||[]).map(m=>{
      const elements=[node('p',{class:'help',text:'截止 '+date(m.end_time)}),node('p',{text:m.cost?'可用 '+m.cost.name+' × '+m.stock+' · 每次消耗 '+m.cost.count:m.reason})];
      if(m.kind==='roulette'){
        const count=numberInput(1,1,Math.max(1,m.max_count)),run=button('使用活动道具转动',guarded(()=>flow('event_mini',{uid:m.uid,mini_action:'paid',count:count.value,cell:0})),{'data-mini-paid':m.uid});
        const draw=()=>{run.disabled=busy()||!Number.isSafeInteger(Number(count.value))||Number(count.value)<1||Number(count.value)>m.max_count;};count.addEventListener('input',draw);draw();
        elements.push(node('p',{text:'免费剩余 '+(m.free??'待确认')+' · 累计 '+(m.tries??'—')+' 次'+(m.pity?' · 特别奖励保底 '+m.pity+' 次':'')+(m.special_received?' · 特别奖励已获得':'')}),node('div',{class:'actions'},[cmd('免费转动一次','event_mini',{uid:m.uid,mini_action:'free',count:1,cell:0},{disabled:busy()||!(m.free>0)}),field('转动次数',count),run]),...(m.rewards?.length?[table(['转盘奖励','数量','当前概率'],m.rewards.map(r=>[r.name,r.count,(100*r.probability/m.rewards.reduce((n,x)=>n+x.probability,0)).toFixed(4)+'%']))]:[]),...(m.milestones?.length?[table(['累计次数','自动发放奖励','进度'],m.milestones.map(r=>[r.required,r.name+' × '+r.count,r.reached?'已达成':'未达成']))]:[]));
      }else{
        const board=node('div',{class:'event-board','data-mini-kind':m.kind,style:'--board-columns:'+Math.min(10,Math.max(1,m.columns||5))},(m.cells||[]).map(c=>m.kind==='puzzle'?button(c.opened?'✓ '+c.value:String(c.value),guarded(()=>flow('event_mini',{uid:m.uid,mini_action:'paid',count:1,cell:c.id})),{disabled:busy()||c.opened||!m.available,title:c.reward,class:'event-cell'+(c.opened?' opened':''),'data-puzzle-cell':c.id}):node('div',{class:'event-cell'+(c.opened?' opened':''),text:(c.opened?'✓ ':'')+c.value})));
        elements.push(node('p',{text:'已完成 '+(m.clear_count??'—')+' 轮 · 本板已开 '+(m.cells||[]).filter(c=>c.opened).length+' / '+(m.cells||[]).length}),board,
          node('div',{class:'actions'},[cmd(m.kind==='puzzle'?'按当前道具开启 '+m.max_count+' 格':'随机开启 '+m.max_count+' 格','event_mini',{uid:m.uid,mini_action:'paid',count:Math.max(1,m.max_count||0),cell:0},{disabled:busy()||!m.available}),...(m.kind==='bingo'?[cmd('随机开启一格','event_mini',{uid:m.uid,mini_action:'paid',count:1,cell:0},{disabled:busy()||!m.available})]:[cmd('领取完本轮后换下一板','event_mini',{uid:m.uid,mini_action:'renew',count:1,cell:0},{disabled:busy()||!m.can_renew})])]));
      }
      elements.push(node('p',{class:'help',text:m.reason||'只消耗本期小游戏道具；结果和奖励以服务器返回及后查为准。'}));
      return section({roulette:'活动转盘',puzzle:'活动拼图',bingo:'活动宾果'}[m.kind],elements);
    })]):empty('本期没有开放的活动小游戏。');
  }
  function draw(){
    for(const [id,b] of buttons){b.setAttribute('aria-selected',String(id===activityTab));b.classList.toggle('active',id===activityTab);}
    if(activityTab==='stories')content.replaceChildren(stories());
    else if(activityTab==='battles')content.replaceChildren(battles());
    else if(activityTab==='hunts')content.replaceChildren(hunts());
    else if(activityTab==='missions')content.replaceChildren(missions());
    else if(activityTab==='shops')content.replaceChildren(shops());
    else if(activityTab==='minigames')content.replaceChildren(minis());
    else content.replaceChildren(section('活动奖励领取',[cmd('领取当前登录与活动签到奖励','attendance'),cmd('领取达标活动任务奖励','events'),node('p',{class:'help',text:'剧情奖励和小游戏奖励随对应操作发放；商店兑换在活动商店中选择。'}),searchableTable(['签到活动','累计天数','奖励','状态'],(d.rewards||[]).map(r=>[r.name,r.day,r.reward+' × '+r.count,r.claimed?'已领取':'等待服务器签到资格']))]));
  }
  for(const [id,label] of Object.entries(labels)){const b=button(label,()=>{activityTab=id;draw();},{role:'tab','data-event-tab':id});buttons.set(id,b);tabs.append(b);}draw();
  return node('div',{},[node('div',{class:'cards event-hubs'},(d.hubs||[]).map(h=>node('article',{class:'card'},[node('h3',{text:h.name}),badge(h.playing?'游玩开放中':'游玩已结束 · 兑换期',h.playing?'green':''),node('p',{class:'help',text:'游玩截止 '+date(h.play_end_time)+' · 领奖兑换截止 '+date(h.end_time)})]))),tabs,content,...(d.combat?.errors||[]).map(error=>node('p',{class:'help',text:error})),node('p',{class:'help',text:d.combat?.reason||'活动日程以服务器时间为准。'})]);
}
function rewardsPage(d){
  return node('div',{},[routineAuditPanel(d),section('每日 / 每周任务',[node('div',{class:'actions'},[cmd('领取每日任务与阶段奖励','daily'),cmd('领取每周任务与阶段奖励','weekly'),cmd('领取登录奖励','attendance')]),searchableTable(['任务','组','进度','服务端完成标记'],(d.missions||[]).map(m=>[labelCell(m.name,m.id),m.group_type===0?'每日':m.group_type===1?'每周':'其他',m.value+' / '+(m.target??'?'),m.complete?'是':'否']))]),section('通行证任务与奖励',[node('div',{class:'actions'},[cmd('领取当前全部通行证','passes'),cmd('领取活动与通行证任务','events')]),node('div',{class:'cards'},(d.passes||[]).map(p=>node('article',{class:'card'},[node('h3',{text:p.name}),node('p',{text:'等级 '+(p.level??'—')+' · 经验 '+p.exp+' · '+(p.premium?'高级已激活':'基础')+' · ID '+p.id}),node('p',{class:'help',text:p.reason||('当前可领取 '+(p.claimable||[]).length+' 项奖励')}),cmd('领取此通行证','pass',{pass_id:p.id},{disabled:busy()||!p.claimable?.length})])))]),section('当前活动任务',[cmd('领取全部当前活动任务','events'),node('div',{class:'cards'},(d.events||[]).map(e=>node('article',{class:'card'},[node('h3',{text:'活动 '+e.event_id}),node('p',{text:'任务组 '+e.group_id}),node('p',{class:'help',text:e.reason||('当前可领取 '+e.claimable+' 项')}),cmd('领取本组任务','event',{event_id:e.event_id,group_id:e.group_id},{disabled:busy()||!e.unlocked||!e.claimable})]))),node('p',{class:'help',text:'活动资格结合当前日程、开放日、任务进度和新手阶段；未开放或无达标任务时禁用。'})])]);
}
function arenaPlanPreview(free,persistent,multiplier,budget){
  if(!Number.isSafeInteger(multiplier)||multiplier<1||multiplier>40||!Number.isSafeInteger(budget)||budget<0)return null;
  if(!Number.isSafeInteger(free)||free<0||budget>0&&(!Number.isSafeInteger(persistent)||persistent<budget))return null;
  const battles=Math.floor((free+budget)/multiplier),total=battles*multiplier;
  return {battle_count:battles,total_tickets:total,free_tickets_to_use:Math.min(free,total),persistent_tickets_to_use:Math.max(0,total-free),remainder:free+budget-total};
}
function arenaPage(d){
  const gate=d.eligibility,options=d.arena_options||d.arena_plan||{};
  const user=d.responses?.PvpBattleUserInfo?.base_info||{};
  const resource=(d.resources||[]).find(r=>r.type===15);
  const freeValue=options.available_free_tickets??gate?.available_free_tickets??resource?.count;
  const stackValue=options.available_persistent_tickets??resource?.stack_count;
  const free=freeValue==null?null:Number(freeValue),persistent=stackValue==null?null:Number(stackValue);
  const maxMultiplier=Number(options.max_multiplier)||40;
  const knownStack=Number.isSafeInteger(persistent)&&persistent>=0;
  const maxBudget=knownStack?Math.min(persistent,10000):0;
  arenaSelection.tickets=Math.min(maxMultiplier,Math.max(1,arenaSelection.tickets));
  arenaSelection.persistent_tickets=Math.min(maxBudget,arenaSelection.persistent_tickets);
  const multiplier=numberInput(arenaSelection.tickets,1,maxMultiplier);
  multiplier.setAttribute('aria-label','竞技场倍率');multiplier.setAttribute('data-arena','multiplier');multiplier.step='1';
  const budget=numberInput(arenaSelection.persistent_tickets,0,maxBudget);
  budget.setAttribute('aria-label','持久竞技场券预算');budget.setAttribute('data-arena','persistent-budget');budget.step='1';budget.disabled=!knownStack;
  const slider=node('input',{type:'range',min:0,max:maxBudget,step:1,value:arenaSelection.persistent_tickets,'aria-label':'持久竞技场券预算滑块','data-arena':'persistent-slider',disabled:!knownStack});
  const preview=node('p',{class:'arena-plan','data-arena':'plan','aria-live':'polite'});
  const warning=node('p',{class:'help','data-arena':'warning'});
  const params=()=>({tickets:Number(multiplier.value),persistent_tickets:Number(budget.value)});
  const single=button('按所选倍率挑战一场',guarded(()=>flow('arena',params())),{'data-arena':'single'});
  const batch=button('一键连续挑战',guarded(()=>flow('arena_batch',params())),{class:'button primary','data-arena':'batch'});
  const baseEligible=options.match_conditions_available??gate?.match_conditions_available??gate?.available===true;
  const labels={available:'当前可匹配',unavailable:'当前条件不足',missing_state:'资格数据待补查',unsupported:'当前机制未支持',reconciliation_required:'当前对局待核对'};
  const status=badge(labels[gate?.status]||'等待资格查询',gate?.available&&!d.stale?'green':'amber');
  function draw(){
    const p=params(),plan=multiplier.value!==''&&budget.value!==''&&p.tickets<=maxMultiplier&&p.persistent_tickets<=maxBudget?arenaPlanPreview(free,persistent,p.tickets,p.persistent_tickets):null;
    if(plan){
      arenaSelection.tickets=p.tickets;arenaSelection.persistent_tickets=p.persistent_tickets;
      slider.value=String(p.persistent_tickets);
      preview.textContent='预计 '+plan.battle_count+' 场 · 每场 '+p.tickets+' 倍 · 消耗免费券 '+plan.free_tickets_to_use+' 张、持久券 '+plan.persistent_tickets_to_use+' 张 · 授权范围内余票 '+plan.remainder+' 张';
    }else preview.textContent='请输入有效的整数倍率和持久券预算；余额未确认时请同步本页。';
    const reason=d.stale?'资格快照已失效，请同步本页。':!baseEligible?gate?.reason||'资格尚未确认，请同步本页。':!plan?'':!plan.battle_count?'授权门票不足所选倍率，请降低倍率或增加持久券预算。':'';
    warning.textContent=reason;
    const disabled=busy()||d.stale||!baseEligible||!plan||!plan.battle_count;
    single.disabled=!!disabled;batch.disabled=!!disabled;
    if(baseEligible&&!d.stale){status.textContent=plan?.battle_count?'当前可匹配':'当前条件不足';status.className='badge '+(plan?.battle_count?'green':'amber');}
  }
  multiplier.addEventListener('input',draw);budget.addEventListener('input',draw);
  slider.addEventListener('input',()=>{budget.value=slider.value;draw();});draw();
  const latest=state.jobs.find(j=>['arena','arena_batch','arena_resume'].includes(j.name)&&j.state!=='running');
  const summary=latest?.result?.batch_summary||latest?.result?.data?.batch_summary||latest?.batch_summary;
  return node('div',{},[resourceSummary(d),section('普通竞技场',[
    status,
    node('p',{'data-arena':'rank',text:'当前 VP '+(user.vp??'未确认')+' · '+(d.rank_progress?.label||'段位待同步')+' · 胜 '+(user.win_count??'未确认')+' / 负 '+(user.lose_count??'未确认')}),
    node('p',{text:'免费券 '+(free??'未确认')+' 张 · 持久券 '+(persistent??'未确认')+' 张'+(knownStack&&!options.persistent_balance_current?'（登录快照，执行前刷新）':'')}),
    node('div',{class:'form-grid'},[field('每场倍率（1～'+maxMultiplier+'）',multiplier),field('本次持久券预算（默认 0）',node('div',{class:'arena-budget'},[slider,budget]))]),
    node('p',{class:'help',text:'默认只使用免费券。持久券滑块与输入框联动；选择大于 0 的预算后，执行时会刷新登录确认余额。免费券优先，场数向下取整，尾票保留；不会购买门票。'}),
    preview,warning,
    ...(gate?.missing_state?.length?[node('p',{class:'help',text:'需要补查：'+gate.missing_state.join('、')})]:[]),
    node('div',{class:'actions'},[
      ...(state.recovery?.operation==='arena'?[button('核对当前对局状态',guarded(()=>prepare('action','arena_check')),{disabled:!!state.active||!state.login?.authenticated})]:[]),
      ...(state.recovery?.operation==='arena'&&state.recovery?.can_resume?[button(state.recovery.resume_label||'继续当前对局',guarded(()=>prepare('action','arena_resume')),{disabled:!!state.active||!state.login?.authenticated})]:[]),
      batch,single]),
    node('p',{class:'help',text:'连续挑战逐场匹配、计算、结算并核对，再开始下一场。可在顶部停止；当前场完成后不再新开。异常时保存当前对局供恢复。'}),
    node('p',{class:'help',text:'客户端要等首回合播放结束并完成战斗验证才开放跳过；这里直接计算整场，不播放回合动画，因此实际等待更短，结算仍需通过服务器战斗验证。'}),
    ...(summary?[node('p',{class:'arena-plan',text:'最近连续挑战：完成 '+summary.completed_battles+' / '+summary.planned_battles+' 场 · 免费券 '+summary.free_used+' 张 · 持久券 '+summary.persistent_used+' 张'+(summary.stopped?' · 已停止':'')})]:[]),
    ...(latest?[node('p',{class:latest.state==='failed'?'error':'help',text:'最近对局：'+(latest.error||latest.result?.validation||'查看操作记录中的后查与资源变化')})]:[]),
    node('details',{class:'query-block'},[node('summary',{text:'当前战队、战绩与资格证据'}),genericPanel(d),structured(gate||{})])])]);
}
function genericPanel(d){const wrap=node('div',{class:'query-panels'});for(const [name,value] of Object.entries(d.responses||{})){const details=node('details',{class:'query-block'},node('summary',{text:state.meta.routes.find(r=>r.name===name)?.label||name}));details.append(structured(value));wrap.append(details);}return wrap;}
function structured(value,depth=0){
  if(depth>5)return node('span',{text:'可在接口工具查看完整记录'});
  if(value===null||typeof value!=='object')return node('span',{text:String(value??'—')});
  if(Array.isArray(value)){if(!value.length)return empty('暂无记录');const slice=value.slice(0,100);if(value.every(x=>x&&typeof x==='object'&&!Array.isArray(x))){const keys=[...new Set(slice.flatMap(x=>Object.keys(x)))].filter(k=>k!=='_name');return node('div',{class:'table-scroll'},table(['名称',...keys],slice.map(x=>[x._name?entityLabel(x):'—',...keys.map(k=>typeof x[k]==='object'?structured(x[k],depth+1):String(x[k]??'—'))])));}return node('div',{},slice.map(x=>structured(x,depth+1)));}
  return node('dl',{class:'key-values'},Object.entries(value).filter(([k])=>k!=='_name').flatMap(([k,v])=>[node('dt',{text:state.meta.routes.find(r=>r.name===k)?.label||({level:'等级',exp:'经验',id:'配置 ID',engine_type:'战斗引擎',reward_info_bundle:'获得奖励',basic:'基础奖励',point:'积分',rank:'排名',is_season_reward:'赛季奖励',base_info:'基础信息',equip_info:'装备',costume_info:'服装',item_info:'道具',fish_info:'鱼',reward_info:'获得奖励',collected_fish:'获得鱼数量',gained_exp:'获得钓鱼经验',fishing_coin:'获得钓鱼币',auto_sell:'自动出售',fishing:'捕鱼装置'}[k])||k}),node('dd',{},structured(v,depth+1))]));
}
function rewardView(data){return node('div',{},[structured(data),node('p',{class:'help',text:'以上为本次实际返回与后查信息。完整请求和原始响应保存在本机私有证据目录。'})]);}

// Descriptor-backed nested forms keep the advanced API browser usable without
// hand-writing JSON. Native inventory selectors preserve the exact int64 string.
function routeControl(f,id,initial){
  if(f.repeated&&f.message==='ItemDBInfo'){
    const items=state.panels.equipment?.inventory?.items||state.panels.growth?.inventory?.items||state.snapshot?.items;
    if(items){const picker=materialPicker(items);picker.element.id=id;picker.element.readValue=()=>Object.entries(picker.value()).map(([index,count])=>{const item=items.find(i=>i.item_unique_id===index),allowed=new Set((f.fields||[]).map(x=>x.name));return Object.fromEntries([...Object.entries(item).filter(([k])=>allowed.has(k)),['item_count',count]]);});return picker.element;}
  }
  if(f.repeated){
    const list=node('div',{class:'nested-list'}),rows=[];
    const add=(v)=>{const inner=routeControl({...f,repeated:false},id+'-'+rows.length,v),row=node('div',{class:'nested-row'},[inner,button('移除',()=>{row.remove();rows.splice(rows.findIndex(r=>r.row===row),1);},{type:'button'})]);rows.push({row,inner});list.append(row);};
    const element=node('div',{id,class:'nested-control'},[list,button('＋ 添加一项',()=>add(undefined),{type:'button'})]);
    element.readValue=()=>rows.map(r=>r.inner.readValue()).filter(x=>x!==undefined);
    for(const v of Array.isArray(initial)?initial:[])add(v);return element;
  }
  if(f.message&&f.fields){
    const toggle=node('input',{type:'checkbox',checked:initial!==undefined}),children=node('div',{class:'nested-fields'}),controls=[];
    for(const child of f.fields){const control=routeControl(child,id+'-'+child.name,initial?.[child.name]);controls.push([child.name,control]);children.append(field(child.label+' · '+child.name,control));}
    const element=node('div',{id,class:'nested-control'},[node('label',{class:'actions'},[toggle,'填写此对象']),children]);
    children.hidden=!toggle.checked;toggle.onchange=()=>{children.hidden=!toggle.checked;};
    element.readValue=()=>toggle.checked?Object.fromEntries(controls.map(([k,c])=>[k,c.readValue()]).filter(([,v])=>v!==undefined)):undefined;return element;
  }
  let control;
  if(f.message)control=node('textarea',{id,placeholder:'此层协议未展开，填写 JSON 对象'});
  else if(f.type===8)control=selectOptions([{value:'',name:'不传'},{value:'true',name:'是'},{value:'false',name:'否'}],r=>r.name,r=>r.value);
  else if(f.options)control=selectOptions([{value:'',name:'不传'},...f.options],r=>r.name+(r.value!==''?' ('+r.value+')':''),r=>r.value);
  else control=node('input',{id,type:'text',placeholder:'留空使用协议默认值',autocomplete:'off'});
  control.id=id;if(initial!==undefined)control.value=f.message?JSON.stringify(initial):String(initial);
  control.readValue=()=>{const raw=control.value.trim();if(raw==='')return undefined;if(f.message)return JSON.parse(raw);if(f.type===8)return raw==='true';if([3,4,6,9,12,16,18].includes(f.type))return raw;const n=Number(raw);if(!Number.isFinite(n))throw Error(f.label+' 必须是数字');return n;};return control;
}
