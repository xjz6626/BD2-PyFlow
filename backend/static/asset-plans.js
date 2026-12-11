'use strict';

function fishingShopPanel(d){
  const data=d.fishing_shop, disabled=()=>busy()||d.stale||!data?.available;
  if(!data?.available)return section('钓鱼装备与鱼仓',[empty(data?.reason||'解锁钓鱼后显示鱼竿、鱼仓和可兑换道具。')]);
  const selected=new Set(),saleInfo=node('p',{class:'help','aria-live':'polite'});
  const sell=button('预览出售',()=>{
    const ids=[...selected],names=data.fish.filter(r=>selected.has(r.index)).map(r=>r.name);
    confirmWorkflow('出售所选鱼','出售 '+ids.length+' 条鱼。'+names.join('、'),'fishing_sell',{ids});
  },{'data-fish-shop':'sell'});
  function drawSale(){
    saleInfo.textContent='已选 '+selected.size+' / 100 条鱼。实际钓鱼币以商店结算为准。';
    sell.disabled=disabled()||!selected.size||selected.size>100;
  }
  const fishRows=data.fish.map(r=>{
    const box=node('input',{type:'checkbox','aria-label':'出售 '+r.name+' #'+r.index,
      disabled:disabled()||!r.sellable,'data-fish-index':r.index});
    box.onchange=()=>{if(box.checked)selected.add(r.index);else selected.delete(r.index);drawSale();};
    return [r.name,r.size,r.locked?'已锁定':r.sellable?'可选择':'不可出售',box];
  });
  drawSale();
  const rods=data.rods.map(r=>[r.name,r.equipped?'使用中':
    cmd('装备','fishing_rod_set',{rod:r.index},{disabled:disabled(),'data-fish-shop':'rod'})]);
  const skins=data.skins.map(r=>[r.name,r.equipped?'使用中':r.owned?
    cmd('使用','fishing_skin_set',{skin_id:r.id},{disabled:disabled(),'data-fish-shop':'skin-set'}):
    button('购买 · '+r.price+' 小屋装饰币',()=>confirmWorkflow('购买渔船外观','消耗 '+r.price+' 小屋装饰币购买 '+r.name+'。',
      'fishing_skin_buy',{skin_id:r.id,price:r.price}),
      {disabled:disabled()||r.price<=0,'data-fish-shop':'skin-buy'})]);
  const products=data.products.map(p=>{
    const count=numberInput(1,1,Math.max(1,p.max_count)), total=node('span',{class:'help','aria-live':'polite'});
    count.disabled=disabled()||p.max_count<1;
    count.setAttribute('aria-label',p.name+' 兑换数量');
    const buy=button('预览兑换',()=>confirmWorkflow('兑换钓鱼商品','消耗 '+(p.price*Number(count.value)).toLocaleString()+
      ' 钓鱼币兑换 '+(p.units*Number(count.value))+' × '+p.name+'。','fishing_buy',{group:p.group,id:p.id,count:count.value,price:p.price}),
      {'data-fish-shop':'buy'});
    const draw=()=>{const n=Number(count.value);buy.disabled=count.disabled||!count.checkValidity()||!Number.isInteger(n);
      total.textContent=buy.disabled?'':'合计 '+(p.price*n).toLocaleString()+' 钓鱼币';};
    count.oninput=draw;draw();
    return [p.name+' × '+p.units,p.price+' 钓鱼币',p.remaining??'不限',count,node('div',{},[buy,total])];
  });
  return node('div',{},[
    section('钓鱼装备',[rods.length?table(['鱼竿','装备状态'],rods):empty('鱼仓中没有可装备的鱼竿。'),
      ...(skins.length?[table(['渔船外观','操作'],skins)]:[])]),
    section('钓鱼商店',[products.length?searchableTable(['商品','单价','剩余限购','兑换次数','操作'],products):empty('当前没有可展示的商品。')]),
    section('鱼仓与出售',[fishRows.length?searchableTable(['鱼','尺寸','状态','出售'],fishRows):empty('鱼仓暂无鱼。'),saleInfo,sell]),
    ...(data.waters.length?[section('已解锁水域',[table(['水域','推荐钓鱼等级'],data.waters.map(r=>[r.name,r.level])),
      node('p',{class:'help',text:'主动抛竿与收线请在游戏内操作。'})])]:[])
  ]);
}

function lifeWorldPanel(d){
  const world=d.life_world;
  if(!world?.worlds?.length)return section('生活世界',[empty(world?.reason||'同步后显示生活世界状态。')]);
  const current=world.worlds.find(r=>r.id===world.current);
  if(world.current)return section('生活世界',[node('p',{text:'当前世界 · '+(current?.name||'#'+world.current)})]);
  const choices=node('select',{'aria-label':'选择生活世界'},[node('option',{value:'',text:'请选择一个世界'}),
    ...world.worlds.map(r=>node('option',{value:r.id,text:r.name}))]);
  const choose=button('预览选择',()=>confirmWorkflow('选择初始生活世界','选定 '+choices.selectedOptions[0].textContent+'。',
    'life_world_choose',{world_id:choices.value}),
    {disabled:true,'data-life-world':'choose'});
  choices.onchange=()=>{choose.disabled=busy()||d.stale||!choices.value;};
  return section('生活世界',[field('初始世界',choices),choose]);
}

