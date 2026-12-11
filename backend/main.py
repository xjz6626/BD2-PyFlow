# main.py
import json
import os
import time
import logging

# 导入配置和核心客户端
from config import SESSION_CACHE_FILE, CACHE_DURATION_SECONDS
from api_client import APIClient
from login_module import perform_game_login

# 从业务模块导入顶层函数
from gacha_module import show_gacha_menu,update_gacha_mapping_from_log
from cafeteria_module import claim_cafeteria_reward, display_cafeteria_rewards
from dispatch_module import claim_dispatch_rewards, display_dispatch_rewards, reset_dispatches, retry_failed_dispatches
from total_war_module import claim_total_war_reward, display_total_war_rewards
# =================新增导入=================
from mail_module import claim_all_mail, display_mail_rewards
from map_module import enter_map_and_load_data 
from mission_module import (
    show_mission_menu, 
    claim_all_battle_passes_auto, 
    claim_character_pass_auto,
    claim_weekly_missions_manual,
    claim_all_daily_rewards_public,
    claim_all_weekly_rewards_public
)
from hunt_module import show_hunt_menu # 新增导入
# =========================================

def setup_logging():
    """配置日志记录器"""
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(module)s - %(message)s',
        handlers=[
            logging.FileHandler("automation.log", mode='w', encoding='utf-8'),
            logging.StreamHandler()
        ]
    )

def handle_dispatch_logic(api_client):
    """封装完整的派遣收菜、重新派遣和重试逻辑"""
    response = claim_dispatch_rewards(api_client)
    if response:
        display_dispatch_rewards(response)
        delay_after_claim = 3
        logging.info(f"等待 {delay_after_claim} 秒，以确保服务器完成奖励结算...")
        time.sleep(delay_after_claim)
        failed_missions = reset_dispatches(api_client)
        if failed_missions:
            while True:
                retry_choice = input("\n> 检测到有派遣任务失败，是否立即重试? (y/n): ").lower()
                if retry_choice == 'y':
                    retry_failed_dispatches(api_client, failed_missions)
                    break
                elif retry_choice == 'n':
                    print(" -> 已取消重试。")
                    break
                else:
                    print("[!] 输入无效，请输入 'y' 或 'n'。")
    else:
        print("\n[!] 未领取到任何派遣奖励。")
        while True:
            choice = input("> 是否要直接尝试重新派遣？(y/n): ").lower()
            if choice == 'y':
                failed_missions = reset_dispatches(api_client)
                if failed_missions:
                    while True:
                        retry_choice = input("\n> 检测到有派遣任务失败，是否立即重试? (y/n): ").lower()
                        if retry_choice == 'y':
                            retry_failed_dispatches(api_client, failed_missions)
                            break
                        elif retry_choice == 'n':
                            print(" -> 已取消重试。")
                            break
                        else:
                            print("[!] 输入无效，请输入 'y' 或 'n'。")
                break
            elif choice == 'n':
                break
            else:
                 print("[!] 输入无效，请输入 'y' 或 'n'。")

def claim_all_rewards(api_client):
    """使用 APIClient 一键领取所有日常/周常/通行证等奖励"""
    print("\n" + "="*20 + " [开始一键领取所有奖励] " + "="*20)

    # 邮箱
    mail_response = claim_all_mail(api_client)
    if mail_response: display_mail_rewards(mail_response)

    # 食堂
    cafeteria_response = claim_cafeteria_reward(api_client)
    if cafeteria_response: display_cafeteria_rewards(cafeteria_response)

    # 派遣 (领取 + 重派)
    dispatch_response = claim_dispatch_rewards(api_client)
    if dispatch_response:
        display_dispatch_rewards(dispatch_response)
        delay_after_claim = 3
        logging.info(f"等待 {delay_after_claim} 秒，以确保服务器完成奖励结算...")
        time.sleep(delay_after_claim)
    # 无论是否领取到奖励，都尝试重派
    reset_dispatches(api_client) # 注意：这里没有处理重派失败的情况，可以在这里加入重试逻辑

    # 总力战
    total_war_response = claim_total_war_reward(api_client)
    if total_war_response: display_total_war_rewards(total_war_response)

    # 每日任务 (调用新的公开函数)
    claim_all_daily_rewards_public(api_client)

    # 每周任务 (调用新的公开函数)
    claim_all_weekly_rewards_public(api_client)

    # 通行证任务 (调用新的公开函数)
    claim_all_battle_passes_auto(api_client)

    print("\n" + "="*20 + " [所有奖励一键领取完毕] " + "="*20)

