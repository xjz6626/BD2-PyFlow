# mission_module.py
import time
import logging
import re
import os
import config  # 必须直接导入 config 以便修改内存变量


def _claim_standard_missions(api_client, group_type, group_id):
    request = MissionClearRequest(seq=int(time.time()), is_all=True,
                                  group_type=group_type, group_id=group_id)
    return api_client.send_request('/MissionClear', request, MissionClearResponse)


def claim_all_daily_rewards_public(api_client):
    return _claim_standard_missions(api_client, 0, 1)


def claim_all_weekly_rewards_public(api_client):
    return _claim_standard_missions(api_client, 1, 2)

try:
    from protos_pb2 import (
        MissionClearRequest, MissionClearResponse,
        EventMissionInfoRequest, EventMissionInfoResponse
    )
except ImportError:
    logging.error("无法导入 protos_pb2.py。请确保已添加 Mission 相关的请求/响应并重新编译了 .proto 文件。")
    MissionClearRequest = MissionClearResponse = EventMissionInfoRequest = EventMissionInfoResponse = None

# ==============================================================================
# 1. 自动同步配置模块 (写入 config.py)
# ==============================================================================

def _update_config_file(new_ids):
    """
    [内部工具] 使用正则替换 config.py 中的 BATTLE_PASS_GROUPS 列表
    """
    try:
        # 确定文件路径
        config_path = getattr(config, '__file__', 'config.py')
        
        with open(config_path, 'r', encoding='utf-8') as f:
            content = f.read()

        # 构造新的列表字符串
        new_list_str = f"BATTLE_PASS_GROUPS = {str(sorted(new_ids))}"

        # 使用正则查找并替换: BATTLE_PASS_GROUPS = [...]
        pattern = r"BATTLE_PASS_GROUPS\s*=\s*\[.*?\]"
        
        if re.search(pattern, content, re.DOTALL):
            new_content = re.sub(pattern, new_list_str, content, flags=re.DOTALL)
            logging.info(f"已更新 config.py 中的通行证列表: {new_ids}")
        else:
            # 如果没找到，追加到末尾
            new_content = content + "\n\n" + new_list_str
            logging.warning("未在 config.py 找到 BATTLE_PASS_GROUPS，已追加到末尾。")

        # 写回文件
        with open(config_path, 'w', encoding='utf-8') as f:
            f.write(new_content)
            
        # 核心：同时更新内存中的变量，确保当前运行立即生效
        config.BATTLE_PASS_GROUPS = new_ids

    except Exception as e:
        logging.error(f"保存 config.py 失败: {e}")

def update_battle_pass_ids(api_client):
    """
    [自动同步] 扫描所有活动任务，提取活跃的 Group ID (20xx系列)，并写入 config.py
    """
    if not EventMissionInfoRequest: return

    print("\n" + "="*50)
    print("🔄 正在扫描活跃的活动任务 ID (EventMissionInfo)...")
    print("="*50)

    # 1. 发送请求
    req = EventMissionInfoRequest()
    req.seq = int(time.time())
    
    resp = api_client.send_request(
        endpoint="/EventMissionInfo",
        request_proto=req,
        response_proto_class=EventMissionInfoResponse
    )

    if not resp or not resp.event_mission_info:
        print("⚠️ 未能获取活动任务列表。")
        return

    # 2. 提取 2000~2999 之间的 ID (典型的活动通行证)
    found_groups = set()
    print(f"分析 {len(resp.event_mission_info)} 条任务数据...")

    for info in resp.event_mission_info:
        # info.event_id 对应源码中的 Field 1
        if 2000 <= info.event_id < 3000:
            found_groups.add(info.event_id)

    if not found_groups:
        print("⚠️ 未找到类似通行证 (ID 2000+) 的活动。")
        return

    new_ids = sorted(list(found_groups))
    print(f"✅ 发现活跃活动组 ID: {new_ids}")

    # 3. 对比并更新
    old_ids = getattr(config, 'BATTLE_PASS_GROUPS', [])
    if new_ids != sorted(old_ids):
        print(f"🔄 检测到配置变化，正在更新 config.py: {old_ids} -> {new_ids}")
        _update_config_file(new_ids)
    else:
        print("👌 config.py 配置已是最新。")

# ==============================================================================
# 2. 通用一键领取核心 (基于 MissionClearRequest)
# ==============================================================================

