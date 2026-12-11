# map_module.py
import time
import logging
import json
import base64

# 导入此模块需要的所有 Protobuf 定义
try:
    from protos_pb2 import (
        PackPreviewInfoRequest, PackPreviewInfoResponse,
        WaypointInfoRequest, WaypointInfoResponse,
        DeckInfoRequest, FieldObjectInfoRequest, FieldTrapInfoRequest, PackInGameInfoRequest,
        MonsterInfoRequest, MonsterInfoResponse,
        TodayQuestInfoRequest, TodayQuestInfoResponse,
        FieldDeckInfoRequest, FieldDeckInfoResponse
    )
except ImportError as e:
    logging.error(f"无法导入 protos_pb2.py: {e}")
    logging.error("请确保您已更新 protos.proto 文件并重新运行了 protoc 编译器。")
    exit()

# ==============================================================================
# 核心地图加载流程函数 (最终修正版)
# ==============================================================================

def enter_map_and_load_data(api_client, pack_id):
    """
    (最终修正版) 模拟进入一个新地图的请求序列。
    序列: PackPreviewInfo -> Loki -> BatchRequest -> MonsterInfo ...
    """
    print("\n" + "="*50)
    print(f"🚀🚀🚀 开始完整模拟进入地图 (ID: {pack_id}) 流程 🚀🚀🚀")
    print("="*50)

    # 步骤 1: /PackPreviewInfo
    preview_response = get_pack_preview_info(api_client, pack_id)
    if not preview_response:
        logging.error("进入地图失败：第 1 步 - 获取 PackPreviewInfo 失败。")
        return False, None
    display_pack_preview_info(preview_response, pack_id)
    
    # 步骤 2: Loki Log (enterPack)
    if not api_client.send_loki_log_request(pack_id):
        logging.warning("警告：第 2 步 - 发送 enterPack Loki 日志失败，但流程将继续。")

    # 步骤 3: /BatchRequest (加载核心地图数据)
    batch_responses = send_batch_request_for_map(api_client, pack_id)
    if not batch_responses or any(batch_responses.get(path) is None for path in
                                   ['/DeckInfo', '/FieldObjectInfo', '/FieldTrapInfo', '/PackInGameInfo']):
        logging.error("进入地图失败：第 3 步 - BatchRequest 失败，未能收到任何解析后的响应。")
        return False, None

    # 步骤 4: /MonsterInfo (获取怪物信息)
    from client_data import load_client_data
    monster_group_ids = load_client_data()['monster_groups'].get(str(pack_id))
    if monster_group_ids is None:
        logging.error("No verified monster groups for this pack; refresh client_data.json.")
        return False, None
    if not monster_group_ids:
        logging.info("The client table has no monsters for this pack.")
    if monster_group_ids and get_monster_info(api_client, monster_group_ids) is None:
        logging.error("进入地图失败：第 4 步 - 获取 MonsterInfo 失败。")
        return False, None
    
    # 步骤 5: /TodayQuestInfo
    if not get_today_quest_info(api_client):
        logging.error("进入地图失败：第 5 步 - 获取 TodayQuestInfo 失败。")
        return False, None

    # 步骤 6: /WaypointInfo
    waypoint_response = get_waypoint_info(api_client, pack_id)
    if not waypoint_response:
        logging.error("进入地图失败：第 6 步 - 获取 WaypointInfo 失败。")
        return False, None
        
    available_waypoints = list(waypoint_response.waypoint_id) if waypoint_response.waypoint_id else []
    display_waypoint_info(waypoint_response, pack_id)


    # 步骤 7: /FieldDeckInfo
    if not get_field_deck_info(api_client):
        logging.error("进入地图失败：第 7 步 - 获取 FieldDeckInfo 失败。")
        return False, None

    # 步骤 8: 解析位置信息
    pack_in_game_info_response = batch_responses.get("/PackInGameInfo")
    if pack_in_game_info_response and pack_in_game_info_response.position:
        logging.info("成功从 BatchRequest 响应中解析出 PackInGameInfo。")
        print_position_info(pack_in_game_info_response)
        print("\n✅ **地图完整加载流程模拟成功！**")
        return True, available_waypoints
    else:
        logging.warning("BatchRequest 响应中未找到 /PackInGameInfo 的有效位置数据，但之前的请求均已成功。")
        return True, available_waypoints

# ==============================================================================
# 辅助函数：封装各个API请求
# ==============================================================================

