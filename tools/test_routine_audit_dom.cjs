/* Offline DOM interactions for guide conveniences; no real HTTP or game calls. */
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const {JSDOM,VirtualConsole}=require(path.join(root,'local-validation/2026-11-16/ui-test/node_modules/jsdom'));
const errors=[],checks=[],sink=new VirtualConsole();sink.on('jsdomError',e=>errors.push(e.message));
const dom=new JSDOM('<!doctype html><head><meta name="bd2-csrf" content="offline"></head><body><div id="notice"></div><main id="fixture"></main></body>',{url:'http://127.0.0.1:8772/',runScripts:'outside-only',virtualConsole:sink});
const w=dom.window,ctx=dom.getInternalVMContext(),run=s=>vm.runInContext(s,ctx),tick=()=>new Promise(r=>setImmediate(r));
w.fetch=async()=>{throw Error('Unexpected network call');};
const app=fs.readFileSync(path.join(root,'backend/static/app.js'),'utf8');
run(app.replace(/^init\(\)\.catch\(e=>notice\(e\.message\)\);\s*$/m,''));run(fs.readFileSync(path.join(root,'backend/static/assistant.js'),'utf8'));
const check=(name,fn)=>{fn();checks.push(name);},get=s=>w.document.querySelector(s);
const hunts=[
 {group_id:2,id:1,name:'金币普通',type_group_id:1,difficulty:0,cost_type:21,unlocked:true,bonus_rate:50},
 {group_id:2,id:2,name:'金币困难',type_group_id:1,difficulty:1,cost_type:21,unlocked:true,bonus_rate:50},
 {group_id:2,id:3,name:'金币超困难',type_group_id:1,difficulty:2,cost_type:21,unlocked:false,bonus_rate:50},
 {group_id:2,id:4,name:'经验普通',type_group_id:2,difficulty:0,cost_type:21,unlocked:true,bonus_rate:100},
 {group_id:2,id:5,name:'经验困难',type_group_id:2,difficulty:1,cost_type:21,unlocked:null,bonus_rate:100},
 {group_id:1,id:7,name:'狩猎场',type_group_id:1,difficulty:3,cost_type:21,unlocked:true,bonus_rate:200},
 {group_id:2,id:8,name:'火把圣石',type_group_id:3,difficulty:2,cost_type:32,unlocked:true,bonus_rate:300}
];
const claimed={id:101,group_id:1,group_type:0,event_id:null,name:'已领取的登录',category:'每日',value:1,target:1,remaining:0,status:'claimed',support:'partial',feature:'system',suggested_steps:[],guidance:'跨日累计'};
const tasks=[claimed,
 {...claimed,id:224,group_id:2,group_type:1,name:'消耗火把',category:'每周',value:6,target:60,remaining:54,status:'pending',support:'automatic',feature:'routine',suggested_steps:['daily_torch'],guidance:'免费火把设置'},
 {...claimed,id:228,group_id:2,group_type:1,name:'向女神像许愿',category:'每周',value:1,target:3,remaining:2,status:'pending',support:'automatic',feature:'routine',suggested_steps:['statue'],guidance:'SquareReward按每日资格许愿，按服务器累计周次数'},
 {...claimed,id:999,name:'未知任务',status:'pending',support:'unknown',feature:null,suggested_steps:[],guidance:'游戏内确认'}];
const audit={note:'服务器当前项目；玩法覆盖不是账号完成状态。',periods:[{id:'weekly',name:'每周',total:2,claimed:0,claimable:0,pending:2,needs_manual:1,reset:'1795392000000',sections:[{target:3,value:0,status:'pending',reward:{name:'阶段奖励',count:4}}]}],
 coverage:[{name:'末日之书',support:'partial',feature:'guild',detail:'只领奖，不代替战斗'}],
 terms:[{spoken:'炼制',official:'强化级别精炼',note:'属性精炼是另一流程'}],sources:[{title:'资源攻略',url:'https://www.gamekee.com/zsca2/691473.html',updated:'2026-06-01'}]};