function lifePage(d){
  const data=d.field_talents||{},characters=data.characters||[],wrap=node('div');
  const fishing=d.fishing||{};
  const fishingAutoSell=node('input',{type:'checkbox',checked:false,'data-fishing':'auto-sell'});
  const fishingStatus=node('p',{'data-fishing':'status'});
  const fishingClaim=button('领取捕鱼装置收益',guarded(()=>flow('fishing_claim',{auto_sell:fishingAutoSell.checked})),
    {'data-fishing':'claim'});
  function updateFishing(){
    const eligible=fishingAutoSell.checked?(fishing.can_collect??fishing.eligible):fishing.eligible;
    fishingClaim.disabled=busy()||d.stale||eligible!==true;
    fishingAutoSell.disabled=busy()||d.stale;
    fishingStatus.textContent=fishingAutoSell.checked&&eligible?'领取时将本次渔笼里的鱼全部自动出售。':fishing.reason||'同步后显示捕鱼装置收益。';
  }
  fishingAutoSell.onchange=updateFishing;updateFishing();
  wrap.append(section('捕鱼装置 · 累计收益',[
    fishingStatus,
    ...(fishing.boat_level?[node('p',{text:'渔船 Lv.'+fishing.boat_level+' · 钓鱼 Lv.'+fishing.level+' · 待领 '+fishing.fish_count+' 条鱼 · 预计经验 +'+fishing.total_add_exp}),
      node('p',{class:'help',text:'鱼仓 '+fishing.inventory_count+(fishing.inventory_capacity!=null?' / '+fishing.inventory_capacity:'')+' · 每 '+Math.round(fishing.frequency_seconds/60)+' 分钟产鱼 · 最多累计 '+Math.round(fishing.max_accumulation_seconds/3600)+' 小时'+(fishing.full?' · 收益已达上限':'')}),
      node('p',{class:'help',text:'上次领取：'+(Number(fishing.receipt_time)>0?new Date(Number(fishing.receipt_time)).toLocaleString():'尚未领取')})]:[]),
    node('label',{class:'daily-option'},[fishingAutoSell,node('span',{text:'领取时自动出售本次渔笼的全部鱼'})]),fishingClaim,
    node('p',{class:'help',text:'默认保留鱼；开启自动出售后可在鱼仓满时收菜，原鱼仓内的鱼保持不变。每日清单也可单独保存此设置。'})
  ]));
  if(d.fishing_shop)wrap.append(fishingShopPanel(d));
  if(d.life_world)wrap.append(lifeWorldPanel(d));
  if(d.pack_jam?.length)wrap.append(section('卡带事件奖励',[table(['卡带','状态'],d.pack_jam.map(r=>[
    r.name,r.claimed?'已领取':cmd('领取','pack_jam_claim',{pack_id:r.id},{disabled:busy()||d.stale})
  ]))]));
  if(!data.available){wrap.append(section('当前地图天赋',[node('p',{class:'help',text:data.reason||'请先同步当前地图状态。'})]));}
  else{
    const character=selectOptions(characters,c=>c.name+' · '+c.label+' Lv.'+c.level+' · 催化剂 '+c.cost+(c.needs_healing?' · 执行前补血':''),c=>c.index),
      choices=node('div',{class:'task-grid'}),budget=numberInput(0,0,1000000000000),reserve=numberInput(0,0,1000000000000),reason=node('p',{class:'help'});
    const totalCost=c=>Number(c?.cost)+Number(c?.healing_cost??0);
    const healingFee=c=>c?.needs_healing?'（含补血 '+c.healing_cost+'）':'';
    character.setAttribute('data-field-talent','character');budget.setAttribute('data-field-talent','budget');reserve.setAttribute('data-field-talent','reserve');
    const all=button('全选当前可用对象',()=>{for(const e of choices.querySelectorAll('input[type="checkbox"]'))if(!e.disabled)e.checked=true;update();},{class:'button secondary','data-field-talent':'all'});
    const submit=button('使用所选地图天赋',guarded(()=>{
      const c=characters.find(c=>String(c.index)===character.value);
      if(!c?.available||!budget.checkValidity()||!reserve.checkValidity())throw Error('当前地图天赋不可用或预算格式无效。');
      return flow('field_talent',{character:character.value,pack_id:data.pack_id,map_id:data.map_id,expected:data.expected,
        object_ids:[...choices.querySelectorAll('input:checked')].map(e=>e.value),catalyst_budget:budget.value,reserve_catalyst:reserve.value});
    }),{class:'button primary','data-field-talent':'submit'});
    function update(){
      const c=characters.find(c=>String(c.index)===character.value),count=choices.querySelectorAll('input:checked').length;
      submit.disabled=busy()||d.stale||!data.wallet_refresh_available||!c?.available||!budget.checkValidity()||!reserve.checkValidity()||Number(budget.value)<totalCost(c)||c?.class_type!==6&&!count;
      all.disabled=busy()||d.stale||!c?.available||c.class_type===6;
      reason.textContent=(c?.reason||'本次催化剂 '+(c?totalCost(c):'待确认')+healingFee(c)+'；'+(c?.class_type===6?'仅短时侦测，当前等级约 '+(c.duration_seconds??'待确认')+' 秒；领取特殊点请使用下方固定点组合入口。':'已选 '+count+' 个真实对象，整次使用只计 1 次天赋费用。'))+(!data.wallet_refresh_available?' 当前缺少真实钱包刷新入口。':'');
    }
    function draw(){
      const c=characters.find(c=>String(c.index)===character.value);
      choices.replaceChildren(...(c?.objects||[]).map(o=>node('label',{class:'task-choice'},[
        node('input',{type:'checkbox',value:String(o.id),disabled:busy()||d.stale||!c.available,'data-field-object':o.id,onchange:update}),
        node('span',{},[node('strong',{text:(c.class_type===4?'奖励对象 ':'奖励怪物 ')+o.id}),node('small',{text:o.name||'当前地图真实对象'})])
      ])));
      update();
    }
    character.onchange=draw;budget.oninput=update;reserve.oninput=update;draw();
    wrap.append(section('调查／吸收／召集 · 当前卡带 '+data.pack_id+'，地图 '+data.map_id,[
      field('天赋角色',character),choices,all,node('div',{class:'form-grid'},[field('本次催化剂预算',budget),field('完成后至少保留催化剂',reserve)]),reason,submit,
      node('p',{class:'help',text:data.reason||'执行前核对当前地图与催化剂，执行后核对费用、奖励、经验和地图对象。'})
    ]));
    function combinedResearch(o){
      operationDialog('调查并领取固定特殊点 '+o.id,close=>{
        const eligible=characters.filter(c=>c.class_type===6),selected=selectOptions(eligible,c=>c.name+' · 侦测 '+(c.duration_seconds??'?')+' 秒 · 催化剂 '+c.cost,c=>c.index),
          cap=numberInput(0,0,1000000000000),keep=numberInput(0,0,1000000000000),hint=node('p',{class:'help'});
        selected.setAttribute('data-field-combo','character');cap.setAttribute('data-field-combo','budget');keep.setAttribute('data-field-combo','reserve');
        const apply=button('确认单次激活并调查此点',guarded(async()=>{
          const c=eligible.find(c=>String(c.index)===selected.value);
          if(busy()||d.stale||!c?.available||!cap.checkValidity()||!keep.checkValidity()||Number(cap.value)<totalCost(c))throw Error('请明确选择可用调查角色并填写足额的单次预算。');
          close();await flow('field_research_talent',{character:selected.value,pack_id:data.pack_id,map_id:data.map_id,
            object_id:o.id,expected:data.expected,catalyst_budget:cap.value,reserve_catalyst:keep.value});
        }),{class:'button primary','data-field-combo':'submit'});
        function refresh(){const c=eligible.find(c=>String(c.index)===selected.value);apply.disabled=busy()||d.stale||!data.wallet_refresh_available||!c?.available||!cap.checkValidity()||!keep.checkValidity()||Number(cap.value)<totalCost(c);
          hint.textContent=c?.reason||'仅角色 '+(c?.name||'未选择')+' 激活一次，预计消耗 '+(c?totalCost(c):'?')+' 催化剂'+healingFee(c)+'；只交互固定点 '+o.id+'。先预读和定位，再激活并紧接交互，最后统一核对。到期或未知回包即停止，不再次激活。';}
        selected.onchange=refresh;cap.oninput=refresh;keep.oninput=refresh;refresh();
        return node('div',{},[node('p',{text:'所选真实点位 '+o.id+' · 当前卡带 '+data.pack_id+'／地图 '+data.map_id}),
          field('调查天赋角色',selected),field('本次催化剂预算',cap),field('完成后至少保留催化剂',keep),hint,apply]);
      });
    }
    const research=(data.research||[]).map(o=>node('article',{class:'panel'},[
      node('h3',{text:'调查点 '+o.id}),node('p',{class:'help',text:o.name||'当前地图真实调查点'}),
      node('p',{text:o.reason||(o.reward_count?'奖励数量 '+o.reward_count:'收藏品调查点')}),
      cmd('前往并调查','field_research',{pack_id:data.pack_id,map_id:data.map_id,object_id:o.id,expected:data.expected},
        {disabled:busy()||d.stale||!data.wallet_refresh_available||!o.available,'data-field-research':o.id}),
      ...(o.combo_available?[button('单次激活调查并领取此特殊点',()=>combinedResearch(o),
        {disabled:busy()||d.stale||!data.wallet_refresh_available||!characters.some(c=>c.class_type===6&&c.available),'data-field-research-talent':o.id})]:[])
    ]));
    wrap.append(section('地图调查点',[research.length?node('div',{class:'cards'},research):empty('当前地图没有尚未领取的普通调查奖励。'),
      node('p',{class:'help',text:'只前往已核实的固定对象。调查为短时本地侦测（低等级约6秒），单独激活后再同步可能已到期；特殊点组合入口会先定位、只激活一次并紧接该点。探索任务的调查由每周探索单独推进。'}),
      ...(data.research_effect?[node('p',{class:'help','data-field-research-effect':'status',text:'原成功回执侦测：'+(data.research_effect.expired?'已到期':'同步时剩余 '+data.research_effect.remaining_seconds+' 秒')+'；最终以发送前服务器时间和原截止时间为准。'})]:[])]));
    const boxes=(data.manual_rewards||[]).map(o=>node('article',{class:'card'},[
      node('h3',{text:'宝箱 '+o.id}),node('p',{class:'help',text:o.reason||'独立开启的特殊宝箱；不消耗催化剂，不计入吸收天赋。'}),
      cmd('前往并开启','field_reward',{pack_id:data.pack_id,map_id:data.map_id,object_id:o.id,expected:data.expected},
        {disabled:busy()||d.stale||!data.wallet_refresh_available||!o.available,'data-field-reward':o.id})
    ]));
    wrap.append(section('当前地图宝箱',boxes.length?node('div',{class:'cards'},boxes):empty('当前地图没有尚未领取的可开启宝箱。')));
    if(data.blocked_objects?.length)wrap.append(node('details',{class:'query-block'},[node('summary',{text:'需要补充场景状态的对象 '+data.blocked_objects.length}),structured(data.blocked_objects)]));
  }
  wrap.append(node('details',{class:'query-block'},[node('summary',{text:'钓鱼、小屋与收藏原始状态'}),genericPanel(d)]));
  return wrap;
}

