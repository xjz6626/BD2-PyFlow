# dispatch_module.py
import time
import logging

# 从 config 模块导入派遣相关的配置
from config import DISPATCH_IDS_TO_CLAIM, DISPATCH_GROUPS_TO_RESET

# 只需要导入 Protobuf 的定义
try:
    from protos_pb2 import (
        DispatchRewardRequest, DispatchRewardResponse, 
        TalentSkillUseRequest, TalentSkillUseResponse
    )
except ImportError:
    logging.error("无法导入 protos_pb2.py。请确保已正确生成。")
    exit()

# --- 内部函数，现在也使用 APIClient ---
def _use_talent_skill_for_dispatch(api_client, character_inven_index, dispatch_ids):
    """内部函数，为指定的角色和派遣任务列表使用天赋技能。"""
    logging.info(f"Using talent skill for char_inven_index: {character_inven_index} on dispatches: {dispatch_ids}")
    
    request = TalentSkillUseRequest()
    request.seq = int(time.time())
    request.inven_index = character_inven_index
    request.object_id.extend(dispatch_ids)

    skill_response = api_client.send_request(
        endpoint="/TalentSkillUse",
        request_proto=request,
        response_proto_class=TalentSkillUseResponse
    )
    
    # --- 核心修改：增强日志和判断 ---
    if skill_response:
        if skill_response.is_success:
            logging.info(f"Successfully reset dispatches for character {character_inven_index}.")
            return True
        else:
            # 服务器成功处理了请求，但明确返回了 is_success: False
            logging.error(f"Failed to reset dispatches for character {character_inven_index}. Server response was: {skill_response}")
            return False
    else:
        # api_client.send_request 返回了 None，意味着网络请求或解密失败
        logging.error(f"Failed to reset dispatches for character {character_inven_index}. The request to the server failed or the response could not be parsed.")
        return False
    # --- 修改结束 ---

def reset_dispatches(api_client):
    """
    使用 APIClient 和配置文件，重新派遣所有任务。
    :return: 一个包含所有派遣失败的 group 字典的列表。
    """
    print("\n" + "="*50)
    print("⚙️⚙️⚙️ 开始执行'重新派遣'流程 ⚙️⚙️⚙️")
    print("="*50)
    
    failed_groups = []
    
    # --- 核心修改：增加延迟时间 ---
    delay_between_skills = 5  # 将延迟从1秒增加到5秒
    # --- 修改结束 ---

    for i, group in enumerate(DISPATCH_GROUPS_TO_RESET):
        success = _use_talent_skill_for_dispatch(
            api_client,
            group["char_inven_index"],
            group["dispatch_ids"]
        )
        if not success:
            failed_groups.append(group)
        
        # 如果不是最后一次调用，就进行延迟
        if i < len(DISPATCH_GROUPS_TO_RESET) - 1:
            logging.info(f"Waiting for {delay_between_skills} seconds before next skill use...")
            time.sleep(delay_between_skills)
    
    print("\n--- '重新派遣'流程执行完毕 ---")
    if not failed_groups:
        print("✅ 所有派遣任务已成功重新派遣！")
    else:
        print("❌ 部分或全部派遣任务重新派遣失败，请检查日志。")
        
    return failed_groups

# ... (claim_dispatch_rewards, display_dispatch_rewards, 和 retry_failed_dispatches 函数保持不变) ...
def claim_dispatch_rewards(api_client):
    request = DispatchRewardRequest()
    request.seq = int(time.time())
    request.dispatch_id.extend(DISPATCH_IDS_TO_CLAIM)
    logging.info(f"Attempting to claim rewards for dispatch IDs: {DISPATCH_IDS_TO_CLAIM}")
    return api_client.send_request(
        endpoint="/DispatchReward",
        request_proto=request,
        response_proto_class=DispatchRewardResponse
    )

def display_dispatch_rewards(response):
    if not response:
        logging.warning("未能获取到有效的派遣奖励信息，无法显示。")
        return
    print("\n" + "="*50)
    print("✨✨✨ '派遣收菜'成功！ 获得奖励如下 ✨✨✨")
    print("="*50)
    print("\n" + "-"*15 + " [ 获 得 物 品 ] " + "-"*15)
    if not response.item_info:
        print("    (本次没有可领取的派遣奖励)")
    else:
        for item in response.item_info:
            print(f"    - 物品ID: {item.item_id}, 数量: {item.item_count}, 唯一ID: {item.item_unique_id}")
    print("\n" + "-"*47)

def retry_failed_dispatches(api_client, failed_groups):
    print("\n" + "="*50)
    print("🔧🔧🔧 开始重试失败的派遣任务 🔧🔧🔧")
    print("="*50)
    still_failed_groups = []
    for group in failed_groups:
        print(f"\nRetrying for character {group['char_inven_index']}...")
        success = _use_talent_skill_for_dispatch(
            api_client,
            group["char_inven_index"],
            group["dispatch_ids"]
        )
        if not success:
            still_failed_groups.append(group)
        time.sleep(1)
    print("\n--- 重试流程执行完毕 ---")
    if not still_failed_groups:
        print("✅ 所有之前失败的任务均已重试成功！")
    else:
        print("❌ 仍有部分任务重试失败，请稍后再试或检查游戏内情况。")