def main():
    """主程序入口"""
    print("====== 棕色尘埃2自动化工具 (v32 - 地图模拟版) ======")
    user_key, session_cookie = None, None
    owner_index = None

    if os.path.exists(SESSION_CACHE_FILE):
        try:
            with open(SESSION_CACHE_FILE, 'r') as f:
                cache_data = json.load(f)
            if time.time() - cache_data.get('timestamp', 0) < CACHE_DURATION_SECONDS:
                user_key, session_cookie = cache_data.get('user_key'), cache_data.get('session_cookie')
                owner_index = cache_data.get('owner_index')
                logging.info("成功从缓存加载有效凭证。")
        except (json.JSONDecodeError, KeyError): pass
    
    if not (user_key and session_cookie):
        logging.info("缓存无效或不存在，正在执行登录流程...")
        user_key, session_cookie = perform_game_login()
        if not (user_key and session_cookie):
            logging.critical("登录失败，程序退出。")
            exit()
        owner_index = getattr(perform_game_login, 'last_owner_index', None)
        with open(SESSION_CACHE_FILE, 'w') as f:
            json.dump({'user_key': user_key, 'session_cookie': session_cookie, 'timestamp': time.time(), 'owner_index': owner_index}, f)

    try:
        api_client = APIClient(user_key, session_cookie, owner_index=owner_index)
    except ValueError as e:
        logging.critical(f"APIClient 初始化失败: {e}，程序退出。")
        exit()

    try:
        while True:
            print("\n" + "="*20 + " [主菜单] " + "="*20)
            print("  [1] 进入抽卡系统")
            print("  [2] 领取食堂奖励")
            print("  [3] 领取派遣奖励并重新派遣")
            print("  [4] 仅重新派遣任务 (无需领取)")
            print("  [5] 领取总力战奖励")
            print("  [6] ⭐ 一键领取以上所有奖励 ⭐")
            print("  [7] 领取邮箱奖励 (新增)")
            print("  [8] 进入地图 (测试)")
            print("  [9] 进入任务奖励领取菜单 (新增/修改)") # <--- 修改选项 9
            # print("  [10] 领取每周任务奖励 (新增)") # <-- 新增行
            print("  [10] 日常材料扫荡 (新增)") # <--- 确保序号正确
            print("  [11] 🔄 同步最新卡池 ID (推荐)")  # 新增
            print("  [12] 好感度与约会")
            print("  [0] 退出程序")
            
            main_choice = input("\n> 请选择要执行的操作: ")

            if main_choice == '1':
                show_gacha_menu(api_client)
            elif main_choice == '2':
                response = claim_cafeteria_reward(api_client)
                if response: display_cafeteria_rewards(response)
            elif main_choice == '3':
                handle_dispatch_logic(api_client)
            elif main_choice == '4':
                failed_missions = reset_dispatches(api_client)
                if failed_missions:
                    while True:
                        retry_choice = input("\n> 检测到有派遣任务失败，是否立即重试? (y/n): ").lower()
                        if retry_choice == 'y':
                            retry_failed_dispatches(api_client, failed_missions)
                            break
                        elif retry_choice == 'n':
                            print(" -> 已取消重试。")
                            break
                        else:
                            print("[!] 输入无效，请输入 'y' 或 'n'。")
            elif main_choice == '5':
                response = claim_total_war_reward(api_client)
                if response: display_total_war_rewards(response)
            elif main_choice == '6':
                claim_all_rewards(api_client)
            elif main_choice == '7':
                response = claim_all_mail(api_client)
                if response: display_mail_rewards(response)
            elif main_choice == '8':
                pack_id_str = input("\n>请输入要进入的地图ID (例如: 7): ")
                if pack_id_str.isdigit():
                    pack_id = int(pack_id_str)
                    success, waypoints = enter_map_and_load_data(api_client, pack_id)
                    if success:
                        print(f"\n测试完成：成功进入地图 {pack_id}，获取到 {len(waypoints)} 个传送点。")
                    else:
                        print(f"\n测试完成：进入地图 {pack_id} 的过程中发生错误，请检查日志。")
                else:
                    print("[!] 输入无效，请输入一个数字。")
            elif main_choice == '9':
            # 直接调用 mission_module 里的子菜单函数
                show_mission_menu(api_client)
            elif main_choice == '10': # <--- 新增 elif 块
                show_hunt_menu(api_client)
            elif main_choice == '11':
                update_gacha_mapping_from_log(api_client)
            elif main_choice == '12':
                from relationship_cli import show_relationship_menu
                show_relationship_menu(api_client)
            elif main_choice == '0':
                break
            else:
                print("[!] 输入无效，请重新选择。")
            
            if main_choice != '0' and main_choice != '9': # <--- 修改这里:
                input("\n按回车键返回主菜单...")

    except (KeyboardInterrupt):
        print("\n\n操作已取消。")
    
    print("\n====== 自动化流程执行完毕 ======")

if __name__ == "__main__":
    setup_logging()
    main()
