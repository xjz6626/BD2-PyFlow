# gacha_module.py
import time
import logging
import os
import json

# 从 config 模块导入配置
from config import GACHA_MAPPING_FILE
# 从 api_client 模块导入 APIClient 类 (虽然本模块不直接使用，但调用它的函数需要)
from api_client import APIClient

try:
    from protos_pb2 import GachaInfoRequest, GachaInfoResponse, GachaBuyRequest, GachaBuyResponse, ItemDBInfo,GachaLogRequest, GachaLogResponse
except ImportError:
    logging.error("无法导入 protos_pb2.py。请确保已正确生成。")
    # 让后续调用失败，或者提供默认值/退出
    GachaInfoRequest = GachaInfoResponse = GachaBuyRequest = GachaBuyResponse = ItemDBInfo = None
    # exit() # 可以选择在这里退出

# ==============================================================================
# 内部函数与数据加载
# ==============================================================================
def _send_gacha_request(api_client: APIClient, gacha_buy_req: GachaBuyRequest):
    """内部函数，使用 APIClient 发送所有类型的抽卡请求。"""
    if not GachaBuyResponse: # 检查 Protobuf 定义是否加载成功
        logging.error("GachaBuyResponse 定义未加载，无法发送抽卡请求。")
        return None
    return api_client.send_request(
        endpoint="/GachaBuy",
        request_proto=gacha_buy_req,
        response_proto_class=GachaBuyResponse
    )

