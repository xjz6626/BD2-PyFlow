# cafeteria_module.py
import time
import logging
from datetime import datetime

# 我们只需要导入 Protobuf 的定义
try:
    from protos_pb2 import CafeteriaCumulativeRewardRequest, CafeteriaCumulativeRewardResponse
except ImportError:
    logging.error("无法导入 protos_pb2.py。请确保已正确生成。")
    exit()

def claim_cafeteria_reward(api_client):
    """
    使用 APIClient 发送领取食堂累计奖励的请求。
    :param api_client: 已经初始化好的 APIClient 实例。
    :return: CafeteriaCumulativeRewardResponse 对象或 None
    """
    # 1. 构造请求
    request = CafeteriaCumulativeRewardRequest()
    request.seq = int(time.time())

    # 2. 发送请求并返回结果，所有复杂的网络逻辑都由 APIClient 处理
    return api_client.send_request(
        endpoint="/CafeteriaCumulativeReward",
        request_proto=request,
        response_proto_class=CafeteriaCumulativeRewardResponse
    )

def display_cafeteria_rewards(response):
    """
    格式化并打印食堂收菜的奖励 (此函数无需修改)。
    """
    if not response:
        logging.warning("未能获取到有效的食堂奖励信息，无法显示。")
        return

    print("\n" + "="*50)
    print("🌾🌾🌾 '食堂收菜'成功！ 获得奖励如下 🌾🌾🌾")
    print("="*50)
    
    # 将时间戳转换为可读格式
    receipt_time_str = datetime.fromtimestamp(response.reward_receipt_time / 1000).strftime('%Y-%m-%d %H:%M:%S')
    print(f"\n  领取时间: {receipt_time_str}")

    reward_bundle = response.cumulative_reward_info
    
    print("\n" + "-"*15 + " [ 获 得 物 品 ] " + "-"*15)
    
    print("\n  [普通物品 (item_info)]")
    if not reward_bundle.item_info:
        print("    (无普通物品)")
    else:
        for item in reward_bundle.item_info:
            print(f"    - 物品ID: {item.item_id}, 数量: {item.item_count}, 唯一ID: {item.item_unique_id}")

    print("\n" + "-"*47)