function dispatchManagePanel(d){
  const active=response(d,'DispatchInfo','dispatch_info'),characters=d.characters||[];
  const char=selectOptions(characters,c=>c.name+' · 天赋 '+c.level+' · 每次催化剂 '+(c.catalyst_per_dispatch??'待确认')+(c.needs_healing?' · 执行前补血':''),c=>c.index);
  const restart=node('input',{type:'checkbox',checked:false,'data-dispatch-manage':'restart'}),budget=numberInput(0,0,1000000000000),reserve=numberInput(0,0,1000000000000),choices=node('div',{class:'task-grid'}),cost=node('p',{class:'help'});
  char.setAttribute('data-dispatch-manage','character');budget.setAttribute('data-dispatch-manage','budget');reserve.setAttribute('data-dispatch-manage','reserve');
  const submit=button('按预算开始所选派遣',guarded(()=>{
    if(!budget.checkValidity()||!reserve.checkValidity())throw Error('催化剂预算和保留量必须为有效整数。');
    return flow('dispatch_manage',{character:char.value,ids:[...choices.querySelectorAll('input:checked')].map(i=>i.value),restart_completed:restart.checked,max_catalyst:budget.value,reserve_catalyst:reserve.value});
  }),{class:'button primary','data-dispatch-manage':'submit'});
  function update(){
    const c=characters.find(c=>String(c.index)===char.value),selected=[...choices.querySelectorAll('input:checked')];
    const heal=c?.healing_cost??0,amount=Number(c?.catalyst_per_dispatch)*selected.length+(selected.length?heal:0);
    submit.disabled=busy()||d.stale||!selected.length||!!c?.healing_reason||!Number.isSafeInteger(amount)||amount<0||!budget.checkValidity()||!reserve.checkValidity()||amount>Number(budget.value);
    cost.textContent=c?.healing_reason||'本次预计消耗催化剂 '+(Number.isSafeInteger(amount)?amount:'待确认')+(heal&&selected.length?'（含补血 '+heal+'）':'')+'。执行前重新核对预算和保留量。';
  }
  function draw(){
    const c=characters.find(c=>String(c.index)===char.value);
    choices.replaceChildren(...(c?.options||[]).map(r=>node('label',{class:'task-choice'},[
      node('input',{type:'checkbox',value:String(r.id),disabled:busy()||!['ready',...(restart.checked?['claimable']:[])].includes(r.state),'data-dispatch-target':r.id,onchange:update}),
      node('span',{},[node('strong',{text:r.name+' · Lv.'+r.level}),node('small',{text:({running:'派遣中',claimable:'已完成；勾选领取后重新派遣可选择',ready:'可选',missing_state:'状态待确认'}[r.state]||r.state)+(r.end_time?' · 结束 '+new Date(Number(r.end_time)).toLocaleString('zh-CN'):'')})])
    ])));
    update();
  }
  char.onchange=draw;restart.onchange=draw;budget.oninput=update;reserve.oninput=update;draw();
  return section('当前派遣与预算重派',[
    cmd('领取所有已完成派遣','dispatch_claim',{}, {disabled:busy()||d.stale||!active.some(r=>Number(r.end_time)>0&&Number(r.end_time)<=Number(d.server_time))}),
    field('派遣天赋角色',char),node('label',{class:'daily-option'},[restart,'领取所选已完成目标的奖励，然后按原名单重新派遣']),choices,
    node('div',{class:'form-grid'},[field('本次催化剂总预算',budget),field('完成后至少保留催化剂',reserve)]),cost,submit,
    node('p',{class:'help',text:'执行前和执行后均刷新真实催化剂余额。只处理选中的目标；仍在派遣的对象不重复开始。领取和重派逐次保存单发回执，结果不明时通过原操作核对入口恢复。'})
  ]);
}

