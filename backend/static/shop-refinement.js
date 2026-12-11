'use strict';

function smeltingDialog(e){
  const info=e._smelting;
  if(state.panels.equipment?.refinement_candidate){notice('请先采用或维持现有属性精炼候选。');return;}
  if(!info?.available){notice(info?.reason||'请同步装备后查看强化级别精炼。');return;}
  operationDialog('强化级别精炼 · '+named(e),close=>{
    const attempts=numberInput(1,1,100),score=numberInput(0,0,info.maximum_score),gold=numberInput(0,0,1000000000000000),materials=new Map();
    attempts.setAttribute('data-smelting','attempts');score.setAttribute('data-smelting','target');gold.setAttribute('data-smelting','gold');
    const costView=node('div',{'data-smelting':'cost'}),error=node('p',{class:'help','data-smelting':'error'}),budgets=node('div',{class:'form-grid'},[field('金币最多消耗',gold)]);
    const single=node('input',{type:'checkbox','data-smelting':'single'});
    const costs=info.costs||[];
    for(const c of costs){if(c.type===4)continue;const key=c.type+':'+c.id;if(materials.has(key))continue;const input=numberInput(0,0,1000000000000);input.setAttribute('data-smelting-material',key);materials.set(key,input);budgets.append(field(c.name+'最多消耗',input));}
    const valid=input=>input.value!==''&&Number.isSafeInteger(Number(input.value))&&input.checkValidity();
    const submit=button('确认执行强化级别精炼',guarded(async()=>{
      draw();if(submit.disabled)return;
      const parameters={equipment:String(e.inven_index),expected:info.expected,attempts:attempts.value,target_score:score.value,gold_budget:gold.value,material_budget:Object.fromEntries([...materials].map(([key,input])=>[key,input.value]))};
      if(single.checked)parameters.single=true;
      close();await flow('smelt',parameters);
    }),{class:'button primary','data-smelting':'submit'});
    function draw(){
      const messages=[],n=Number(attempts.value);
      if(!valid(attempts))messages.push('最多次数为1–100的整数');
      if(!valid(score))messages.push('目标分数为0–'+info.maximum_score+'的整数');
      if(Number(score.value)>0&&Number(score.value)<=info.score)messages.push('当前评分已达到该目标，请选择更高目标或不设目标');
      costView.replaceChildren(table(['消耗','每次','本次最多'],costs.map(c=>[c.name,String(c.count),valid(attempts)?String(c.count*n):'请输入有效次数'])));
      for(const c of costs){const input=c.type===4?gold:materials.get(c.type+':'+c.id);if(!input||!valid(input)||!valid(attempts)||Number(input.value)<c.count*n)messages.push(c.name+'预算不足以覆盖最多次数或无效');}
      error.textContent=messages.join('；');submit.disabled=busy()||messages.length>0;
    }
    for(const input of [attempts,score,gold,...materials.values()])input.addEventListener('input',draw);
    const fill=button('按当前最多次数填入预算',()=>{if(!valid(attempts))return;for(const c of costs){const input=c.type===4?gold:materials.get(c.type+':'+c.id);if(input)input.value=String(c.count*Number(attempts.value));}draw();},{'data-smelting':'fill-budget'});
    const targetButtons=[18,22].map(value=>button('攻略参考：'+value+' 分',()=>{score.value=String(value);draw();},{disabled:value<=info.score||value>info.maximum_score,'data-refine-score':String(value)}));
    single.onchange=()=>{
      attempts.disabled=score.disabled=single.checked;
      if(single.checked){attempts.value='1';score.value='0';}
      targetButtons.forEach((button,i)=>{button.disabled=single.checked||[18,22][i]<=info.score||[18,22][i]>info.maximum_score;});
      draw();
    };
    draw();
    return node('div',{},[node('p',{text:'当前评分 '+info.score+' / '+info.maximum_score}),
      node('p',{class:'help',text:'调整强化级别评分，结果由服务器决定。目标分数仅为停止条件；属性词条与装备稀有度、品质保持不变。'}),
      node('label',{class:'daily-option'},[single,'使用单次精炼']),
      node('div',{class:'form-grid'},[field('最多尝试次数',attempts),field('达到分数停止（0 不设）',score)]),node('div',{class:'actions'},targetButtons),
      node('p',{class:'help',text:'18／22分为普通UR装备攻略参考；按所选装备当前评分选择，不能保证命中。'}),costView,budgets,fill,
      node('p',{class:'help',text:'预算默认0，不自动消费。执行前重新核对装备、费用与可用余额；按服务器实际次数计费。中断后只核对原结果，不重复精炼。'}),error,submit]);
  });
}