def load_gacha_mapping():
    """从 JSON 文件加载卡池名称映射。"""
    if not os.path.exists(GACHA_MAPPING_FILE):
        logging.error(f"找不到卡池映射文件 '{GACHA_MAPPING_FILE}'")
        return []
    try:
        with open(GACHA_MAPPING_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
            return data.get("gacha_pools", [])
    except json.JSONDecodeError:
        logging.error(f"解析卡池映射文件 '{GACHA_MAPPING_FILE}' 失败。")
        return []
    except Exception as e:
        logging.error(f"加载卡池映射文件时发生错误: {e}")
        return []

# ==============================================================================
# API 调用函数
# ==============================================================================
def get_gacha_info(api_client: APIClient):
    """使用 APIClient 从服务器获取所有卡池信息。"""
    if not GachaInfoRequest or not GachaInfoResponse: # 检查 Protobuf 定义
        logging.error("GachaInfoRequest/Response 定义未加载，无法获取卡池信息。")
        return None
    request = GachaInfoRequest()
    request.seq = int(time.time())
    return api_client.send_request(
        endpoint="/GachaInfo",
        request_proto=request,
        response_proto_class=GachaInfoResponse
    )

def perform_free_pull(api_client: APIClient, gacha_id: int):
    """执行免费单抽。"""
    if not GachaBuyRequest: return None # 检查 Protobuf 定义
    info = get_gacha_info(api_client)
    if info is None or not any(p['product_id'] == gacha_id for p in available_free_pulls(info)):
        logging.warning('Free pull unavailable or product not confirmed by current client tables.')
        return None
    logging.info(f"正在尝试为 gacha_id: {gacha_id} 执行免费单抽...")
    gacha_buy_req = GachaBuyRequest()
    gacha_buy_req.seq = int(time.time())
    gacha_buy_req.id = gacha_id
    gacha_buy_req.buy_type = 0
    return _send_gacha_request(api_client, gacha_buy_req)


def available_free_pulls(info, now_ms=None):
    """Client 0x060074E5 rules: single product, OneFreePickCount < FreeCountDay.

    Only the verified base allowance is used; event bonus allowance requires its
    own design/config evidence and is not inferred from a boolean flag.
    """
    from client_data import load_client_data
    data = load_client_data()
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    users = {u.group_id: u for u in info.gacha_user_info}
    available = []
    for schedule in info.schedule_info:
        if not schedule.start_date <= now_ms <= schedule.end_date:
            continue
        group = data['gacha_groups'].get(str(schedule.id))
        if not group:
            continue
        product_id = group['single_id']
        product = data['gacha_products'].get(str(product_id), {})
        limit = product.get('daily_free', 0)
        used = users[schedule.id].one_free_pick_count if schedule.id in users else 0
        if product.get('count') == 1 and limit > used:
            available.append({'group_id': schedule.id, 'product_id': product_id,
                              'used': used, 'verified_daily_limit': limit})
    return available

def _ticket_pull(api_client, gacha_id, count):
    """Build ticket purchases from client tables and the current owned inventory."""
    from client_data import load_client_data
    from protos_pb2 import ItemInfoRequest, ItemInfoResponse
    data = load_client_data()
    selected = next((g for g in data['gacha_groups'].values()
                     if gacha_id in (g['single_id'], g['ten_id'])), None)
    if not selected:
        logging.error("Unverified gacha ID; refresh the client data before purchasing.")
        return None
    product_id = selected['single_id' if count == 1 else 'ten_id']
    product = data['gacha_products'].get(str(product_id), {})
    if product.get('count') != count or not product.get('ticket_ids'):
        logging.error("The client table does not confirm a ticket product of this size.")
        return None
    inventory = api_client.send_request('/ItemInfo', ItemInfoRequest(seq=int(time.time())), ItemInfoResponse)
    if inventory is None:
        return None
    owned = [i for i in inventory.item_info if i.item_id in product['ticket_ids'] and i.item_count > 0]
    if sum(i.item_count for i in owned) < count:
        logging.error("Insufficient tickets; purchase cancelled without a currency fallback.")
        return None
    request = GachaBuyRequest(seq=int(time.time()), id=product_id, buy_type=1)
    remaining = count
    for item in owned:
        ticket = request.use_gacha_ticket_info.add()
        ticket.CopyFrom(item)
        ticket.item_count = min(item.item_count, remaining)
        remaining -= ticket.item_count
        if remaining == 0:
            break
    return _send_gacha_request(api_client, request)


def perform_ticket_single_pull(api_client: APIClient, gacha_id: int):
    """Spend exactly one owned ticket, without falling back to jewelry."""
    return _ticket_pull(api_client, gacha_id, 1)


def perform_ticket_ten_pull(api_client: APIClient, gacha_id: int):
    """Use the client's separate ten-pull product and exactly ten owned tickets."""
    return _ticket_pull(api_client, gacha_id, 10)

# ==============================================================================
# 新增：一键领取所有免费单抽
# ==============================================================================
def perform_all_free_pulls(api_client: APIClient):
    """
    按客户端商品表和服务器免费计数，仅对尚有基础免费次数的单抽执行一次。
    """
    print("\n" + "="*20 + " [开始一键领取所有免费单抽] " + "="*20)
    gacha_info = get_gacha_info(api_client)
    plans = available_free_pulls(gacha_info) if gacha_info is not None else []
    gacha_mapping = load_gacha_mapping()

    if gacha_info is None:
        print("\n[!] 无法获取卡池信息或映射文件，无法执行一键免费单抽。")
        return

    # 获取当前可用的卡池列表
    available_pools = []
    pool_names = {} # 用于存储 gacha_id 到 name 的映射，方便显示结果
    if gacha_info.schedule_info:
        for schedule in gacha_info.schedule_info:
            for mapping in gacha_mapping:
                # 确保 mapping 包含必要的键
                if "schedule_id" in mapping and "gacha_id" in mapping and "name" in mapping:
                    if schedule.id == mapping["schedule_id"]:
                        pool_info = mapping.copy()
                        if any(plan['product_id'] == pool_info['gacha_id'] for plan in plans):
                            available_pools.append(pool_info)
                        pool_names[pool_info['gacha_id']] = pool_info['name']
                        break # 找到匹配就处理下一个 schedule

    matched = {p['gacha_id'] for p in available_pools}
    for plan in plans:
        if plan['product_id'] not in matched:
            available_pools.append({'gacha_id': plan['product_id'], 'name': '卡池组 ' + str(plan['group_id'])})

    if not available_pools:
        print("\n[!] 未能将服务器卡池与本地 gacha_mapping.json 匹配，或没有可用的卡池。")
        return

    print(f"\n检测到 {len(available_pools)} 个当前可用的卡池，将尝试为每个卡池领取免费单抽...")
    total_successful_pulls = 0
    pull_delay = 2 # 每次抽卡之间的延迟（秒）

    for i, pool in enumerate(available_pools):
        gacha_id = pool['gacha_id']
        pool_name = pool.get('name', f"未知卡池 (ID: {gacha_id})")
        print(f"\n--- 正在尝试卡池: {pool_name} (ID: {gacha_id}) ---")

        gacha_response = perform_free_pull(api_client, gacha_id)

        if gacha_response:
            display_gacha_results(gacha_response, pool_name) # 传递卡池名称以便显示
            total_successful_pulls += 1
        else:
            # perform_free_pull 内部会记录错误日志
            logging.warning(f"卡池 '{pool_name}' (ID: {gacha_id}) 的免费单抽失败或无免费次数。")
            print(f"[!] 卡池 '{pool_name}' 免费单抽失败或无免费次数。")
            if getattr(api_client, 'last_result', {}).get('path') == '/GachaBuy':
                logging.warning('Purchase result unconfirmed; stopping free workflow for state reconciliation.')
                break

        # 在两次抽卡之间加入延迟
        if i < len(available_pools) - 1:
            logging.info(f"等待 {pull_delay} 秒...")
            time.sleep(pull_delay)

    print("\n" + "="*20 + " [一键免费单抽执行完毕] " + "="*20)
    print(f"共成功执行 {total_successful_pulls} 次免费单抽。")


# ==============================================================================
# 结果显示与主菜单函数 (重构)
# ==============================================================================
def display_gacha_results(response: GachaBuyResponse, pool_name: str = "当前卡池"):
    """格式化并打印抽卡结果。新增 pool_name 参数用于显示。"""
    if not response:
        logging.warning(f"未能获取到卡池 '{pool_name}' 有效的抽卡结果，无法显示。")
        print(f"\n[!] 卡池 '{pool_name}' 未能获取到有效的抽卡结果。")
        return
    print("\n" + "="*50)
    print(f"🎉🎉🎉 卡池 '{pool_name}' 抽卡响应解析成功！ 🎉🎉🎉")
    print("="*50)

    # 尝试访问字段，如果不存在则给默认值
    get_point = getattr(response, 'get_point', 0)
    reward_bundle = getattr(response, 'reward_info_bundle', None)

    print(f"\n  本次获得保底点数 (get_point): {get_point}")

    if not reward_bundle:
        print("\n[!] 响应中未找到 'reward_info_bundle'，无法显示具体奖励。")
        print("\n" + "-"*47)
        return

    print("\n" + "-"*15 + " [ 抽 卡 结 果 ] " + "-"*15)

    print("\n  [时装 (costume_info)]")
    costume_info = getattr(reward_bundle, 'costume_info', [])
    if not costume_info: print("    (本次未获得时装)")
    else:
        for item in costume_info:
            print(f"    - 时装ID: {item.id}, 唯一ID: {item.inven_index}")

    print("\n  [武器/装备 (equip_info)]")
    equip_info = getattr(reward_bundle, 'equip_info', [])
    if not equip_info: print("    (本次未获得武器/装备)")
    else:
        for item in equip_info:
            print(f"    - 装备模板ID: {item.base_info.id}, 装备唯一ID: {item.inven_index}")

    print("\n  [普通物品/金线 (item_info)]")
    item_info = getattr(reward_bundle, 'item_info', [])
    if not item_info: print("    (本次未获得普通物品)")
    else:
        for item in item_info:
            print(f"    - 物品ID: {getattr(item, 'item_id', 'N/A')}, 数量: {getattr(item, 'item_count', 'N/A')}, 唯一ID: {getattr(item, 'item_unique_id', 'N/A')}")

    print("\n" + "-"*47)

def show_gacha_menu(api_client: APIClient):
    """处理所有与抽卡相关的菜单和逻辑 (重构版)。"""
    while True: # 主循环，停留在抽卡菜单直到用户选择返回主菜单
        gacha_info = get_gacha_info(api_client)
        gacha_mapping = load_gacha_mapping()

        if not gacha_info or not gacha_mapping:
            print("\n[!] 无法获取卡池信息或映射文件。")
            input("\n按回车键返回主菜单...")
            return # 获取信息失败则直接返回主菜单

        # 获取当前可用卡池
        available_pools = []
        if gacha_info.schedule_info:
            for schedule in gacha_info.schedule_info:
                for mapping in gacha_mapping:
                    if "schedule_id" in mapping and "gacha_id" in mapping and "name" in mapping:
                        if schedule.id == mapping["schedule_id"]:
                            available_pools.append(mapping.copy())
                            break

        if not available_pools:
            print("\n[!] 未能将服务器卡池与本地 gacha_mapping.json 匹配，或当前无可用卡池。")
            input("\n按回车键返回主菜单...")
            return # 无可用卡池则返回

        print("\n" + "="*20 + " [抽卡系统 - 请选择卡池] " + "="*20)
        for i, pool in enumerate(available_pools):
            print(f"  [{i+1}] {pool['name']} (ID: {pool['gacha_id']})")
        print("  ---")
        print(f"  [{len(available_pools) + 1}] ⭐ 一键领取所有免费单抽 ⭐") # 新增选项放在最后
        print("  [0] 返回主菜单")

        choice = input("\n> 请输入卡池序号或指令序号: ")
        if not choice.isdigit():
            print("[!] 输入无效，请输入数字。")
            continue # 返回卡池选择

        choice_num = int(choice)

        if choice_num == 0:
            print("正在返回主菜单...")
            break # 退出抽卡系统的循环

        elif 1 <= choice_num <= len(available_pools):
            # --- 进入选定卡池的操作循环 ---
            choice_idx = choice_num - 1
            selected_pool = available_pools[choice_idx]
            gacha_id = selected_pool['gacha_id']
            pool_name = selected_pool['name']

            while True: # 循环进行抽卡类型选择，直到返回卡池列表
                print(f"\n--- 当前卡池: {pool_name} (ID: {gacha_id}) ---")
                print("  [1] 免费单抽 (尝试)")
                print("  [2] 券单抽")
                print("  [3] 券十连抽")
                print("  [0] 返回卡池选择列表")

                pull_choice_str = input("\n> 请输入抽卡类型序号: ")
                if not pull_choice_str.isdigit():
                    print("[!] 输入无效，请输入数字。")
                    continue # 重新选择抽卡类型

                pull_choice = int(pull_choice_str)
                gacha_response = None

                if pull_choice == 1:
                    gacha_response = perform_free_pull(api_client, gacha_id)
                elif pull_choice == 2:
                    gacha_response = perform_ticket_single_pull(api_client, gacha_id)
                elif pull_choice == 3:
                    gacha_response = perform_ticket_ten_pull(api_client, gacha_id)
                elif pull_choice == 0:
                    print("正在返回卡池选择列表...")
                    break # 退出当前卡池的操作循环，返回外层卡池选择循环
                else:
                    print("[!] 输入的抽卡类型序号无效。")
                    continue # 重新选择抽卡类型

                # 显示抽卡结果
                if gacha_response:
                    display_gacha_results(gacha_response, pool_name)
                elif pull_choice != 0: # 如果不是返回操作，且响应为空，则提示失败
                    print(f"\n[!] 卡池 '{pool_name}' 的抽卡请求失败或未收到有效响应。")

                input("\n按回车键继续...") # 每次操作后暂停，方便查看结果

        elif choice_num == len(available_pools) + 1:
            # --- 执行一键领取所有免费单抽 ---
            perform_all_free_pulls(api_client)
            input("\n按回车键返回卡池选择列表...") # 执行完后暂停

        else:
            print("[!] 输入的序号无效，请重新输入。")
            continue # 返回卡池选择
    
def update_gacha_mapping_from_log(api_client):
    """
    [自动映射] 发送 GachaLog 请求 (LastLogTime=0)，
    强制服务器返回最新日志，从中提取 ScheduleID -> GachaID 的映射。
    """
    if not GachaLogRequest:
        logging.error("❌ 缺少 Protobuf 定义，无法执行同步。")
        return

    print("\n" + "="*50)
    print("🔄 正在同步最新卡池 ID (强制全量刷新)...")
    print("="*50)

    # 1. 构造请求
    # 关键点：last_log_time 必须设为 0，否则服务器不返回数据
    request = GachaLogRequest()
    request.last_log_time = 0    
    request.seq = int(time.time())

    # 2. 发送请求
    response = api_client.send_request(
        endpoint="/GachaLog",
        request_proto=request,
        response_proto_class=GachaLogResponse
    )

    if not response:
        print("❌ 同步失败：请求未成功或解密失败。")
        return

    if not response.gacha_log:
        print("⚠️ 服务器返回了空日志！")
        print("   原因可能是：")
        print("   1. 账号近期没有抽卡记录（请先去游戏里免费单抽一次）。")
        return

    # 3. 处理数据并更新 JSON
    _process_log_and_update_json(response.gacha_log)

def _process_log_and_update_json(gacha_log_list):
    """(内部函数) 解析日志列表并更新本地配置文件"""
    
    # --- 1. 读取你的本地 JSON ---
    try:
        if os.path.exists(GACHA_MAPPING_FILE):
            with open(GACHA_MAPPING_FILE, 'r', encoding='utf-8') as f:
                local_data = json.load(f)
        else:
            local_data = {"gacha_pools": []}
    except Exception as e:
        logging.warning(f"读取本地映射文件失败: {e}，将创建新结构。")
        local_data = {"gacha_pools": []}

    # 确保 "gacha_pools" 键存在
    if "gacha_pools" not in local_data:
        local_data["gacha_pools"] = []

    # 建立索引：{ schedule_id: 整个条目对象 }
    # 这样我们可以直接修改对象，保留原有的 "name"
    existing_map = {p['schedule_id']: p for p in local_data['gacha_pools']}
    
    updated_count = 0
    print(f"分析到 {len(gacha_log_list)} 条日志记录...")
    
    # --- 2. 遍历服务器日志 ---
    for log in gacha_log_list:
        s_id = log.gacha_group_id # Schedule ID (排期)
        from client_data import load_client_data
        group = load_client_data()['gacha_groups'].get(str(s_id))
        if not group:
            continue
        g_id = group['single_id']
        if s_id in existing_map:
            existing_map[s_id]['ten_gacha_id'] = group['ten_id']

        if s_id <= 0 or g_id <= 0: continue

        # 逻辑：如果 ScheduleID 已存在，就更新 ID；如果不存在，就新增。
        if s_id in existing_map:
            # [情况A] 已存在的卡池 (比如 "大公主")
            current_entry = existing_map[s_id]
            old_gid = current_entry.get('gacha_id')
            
            # 只有 ID 变了才更新，名字绝对不动
            if old_gid != g_id:
                print(f"  [更新] {current_entry['name']}: {old_gid} -> {g_id}")
                current_entry['gacha_id'] = g_id
                updated_count += 1
        else:
            # [情况B] 发现新卡池
            # 自动生成名字，例如 "自动发现_角色池_165"
            pool_type = "角色" if str(g_id).startswith("101") else "武器" if str(g_id).startswith("201") else "未知"
            new_name = f"自动发现_{pool_type}池_{s_id}"
            
            print(f"  [新增] {new_name}: ID {g_id}")
            
            new_entry = {
                "name": new_name,
                "schedule_id": s_id,
                "gacha_id": g_id
            }
            # 加入到列表和索引中
            local_data['gacha_pools'].append(new_entry)
            existing_map[s_id] = new_entry
            updated_count += 1

    # --- 3. 保存回文件 (保持你的格式) ---
    if updated_count > 0:
        # 按 schedule_id 倒序排列，让最新的卡池排在最上面，方便你看
        local_data['gacha_pools'].sort(key=lambda x: x['schedule_id'], reverse=True)
        
        try:
            with open(GACHA_MAPPING_FILE, 'w', encoding='utf-8') as f:
                # indent=2 保证缩进漂亮，ensure_ascii=False 保证中文显示为 "大公主" 而不是 "\u5927..."
                json.dump(local_data, f, indent=2, ensure_ascii=False)
            print(f"✅ 更新完成！已同步 {updated_count} 个卡池。")
        except Exception as e:
            logging.error(f"保存文件失败: {e}")
    else:
        print("👌 本地配置已是最新，无需更新。")
