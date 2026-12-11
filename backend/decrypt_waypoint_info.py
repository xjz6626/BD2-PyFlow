# decrypt_waypoint_info.py
import base64
import logging

# 确保 protos_pb2.py 是最新的
try:
    from protos_pb2 import WaypointInfoRequest, WaypointInfoResponse
except (ImportError, AttributeError):
    logging.error("错误: 无法导入 WaypointInfoRequest/Response。")
    logging.error("请确保您已将它们添加到 .proto 文件并重新生成了 protos_pb2.py。")
    exit()

# 导入你的项目中的核心解密函数
from login_module import decrypt_data

# ==============================================================================
# 步骤 1: 请在这里粘贴您需要解密的信息
# ==============================================================================
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# --- 请求解密区 ---
ENCRYPTED_REQUEST_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# --- 响应解密区 ---
ENCRYPTED_RESPONSE_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# ==============================================================================
# 步骤 2: 主程序入口
# ==============================================================================
if __name__ == "__main__":
    if "请在这里粘贴" in DYNAMIC_USER_KEY:
        print("[!] 错误: 请先将您的 `DYNAMIC_USER_KEY` 粘贴到脚本中！")
        exit()

    # --- 解密请求 ---
    if "请在这里粘贴" not in ENCRYPTED_REQUEST_DATA:
        print("\n--- 开始解密 WaypointInfo 请求 ---")
        try:
            decrypted_request_bytes = decrypt_data(ENCRYPTED_REQUEST_DATA, DYNAMIC_USER_KEY)
            parsed_request = WaypointInfoRequest()
            parsed_request.ParseFromString(decrypted_request_bytes)
            
            print("\n" + "="*50)
            print("✅✅✅ WaypointInfoRequest 解密并解析成功！ ✅✅✅")
            print("="*50)
            print("\n--- 解密后的请求内容 ---")
            print(f"  - 请求序列号 (seq): {parsed_request.seq}")
            print(f"  - 地图ID (pack_id): {parsed_request.pack_id}")
        except Exception as e:
            print(f"\n[!] 请求解密或解析失败: {e}")
    else:
        print("\n--- 未提供请求密文，跳过请求解密 ---")

    # --- 解密响应 ---
    if "请在这里粘贴" not in ENCRYPTED_RESPONSE_DATA:
        print("\n--- 开始解密 WaypointInfo 响应 ---")
        try:
            decrypted_response_bytes = decrypt_data(ENCRYPTED_RESPONSE_DATA, DYNAMIC_USER_KEY)
            parsed_response = WaypointInfoResponse()
            parsed_response.ParseFromString(decrypted_response_bytes)

            print("\n" + "="*50)
            print("🎉🎉🎉 WaypointInfoResponse 解密并解析成功！ 🎉🎉🎉")
            print("="*50)
            print("\n--- 解密后的响应内容 ---")
            print(f"  - 发现 {len(parsed_response.waypoint_id)} 个传送点。")
            print(f"  - 传送点ID列表: {list(parsed_response.waypoint_id)}")
        except Exception as e:
            print(f"\n[!] 响应解密或解析失败: {e}")
    else:
        print("\n--- 未提供响应密文，跳过响应解密 ---")