// Uses the existing direct workflow and bounded, explicitly selected plans.
function assetBudgetControls(items,withCatalyst=false,materialNames={}){
  const gold=numberInput(0,0,1000000000000),inputs=new Map(),totals=new Map();
  gold.setAttribute('data-asset-gold-budget','true');
  for(const item of items||[]){
    if(![5,8,14,19].includes(Number(item.type))||Number(item.keep_flag)||Number(item.item_count)<=0||Number(item.expiry_time)>0&&Number(item.expiry_time)<=Date.now())continue;
    const key=Number(item.type)+':'+Number(item.item_id),row=totals.get(key)||{name:named(item),count:0};row.count+=Number(item.item_count);totals.set(key,row);
  }
  for(const [key,name]of Object.entries(materialNames))if(key!=='4:0'&&key!=='12:0'&&/^(5|8|14|19):\d+$/.test(key)){const existing=totals.get(key);totals.set(key,{name:name+' · 可含本计划新炼金材料'+(existing?'（当前'+existing.count+'）':''),count:1000000000000});}
  if(withCatalyst)totals.set('12:0',{name:'催化剂（执行前刷新实际余额）',count:1000000000000});
  const search=node('input',{type:'search',placeholder:'筛选预算材料','aria-label':'筛选预算材料'}),list=node('div',{class:'form-grid'});
  for(const [key,row]of totals){const input=numberInput(0,0,row.count);input.setAttribute('data-asset-budget',key);inputs.set(key,input);const label=field(row.name+(key==='12:0'?'':' · 持有 '+row.count),input);label.dataset.budgetName=(row.name+' '+key).toLowerCase();list.append(label);}
  search.oninput=()=>{for(const label of list.children)label.hidden=!label.dataset.budgetName.includes(search.value.trim().toLowerCase());};
  const value=()=>{
    if(!gold.checkValidity()||[...inputs.values()].some(i=>!i.checkValidity()||!Number.isSafeInteger(Number(i.value))))throw Error('金币和材料预算必须是范围内的整数。');
    return {gold_budget:gold.value,material_budget:Object.fromEntries([...inputs].filter(([,v])=>Number(v.value)>0).map(([k,v])=>[k,v.value]))};
  };
  return {element:node('div',{},[field('本次金币总预算（硬上限）',gold),node('details',{},[node('summary',{text:'每种材料的本次预算（默认均为0）'}),search,list]),node('p',{class:'help',text:'预算只授权本次计划。未填写的材料预算为0；执行前按真实未保护、未过期库存选择材料。'})]),value};
}

