'use strict';
// Loaded after assistant.js. All actions use the existing managed workflow and job journal.
function permanentTotalwarRosterStatus(d){
  const roster=d.totalwar?.roster,count=key=>Number.isInteger(roster?.[key])&&roster[key]>=0?String(roster[key]):'待同步';
  const fields=[['saved_costumes','原保存'],['owned_costumes','当前拥有'],['active_costumes','出战'],['effective_cheer_costumes','实际应援'],['missing_costumes','待同步新增']];
  const summary=node('p',{'data-totalwar-roster-summary':'counts'},fields.flatMap(([key,label],i)=>[...(i?[' · ']:[]),node('span',{'data-totalwar-roster-count':key,text:label+' '+count(key)+' 件'})]));
  const help=!roster?'同步常驻挑战后显示原保存、当前拥有与开战应援数量。':(d.stale?'上次同步：':'')+'保存时应援 '+count('saved_cheer_costumes')+' 件；'+(roster.requires_sync===true?'挑战会先按游戏规则同步新增服装，再使用当前已保存的出战配置进入战斗。':'开战前会重新核对当前拥有服装与已保存配置。');
  return node('div',{'data-totalwar-roster-status':'current'},[summary,node('p',{class:'help','data-totalwar-roster-help':'sync',text:help})]);
}