const shopView={group:'all',search:'',wishOnly:false,page:0,selected:new Map()};

function shopsPage(d){
  const saved=state.settings.shops||{wishlist:[],reserves:{}},wishlist=new Set(saved.wishlist||[]),reserveValues={...saved.reserves};
  const all=(d.shops||[]).flatMap(s=>(s.products||[]).map(p=>({...p,shop_name:s.name,shop_id:String(s.id)}))),byKey=new Map(all.map(p=>[p.product_key,p]));
  for(const [key,chosen] of shopView.selected){const p=byKey.get(key);if(!p||p.expected!==chosen.expected||!p.available)shopView.selected.delete(key);}
  const groups=selectOptions([{id:'all',name:'全部常驻商店'},...(d.shops||[])],r=>r.name,r=>r.id);groups.value=shopView.group;
  if(!groups.value){groups.value='all';shopView.group='all';}
  const search=node('input',{type:'search',value:shopView.search,placeholder:'搜索商品或货币','aria-label':'搜索常驻商品'}),onlyWish=node('input',{type:'checkbox',checked:shopView.wishOnly,'data-shop':'wish-only'});
  const container=node('div',{'data-shop':'products'}),preview=node('div',{'data-shop':'plan'}),wallets=node('div',{class:'cards'}),reservesBox=node('div',{class:'form-grid'}),pageInfo=node('span',{class:'help'});
  const allCurrencies=new Map();for(const s of d.shops||[])for(const c of s.currencies||[])allCurrencies.set(c.currency_key,c);
  for(const p of all)if(!allCurrencies.has(p.price.currency_key))allCurrencies.set(p.price.currency_key,{...p.price,count:p.stock,current:p.stock_current});
  const reserveInputs=new Map();
  for(const [key,c] of allCurrencies){
    wallets.append(node('article',{class:'card'},[node('strong',{text:c.name}),node('p',{text:c.count==null?'执行前核对余额':String(c.count)}),node('small',{text:c.current?'当前可用道具':'最近登录快照'})]));
    const input=numberInput(String(reserveValues[key]??0),0,1000000000000);input.setAttribute('data-shop-reserve',key);reserveInputs.set(key,input);reservesBox.append(field(c.name+'至少保留',input));
    input.addEventListener('input',()=>{reserveValues[key]=input.value;drawPlan();});
  }
  const selected=()=>[...shopView.selected.values()];
  const totals=()=>{const result=new Map();for(const p of selected()){const price=byKey.get(p.product_key)?.price;if(price)result.set(price.currency_key,{...price,total:(result.get(price.currency_key)?.total||0)+price.count*p.count});}return [...result.values()];};
  const validReserves=()=>[...reserveInputs.values()].every(i=>i.value!==''&&Number.isSafeInteger(Number(i.value))&&i.checkValidity());
  const reserveParameters=()=>Object.fromEntries(Object.entries(reserveValues).map(([k,v])=>[k,String(v)]));
  const buy=button('预览并兑换所选商品',guarded(()=>flow('shop_buy',{products:selected().map(({group_id,id,sale_group,count,expected})=>({group_id,id,sale_group,count,expected})),reserves:reserveParameters()})),{class:'button primary','data-shop':'buy'});
  const save=button('保存心愿单与货币预留',guarded(async()=>{
    if(!validReserves())throw Error('请输入有效的货币预留整数。');
    state.settings=await api('/api/settings',{...state.settings,shops:{wishlist:[...wishlist],reserves:reserveParameters()}});
    notice('已保存常驻商店设置；未兑换商品。');
  }),{'data-shop':'save'});
  function drawPlan(){
    const costs=totals(),valid=validReserves(),invalidCounts=selected().filter(chosen=>{const p=byKey.get(chosen.product_key);return !p||!p.available||!Number.isSafeInteger(chosen.count)||chosen.count<1||chosen.count>p.max_count;});
    preview.replaceChildren(node('p',{text:'固定清单：'+selected().length+' 项商品'}),
      ...(costs.length?[table(['货币','本次费用','兑换后至少保留'],costs.map(c=>[c.name,String(c.total),String(reserveValues[c.currency_key]??0)]))]:[empty('勾选商品并输入数量后显示总费用。')]),
      ...(!valid?[node('p',{class:'help',text:'货币预留必须是范围内的整数。'})]:[]),
      ...(invalidCounts.length?[node('p',{class:'help',text:'商品当前可兑换数量已变化，请重新输入所选商品数量。'})]:[]));
    buy.disabled=busy()||!selected().length||selected().length>100||!valid||invalidCounts.length>0;save.disabled=!!state.submitting||!valid;
    if(selected().length>100)preview.append(node('p',{class:'help',text:'每次最多兑换100项，请减少本次清单。'}));
  }
  function draw(){
    const term=shopView.search.toLowerCase(),rows=all.filter(p=>(shopView.group==='all'||p.shop_id===shopView.group)&&(!shopView.wishOnly||wishlist.has(p.product_key))&&(!term||(p.name+' '+p.shop_name+' '+p.price.name).toLowerCase().includes(term)));
    const pages=Math.max(1,Math.ceil(rows.length/40));shopView.page=Math.max(0,Math.min(shopView.page,pages-1));
    container.replaceChildren(rows.length?table(['选择／心愿','商品','商店／周期','价格','限购／重置','数量'],rows.slice(shopView.page*40,(shopView.page+1)*40).map(p=>{
      const pick=node('input',{type:'checkbox',checked:shopView.selected.has(p.product_key),disabled:busy()||!p.available,'data-shop-select':p.product_key,'aria-label':'兑换 '+p.name});
      const wish=node('input',{type:'checkbox',checked:wishlist.has(p.product_key),'data-shop-wish':p.product_key,'aria-label':'收藏 '+p.name});
      const count=numberInput(shopView.selected.get(p.product_key)?.count||1,1,Math.max(1,p.max_count));count.disabled=busy()||!p.available;count.setAttribute('data-shop-count',p.product_key);
      const choose=()=>{if(pick.checked&&count.value!==''&&Number.isInteger(Number(count.value))&&count.checkValidity())shopView.selected.set(p.product_key,{...p,count:Number(count.value)});else shopView.selected.delete(p.product_key);drawPlan();};
      pick.onchange=choose;count.oninput=()=>{if(shopView.selected.has(p.product_key))choose();};wish.onchange=()=>{wish.checked?wishlist.add(p.product_key):wishlist.delete(p.product_key);if(shopView.wishOnly)draw();};
      return [node('div',{},[node('label',{},[pick,'兑换']),node('label',{},[wish,'心愿'])]),
        node('div',{},[node('strong',{text:p.name}),node('small',{class:'help',text:p.reason||p.reward?.name||''})]),
        p.shop_name+' · '+p.limit_name,p.price.name+' × '+p.price.count,
        node('span',{},[p.remaining==null?'不限购':'本期剩余 '+p.remaining,...(Number(p.reset_time)>0?[node('small',{class:'help',text:'重置 '+new Date(Number(p.reset_time)).toLocaleString('zh-CN')})]:[]),...(Number(p.end_time)>0?[node('small',{class:'help',text:'结束 '+new Date(Number(p.end_time)).toLocaleString('zh-CN')})]:[])]),count];
    })):empty('当前筛选没有在售商品；轮换商品按服务器当前销售窗口显示。'));
    pageInfo.textContent=rows.length+' 项 · 第 '+(shopView.page+1)+' / '+pages+' 页';previous.disabled=shopView.page===0;next.disabled=shopView.page>=pages-1;drawPlan();
  }
  const previous=button('上一页',()=>{shopView.page--;draw();}),next=button('下一页',()=>{shopView.page++;draw();});
  groups.onchange=()=>{shopView.group=groups.value;shopView.page=0;draw();};search.oninput=()=>{shopView.search=search.value;shopView.page=0;draw();};onlyWish.onchange=()=>{shopView.wishOnly=onlyWish.checked;shopView.page=0;draw();};
  const selectWishes=button('选入当前可买心愿商品',()=>{for(const p of all)if(wishlist.has(p.product_key)&&p.available&&!shopView.selected.has(p.product_key))shopView.selected.set(p.product_key,{...p,count:1});draw();},{disabled:busy(),'data-shop':'select-wishes'});
  draw();
  return node('div',{},[section('常驻货币与预留',[node('p',{class:'help',text:d.wallet_note}),wallets,node('details',{},[node('summary',{text:'设置每种货币的最低保留量'}),reservesBox]),save]),
    section('常驻兑换商品',[node('div',{class:'toolbar'},[groups,search,node('label',{},[onlyWish,'只看心愿单'])]),node('div',{class:'actions'},[selectWishes,button('清空本次清单',()=>{shopView.selected.clear();draw();},{'data-shop':'clear'})]),container,node('div',{class:'table-footer'},[pageInfo,node('div',{},[previous,next])])]),
    section('本次兑换计划',[preview,node('p',{class:'help',text:'心愿单不会自动购买。确认后只处理固定商品与数量；先核对总费用、当前限购和货币预留，每项兑换后检查购买次数与余额。'}),buy])]);
}