function mainOptionDialog(e){
  const info=e._main_option;
  if(!info?.available){notice(info?.reason||'请先同步可切换的专武主属性。');return;}
  operationDialog('切换首条专武主属性 · '+named(e),close=>{
    const target=selectOptions(info.choices||[],r=>r.name+' '+r.display_value,r=>r.id);target.value=String(info.current);target.setAttribute('data-main-option','target');
    const apply=button('切换为所选主属性',guarded(async()=>{const id=Number(target.value);if(id===Number(info.current))throw Error('请选择与当前不同的主属性。');close();await flow('equip_main_option',{equipment:info.equipment,expected:info.expected,group_id:info.group_id,id});}),{class:'button primary',disabled:busy(),'data-main-option':'submit'});
    return node('div',{},[node('p',{text:info.reason}),field('目标主属性',target),node('p',{class:'help',text:'这是直接、免费切换首条主属性。已有随机精炼候选时需先处理候选；执行后核对该词条及其余装备。'}),apply]);
  });
}

function economySalvageDialog(rows,includeExclusive=false){
  const selected=rows.filter(Boolean);
  if(!selected.length){notice('请先选择要经济分解的装备。');return;}
  if(selected.length>1000){notice('一次经济分解最多1000件，请减少选择。');return;}
  operationDialog('按预算强化后分解 · '+selected.length+'件',close=>{
    const level=numberInput(9,0,9),attempts=numberInput(100,0,10000),budget=assetBudgetControls(state.panels.equipment?.inventory?.items||[]);
    return node('div',{},[node('p',{class:'help',text:'先按强化成功率和所设预算规划目标等级，再逐次强化。实际消耗不超过预算；达到目标、次数或预算上限后按当前等级分解。0预算表示直接分解，原满级分解入口继续保留。'}),table(['固定装备','当前强化','游戏评分'],selected.map(e=>[named(e),'+'+(e.base_info?.level||0),String(e._equipment?.score??'未评分')])),node('div',{class:'form-grid'},[field('最高强化等级',level),field('本次总强化尝试上限',attempts)]),budget.element,button('执行经济分解计划',guarded(async()=>{
      if(!level.checkValidity()||!attempts.checkValidity())throw Error('请输入有效的强化等级和次数。');const params={ids:selected.map(e=>String(e.inven_index)),expected:Object.fromEntries(selected.map(e=>[String(e.inven_index),e._equipment?.fingerprint])),include_exclusive:!!includeExclusive,max_level:level.value,max_attempts:attempts.value,...budget.value()};close();await flow('equipment_economy',params);
    }),{class:'button danger',disabled:busy(),'data-equipment-economy':'submit'})]);
  });
}

