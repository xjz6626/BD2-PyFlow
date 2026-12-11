"""Build a public coverage matrix from this round's PRIVATE HTTP ledgers.

Offline only. Do not treat a protocol binding, a disabled form, a unit test,
or a captured historical success as a current end-to-end workflow success.
No request/response bodies, account identifiers or credentials are exported.
"""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from webui import READ_ONLY

BASE=ROOT/'local-validation/2026-11-16/webui-logic-replan'
START='20261116-125629'
REPLAN_START='20261116-155800'
POSTCHECKED={'HuntDispatch','PvpBattleMatching','PvpBattleEnd','BattleExit','EquipLock','MissionClear'}


def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))


def main():
    fixtures=BASE/'current-dom-fixtures'
    meta=read(fixtures/'meta.private.json')
    observations=[];directories=[]
    for kind in ('live','sync'):
        for directory in sorted((ROOT/'local-validation/2026-11-16/webui'/kind).iterdir()):
            ledger=directory/'ledger.private.json'
            if directory.name<START or not ledger.is_file():continue
            directories.append(str(directory.relative_to(ROOT)).replace('\\','/'))
            for row in read(ledger):
                t=row.get('transport',{})
                observations.append(dict(name=row['path'].lstrip('/'),http=t.get('http_status'),
                    code=t.get('error_type'),success=bool(row.get('decoded') and t.get('http_status')==200 and t.get('error_type')==0),
                    replan=directory.name>=REPLAN_START,
                    evidence=str(directory.relative_to(ROOT)).replace('\\','/')))
    routes=[]
    for route in meta['routes']:
        name=route['name'];found=[r for r in observations if r['name']==name]
        successful=[r for r in found if r['success']]
        readonly=name in READ_ONLY
        full=name in POSTCHECKED and bool(successful)
        status=('真实变更成功及后查通过' if full else '只读真实成功' if successful and readonly
                else '仅服务器业务成功，未证明完整流程' if successful
                else '未验证；底层变更表单禁用，须完整业务流程' if not readonly
                else '只读表单存在；本轮未真实验证')
        routes.append(dict(name=name,label=route['label'],binding=True,web_form=True,
            raw_form_enabled=route['mode']=='query',mode=route['mode'],
            readonly_real_success=bool(successful and readonly),
            mutation_real_success=bool(successful and not readonly),
            mutation_postcheck_passed=full,status=status,
            sends_this_round=len(found),successful_sends_this_round=len(successful),
            evidence=sorted({r['evidence'] for r in successful})))
    # Some dedicated workflows retain a legacy typed binding outside the 162
    # captured/source form registry. Count their evidence without inventing a
    # raw form or silently dropping a real reversible EquipLock validation.
    registered={r['name'] for r in routes}
    extras=[]
    for name in sorted({r['name'] for r in observations}-registered):
        found=[r for r in observations if r['name']==name];successful=[r for r in found if r['success']]
        full=name in POSTCHECKED and bool(successful)
        extras.append(dict(name=name,label='专用工作流保留的类型绑定',binding=True,web_form=False,dedicated_web_entry=True,
            raw_form_enabled=False,mode='workflow-only',readonly_real_success=False,
            mutation_real_success=bool(successful),mutation_postcheck_passed=full,
            status='真实变更成功及后查通过（专用工作流入口）' if full else '未证明完整工作流',
            sends_this_round=len(found),successful_sends_this_round=len(successful),
            evidence=sorted({r['evidence'] for r in successful})))
    mutations=[r for r in observations if r['name'] not in READ_ONLY and r['name'] not in ('LoginUser','BatchRequest')]
    accounting=dict(scope='webui/live and webui/sync ledgers since '+START+'; excludes 12:31 original failure and previous delivery consumption',
        evidence_directories=len(directories),journal_rows=len(observations),
        login_user_sends=sum(r['name']=='LoginUser' for r in observations),
        attendance_sends=sum(r['name']=='Attendance' for r in observations),
        mutation_sends_by_path=dict(Counter('/'+r['name'] for r in mutations)),
        mutation_business_results=dict(Counter(str(r['code']) for r in mutations)),
        successful_read_sends=sum(r['success'] and r['name'] in READ_ONLY for r in observations),
        failed_read_sends=sum(not r['success'] and r['name'] in READ_ONLY for r in observations),
        distinct_readonly_routes_succeeded=sum(r['readonly_real_success'] for r in routes),
        distinct_mutation_routes_postchecked=sum(r['mutation_postcheck_passed'] for r in routes+extras))
    current=[r for r in observations if r['replan']]
    current_mutations=[r for r in current if r['name'] not in READ_ONLY and r['name'] not in ('LoginUser','BatchRequest')]
    replan_accounting=dict(scope='new replan validation since '+REPLAN_START+'; earlier proof retained separately',
        journal_rows=len(current),login_user_sends=sum(r['name']=='LoginUser' for r in current),
        attendance_sends=sum(r['name']=='Attendance' for r in current),
        mutation_sends_by_path=dict(Counter('/'+r['name'] for r in current_mutations)),
        mutation_business_results=dict(Counter(str(r['code']) for r in current_mutations)),
        successful_read_sends=sum(r['success'] and r['name'] in READ_ONLY for r in current),
        failed_read_sends=sum(not r['success'] and r['name'] in READ_ONLY for r in current))
    completion=read(ROOT/'local-validation/2026-11-16/webui/live/20261116-160834-846688-4e69f26bdee2400e/completion.private.json')
    assert completion['online_settlement_accepted'] and all(completion['checks'].values())
    replan_validation=dict(accounting=replan_accounting,python_tests=380,offline_dom_checks=294,
        synthetic_dom_cases=22,browser_acceptance=False,
        seed=3603,arena_checks=completion['checks'],arena_resource_changes=completion['resource_changes'],
        arena_calculation_sha256=completion['calculation_sha256'],
        arena_source='local-validation/2026-11-16/webui/live/20261116-155856-327977-e9289e9dcdae8da7',
        arena_completion='local-validation/2026-11-16/webui/live/20261116-160834-846688-4e69f26bdee2400e',
        current_pending=False,build_id=meta['build_id'])
    report=dict(generated_at=datetime.now().astimezone().isoformat(),
        validation_kind='real listening WebUI HTTP integration; browser clicks NOT accepted',
        bindings=len(routes),forms=len(routes),accounting=accounting,replan_validation=replan_validation,routes=routes,workflow_only_paths=extras)
    output=ROOT/'docs/interfaces/webui-coverage-2026-11-16.json'
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    md=['# 2026-11-16 WebUI 当前功能覆盖矩阵','',
        '口径：保留 12:56 起已完成流程证据；本次业务重构新增验证从 15:58 单独统计。绑定、表单、只读成功、变更后查分别计数。浏览器工具连接失败，实际点击和视觉验收未完成；离线 DOM 不是浏览器。','',
        '新版：380 项 Python 回归、294 项离线 DOM（含 22 项明确模拟状态）通过。单场 seed3603 完整计算、结算、退出及六项后查通过。日常恢复目前为离线故障/协议与 DOM 验证，未重跑已完成日常凑覆盖。','',
        '|功能|接口／网页入口|本轮真实只读|本轮真实变更及后查|当前条件／未验证边界|',
        '|---|---|---|---|---|',
        '|登录|LoginUser；右上角登录|复用此前显式登录|本次重构 LoginUser、Attendance 均 0；不重复领奖|启动、缓存恢复、后台同步不登录；本次未再次点击登录|',
        '|账号状态|概览、好感快照与系统页|成功|无需变更|钱包与堆叠资源明确为非实时登录快照|',
        '|狩猎与副本|四横标签、资格／免费资源卡|成功|属性石 2:21 ×1，免费火炬 60→54，暗圣石 +30|普通狩猎当前未通关资格；其他关卡未消费验证|',
        '|竞技场|普通竞技场、阶段恢复与统一资格|新版当前只读成功|新场 seed3603：同场单匹配／结算／退出；券51→50、VP1632→1648、胜场2→3、负场0、空闲；旧场4372证据保留|DeathTime 已离线实现/原IL比对，但真实长局与逐事件差分未验证；击退、召唤、复杂图仍未支持|',
        '|邮件|MailInfo 表单、单项领取|真实收件箱查询成功，当前 3 条|本轮不重复已完成的邮件领取|当前收件箱数量不等于可领附件；MailOpen 未在本轮重放|',
        '|餐厅|日常页单项领取|成功；已补表驱动最短 10 分钟资格|本轮不重复此前已领收益|本轮仅当前查询与门禁回归，没有重新领取|',
        '|派遣|按角色候选、占用、费用、领取与开始入口|新版当前只读成功；2个角色、6个候选；当前无派遣|没有发送 TalentSkillUse 或 DispatchReward|候选可从角色天赋和派遣记录重建；正费用缺当前催化剂余额及独立后余额来源，流程未完整|',
        '|一键日常|依赖、预算、步骤状态与继续剩余步骤|新版当前只读成功|没有重跑已完成步骤或领奖|计划/断点/单发/按实际步骤恢复及账号版本约束已离线验证；新组合流程未真实消费验收|',
        '|抽卡|卡池、免费与指定券按钮|成功；用服务器时钟核对日程|本轮不重复已用免费抽，不使用付费券凑覆盖|4 个当前卡池基础免费已用完；券抽未真实验证|',
        '|养成|角色、材料、潜能入口|成功|本轮未消耗材料|升级／潜能按钮与本地检查存在，但未证明所有支付和后查；觉醒／突破变更未完整实现|',
        '|装备|分类、专武、服装共享装备入口|成功|一件锁定→后查→恢复原标记→后查，两次各单发，无资源消耗|强化、炼制、制作、穿戴、分解未在本轮消费验证|',
        '|每日／每周|当前任务与单项领取|成功|本轮新增每日 109 领取一次，材料箱 504145 ×1，后查已领|当前每日 7/7 已领、周常 1/4 已领；无新的达标未领，不重放|',
        '|活动／通行证|按开放日／阶段显示资格|成功|本轮不重复此前已领内容|当前无达标未领奖项；未来活动组与阶段按钮禁用|',
        '|好感／约会|咨询、送礼、聊天、约会入口|成功；23 好感、15 约会对象|本轮未花 AP 或礼物|快速咨询当前均不满足；普通咨询／约会有入口，未在本轮变更验证；旧堆叠 AP 不授权支付|',
        '|公会／讨伐|当前状态、接口入口|成功|本轮不重复讨伐领奖|其他变更未完整覆盖|',
        '|生活／收藏|钓鱼、小屋状态与接口入口|成功|本轮无玩法消费|其他玩法只有部分查询／表单；不宣称完整助手流程|',
        '|其他接口表单|162 个表单；逐项见下表|按真实账本标记|仅下表明确通过的 6 条变更路径|底层变更表单全部禁用；不能用协议绑定冒充可用业务流程|','',
        '## 按路径统计','',
        f"本轮 {accounting['journal_rows']} 行私有账本；只读成功路径 {accounting['distinct_readonly_routes_succeeded']} 条，完整变更后查路径 {accounting['distinct_mutation_routes_postchecked']} 条。原 12:31 拒绝单独保存，不计为本轮新发送。",'',
        '|路径|绑定／表单|只读真实成功|变更成功＋后查|底层提交|本轮结论|','|---|---|---|---|---|---|']
    for r in routes+extras:
        md.append(f"|`/{r['name']}`|是／{'是' if r['web_form'] else '专用按钮'}|{'是' if r['readonly_real_success'] else '—'}|{'是' if r['mutation_postcheck_passed'] else '—'}|{'只读可用' if r['raw_form_enabled'] else '禁用'}|{r['status']}|")
    md+=['','本次重构资源：仅 1 次 PvpBattleMatching、1 次 PvpBattleEnd、1 次 BattleExit；免费竞技场券 -1，VP +16，无额外扫荡/抽卡/领奖。详细独立统计见 JSON 的 replan_validation.accounting。',
         '','完整机器可读证据索引：`webui-coverage-2026-11-16.json`。路径只引用忽略目录，不导出原始请求、响应或登录凭据。','']
    output.with_suffix('.md').write_text('\n'.join(md),encoding='utf-8')
    (BASE/'session-accounting.private.json').write_text(json.dumps(dict(accounting,directories=directories),ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(bindings=len(routes),accounting=accounting),ensure_ascii=False,indent=2))


if __name__=='__main__':main()