run(`state.meta={daily_defaults:{},daily_steps:${JSON.stringify(['free_all','home','daily_hunt','daily_torch','arena','daily','weekly','statue','daily_dating'].map(id=>({id,label:id})))},operations:{},features:[]};state.settings={daily:{steps:['daily_hunt'],rice_mode:'budget',rice_budget:12,arena_tickets:4,dating_buy_deco:false}};state.panels={};state.page='routine';state.login={authenticated:true};state.active=null;state.syncStatus={};globalThis.sent=[];globalThis.visits=[];api=async(path,data)=>{sent.push({path,data});return data;};prepare=async(...args)=>{sent.push(args);};go=page=>visits.push(page);gameIconKeys=()=>[];gameIcon=()=>node('span');globalThis.panel={hunts:${JSON.stringify(hunts)},checklist:{items:${JSON.stringify(tasks)},audit:${JSON.stringify(audit)},passes:[]}};function render(){document.getElementById('fixture').replaceChildren(routinePage(panel));}render();`);
(async()=>{
check('Open-only task filter defaults on and hides received tasks',()=>{assert(get('[data-audit="only-open"]').checked);assert(!get('[data-audit="tasks"]').textContent.includes('已领取的登录'));assert(get('[data-audit="tasks"]').textContent.includes('还差 54'));});
get('[data-audit="only-open"]').click();
check('Received tasks can be shown without a query',()=>assert(get('[data-audit="tasks"]').textContent.includes('已领取的登录')));
check('Stage progress and server reset are shown',()=>{const t=get('[data-audit="periods"]').textContent;assert(t.includes('阶段 3 项'));assert(t.includes('服务器下次重置'));assert(t.includes('需手动或选目标 1'));});
check('Coverage and term distinctions are available',()=>{assert(get('[data-audit="coverage"]').textContent.includes('不代替战斗'));assert(get('[data-audit="terms"]').textContent.includes('强化级别精炼'));assert.equal(get('[data-audit="terms"] a').href,'https://www.gamekee.com/zsca2/691473.html');});
get('[data-audit-feature="routine"]').click();
check('Missing task entry only navigates to a feature',()=>{assert.equal(run('visits.at(-1)'),'routine');assert.equal(run('sent.length'),0);});
get('[data-daily-shortcut="gold"]').click();
check('Gold preset selects the highest confirmed unlocked difficulty',()=>assert.equal(get('[data-daily="rice-hunt"]').value,'2:2'));
get('[data-daily-shortcut="exp"]').click();
check('Unknown unlock status cannot authorize a higher difficulty',()=>assert.equal(get('[data-daily="rice-hunt"]').value,'2:4'));
get('[data-daily-shortcut="bonus"]').click();
check('Daily bonus preset excludes hunting fields and torch stages',()=>assert.equal(get('[data-daily="rice-hunt"]').value,'2:4'));
check('Presets leave budgets multipliers and payment permissions unchanged',()=>{assert.equal(get('[data-daily="rice-mode"]').value,'budget');assert.equal(get('[data-daily="rice-budget"]').value,'12');assert.equal(get('[data-daily="arena-multiplier"]').value,'4');assert(!get('[data-daily="dating-buy-deco"]').checked);assert.equal(run('sent.length'),0);});
get('[data-daily="fill-missing"]').click();
check('Fill missing selects only supported task suggestions',()=>{assert(get('[data-daily-step="daily_torch"]').checked);assert(get('[data-daily-step="statue"]').checked);assert(!get('[data-daily-step="daily_dating"]').checked);assert.equal(run('sent.length'),0);});
get('[data-daily="save"]').click();await tick();
check('Saving presets only writes local settings',()=>{assert.equal(run('sent.length'),1);assert.equal(run('sent[0].path'),'/api/settings');assert.equal(run('sent[0].data.daily.hunt_id'),4);assert.equal(run('sent[0].data.daily.rice_budget'),12);});
run('panel.hunts=[];render();');
check('Unsynced presets are disabled',()=>assert([...w.document.querySelectorAll('[data-daily-shortcut]')].every(e=>e.disabled)));
run('document.getElementById("fixture").replaceChildren(rewardsPage(panel));');
check('Rewards page shares the audit panel',()=>assert(get('[data-audit="periods"]')));
run("panel.routine_tasks={tasks:['daily_room_visit','daily_room_like','daily_arcade_menu','daily_explore'].map(id=>({id,label:id,value:1,target:3,remaining:2,reason:id==='daily_explore'?'只结算已达标阶段':'服务器当前进度'})),manual_conditions:[{label:'玩街机',reason:'完整游玩仍待适配'}]};document.getElementById('fixture').replaceChildren(rewardsPage(panel));");
check('Current routine progress and manual arcade boundary are shown',()=>{const t=get('[data-audit="task-actions"]').textContent;assert(t.includes('还差 2'));assert(t.includes('只结算已达标阶段'));assert(t.includes('完整游玩仍待适配'));assert.equal(w.document.querySelectorAll('[data-routine-action]').length,4);});
get('[data-routine-action="daily_room_visit"]').click();await tick();
check('Routine entry only opens the exact managed workflow preview',()=>{const sent=JSON.parse(run('JSON.stringify(sent.at(-1))'));assert.deepEqual(sent,['workflow','daily_room_visit',{}]);});
check('No DOM errors occurred',()=>assert.deepEqual(errors,[]));
console.log(JSON.stringify({checks:checks.length,errors:errors.length,synthetic:true,game_requests:0,browser_visual_qa:false}));
})().catch(e=>{console.error(e.stack);process.exitCode=1;});