function growthPlanPanel(d){
  const options=d.growth_options;
  if(!options)return section('完整养成计划',empty('同步角色养成状态后可规划升级、突破、天赋、刻印、觉醒、服装强化与潜能。'));
  const characters=selectOptions(options.characters||[],r=>r.name+' · Lv.'+r.level,r=>r.index),costumes=node('select'),kind=selectOptions([
    ['level','角色升级（自动衔接突破）'],['class','角色突破一次'],['talent','天赋升级'],['imprint','三个槽位刻印'],['awaken','角色觉醒'],['costume','服装强化'],['burst','服装升华'],['nodes','激活潜能节点'],['connect','连接服装潜能'],['node_lock','切换技能潜能锁定']
  ],r=>r[1],r=>r[0]),details=node('div'),queue=node('div'),actions=[],budget=assetBudgetControls(d.inventory?.items||[]);
  let controls={};
  characters.setAttribute('data-growth-plan','character');costumes.setAttribute('data-growth-plan','costume');kind.setAttribute('data-growth-plan','kind');
  function selectedCharacter(){return options.characters.find(c=>String(c.index)===characters.value);}
  function selectedCostume(){return options.costumes.find(c=>String(c.index)===costumes.value);}
  function showCostumes(){const c=selectedCharacter();costumes.replaceChildren(...(options.costumes||[]).filter(r=>r.unique===c?.unique).map(r=>node('option',{value:r.index,text:r.name+' +'+r.level+' · 升华'+r.burst})));show();}
  function show(){
    const c=selectedCharacter(),s=selectedCostume(),k=kind.value;controls={};const children=[];
    if(['level','talent','costume','burst'].includes(k)){
      const current=k==='level'?c?.level:k==='talent'?c?.talent_level:k==='costume'?s?.level:s?.burst;
      const max=k==='level'?100:k==='talent'?c?.talent_max:k==='costume'?s?.max_level:s?.burst_max;
      controls.target=numberInput(current??0,current??0,max??0);controls.target.setAttribute('data-growth-plan','target');children.push(field('目标等级／加值',controls.target));
    }else if(k==='imprint'){
      controls.levels=(c?.imprint_max||[]).map((max,i)=>numberInput(c.awakening?.levels?.[i]||0,c.awakening?.levels?.[i]||0,max));
      children.push(...controls.levels.map((input,i)=>field('刻印槽'+(i+1)+'目标等级',input)));
      if(controls.levels.length!==3)children.push(empty('此角色当前未开放刻印。'));
    }else if(k==='nodes'){
      controls.nodes=[];
      children.push(node('div',{class:'task-grid'},(s?.nodes||[]).map(n=>{const input=node('input',{type:'checkbox',value:String(n.id),checked:false,disabled:n.active,'data-growth-node':n.id});controls.nodes.push(input);return node('label',{class:'task-choice'},[input,node('span',{text:'节点'+n.id+(n.active?' · 已激活':'')+' · 突破阶级'+n.grade+' · 前置 '+(n.previous.join('、')||'无')+' · '+Object.entries(n.cost||{}).map(([k,v])=>k+'×'+v).join('，')})]);})));
    }else if(k==='node_lock'){
      controls.node=selectOptions((s?.nodes||[]).filter(n=>n.active&&![1,2].includes(n.kind)),n=>'技能节点'+n.id+(n.locked?' · 已锁定':' · 开启'),n=>n.id);
      controls.locked=node('input',{type:'checkbox',checked:true});children.push(field('已激活技能潜能',controls.node),node('label',{},[controls.locked,'锁定（取消勾选为开启）']));
    }else children.push(node('p',{class:'help',text:k==='awaken'?'三个刻印槽必须已满级，按当前设计表支付觉醒费用。':k==='class'?'需已达到本阶段等级上限。':'连接所选服装的潜能。'}));
    details.replaceChildren(...children);
  }
  function readAction(){
    const k=kind.value,c=selectedCharacter(),s=selectedCostume();if(!c)throw Error('请选择角色。');
    if([...details.querySelectorAll('input[type=number]')].some(i=>!i.checkValidity()))throw Error('请输入有效目标等级。');
    let action={kind:k};if(['level','class','talent','imprint','awaken','nodes','connect'].includes(k))action.character=c.index;
    if(['costume','burst','nodes','connect','node_lock'].includes(k)){if(!s)throw Error('请选择该角色实际持有的服装。');action.costume=s.index;}
    if(controls.target)action.target=controls.target.value;
    if(k==='imprint'){if(controls.levels.length!==3)throw Error('该角色尚未开放刻印。');action.levels=controls.levels.map(i=>i.value);}
    if(k==='nodes'){action.ids=controls.nodes.filter(i=>i.checked).map(i=>i.value);if(!action.ids.length)throw Error('请勾选要激活的潜能节点。');}
    if(k==='node_lock'){if(!controls.node.value)throw Error('当前没有可切换的已激活技能潜能。');action.node=controls.node.value;action.locked=controls.locked.checked;}
    return {...action,_label:c.name+(s&&'costume'in action?' · '+s.name:'')+' · '+kind.selectedOptions[0].textContent+(action.target!=null?' → '+action.target:'')};
  }
  const submit=button('执行固定养成计划',guarded(()=>{if(!actions.length)throw Error('请先添加养成目标。');return flow('growth_plan',{expected:options.expected,actions:actions.map(({_label,...a})=>a),...budget.value()});}),{class:'button primary','data-growth-plan':'submit'});
  function drawQueue(){queue.replaceChildren(...actions.map((a,i)=>node('div',{class:'actions'},[node('span',{text:(i+1)+'. '+a._label}),button('移除',()=>{actions.splice(i,1);drawQueue();})])));submit.disabled=busy()||d.stale||!actions.length;}
  characters.onchange=showCostumes;costumes.onchange=show;kind.onchange=show;showCostumes();drawQueue();
  return section('完整养成计划',[node('p',{class:'help',text:options.note}),node('div',{class:'form-grid'},[field('角色',characters),field('角色持有服装',costumes),field('养成目标类型',kind)]),details,button('添加此目标',guarded(()=>{if(actions.length>=100)throw Error('一次最多100项目标。');actions.push(readAction());drawQueue();}),{disabled:busy()||d.stale,'data-growth-plan':'add'}),queue,budget.element,submit]);
}