function permanentTeamEditor(d,mode){
  const total=mode==='totalwar',rogue=mode==='roguelike',route=total?'TotalWarDeckInfo':rogue?'EvilCastleRogueLikeInfo':'ColosseumDeckInfo',operation=total?'totalwar_team':rogue?'roguelike_team':'colosseum_team';
  const original=d.states?.[route]||{},inventory=rogue?d.roguelike_inventory||{}:d.inventory||{},roster=(inventory.characters||[]).filter(c=>rogue||c.permanent_eligible===true),costumes=inventory.costumes||[],equipment=d.inventory?.equipment||[];
  const copy=v=>JSON.parse(JSON.stringify(v)),rows=copy(original.deck_info||[]),contents=copy(original.contents_item_info||original.deck_item_info||[]),queue=node('div'),equipmentForm=node('div');
  const title=total?'末日之书出战／应援和独立配装':rogue?'本轮临时战队':'黄金竞技场独立战队';
  const character=selectOptions(roster,c=>named(c)+' · Lv.'+(c.level||1),c=>String(c.inven_index)),costume=node('select'),role=selectOptions([['0','出战'],['1','应援']],r=>r[1],r=>r[0]);
  const golden=!total&&!rogue,rules=golden?(d.colosseum_rules||{}):{},columns=Number(rules.columns||3),gridRows=Number(rules.rows||4),maxCharacters=golden?Number(rules.max_characters||5):5;
  const blocked=new Set((rules.blocked_positions||[]).map(Number)),bannedCostumes=new Set((rules.banned_costumes||[]).map(Number)),costLimit=rules.cost_limit;
  const outfitCost=s=>Object.hasOwn(rules.cost_by_costume_id||{},String(s?.id))?Number(rules.cost_by_costume_id[String(s.id)]):rules.cost_default==null?null:Number(rules.cost_default);
  const positionLabel=id=>'第 '+(Math.floor(id/columns)+1)+' 行 · 第 '+(id%columns+1)+' 列';
  const position=selectOptions(Array.from({length:columns*gridRows},(_,i)=>({id:i,name:positionLabel(i)+(blocked.has(i)?'（本赛季禁用）':'')})),r=>r.name,r=>r.id),sequence=numberInput(1,1,maxCharacters);
  for(const option of position.options)option.disabled=blocked.has(Number(option.value));
  for(const [name,input]of Object.entries({character,costume,role,position,sequence}))input.setAttribute('data-permanent-team-'+name,mode);
  const independent=node('input',{type:'checkbox','data-permanent-equipment':'enabled'}),equipControls=[],connection=node('select'),selectionInfo=node('p',{class:'help'});
  const current=()=>roster.find(c=>String(c.inven_index)===character.value),ownCostumes=()=>costumes.filter(c=>String(c.unique_character_id||c._name?.useUniqueCharId)===String(current()?.unique_character_id||current()?._name?.uniqueCharId));
  function editEquipment(){
    if(!total)return;
    const c=current(),row=contents.find(r=>String(r.char_inven_index)===character.value);independent.checked=!!row;equipControls.length=0;
    for(let slot=0;slot<5;slot++){
      const options=equipment.filter(e=>e._equipment?.slot===slot&&(!e._equipment.exclusive_character_id||Number(e._equipment.exclusive_character_id)===Number(c?.unique_character_id))),select=selectOptions([{inven_index:'0',name:'空位／卸下'},...options],e=>named(e)+(e.base_info?' · '+(e._equipment?.rarity||'')+' +'+(e.base_info.level||0):''),e=>String(e.inven_index));
      select.value=String(row?.equip_info?.find(e=>Number(e.equip_type||0)===slot)?.equip_inven_index||'0');select.disabled=!independent.checked;select.setAttribute('data-permanent-equipment-slot',slot);equipControls.push(select);
    }
    const connections=d.connect_options?d.connect_options.filter(r=>Number(r.unique_character_id)===Number(c?.unique_character_id)):ownCostumes();
    connection.replaceChildren(node('option',{value:'0',text:'不连接服装潜能'}),...connections.map(c=>node('option',{value:String(c.id),text:named(c)})));connection.value=String(row?.connect_potential_costume||0);connection.disabled=!independent.checked;
    equipmentForm.replaceChildren(node('label',{class:'daily-option'},[independent,'为此角色保存独立配装（不改变普通库存穿戴）']),node('div',{class:'form-grid'},equipControls.map((s,i)=>field(['武器','身体防具','头部防具','饰品','手部防具'][i],s))),field('连接潜能服装',connection),button('将此角色配装加入当前方案',guarded(()=>{
      if(!c)throw Error('请选择当前持有角色。');const i=contents.findIndex(r=>String(r.char_inven_index)===character.value),ids=equipControls.map(s=>s.value);
      if(independent.checked){const used=new Set(contents.filter((r,n)=>n!==i).flatMap(r=>(r.equip_info||[]).map(e=>String(e.equip_inven_index||0))).filter(id=>id!=='0'));if(ids.some(id=>id!=='0'&&used.has(id)))throw Error('所选装备已在此玩法其他角色的独立配装中；请先编辑原角色。');}
      if(i>=0)contents.splice(i,1);
      if(independent.checked)contents.push({char_inven_index:character.value,equip_info:ids.map((id,slot)=>({equip_type:slot,equip_inven_index:id})),connect_potential_costume:Number(connection.value)});
      selectionInfo.textContent='已更新 '+named(c)+' 的本次独立配装方案；保存战队时一并应用。';drawQueue();
    }),{disabled:busy()||d.stale||!c,'data-permanent-equipment':'add'}));
  }
  independent.onchange=()=>{for(const s of equipControls)s.disabled=!independent.checked;connection.disabled=!independent.checked;};
  const rowKey=r=>String(golden?r.costume_inven_index:r.char_inven_index);
  function drawSelection(){
    if(total)return;
    const existing=rows.find(r=>rowKey(r)===(golden?costume.value:character.value));
    if(existing){position.value=String(existing.position??0);sequence.value=String(existing.sequence||1);}
    else sequence.value=String(Math.min(maxCharacters,rows.filter(r=>Number(r.position||0)>=0).length+1));
  }
  function drawCharacter(){
    const c=current(),outfits=ownCostumes();costume.replaceChildren(...outfits.map(s=>node('option',{value:String(s.inven_index),text:named(s)+' +'+(s.level||0)+(golden&&outfitCost(s)!=null?' · 费用 '+outfitCost(s):'')+(bannedCostumes.has(Number(s.id))?'（本赛季禁用）':''),disabled:bannedCostumes.has(Number(s.id))})));
    const existing=rows.find(r=>String(r.char_inven_index)===character.value);
    if(golden&&existing)costume.value=String(existing.costume_inven_index||costume.value);
    if(total)costume.value=String(c?.use_costume||costume.value);drawSelection();editEquipment();
  }
  const save=button('保存这份战队与配装方案',guarded(()=>{
    if(!rows.length)throw Error('请先添加出战角色或服装。');
    const configuration={deck_info:copy(rows)};if(total)configuration.contents_item_info=copy(contents);
    return flow(operation,{expected:d.fingerprints?.[route],configuration});
  }),{class:'button primary','data-permanent-team-save':mode});
  function drawQueue(){
    const active=total?rows.filter(r=>Number(r.play_type||0)===0):rows.filter(r=>Number(r.position||0)>=0);
    const outfits=active.map(r=>costumes.find(s=>String(s.inven_index)===String(r.costume_inven_index))),priced=golden?rows.filter(r=>r.costume_inven_index&&String(r.costume_inven_index)!=='0').map(r=>costumes.find(s=>String(s.inven_index)===String(r.costume_inven_index))):outfits,costs=priced.map(outfitCost),costUnknown=golden&&costLimit!=null&&costs.some(c=>c==null),totalCost=costs.reduce((sum,c)=>sum+(c||0),0);
    const orderInvalid=!total&&active.map(r=>Number(r.sequence||0)).sort((a,b)=>a-b).some((n,i)=>n!==i+1);
    const selectedRows=golden?rows.filter(r=>r.costume_inven_index&&String(r.costume_inven_index)!=='0'):rows;
    const invalid=orderInvalid||golden&&(new Set(active.map(r=>Number(r.position||0))).size!==active.length||new Set(selectedRows.map(rowKey)).size!==selectedRows.length||active.some((r,i)=>!outfits[i]||!roster.some(c=>String(c.inven_index)===String(r.char_inven_index)&&String(c.unique_character_id||c._name?.uniqueCharId)===String(outfits[i]?.unique_character_id||outfits[i]?._name?.useUniqueCharId))||blocked.has(Number(r.position||0))||Number(r.position||0)>=columns*gridRows||bannedCostumes.has(Number(outfits[i]?.id)))||costUnknown||costLimit!=null&&totalCost>Number(costLimit));
    queue.replaceChildren(node('p',{'data-permanent-team-summary':mode,text:total?'本地编辑方案：出战 '+active.length+' / 20 · 已列应援 '+(rows.length-active.length)+' · 独立配装 '+contents.length+' 位角色':'当前出战 '+active.length+' / '+maxCharacters+(golden&&costLimit!=null?' · 阵容费用 '+(costUnknown?'待同步':totalCost)+' / '+costLimit:'')+(invalid?' · 当前方案不符合本赛季规则':'')}),table(total?['顺序','服装','用途','调整']:['角色／服装','位置','出手顺序','调整'],rows.map((r,i)=>{
      const c=roster.find(c=>String(c.inven_index)===String(r.char_inven_index)),s=costumes.find(s=>String(s.inven_index)===String(total?r.inven_index:r.costume_inven_index));
      const move=delta=>{const j=i+delta;if(j<0||j>=rows.length)return;[rows[i],rows[j]]=[rows[j],rows[i]];drawQueue();};
      const actions=node('div',{class:'actions'},[...(total?[button('↑',()=>move(-1),{disabled:busy()||i===0,'aria-label':'上移 '+named(s||c||{})}),button('↓',()=>move(1),{disabled:busy()||i===rows.length-1,'aria-label':'下移 '+named(s||c||{})})]:golden?[button('编辑此服装',()=>{character.value=String(r.char_inven_index);drawCharacter();costume.value=String(r.costume_inven_index);drawSelection();},{disabled:busy()||d.stale,'data-permanent-team-edit':rowKey(r)})]:[]),button('移除',()=>{rows.splice(i,1);drawQueue();},{disabled:busy(),'data-permanent-team-remove':total?String(r.inven_index):rowKey(r)})]);
      return total?[String(i+1),node('span',{class:'entity-label'},[gameIcon(s||c||{}),node('span',{text:named(s||c||{})})]),Number(r.play_type||0)===0?'出战':'应援',actions]:[node('span',{class:'entity-label'},[gameIcon(s||c||{}),node('span',{text:named(s||c||{})})]),Number(r.position)>=0?positionLabel(Number(r.position||0)):'候补',String(Number(r.sequence||0)),actions];
    })));
    save.disabled=busy()||d.stale||!d.fingerprints?.[route]||!active.length||active.length>(total?20:maxCharacters)||invalid;
  }
  const add=button(total?'添加／更换服装用途':golden?'添加／更新此服装位置':'添加／更新此角色位置',guarded(()=>{
    const c=current();if(!c)throw Error('请选择当前持有的可用角色。');
    if(total){if(!costume.value)throw Error('请选择持有服装。');const index=rows.findIndex(r=>String(r.inven_index)===costume.value),entry={play_type:Number(role.value),inven_index:costume.value,char_inven_index:character.value};if(Number(role.value)===0&&rows.filter((r,i)=>i!==index&&Number(r.play_type||0)===0).length>=20)throw Error('出战服装最多20件。');if(index>=0)rows[index]=entry;else rows.push(entry);}
    else {if(!sequence.checkValidity())throw Error('出手顺序请输入1～'+maxCharacters+'。');if(!rogue&&!costume.value)throw Error('请选择持有服装。');if(blocked.has(Number(position.value)))throw Error('该位置本赛季禁用。');if(bannedCostumes.has(Number(costumes.find(s=>String(s.inven_index)===costume.value)?.id)))throw Error('该服装本赛季禁用。');const index=rows.findIndex(r=>rowKey(r)===(golden?costume.value:character.value));if(rows.some((r,i)=>i!==index&&Number(r.position||0)>=0&&Number(r.position||0)===Number(position.value)))throw Error('位置不可重复。');if(index<0&&rows.filter(r=>Number(r.position||0)>=0).length>=maxCharacters)throw Error('最多出战'+maxCharacters+(golden?'件服装。':'位角色。'));const entry={char_inven_index:character.value,position:Number(position.value),sequence:Number(sequence.value)};if(!rogue)entry.costume_inven_index=costume.value;if(index>=0)rows[index]=entry;else rows.push(entry);}
    drawQueue();
  }),{disabled:busy()||d.stale||!roster.length,'data-permanent-team-add':mode});
  character.onchange=drawCharacter;if(golden)costume.onchange=drawSelection;drawCharacter();drawQueue();
  return node('details',{'data-permanent-team-editor':mode},[node('summary',{text:title}),node('p',{class:'help',text:total?'同角色可以选择多件服装。列表保留当前保存的服装队列、用途与独立配装；新增服装在开战前按游戏规则同步到应援。下方为本地编辑方案，调整后请先保存，再使用当前配置挑战。':(golden?'同角色的不同服装可分别出战；每件服装独立编辑位置和出手顺序。':'')+'从当前持有库存选择角色和服装，按'+columns+'×'+gridRows+'阵型位置保存；出手顺序应连续为1至当前人数，最多'+maxCharacters+(golden?'件服装':'人')+(golden&&costLimit!=null?'，阵容费用上限'+costLimit:'')+'。'}),node('div',{class:'form-grid'},[field('角色',character),...(!rogue?[field('持有服装',costume)]:[]),...(total?[field('服装用途',role)]:[field('阵型位置',position),field('出手顺序（1～'+maxCharacters+'）',sequence)])]),add,equipmentForm,selectionInfo,queue,save]);
}

