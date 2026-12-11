'use strict';
// Real locally exported artwork only. No game/CDN requests or credentials.
let gameIconManifest={entries:{},sprites:{}};
let gameArtworkManifest={entries:{},sprites:{}};
let growthCatalog={characters:{},costumes:{},elements:[]};
const itemIconKinds={5:'food',6:'character',8:'resource',9:'box',10:'equipment',11:'costume',13:'quest_item',14:'use_item',17:'collection',19:'ticket'};
async function loadGameIcons(){
  await Promise.all([
    ['manifest.json',m=>{gameIconManifest=m;},m=>m.entries&&m.sprites],
    ['artwork-manifest.json',m=>{gameArtworkManifest=m;},m=>m.entries&&m.sprites],
    ['growth-catalog.json',m=>{growthCatalog=m;},m=>m.characters&&m.costumes&&Array.isArray(m.elements)]
  ].map(async([file,assign,valid])=>{
    try{
      const r=await fetch('/static/game-icons/'+file);
      if(!r.ok)return;
      const m=await r.json();
      if(m.schema===1&&valid(m))assign(m);
    }catch{/* Optional local art cache: all names and controls stay usable. */}
  }));
}
function gameIconKeys(value){
  value=value||{};
  const label=value._name||value;
  let kind=label.kind||itemIconKinds[value.type]||(value.base_info?'equipment':null);
  let id=label.id??value.item_id??value.id??value.base_info?.id;
  if(kind==='currency')id=label.item_type??value.item_type??value.type??id;
  if(!kind&&value.type!=null&&value.item_id===0){kind='currency';id=value.type;}
  const keys=[];
  // Held skin/design overrides default art. Inventory indices never name art.
  if(kind==='costume'&&Number(value.design_id)>0)keys.push('costume_design:'+value.design_id);
  if(kind==='character'&&Number(value.costume_id)>0)keys.push('costume:'+value.costume_id);
  if(kind&&id!=null)keys.push(kind+':'+id);
  return keys;
}
function gameIcon(value={},size='normal'){
  const keys=gameIconKeys(value),label=value._name||value;
  const name=label.display_name||label.name||value.name||'游戏图标';
  const kind=keys[0]?.split(':')[0]||'';
  const portrait=['character','costume','costume_design','unique_character','friendship','dating'].includes(kind);
  const e=node('span',{class:'game-icon '+(portrait?'portrait ':'')+(size==='large'?'large':size==='small'?'small':''),'data-icon-key':keys[0]||'',title:name});
  const fallback=()=>{
    e.classList.add('is-fallback');e.title='图标暂缺 · '+name;
    e.replaceChildren(icon(portrait?'users':kind==='equipment'?'shield':'gift'));
  };
  const key=keys.find(k=>gameIconManifest.entries[k]);
  const sprite=key&&gameIconManifest.sprites[gameIconManifest.entries[key]];
  if(!sprite||!/^[a-f0-9]{24}\.webp$/.test(sprite.file||'')){fallback();return e;}
  e.dataset.iconKey=key;
  e.append(node('img',{src:'/static/game-icons/'+sprite.file,alt:'',width:40,height:40,loading:'lazy',decoding:'async',onerror:fallback}));
  return e;
}
function entityLabel(value,id,sub=''){
  const label=value._name||value;
  return labelCell(label.display_name||label.name||'未解析',id??value.id??value.item_id??value.base_info?.id??label.id??0,sub,value);
}
function gameArtwork(value={}){
  const keys=gameIconKeys(value),label=value._name||value,name=label.display_name||label.name||value.name||'角色';
  const frame=node('span',{class:'game-artwork','aria-hidden':'true'});
  const fallback=()=>{frame.classList.add('is-fallback');frame.title='立绘暂缺 · '+name;frame.replaceChildren(icon('users'));};
  const key=keys.find(k=>gameArtworkManifest.entries[k]);
  const sprite=key&&gameArtworkManifest.sprites[gameArtworkManifest.entries[key]];
  if(!sprite||!/^[a-f0-9]{24}\.webp$/.test(sprite.file||'')){fallback();return frame;}
  frame.dataset.artworkKey=key;frame.dataset.variant=sprite.variant||'full';
  frame.append(node('img',{src:'/static/game-icons/'+sprite.file,alt:'',width:sprite.width,height:sprite.height,loading:'lazy',decoding:'async',onerror:fallback}));
  return frame;
}