function loadoutPlanPanel(d){
  const options=d.loadout_options;
  if(!options)return section('库存多角色配装',empty('同步装备和角色库存后可编辑五槽方案。'));
  const characters=selectOptions(options.characters||[],r=>r.name,r=>r.index),transfer=node('input',{type:'checkbox',checked:false}),selectors=node('div',{class:'form-grid'}),queue=node('div'),loadouts=[];let slots=[];
  characters.setAttribute('data-loadout','character');transfer.setAttribute('data-loadout','transfer');
  function show(){const c=options.characters.find(r=>String(r.index)===characters.value);slots=(options.slots||[]).map((label,slot)=>{const choices=options.equipment.filter(e=>e.slot===slot&&(!e.exclusive||e.exclusive===c?.unique)&&(transfer.checked||e.owner==='0'||e.owner===c?.index));const select=selectOptions([{index:'0',name:'空位／卸下'},...choices],e=>e.name+(e.index==='0'?'':' +'+e.level+(e.owner!=='0'&&e.owner!==c?.index?' · 从其他角色转移':'')),e=>e.index);select.value=choices.some(e=>e.index===c?.equipment?.[slot])?c.equipment[slot]:'0';select.setAttribute('data-loadout-slot',slot);return select;});selectors.replaceChildren(...slots.map((s,i)=>field(options.slots[i],s)));}
  const submit=button('应用这份配装方案',guarded(()=>flow('inventory_loadout',{expected:options.expected,allow_transfer:transfer.checked,loadouts:loadouts.map(({_label,...r})=>r)})),{class:'button primary','data-loadout':'submit'});
  function drawQueue(){queue.replaceChildren(...loadouts.map((r,i)=>node('div',{class:'actions'},[node('span',{text:r._label+'：'+r.equipment.map(id=>options.equipment.find(e=>e.index===id)?.name||'空位').join(' / ')}),button('移除',()=>{loadouts.splice(i,1);drawQueue();})])));submit.disabled=busy()||d.stale||!loadouts.length;}
  characters.onchange=show;transfer.onchange=()=>{loadouts.length=0;drawQueue();show();};show();drawQueue();
  return section('库存多角色配装',[node('p',{class:'help',text:options.note}),node('label',{class:'daily-option'},[transfer,'允许转移其他角色当前穿戴的装备（默认关闭；切换会清空本次方案）']),field('持有角色',characters),selectors,button('添加／替换此角色方案',guarded(()=>{const c=options.characters.find(r=>String(r.index)===characters.value);if(!c)throw Error('请选择角色。');const ids=slots.map(s=>s.value),used=new Set(loadouts.filter(r=>r.character!==c.index).flatMap(r=>r.equipment.filter(n=>n!=='0')));if(ids.some(n=>n!=='0'&&used.has(n)))throw Error('同一装备不能在本次方案中给多个角色使用。');const i=loadouts.findIndex(r=>r.character===c.index);if(i>=0)loadouts.splice(i,1);if(loadouts.length>=20)throw Error('一次最多20个角色。');loadouts.push({character:c.index,equipment:ids,_label:c.name});drawQueue();}),{disabled:busy()||d.stale,'data-loadout':'add'}),queue,submit]);
}

let ancientCrystalView=null;

function saveAncientTargets(view){
  if(view!==ancientCrystalView)return Promise.resolve();
  if(view.saving)return view.saving;
  if(!Object.keys(view.pending).length)return Promise.resolve();
  view.saveFailed=false;
  view.saving=(async()=>{
    while(view===ancientCrystalView&&Object.keys(view.pending).length){
      const changes=view.pending;
      view.pending={};
      try{await api('/api/settings/crafting-targets',changes);}
      catch(error){
        view.pending={...changes,...view.pending};
        view.saveFailed=true;
        throw error;
      }
    }
  })().finally(()=>{view.saving=null;view.updateSaveStatus();});
  view.updateSaveStatus();
  return view.saving;
}

