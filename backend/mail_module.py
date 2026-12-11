# mail_module.py
import time
import logging

# 导入 Protobuf 定义
try:
    from protos_pb2 import MailInfoRequest, MailInfoResponse, MailOpenRequest, MailOpenResponse
except ImportError:
    logging.error("无法导入 protos_pb2.py。请确保已添加 Mail 相关的请求/响应并重新编译了 .proto 文件。")
    exit()

def get_mail_inbox(api_client):
    """
    第一步：发送 MailInfoRequest 来获取邮箱中的所有邮件。
    """
    from captured_api import CapturedAPI
    from game_workflows import MailFlow, WorkflowFailure
    try:
        records, _ = MailFlow(CapturedAPI(api_client)).inbox()
        return records
    except WorkflowFailure:
        logging.error('Mail query failed; inbox state is not known.')
        return None

def claim_all_mail(api_client):
    """
    (已修正) 使用两步流程，一键领取所有邮箱奖励。
    """
    from captured_api import CapturedAPI
    from game_workflows import MailFlow, WorkflowFailure
    try:
        receipt = MailFlow(CapturedAPI(api_client)).claim_all()
        if not receipt.responses:
            print(f'\n没有可领取的邮件附件；服务器邮件总数 {receipt.remaining_count}。')
        return receipt.combined_response()
    except WorkflowFailure as exc:
        logging.error('Mail workflow failed at %s; reconcile state before another claim.', exc.phase)
        return None

def display_mail_rewards(response):
    """
    格式化并打印领取邮箱的奖励。
    """
    if response is None:
        logging.warning("未能获取到有效的邮箱奖励信息，或领取的邮件没有附件。")
        print("\n未取得可确认的邮件领取结果。")
        return

    reward_bundle = response.reward_info_bundle
    # 检查是否有任何实际奖励
    if not any([reward_bundle.item_info, reward_bundle.costume_info, reward_bundle.equip_info]):
        print("\n✅ '一键领取邮箱'成功，但本次领取的邮件没有附件。")
        return

    print("\n" + "="*50)
    print("📬📬📬 '一键领取邮箱'成功！ 获得奖励如下 📬📬📬")
    print("="*50)
    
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
