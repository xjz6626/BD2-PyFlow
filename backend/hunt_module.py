# hunt_module.py
import time
import logging

# 导入 APIClient, 配置, 和 Protobuf 定义
from api_client import APIClient
from config import HUNT_DISPATCH_TARGETS 
try:
    from protos_pb2 import (
        HuntDispatchRequest, HuntDispatchResponse,
        RewardDBInfoBundle
    )
except ImportError:
    logging.error("无法从 protos_pb2.py 导入狩猎派遣消息。")
    HuntDispatchRequest = HuntDispatchResponse = RewardDBInfoBundle = None

# ==============================================================================
# 核心 API 调用函数
# ==============================================================================

def perform_hunt_dispatch(api_client: APIClient, group_id: int, hunt_id: int, count: int):
    """
    发送请求执行狩猎派遣（扫荡）。
    """
    if not HuntDispatchRequest or not HuntDispatchResponse:
        logging.error("缺少 Proto 定义，无法执行。")
        return None

    logging.info(f"执行扫荡: Group={group_id}, HuntID={hunt_id}, Count={count}")
    
    request = HuntDispatchRequest()
    request.seq = int(time.time())
    
    # 👇👇👇 关键修正：严格使用你 Proto 里定义的字段名 👇👇👇
    request.hunt_dispatch_group_id = group_id  # 对应 Field 2
    request.hunt_dispatch_id = hunt_id        # 对应 Field 3
    request.count = count                     # 对应 Field 4

    # 发送请求
    response = api_client.send_request(
        endpoint="/HuntDispatch",
        request_proto=request,
        response_proto_class=HuntDispatchResponse
    )

    return response

# ==============================================================================
# 结果显示函数
# ==============================================================================

def display_hunt_rewards(response: HuntDispatchResponse):
    """
    格式化并打印狩猎派遣（扫荡）获得的奖励。
    """
    if not response or not response.reward_info_bundle:
        print("\n[!] 扫荡完成，但未显示奖励信息 (可能已自动进入背包)。")
        return

    print("\n" + "="*50)
    print("🏹 扫荡成功！获得奖励如下 🏹")
    print("="*50)

    rb = response.reward_info_bundle
    
    # 打印获得的物品
    if rb.item_info:
        for item in rb.item_info:
            info = []
            if item.item_id: info.append(f"物品ID: {item.item_id}")
            if item.item_count: info.append(f"数量: {item.item_count}")
            print(f"  - {', '.join(info)}")
            
    print("-" * 50)

# ==============================================================================
# 主菜单与交互函数
# ==============================================================================

def show_hunt_menu(api_client: APIClient):
    """
    显示狩猎派遣菜单
    """
    if not HUNT_DISPATCH_TARGETS:
        print("\n[!] Config 中未配置 HUNT_DISPATCH_TARGETS。")
        return

    print("\n" + "="*20 + " [日常材料扫荡] " + "="*20)
    
    for i, target in enumerate(HUNT_DISPATCH_TARGETS):
        print(f"  [{i+1}] {target['name']} (G:{target['group_id']}, ID:{target['hunt_id']})")
    print("  [0] 返回主菜单")

    choice = input("\n> 请选择序号: ")
    if not choice.isdigit() or int(choice) == 0: return
    
    idx = int(choice) - 1
    if 0 <= idx < len(HUNT_DISPATCH_TARGETS):
        target = HUNT_DISPATCH_TARGETS[idx]
        
        count = input("> 扫荡次数: ")
        if count.isdigit() and int(count) > 0:
            # 👇👇👇 修复点：加上了提示信息和结果显示 👇👇👇
            print(f"\n🚀 正在执行扫荡: {target['name']} ({count}次) ...")
            
            response = perform_hunt_dispatch(api_client, target['group_id'], target['hunt_id'], int(count))
            
            if response:
                display_hunt_rewards(response)
            else:
                print("❌ 扫荡请求失败，未收到响应。")
        else:
            print("次数无效。")
    else:
        print("序号无效。")