def claim_event_mission_batch(api_client, event_id, group_id=None):
    """
    [核心] 一键领取活动/通行证奖励 (对应 group_type=2, is_all=True)
    :param event_id: 活动总ID (Field 6)，如 2049, 2050, 40
    :param group_id: 具体组ID (Field 4)，如 2049, 10305。如果不传则默认等于 event_id
    """
    if not MissionClearRequest: return False

    target_group = group_id if group_id else event_id
    
    # 构造请求 (完全复刻抓包)
    req = MissionClearRequest()
    req.seq = int(time.time())
    req.is_all = True           # Field 2: true (一键领取)
    req.group_type = 2      # Field 3: 2 (活动任务类型)
    req.group_id = target_group # Field 4: 目标组ID
    # req.id = 0                # Field 5: 一键领时不传 (Proto默认为0不序列化)
    req.event_id = event_id     # Field 6: 活动总ID

    resp = api_client.send_request(
        endpoint="/MissionClear",
        request_proto=req,
        response_proto_class=MissionClearResponse
    )

    if resp and resp.reward_info_bundle:
        # 判断是否有实际奖励 (物品、服装、装备等)
        rb = resp.reward_info_bundle
        has_reward = (len(rb.item_info) > 0 or 
                      len(rb.costume_info) > 0 or 
                      len(rb.equip_info) > 0)
        
        if has_reward:
            print(f"  🎁 [Group {target_group}] 领取成功！获得奖励。")
            return True
        else:
            # print(f"  👌 [Group {target_group}] 没有可领取的奖励。") # 减少刷屏，无奖励不提示
            return False
    return False

# ==============================================================================
# 3. 业务逻辑封装
# ==============================================================================

def claim_all_battle_passes_auto(api_client):
    """
    [业务] 自动领取所有配置中的「活动通行证」(2049, 2050...)
    """
    # 1. 先同步 ID
    update_battle_pass_ids(api_client)
    
    # 2. 读取最新 ID
    groups = getattr(config, 'BATTLE_PASS_GROUPS', [])
    if not groups:
        print("⚠️ 未配置任何活动通行证 ID。")
        return

    print(f"\n🚀 开始一键领取活动通行证: {groups}")
    count = 0
    for gid in groups:
        # 活动通行证特征: GroupID == EventID
        if claim_event_mission_batch(api_client, event_id=gid, group_id=gid):
            count += 1
            time.sleep(1) # 领到奖了稍微歇一下
        else:
            time.sleep(0.2) # 没领到就快点下一个
            
    print(f"✅ 活动通行证检查完毕。")

def claim_character_pass_auto(api_client):
    """Claim only character-pass groups actually returned for event 40."""
    response = api_client.send_request('/EventMissionInfo',
        EventMissionInfoRequest(seq=int(time.time())), EventMissionInfoResponse)
    if response is None:
        return
    groups = sorted({row.group_id for row in response.event_mission_info if row.event_id == 40})
    if not groups:
        print("当前没有 Event 40 的角色通行证任务。")
        return
    for group in groups:
        claim_event_mission_batch(api_client, 40, group)

def claim_weekly_missions_manual(api_client):
    """Claim eligible weekly rewards without hardcoded mission IDs."""
    return claim_all_weekly_rewards_public(api_client)

# ==============================================================================
# 4. 菜单入口
# ==============================================================================

def show_mission_menu(api_client):
    """显示任务相关菜单"""
    while True:
        print("\n" + "="*20 + " [任务与通行证] " + "="*20)
        print("  [1] 🔄 自动同步并领取活动通行证 (推荐)")
        print("  [2] 🔥 一键领取角色通行证 (Event 40)")
        print("  [3] 🗓️ 领取每周任务 (测试 ID)")
        print("  [9] 🚀 一键执行所有上述操作")
        print("  [0] 返回主菜单")
        
        choice = input("\n> 请选择: ")
        
        if choice == '1':
            claim_all_battle_passes_auto(api_client)
        elif choice == '2':
            claim_character_pass_auto(api_client)
        elif choice == '3':
            claim_weekly_missions_manual(api_client)
        elif choice == '9':
            print("\n>>> 开始全套任务清理流程 <<<")
            claim_all_battle_passes_auto(api_client)
            claim_character_pass_auto(api_client)
            claim_weekly_missions_manual(api_client)
            print("\n>>> 全套流程结束 <<<")
        elif choice == '0':
            break
        else:
            print("输入无效。")