function ancientCrystalPanel(d){
  const options=d.crafting_options,guide=options.ancient_crystal;
  if(!Number.isSafeInteger(guide.batch_limit)||!Array.isArray(guide.recipes)||guide.recipes.some(r=>!Number.isSafeInteger(r.recycle_gold)))
    return section('古代水晶打造规划',empty('同步装备工坊以读取新版打造、筛选和满级回收规则。'));
  const view=ancientCrystalView??={targets:{...state.settings?.crafting_targets},pending:{},saving:null,saveFailed:false};
  const {targets}=view;
  const saveStatus=node('span',{'data-ancient-craft':'save-status','aria-live':'polite'});
  const retry=button('重试保存',()=>saveAncientTargets(view).catch(()=>{}),{'data-ancient-craft':'retry-save'});
  view.updateSaveStatus=()=>{
    saveStatus.textContent=view.saveFailed?'目标保存失败。':view.saving?'正在保存目标…':'目标已按账号保存。';
    retry.classList.toggle('hidden',!view.saveFailed);
  };
  view.updateSaveStatus();
  const crystals=guide.stock[guide.crystal]||0;
  const batchSize=numberInput(view.batchSize??1,1,guide.batch_limit);
  batchSize.dataset.ancientCraft='batch-size';
  const finish=node('input',{type:'checkbox',checked:view.finishGear??true,'data-ancient-craft':'finish'});
  finish.onchange=()=>{view.finishGear=finish.checked;};
  const controls=new Map();
  const summary=node('p',{'data-ancient-craft':'summary','aria-live':'polite'});
  const disabled=()=>busy()||d.stale||!!d.refinement_candidate;
  const goals=()=>guide.recipes.filter(r=>Number(controls.get(r.id).value)>r.owned);
  const submit=button('按目标连续打造',guarded(()=>{
    const rows=goals();
    if(disabled()||!rows.length||submit.disabled)return;
    const request={expected:options.expected,batch_size:Number(batchSize.value),finish_gear:finish.checked,goals:rows.map(r=>({
      recipe:r.id,target:Number(controls.get(r.id).value),character:r.worker.index
    }))};
    operationDialog('确认连续打造',close=>node('div',{},[
      node('p',{text:'每批最多 '+request.batch_size+' 件。目标达标前按设定批次打造，水晶、可用材料或仓库空位不足时缩小批次。缺少可合成材料时自动炼金补足，消耗现有原料和催化剂。'}),
      node('p',{class:'help',text:'整批筛选后再判断是否达标。本批产出的 3 星装备全部保留，最终件数可能超过目标。'}),
      node('p',{class:'help',text:'制作或炼金所需角色倒下时，先用复活天赋补血，按天赋消耗天赋神药。'}),
      node('div',{class:'table-scroll'},table(['配方','已有达标','目标','最低星级','满级回收预计金币 / 件'],
        rows.map((r,i)=>[r.name,r.owned,request.goals[i].target,r.min_stars+' 星',r.recycle_gold.toLocaleString('zh-CN')]))),
      node('p',{class:'help',text:'最多使用本次库存里的 '+crystals.toLocaleString('zh-CN')+' 个远古水晶。每批新出的低于 3 星的装备集中强化到 +9 再分解。金币不足时保留本批低星装备并停止。'}),
      ...(request.finish_gear?[node('p',{class:'help',text:'本批新出的 3 星装备自动升满级并精炼到至少 18 分。每件最多尝试强化 500 次。精炼每批最多 100 次，未达标时会继续下一批，直到达标、资源不足、游戏停止或手动停止。'})]:[]),
      button('确认开始打造',guarded(async()=>{
        if(disabled())return;
        try{await saveAncientTargets(view);}catch(_){throw Error('目标保存失败，请重试保存。');}
        if(view!==ancientCrystalView||disabled())return;
        close();
        await flow('target_crafting',request);
      }),{class:'button danger','data-ancient-craft':'confirm'}),
      button('取消',close)
    ]));
  }),{class:'button primary','data-ancient-craft':'submit'});
  const gapCells=new Map();
  function update(){
    const invalid=[...controls.values()].some(input=>!input.checkValidity()||!Number.isSafeInteger(Number(input.value)));
    const invalidBatch=!batchSize.checkValidity()||!Number.isSafeInteger(Number(batchSize.value));
    const rows=goals();
    for(const r of guide.recipes){
      const input=controls.get(r.id);
      gapCells.get(r.id).textContent=input.checkValidity()?String(Math.max(0,Number(input.value)-r.owned)):'—';
    }
    const missing=rows.reduce((sum,r)=>sum+Number(controls.get(r.id).value)-r.owned,0);
    const shortTalent=rows.some(r=>!r.worker);
    const lacksCrystal=rows.length>0&&crystals<rows[0].cost[guide.crystal];
    summary.textContent='可用远古水晶 '+crystals.toLocaleString('zh-CN')+
      (invalid?' · 请输入非负整数目标':invalidBatch?' · 批次须为 1–'+guide.batch_limit+' 件':shortTalent?' · 所选配方需要 Lv.5 制作天赋':lacksCrystal?' · 水晶不足一次打造':' · 共缺 '+missing+' 件');
    submit.disabled=disabled()||invalid||invalidBatch||shortTalent||lacksCrystal||!rows.length;
  }
  batchSize.oninput=()=>{
    if(batchSize.checkValidity())view.batchSize=Number(batchSize.value);
    update();
  };
  const rows=guide.recipes.map(r=>{
    const input=numberInput(targets[r.id]??0,0,2147483647);
    input.dataset.ancientTarget=r.id;
    input.setAttribute('aria-label',r.name+'目标件数');
    input.oninput=()=>{
      const count=Number(input.value);
      if(input.checkValidity()&&Number.isSafeInteger(count)&&count!==(targets[r.id]??0)){
        targets[r.id]=view.pending[r.id]=count;
        saveAncientTargets(view).catch(()=>{});
      }
      update();
    };
    controls.set(r.id,input);
    const gap=node('span',{'data-ancient-gap':r.id});
    gapCells.set(r.id,gap);
    return [r.school,r.name,r.min_stars+' 星',r.owned,
      node('div',{class:'ancient-crystal-target'},[input]),gap,r.cost[guide.crystal]];
  });
  update();
  return section('古代水晶打造规划',[
    node('p',{class:'help',text:'目标件数决定何时停止打造该配方，每轮按设定批次打造并在整批筛选后检查。填 0 跳过。'}),
    node('div',{class:'actions help'},[saveStatus,retry]),
    node('div',{class:'form-grid'},[field('每批最多打造件数',batchSize),node('label',{class:'daily-option'},[finish,'新出的 3 星装备升满级并精炼到 18 分'])]),
    summary,node('div',{class:'table-scroll'},table(['分组','配方','保留星级','已有达标','目标件数','缺口','水晶 / 次'],rows)),submit
  ]);
}
