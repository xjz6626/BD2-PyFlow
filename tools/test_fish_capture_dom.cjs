'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '..');
const {JSDOM, VirtualConsole} = require(path.join(root, 'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const sink = new VirtualConsole(), errors = [], checks = [];
sink.on('jsdomError', e => errors.push(e.message));
const dom = new JSDOM(fs.readFileSync(path.join(root, 'backend/templates/index.html'), 'utf8'), {
  url: 'http://127.0.0.1:8772/', runScripts: 'outside-only', virtualConsole: sink
});
const w = dom.window, ctx = dom.getInternalVMContext();
const run = text => vm.runInContext(text, ctx), get = s => w.document.querySelector(s);
const tick = () => new Promise(resolve => setImmediate(resolve));
w.fetch = async () => { throw Error('Unexpected network request'); };
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
w.HTMLDialogElement.prototype.close = function () { this.open = false; };
for (const file of ['app.js', 'assistant.js', 'shop-refinement.js', 'asset-plans.js']) {
  const source = fs.readFileSync(path.join(root, 'backend/static', file), 'utf8');
  run(source.replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m, ''));
}
run(`state.login={authenticated:true};state.meta={routes:[],operations:{},features:[]};
  state.settings={};state.panels={};state.syncStatus={};
  var submits=[];prepare=async(kind,name,parameters)=>submits.push({kind,name,parameters});
  gameIcon=()=>node('span');gameArtwork=()=>node('span');`);
const check = (name, fn) => { fn(); checks.push(name); };
const submissions = () => JSON.parse(run('JSON.stringify(submits)'));
const change = (element, value, event = 'change') => {
  element.value = value;
  element.dispatchEvent(new w.Event(event, {bubbles: true}));
};
const append = (func, data) => run(`$('feature-body').replaceChildren(${func}(${JSON.stringify(data)}))`);

async function main() {
  const index = '9007199254740993';
  const life = {
    fishing_shop: {
      available:true, rods:[{name:'已装鱼竿',equipped:true},{name:'远投鱼竿',index}],
      skins:[{name:'船外观',id:1,price:20,owned:false}],
      fish:[{name:'可出售鱼',index,size:5,sellable:true},{name:'锁定鱼',index:'12',size:5,locked:true,sellable:false}],
      products:[{name:'饵团',units:1,price:300,group:1,id:15,max_count:3},{name:'已购鱼竿',units:1,price:100,group:1,id:1,max_count:0}],
      waters:[{name:'海域',level:1}]
    },
    life_world:{current:0,worlds:[{id:4,name:'岛屿'}]}
  };
  append('lifePage', life);
  const sale = () => get('[data-fish-shop="sell"]');
  check('Locked fish cannot be selected and nothing is selected initially', () => {
    assert(get('[data-fish-index="12"]').disabled);
    assert(sale().disabled);
  });
  get(`[data-fish-index="${index}"]`).click();
  sale().click();
  check('Sale preview presents the selected fish without sending', () => {
    assert.equal(submissions().length,0);
    assert(get('#operation-content').textContent.includes('可出售鱼'));
  });
  get('[data-capture-confirm]').click(); await tick();
  check('Sale only sends the chosen fish and preserves int64 indices', () => assert.deepEqual(submissions().at(-1),
    {kind:'workflow',name:'fishing_sell',parameters:{ids:[index]}}));
  const count = get('[aria-label="饵团 兑换数量"]'), buy = get('[data-fish-shop="buy"]');
  change(count, '4', 'input');
  check('Fishing offer cap blocks oversized purchases', () => {
    assert(buy.disabled);
    assert(get('[aria-label="已购鱼竿 兑换数量"]').disabled);
  });
  change(count, '2', 'input');
  buy.click(); get('[data-capture-confirm]').click(); await tick();
  check('Fishing offer shows total and sends reviewed price', () => {
    assert(get('#feature-body').textContent.includes('合计 600 钓鱼币'));
    assert.deepEqual(submissions().at(-1).parameters,{group:1,id:15,count:'2',price:300});
  });
  get('[data-fish-shop="rod"]').click(); await tick();
  check('Rod preview uses current selected inventory index', () => assert.equal(submissions().at(-1).parameters.rod,index));
  check('Choosing a life world initially requires explicit selection', () => assert(get('[data-life-world="choose"]').disabled));
  change(get('[aria-label="选择生活世界"]'), '4');
  get('[data-life-world="choose"]').click(); get('[data-capture-confirm]').click(); await tick();
  check('Life world preview sends only the selected world', () => assert.equal(submissions().at(-1).parameters.world_id,'4'));
  append('lifePage', {...life,stale:true});
  check('Stale fishing state disables purchase, sale and rod change', () => {
    assert(get('[data-fish-shop="sell"]').disabled);
    assert(get('[data-fish-shop="buy"]').disabled);
    assert(get('[data-fish-shop="rod"]').disabled);
  });

  const stage = {id:6,name:'剧情阶段',current:1,target:1,ready:true,expected:'a'.repeat(64),reason:'目标已完成'};
  const story = {pack_story:{selected:{id:2007,name:'卡带',stage},packs:[{id:2007,name:'卡带',cleared:5},{id:3,name:'另一卡带',cleared:0}]}};
  append('packStoryPanel', story);
  change(get('[aria-label="选择剧情卡带"]'),'3');
  get('[data-pack-story="inspect"]').click(); await tick();
  check('User can switch the story detail via a read-only panel operation', () => assert.deepEqual(submissions().at(-1).parameters,
    {feature:'adventure',pack_id:'3'}));
  get('[data-pack-story="clear"]').click(); get('[data-capture-confirm]').click(); await tick();
  check('Story preview fixes current stage and fingerprint', () => assert.deepEqual(submissions().at(-1).parameters,
    {pack_id:2007,quest_id:6,expected:stage.expected}));
  append('packStoryPanel', {...story,stale:true});
  check('Stale story progress cannot turn in a quest', () => assert(get('[data-pack-story="clear"]').disabled));

  story.pack_story.packs[0].kind='event';
  story.pack_story.packs[1].kind='main';
  story.pack_story.selected.difficulties=[{label:'普通',complete:true},
    {label:'困难',current:true},{label:'超困难'}];
  story.pack_story.selected.quick={available:true,remaining:['困难','超困难'],reason:''};
  const adventure = {...story,hunts:[],event_pack_story:{stories:[
    {uid:31,group_id:1,id:1,name:'开放章节',available:true,start_time:'1000',end_time:'2000'},
    {uid:32,group_id:1,id:2,name:'后续章节',available:false,reason:'请先完成前置剧情',start_time:'1000',end_time:'2000'},
  ]}};
  append('adventurePage', adventure);
  check('The adventure page shows both cartridge types and locks gated event chapters', () => {
    assert(get('optgroup[label="主线卡带"] option'));
    assert(get('optgroup[label="活动卡带"] option'));
    assert.deepEqual([...get('[aria-label="卡带各难度通关状态"]').children].map(x=>x.textContent),
      ['普通 · 已通关','困难 · 当前难度','超困难 · 未记录通关']);
    assert(!get('[data-pack-story="clear"]').disabled);
    assert(get('[data-event-pack-story="32"]').disabled);
  });
  const beforeQuick = submissions().length;
  get('[data-pack-story="quick"]').click(); await tick();
  assert.equal(submissions().length,beforeQuick);
  assert.match(get('#operation-content').textContent,/困难 → 超困难.*克制预设/);
  get('[data-capture-confirm]').click(); await tick();
  check('Quick difficulty run confirms a single chosen cartridge', () => assert.deepEqual(submissions().at(-1),
    {kind:'workflow',name:'pack_story_quick',parameters:{pack_id:2007}}));
  const beforeChapter = submissions().length;
  get('[data-event-pack-story="31"]').click(); await tick();
  assert.equal(submissions().length,beforeChapter);
  get('[data-capture-confirm]').click(); await tick();
  check('Event chapter confirmation submits exactly the selected schedule and chapter', () => assert.deepEqual(submissions().at(-1),
    {kind:'workflow',name:'event_story',parameters:{uid:31,group_id:1,id:1}}));
  append('adventurePage', {...adventure,stale:true});
  check('Stale event chapter data disables the advance control', () => assert(get('[data-event-pack-story="31"]').disabled));
  check('Stale cartridge progression disables quick battles', () => assert(get('[data-pack-story="quick"]').disabled));

  run("activityTab='minigames'");
  append('activitiesPage',{boards:[{uid:17,name:'骰子棋盘',laps:1,position:3,cost:1,cost_type:8,cost_id:10,token:'代币',available:true}]});
  get('[data-board-play="17"]').click(); get('[data-capture-confirm]').click(); await tick();
  check('Board uses the selected schedule and unit payment', () => assert.deepEqual(submissions().at(-1),
    {kind:'workflow',name:'event_board_play',parameters:{uid:17,cost:1,cost_type:8,cost_id:10}}));

  const item={name:'选择券',item_unique_id:index,item_count:1,item_id:5,type:8,_use:{kind:'costume',choices:[{id:7,name:'可选服装'}]}};
  run(`useInventoryDialog(${JSON.stringify(item)})`);
  check('Costume redemption does not default to a choice', () => assert(get('[data-use-inventory="preview"]').disabled));
  change(get('[aria-label="选择要兑换的服装"]'),'7');
  get('[data-use-inventory="preview"]').click(); await tick();
  check('Costume redemption preserves the exact inventory ID and choice', () => assert.deepEqual(submissions().at(-1).parameters,
    {index,type:8,id:5,count:1,choice:'7'}));

  const gear={name:'精炼装备',inven_index:index,_smelting:{available:true,score:3,maximum_score:24,expected:'b'.repeat(64),costs:[
    {type:4,id:0,count:80,name:'金币'},{type:8,id:10,count:30,name:'精炼石'}]}};
  run(`smeltingDialog(${JSON.stringify(gear)})`);
  get('[data-smelting="single"]').click();
  get('[data-smelting="fill-budget"]').click();
  get('[data-smelting="submit"]').click(); await tick();
  check('Single smelting freezes one attempt with its explicit budget', () => assert.deepEqual(submissions().at(-1).parameters,
    {equipment:index,expected:'b'.repeat(64),attempts:'1',target_score:'0',gold_budget:'80',material_budget:{'8:10':'30'},single:true}));
  check('No browser runtime errors', () => assert.deepEqual(errors,[]));
  process.stdout.write(JSON.stringify({passed:checks.length,checks},null,2)+'\n');
}

main().catch(e=>{process.stderr.write(e.stack+'\n');process.exitCode=1;});
