# total_war_module.py
import time
import logging

# 只需要导入 Protobuf 的定义
try:
    from protos_pb2 import TotalWarRewardRequest, TotalWarRewardResponse
except ImportError:
    logging.error("无法导入 protos_pb2.py。请确保已正确生成。")
    exit()

def claim_total_war_reward(api_client):
    """
    使用 APIClient 发送领取总力战奖励的请求。
    """
    # 1. 构造请求
    request = TotalWarRewardRequest()
    request.seq = int(time.time())

    # 2. 发送请求
    return api_client.send_request(
        endpoint="/TotalWarReward",
        request_proto=request,
        response_proto_class=TotalWarRewardResponse
    )

def display_total_war_rewards(response):
    """
    格式化并打印总力战的奖励 (此函数无需修改)。
    """
    if not response:
        logging.warning("未能获取到有效的总力战奖励信息，无法显示。")
        return

    print("\n" + "="*50)
    print("⚔️⚔️⚔️ '总力战收菜'成功！ 获得奖励如下 ⚔️⚔️⚔️")
    print("="*50)

    reward_bundle = response.reward_info_bundle
    
    print("\n" + "-"*15 + " [ 获 得 物 品 ] " + "-"*15)
    
    print("\n  [普通物品 (item_info)]")
    if not reward_bundle.item_info:
        print("    (无普通物品)")
    else:
        for item in reward_bundle.item_info:
            print(f"    - 物品ID: {item.item_id}, 数量: {item.item_count}, 唯一ID: {item.item_unique_id}")

    print("\n  [时装 (costume_info)]")
    if not reward_bundle.costume_info:
        print("    (无时装)")
    else:
        for item in reward_bundle.costume_info:
            print(f"    - 时装ID: {item.id}, 唯一ID: {item.inven_index}")

    print("\n  [武器/装备 (equip_info)]")
    if not reward_bundle.equip_info:
        print("    (无武器/装备)")
    else:
        for item in reward_bundle.equip_info:
            print(f"    - 装备ID: {item.base_info.id}, 唯一ID: {item.inven_index}")
            
    print("\n" + "-"*47)