function permanentBlessEditor(d){
  const options=d.bless_options||[],before=d.states?.ColosseumBlessInfo||{},selected=[new Set(before.attack_id||[]),new Set(before.defense_id||[])],totals=[],groups=[];
  const banned=new Set((d.colosseum_rules?.banned_blessings||[]).map(Number)),controls=[];
  const save=button('保存进攻与防守祝福',guarded(()=>flow('colosseum_bless',{expected:d.fingerprints?.ColosseumBlessInfo,configuration:{bless_info:selected.map((ids,side)=>({deck_type:side,id:[...ids]}))}})),{class:'button primary','data-permanent-bless':'save'});
  function draw(){
    let invalid=false;
    selected.forEach((set,side)=>{
      const limit=Number(d.bless_limits?.[side?'defense':'attack']??d.bless_limit),points=[...set].reduce((sum,id)=>sum+Number(options.find(r=>Number(r.id)===Number(id))?.points||0),0),unknown=[...set].some(id=>!options.some(r=>Number(r.id)===Number(id)));
      totals[side].textContent='已用祝福点数 '+points+(Number.isFinite(limit)?' / '+limit:'')+(unknown?' · 含当前表未收录的祝福，请先更新设计数据':'');
      const forbidden=[...set].some(id=>banned.has(Number(id)));
      if(forbidden)totals[side].textContent+=' · 请移除本赛季禁用祝福';
      invalid=invalid||unknown||forbidden||Number.isFinite(limit)&&points>limit;
    });
    for(const {input,id,side}of controls)input.disabled=busy()||d.stale||banned.has(Number(id))&&!selected[side].has(id);
    save.disabled=busy()||d.stale||!d.fingerprints?.ColosseumBlessInfo||invalid;
  }
  for(let side=0;side<2;side++){
    const total=node('p',{class:'help'});totals.push(total);
    groups.push(node('details',{},[node('summary',{text:side?'防守祝福':'进攻祝福'}),total,node('div',{class:'task-grid'},options.map(r=>{
      const input=node('input',{type:'checkbox',checked:selected[side].has(r.id),'data-permanent-bless-side':side,'data-permanent-bless-id':r.id,disabled:busy()||d.stale});input.onchange=()=>{input.checked?selected[side].add(r.id):selected[side].delete(r.id);draw();};
      controls.push({input,id:r.id,side});
      return node('label',{class:'task-choice'},[input,node('span',{},[node('strong',{text:r.name+' · '+r.points+'点'+(banned.has(Number(r.id))?'（本赛季禁用）':'')}),node('small',{text:r.description})])]);
    }))]));
  }
  draw();return node('details',{'data-permanent-bless':'editor'},[node('summary',{text:'黄金竞技场进攻／防守祝福'}),...groups,save]);
}