function refinementComparison(candidate){
  const original=candidate.original||{},changed=candidate.candidate||{};
  return table(['词条位置','原属性','候选属性'],['main','sub'].flatMap(kind=>(original[kind]||[]).map((s,i)=>{
    const n=changed[kind]?.[i];return [(kind==='main'?'主属性 ':'副属性 ')+(i+1),s.name+' '+s.display_value,n?n.name+' '+n.display_value:'未返回'];
  })));
}

function refinementCandidatePanel(candidate){
  if(!candidate)return null;
  if(!candidate.available)return section('待确认的属性精炼',node('p',{text:candidate.reason}));
  const choose=is_confirm=>flow('equip_refine_confirm',{equipment:candidate.equipment,expected:candidate.expected,candidate_expected:candidate.candidate_expected,is_confirm});
  return section('待确认的属性精炼结果',[node('p',{text:candidate.reason}),refinementComparison(candidate),node('div',{class:'actions'},[
    button('保留原属性',guarded(()=>choose(false)),{disabled:busy(),'data-refinement':'keep'}),
    button('采用新属性',guarded(()=>choose(true)),{disabled:busy(),class:'button primary','data-refinement':'accept'})])]);
}

function attributeRefinementDialog(e){
  const info=e._refinement;
  if(!info?.available){notice(info?.reason||'请同步装备词条后再操作。');return;}
  if(state.panels.equipment?.refinement_candidate){notice('已有待确认候选，请先在装备工坊顶部采用或保留该结果。');return;}
  operationDialog('属性精炼 · '+named(e),close=>{
    const mode=selectOptions([{id:'single',name:'生成一次候选，手动选择'},{id:'auto',name:'按目标连续，达标停止'}],r=>r.name,r=>r.id),attempts=numberInput(10,1,100),gold=numberInput(0,0,1000000000000),materialInputs=new Map(),slotInputs=[],costView=node('div',{'data-refinement':'cost'}),error=node('p',{class:'help','data-refinement':'error'});
    mode.setAttribute('data-refinement','mode');attempts.setAttribute('data-refinement','attempts');gold.setAttribute('data-refinement','gold');
    const slots=['main','sub'].flatMap(kind=>(info[kind]||[]).map(s=>{
      const lock=node('input',{type:'checkbox',disabled:!s.changeable,'data-refinement-lock':kind+':'+s.index,'aria-label':'锁定'+(kind==='main'?'主':'副')+'属性'+(s.index+1)});
      const target=selectOptions(s.choices||[],r=>r.name,r=>r.id);target.multiple=true;target.size=Math.min(4,Math.max(2,(s.choices||[]).length));target.setAttribute('data-refinement-target',kind+':'+s.index);for(const o of target.options)o.selected=false;
      const enabled=node('input',{type:'checkbox',disabled:!s.changeable,'data-refinement-goal':kind+':'+s.index});
      slotInputs.push({kind,slot:s,lock,target,enabled});
      return [(kind==='main'?'主属性 ':'副属性 ')+(s.index+1),s.name+' '+s.display_value,
        node('label',{},[lock,s.changeable?'锁定（额外材料）':s.reason||'固定属性']),node('div',{},[node('label',{},[enabled,'要求此位置达标']),target])];
    }));
    const budgets=node('div',{class:'form-grid'},[field('金币最多消耗',gold)]);
    for(const c of info.costs||[]){if(c.type===4)continue;const key=c.type+':'+c.id;if(materialInputs.has(key))continue;const input=numberInput(0,0,1000000000000);input.setAttribute('data-refinement-material',key);materialInputs.set(key,input);budgets.append(field(c.name+'最多消耗',input));}
    const costs=()=>{const n=slotInputs.filter(s=>s.lock.checked).length,result=new Map();for(const c of info.costs||[]){const key=c.type+':'+c.id;result.set(key,{...c,total:(result.get(key)?.total||0)+c.count+c.lock_count*n});}return [...result.values()];};
    const fill=()=>{const count=mode.value==='auto'?Number(attempts.value):1;for(const c of costs()){const input=c.type===4?gold:materialInputs.get(c.type+':'+c.id);if(input)input.value=String(c.total*count);}draw();};
    const submit=button('预览属性精炼',guarded(async()=>{
      const params={equipment:String(e.inven_index),expected:info.expected,main_locks:slotInputs.filter(s=>s.kind==='main').map(s=>s.lock.checked),sub_locks:slotInputs.filter(s=>s.kind==='sub').map(s=>s.lock.checked),gold_budget:gold.value,material_budget:Object.fromEntries([...materialInputs].map(([k,input])=>[k,input.value]))};
      const auto=mode.value==='auto';if(auto){params.attempts=attempts.value;params.targets=slotInputs.filter(s=>s.enabled.checked).map(s=>({kind:s.kind,index:s.slot.index,ids:[...s.target.selectedOptions].map(o=>Number(o.value))}));}
      close();await flow(auto?'equip_refine_auto':'equip_refine',params);
    }),{class:'button primary','data-refinement':'submit'});
    function draw(){
      const auto=mode.value==='auto',messages=[];attempts.disabled=!auto;
      for(const s of slotInputs){s.enabled.disabled=!auto||!s.slot.changeable||s.lock.checked;s.target.disabled=s.enabled.disabled||!s.enabled.checked;if(s.lock.checked)s.enabled.checked=false;}
      const current=costs();costView.replaceChildren(table(['每次消耗','数量'],current.map(c=>[c.name,String(c.total)])));
      if(!slotInputs.some(s=>s.slot.changeable&&!s.lock.checked))messages.push('至少保留一个可精炼词条未锁定');
      if(auto&&(!Number.isInteger(Number(attempts.value))||!attempts.checkValidity()))messages.push('尝试次数为1–100');
      if(auto&&!slotInputs.some(s=>s.enabled.checked))messages.push('请选择至少一个目标位置');
      if(auto&&slotInputs.some(s=>s.enabled.checked&&!s.target.selectedOptions.length))messages.push('请为所选目标位置选择允许的属性（可多选）');
      for(const c of current){const input=c.type===4?gold:materialInputs.get(c.type+':'+c.id);if(!input||input.value===''||!Number.isSafeInteger(Number(input.value))||!input.checkValidity()||Number(input.value)<c.total)messages.push(c.name+'预算不足一次或无效');}
      error.textContent=messages.join('；');submit.disabled=busy()||messages.length>0;
    }
    for(const s of slotInputs)for(const input of [s.lock,s.enabled,s.target])input.addEventListener('change',draw);
    for(const input of [mode,attempts,gold,...materialInputs.values()])input.addEventListener('input',draw);mode.addEventListener('change',draw);
    fill();
    return node('div',{},[node('p',{class:'help',text:'属性精炼改变词条种类，结果由服务器生成。固定属性不需要锁定费用；首条主属性的独立切换不包含在随机精炼中。'}),
      node('div',{class:'form-grid'},[field('精炼方式',mode),field('最多尝试次数',attempts)]),table(['位置','当前属性','锁定','连续模式目标'],slots),
      ...(info.private_option?[node('p',{text:'专属属性：'+info.private_option.name+' '+info.private_option.display_value+'（保留）'})]:[]),costView,
      node('p',{class:'help',text:'连续模式要求所有已选位置同时满足，各位置可接受多个属性；未达标保留原属性，达标采用并停止。'}),budgets,
      button('按当前次数填入预算上限',fill,{'data-refinement':'fill-budget'}),node('p',{class:'help',text:'次数和预算均为上限。材料不足或产生未确认结果时停止；单次候选在装备工坊顶部手动选择。'}),error,submit]);
  });
}
