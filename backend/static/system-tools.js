'use strict';

function systemPage(d){
  d=d||{};
  const versions=d.versions||{};
  const latest=state.jobs.find(j=>j.name==='version_check'&&j.state==='succeeded');
  const report=latest?.result?.data;
  const rows=[['客户端',versions.app_version||'未确认'],['资源',versions.bundle_version||'未确认'],
    ['本地数据标识',versions.data_version||'未确认'],['设计数据库',String((versions.design_files||[]).length)+' 个']];
  return node('div',{},[
    contentAdapterPanel(state.contentAdapter||{}),
    section('版本与适配检查',[table(['本地内容','版本'],rows),
      node('p',{class:'help',text:'检查官方维护接口中的客户端和资源版本，并校验已安装游戏程序集、设计数据与协议来源。更新提示会列出需要重新适配的项目。'}),
      cmd('检查官方版本','version_check',{}, {'data-version-check':true}),
      ...(report?[node('div',{'data-version-result':report.status},[
        badge(report.compatible?'当前版本一致':'需要检查适配',report.compatible?'green':'amber'),
        node('p',{text:'官方客户端 '+(report.official?.app_version||'未返回')+' · 资源 '+(report.official?.bundle_version||'未返回')}),
        ...(report.notices||[]).map(r=>node('p',{class:'help',text:r.message})),
        ...(report.guidance||[]).map(t=>node('p',{class:'help',text:t})),
        node('small',{text:'检查时间 '+report.checked_at})
      ])]:[])]),
    genericPanel(d)
  ]);
}

function contentAdapterPanel(info){
  const report=info.latest;
  const deployment=info.deployment;
  const localBusy=!!state.active||state.submitting||state.submissionUnknown||!!deployment?.pending;
  const blocked=localBusy||state.reconciliation||!!state.dailyRecovery||!!state.backgroundActive;
  const labels={PackTable:'卡带',PackEventStoryTable:'活动剧情',PackEventBattleTable:'活动挑战',
    MissionTable:'任务配置',EventMissionTable:'活动任务',EventRewardTable:'活动奖励',EventShopTable:'活动商店',
    GachaGroupTable:'卡池',GachaTable:'抽卡商品',GachaRateDisplayTable:'概率公示',CharTable:'角色形态',CostumeTable:'服装',
    MiniGameRouletteTable:'转盘',MiniGamePuzzleEventTable:'拼图',MiniGameBingoTable:'普通宾果',
    TacticsBingoTable:'塔罗战术宾果（配置）',TacticsBingoGroupTable:'塔罗战术宾果关卡组'};
  const status={ready:'候选已通过校验',current:'已校验 · 配置与当前数据一致',review_required:'已生成候选 · 存在待适配项',failed:'扫描未完成'};
  return section('一键版本更新',[
    node('p',{text:'游戏更新并完成资源下载后，点击一键更新。工具自动扫描、校验、切换数据并重启服务，核对新版加载后显示完成；加载失败会自动恢复更新前的数据。'}),
    node('div',{class:'actions'},[
      cmd('一键更新并生效','content_update',{}, {disabled:blocked,'data-content-adapter':'update',class:'button primary'}),
      ...(report?[cmd('应用已有扫描结果','content_activate',{candidate:report.id},
        {disabled:blocked||!report.ready||(info.active===report.id&&!info.restart_required),'data-content-adapter':'activate'})]:[]),
      ...(info.can_rollback?[cmd('回退上一份数据','content_rollback',{},
        {disabled:blocked,'data-content-adapter':'rollback'})]:[])
    ]),
    node('p',{class:'help',text:'更新无需登录，不抽卡、不战斗、不消费。已完成的操作、账号登录和设置保留；存在未核对操作或暂停日常时，先完成原流程。'}),
    node('details',{},[node('summary',{text:'仅检查，不应用'}),
      cmd('仅扫描候选数据','content_scan',{}, {disabled:localBusy,'data-content-adapter':'scan'}),
      node('p',{class:'help',text:'仅供查看差异；此操作不会切换正在运行的数据。日常更新请使用“一键更新并生效”。'})]),
    ...(deployment?[node('p',{'data-content-adapter':'deployment',class:'help',text:deployment.validation||deployment.error||'正在处理版本更新'})]:[]),
    ...(info.restart_required?[node('p',{'data-content-adapter':'restart',class:'help',text:deployment?.pending?'正在自动重启并核对新版加载，请稍候，页面会自动重新连接。':'数据已选中但尚未加载；点击“应用已有扫描结果”自动完成重启和核对。'})]:[]),
    ...(report?[
      badge(status[report.status]||report.status,report.ready?'green':'amber'),
      ...(report.native_battle?[node('p',{class:'help',text:report.native_battle.ready?'原生战斗：当前客户端宿主已通过校验':'原生战斗：待适配，战斗入口保持阻塞；可先启用新版登录、活动和卡池数据。'})]:[]),
      node('p',{text:'扫描时间 '+report.created_at+' · 本机客户端 '+(report.versions?.app_version||'未确认')+' · 资源 '+(report.versions?.bundle_version||'未确认')}),
      node('p',{text:'官方客户端 '+(report.official_versions?.app_version||'未确认')+' · 资源 '+(report.official_versions?.bundle_version||'未确认')+' · '+(info.active===report.id?(info.restart_required?'已选中此候选，等待重启':'已加载生效'):'此候选尚未启用')}),
      ...(report.blockers||[]).map(text=>node('p',{class:'help',text})),
      ...((report.changes||[]).length?[table(['配置','当前','候选','新增','变化','移除'],report.changes.map(r=>[
        labels[r.table]||r.table,String(r.before),String(r.after),String(r.added),String(r.changed),String(r.removed)]))]:[]),
      ...(report.changes||[]).filter(r=>r.examples?.length).map(r=>node('p',{text:(labels[r.table]||r.table)+'新增：'+r.examples.map(x=>x.name+'（'+x.id+'）').join('、')})),
      ...(report.capabilities||[]).map(text=>node('p',{class:'help',text})),
      ...(report.notices||[]).map(text=>node('p',{class:'help',text})),
      ...(report.assets?.notices||[]).map(text=>node('p',{class:'help',text})),
      ...(report.protocol?.issues?.length?[node('details',{},[node('summary',{text:'接口协议变更明细'}),...report.protocol.issues.map(text=>node('p',{text}))])]:[]),
      ...(report.protocol?.new_messages?.length?[node('details',{},[node('summary',{text:'新增协议消息（需要确认新业务流程）'}),...report.protocol.new_messages.map(text=>node('p',{text}))])]:[]),
      ...(report.design_schema?.issues?.length?[node('details',{},[node('summary',{text:'设计字段变更明细'}),...report.design_schema.issues.map(text=>node('p',{text}))])]:[]),
      node('p',{class:'help',text:'设计表包含预载内容，实际开放内容仍由服务器日程决定。数据可用与战斗可用分别校验；全新玩法与新版战斗程序集需要适配代码。'})
    ]:[])
  ]);
}