def send_batch_request_for_map(api_client, pack_id):
    """构造并发送进入地图所需的 BatchRequest。"""
    logging.info("构造并发送进入地图所需的 BatchRequest...")
    deck_info_req = DeckInfoRequest(seq=int(time.time()) + 1)
    field_object_info_req = FieldObjectInfoRequest(seq=int(time.time()) + 2, pack_id=pack_id)
    field_trap_info_req = FieldTrapInfoRequest(seq=int(time.time()) + 3, pack_id=pack_id)
    pack_in_game_info_req = PackInGameInfoRequest(seq=int(time.time()) + 4, pack_id=pack_id)

    batch_list = [
        {"path": "/DeckInfo", "requestData": base64.b64encode(deck_info_req.SerializeToString()).decode('utf-8')},
        {"path": "/FieldObjectInfo", "requestData": base64.b64encode(field_object_info_req.SerializeToString()).decode('utf-8')},
        {"path": "/FieldTrapInfo", "requestData": base64.b64encode(field_trap_info_req.SerializeToString()).decode('utf-8')},
        {"path": "/PackInGameInfo", "requestData": base64.b64encode(pack_in_game_info_req.SerializeToString()).decode('utf-8')}
    ]
    return api_client.send_batch_request(batch_list)

def get_pack_preview_info(api_client, pack_id):
    """获取地图预览信息。"""
    logging.info(f"Requesting preview info for map (pack_id): {pack_id}...")
    request = PackPreviewInfoRequest(seq=int(time.time()), pack_id=pack_id)
    return api_client.send_request("/PackPreviewInfo", request, PackPreviewInfoResponse)

def get_monster_info(api_client, group_ids):
    """获取怪物信息。"""
    logging.info(f"Requesting monster info for group_ids: {group_ids}...")
    request = MonsterInfoRequest(seq=int(time.time()))
    request.group_id.extend(group_ids)
    return api_client.send_request("/MonsterInfo", request, MonsterInfoResponse)

def get_today_quest_info(api_client):
    """获取今日任务信息。"""
    logging.info("Requesting today's quest info...")
    request = TodayQuestInfoRequest(seq=int(time.time()))
    return api_client.send_request("/TodayQuestInfo", request, TodayQuestInfoResponse)

def get_waypoint_info(api_client, pack_id):
    """获取传送点信息。"""
    logging.info(f"Requesting waypoint info for map (pack_id): {pack_id}...")
    request = WaypointInfoRequest(seq=int(time.time()), pack_id=pack_id)
    return api_client.send_request("/WaypointInfo", request, WaypointInfoResponse)

def get_field_deck_info(api_client):
    """获取野外队伍信息。"""
    logging.info("Requesting field deck info...")
    request = FieldDeckInfoRequest(seq=int(time.time()))
    return api_client.send_request("/FieldDeckInfo", request, FieldDeckInfoResponse)

# ==============================================================================
# 辅助函数：用于显示信息
# ==============================================================================

def display_pack_preview_info(response, pack_id):
    """格式化并打印地图预览信息。"""
    if not response:
        return
    print("\n" + "="*20 + f" 地图 {pack_id} 预览信息 " + "="*20)
    print(f"  - 是否有活动奖励: {response.is_pack_event_reward}")
    print(f"  - 加载了 {len(response.quest_title_info)} 条任务标题信息。")

def display_waypoint_info(response, pack_id):
    """格式化并打印传送点信息。"""
    if not response:
        logging.warning(f"未能获取地图 {pack_id} 的传送点信息。")
        return
    print("\n" + "="*20 + f" 地图 {pack_id} 传送点信息 " + "="*20)
    waypoint_ids = list(response.waypoint_id)
    if waypoint_ids:
        print(f"  - 发现 {len(waypoint_ids)} 个传送点: {waypoint_ids}")
    else:
        print("  - 未发现传送点。")


def print_position_info(response):
    """从 PackInGameInfoResponse 中解析并打印玩家位置。"""
    print("\n" + "="*20 + " 玩家位置信息 " + "="*20)
    try:
        pos_data = json.loads(response.position)
        player_pos = pos_data.get("PlayerPosition", {})
        print(f"  - 地图ID (MapId): {pos_data.get('MapId')}")
        print(f"  - 坐标 (X, Y, Z): ({player_pos.get('x')}, {player_pos.get('y')}, {player_pos.get('z')})")
    except (json.JSONDecodeError, AttributeError):
        print(f"  - 无法解析位置数据。原始值: {response.position}")