function permanentCombatPage(d){
  if(!d)return empty('同步常驻挑战，读取当前赛季、免费次数与独立战队。');
  const states=d.states||{},fingerprints=d.fingerprints||{};
  const act=(label,name,params,disabled=false)=>button(label,guarded(()=>flow(name,typeof params==='function'?params():params)),{disabled:busy()||!!d.stale||disabled});
  const editor=(title,name,route,configuration)=>{
    const input=node('textarea',{rows:8,value:JSON.stringify(configuration,null,2),'aria-label':title+'配置'});
    return node('details',{},[node('summary',{text:title}),node('p',{class:'help',text:name.startsWith('colosseum_')?'读取当前黄金竞技场方案后修改；保存前校验服装归属和本赛季规则。':'读取当前独立配置后修改。保存前校验服装归属、装备栏位与当前快照；省略的独立配装会保留。'}),input,
      act('保存此配置',name,()=>({expected:fingerprints[route],configuration:JSON.parse(input.value)}),!fingerprints[route])]);
  };
  const golden=states.ColosseumUserInfo||{},base=golden.base_info||{};
  const count=numberInput(Math.max(1,Math.min(100,d.free_colosseum||1)),1,100);
  const goldDeck=states.ColosseumDeckInfo||{},bless=states.ColosseumBlessInfo||{};
  const gold=section('黄金竞技场 · 独立战队',[
    node('p',{text:`赛季 ${golden.season||'—'} · VP ${base.vp||0} · ${base.win_count||0} 胜 / ${base.lose_count||0} 负 · 免费券 ${d.free_colosseum??'待同步'}`}),
    field('最多挑战场数',count),node('div',{class:'actions'},[
      act('按免费券连续挑战','colosseum_battle',()=>({count:Number(count.value)}),!(d.free_colosseum>0)),
      act('领取赛季奖励','colosseum_reward',{},!golden.is_season_reward)]),
    node('p',{class:'help',text:'按当前保存的黄金竞技场阵容匹配，只用免费券。黄金不计装备属性，连接潜能跟随所选服装；队伍接口保存阵型与出手顺序。胜负取本场服务器验证终局，结算后核对 VP、胜负数和扣券。'}),
    d.inventory?permanentTeamEditor(d,'colosseum'):editor('黄金竞技场配队','colosseum_team','ColosseumDeckInfo',{deck_info:goldDeck.deck_info||[],battle_power:0}),
    d.bless_options?permanentBlessEditor(d):editor('黄金竞技场进攻／防守祝福','colosseum_bless','ColosseumBlessInfo',{bless_info:[{deck_type:0,id:bless.attack_id||[]},{deck_type:1,id:bless.defense_id||[]}]})]);
  const towerInfo=states.EvilCastleTowerInfo?.info||[];
  const towers=section('恶魔城 · 贪欲／愤怒／嫉妒之塔',[
    node('p',{class:'help',text:d.field_engine_ready?'使用当前卡带、真实模式、原客户端 IL 回合与服务器逐回合核对。':d.field_engine_reason||'原客户端战斗宿主待检查。'}),
    ...(d.towers||[]).map(t=>{
      const done=new Set(towerInfo.filter(x=>Number(x.battle_mode)===t.mode).map(x=>x.id));
      const rows=(t.stages||[]).map(r=>({...r,complete:done.has(r.id)}));
      const choice=selectOptions(rows,r=>`第 ${r.id} 层 · ${r.complete?'已通关':'未通关'} · 战力 ${r.power||0}`,r=>r.id);
      return node('div',{class:'actions'},[field(({16:'贪欲之塔',19:'愤怒之塔',20:'嫉妒之塔'})[t.mode],choice),
        act('挑战所选层','tower_battle',()=>({mode:t.mode,stage_index:Number(choice.value)}),!d.field_engine_ready||!rows.length)]);
    })]);
  const castleSections=(d.castles||[]).map(c=>{
    const info=states['EvilCastleInfo:'+c.id]||{},progress=new Map((info.evil_castle_info||[]).map(r=>[r.stage_index,r]));
    const stages=d.castle_stages||[];
    const selected=selectOptions(stages,r=>`第 ${r.id} 层 · 当前 ${progress.get(r.id)?.point||0} 分`,r=>r.id);
    return section('傲慢之塔 · 当前赛季 '+(info.season||'—'),[field('选择楼层',selected),node('div',{class:'actions'},[
      act('完整挑战所选楼层','castle_battle',()=>({pack_id:c.id,stage_index:Number(selected.value)}),!d.field_engine_ready||!stages.length),
      act('领取所选楼层奖励','castle_reward',()=>({pack_id:c.id,stage_index:Number(selected.value)}),!stages.length)])]);
  });
  const total=states.TotalWarDeckInfo||{},totalBattle=act('使用当前配置挑战','totalwar_battle',{},!d.totalwar_engine_ready);
  totalBattle.setAttribute('data-totalwar-battle','current');totalBattle.setAttribute('title','开战前按游戏规则同步新增服装，再使用当前已保存的出战配置。');
  const totalSection=section('末日之书',[
    node('p',{text:`当前总分 ${d.totalwar?.score||0} · 排名 ${d.totalwar?.top_percent??'—'}%`}),
    permanentTotalwarRosterStatus(d),
    ...(d.totalwar?.reward_tiers?.length?[node('p',{class:'help',text:'奖励档位：'+d.totalwar.reward_tiers.map(r=>String(r.score)+'分'+(BigInt(d.totalwar.score||0)>=BigInt(r.score||0)?'（已达成）':'')).join(' · ')})]:[]),
    d.inventory?permanentTeamEditor(d,'totalwar'):editor('出战／应援服装与独立配装','totalwar_team','TotalWarDeckInfo',{deck_info:total.deck_info||[],contents_item_info:total.contents_item_info||[]}),
    totalBattle,
    ...(!d.totalwar_engine_ready?[node('p',{class:'help',text:d.totalwar_engine_reason||'当前末日之书原客户端宿主未就绪，请检查版本适配。'})]:[])]);
  const rl=states.EvilCastleRogueLikeInfo||{},st=rl.state_info||{},s=Number(st.state||0);
  const level=numberInput(Math.max(1,Number(rl.level||1)),1,Math.max(1,Number(rl.max_try_level||1)));
  const quick=numberInput(1,1,Math.max(1,Number(d.free_roguelike||1)));
  const room=(rl.floor_info||[]).find(x=>x.number===st.floor)?.room_info||[];
  const rogueControls=[];
  if(s===0&&rl.level>0)rogueControls.push(...room.filter(r=>!r.is_clear).map(r=>act('进入房间 '+r.number,'roguelike_room',{room_number:r.number})));
  if([1,2,8].includes(s)){
    rogueControls.push(...(rl.choice_info?.id||[]).map((id,i)=>act('选择候选 '+(i+1)+' · '+id,'roguelike_select',{type:Number(rl.choice_info.type||0),id:Number(id)})));
    if([1,2,8].includes(s))rogueControls.push(act('重掷当前候选','roguelike_reroll',{},!(rl.re_roll>0)));
  }
  if([6,7].includes(s))rogueControls.push(...(rl.relic_info||[]).map(r=>act((s===6?'更换遗物 ':'移除遗物 ')+(r._name?.display_name||r.id),'roguelike_choice',{type:2,id:Number(r.id)})));
  if(s===4){
    rogueControls.push(...(rl.shop_info?.item_info||[]).map(r=>act(`购买 ${r.id} · ${r.price} 金币`,'roguelike_shop',{type:Number(r.type),id:Number(r.id)},r.sold_out||Number(rl.rogue_like_gold||0)<Number(r.price))));
    rogueControls.push(act('离开当前商店','roguelike_exit_shop',{}));
  }
  if(s===5)rogueControls.push(act('选择事件选项 1','roguelike_event',{choice_id:1}),act('选择事件选项 2','roguelike_event',{choice_id:2}));
  if([3,9].includes(s))rogueControls.push(act('完成当前房间战斗','roguelike_battle',{},!d.roguelike_engine_ready));
  const rogue=section('救赎之塔 · 本轮临时角色／遗物',[
    node('p',{text:`赛季 ${rl.season||'—'} · 难度 ${rl.level||0} · 楼层 ${st.floor||0} / 房间 ${st.room||0} · 状态 ${['选房间','选服装','选遗物','战斗','商店','事件','替换遗物','移除遗物','通配服装','水晶战斗'][s]||s} · 本轮金币 ${rl.rogue_like_gold||0} · 免费次数 ${d.free_roguelike??'待同步'}`}),
    ...(!d.roguelike_engine_ready?[node('p',{class:'help',text:d.roguelike_engine_reason||'当前救赎之塔原客户端宿主未就绪，请检查版本适配。'})]:[]),
    node('div',{class:'actions'},rogueControls),field('难度',level),field('扫荡次数',quick),node('div',{class:'actions'},[
      act('开始新一轮','roguelike_enter',()=>({level:Number(level.value)}),s!==0||!(d.free_roguelike>0)),
      act('扫荡已解锁难度','roguelike_quick',()=>({level:Number(level.value),clear_count:Number(quick.value)}),s!==0||!(d.free_roguelike>0)),
      act('领取赛季奖励','roguelike_reward',{},!rl.season_reward)]),
    d.roguelike_inventory?permanentTeamEditor(d,'roguelike'):editor('本轮临时战队','roguelike_team','EvilCastleRogueLikeInfo',{deck_info:rl.deck_info||[]})]);
  return node('div',{},[...(d.errors||[]).map(e=>node('p',{class:'help',text:e.route+'：'+e.reason})),gold,towers,...castleSections,totalSection,rogue]);
}
