import base64
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

# 确保 protos_pb2.py 是最新的
try:
    from protos_pb2 import GachaBuyResponse
except ImportError:
    print("错误: 无法导入 protos_pb2.py。")
    print("请确保您已经根据最新的 .proto 文件重新生成了它。")
    exit()

# ==============================================================================
# 1. 请在这里粘贴您需要解密的信息
# ==============================================================================

# 粘贴您在抓取 GachaBuy 响应时所使用的动态 UserKey
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# 粘贴您抓包获取到的 GachaBuy 响应体中的加密 data 字段内容
ENCRYPTED_GACHABUY_RESPONSE_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交
# ==============================================================================
# 2. 解密参数 (与 login_module.py 保持一致)
# ==============================================================================
IV = b'\x00' * 16

# ==============================================================================
# 3. 核心解密与解析函数
# ==============================================================================
def decrypt_server_response(encrypted_base64_data, key_string):
    """
    专门用于解密服务器响应的函数。
    流程: (JSON中的data) -> Base64 Decode -> AES Decrypt -> Base64 Decode -> Protobuf Parse
    """
    try:
        key = key_string.encode('utf-8')
        cipher = AES.new(key, AES.MODE_CBC, IV)
        
        encrypted_bytes = base64.b64decode(encrypted_base64_data)
        decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
        unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
        proto_base64_string = unpadded_bytes.decode('utf-8')
        proto_bytes = base64.b64decode(proto_base64_string)
        print("[1] 解密流程成功，得到最终 Protobuf 数据。")
        
        gacha_buy_response = GachaBuyResponse()
        gacha_buy_response.ParseFromString(proto_bytes)
        print("[2] Protobuf 解析成功！")

        return gacha_buy_response

    except Exception as e:
        print(f"\n[!] 解密或解析过程中发生错误: {e}")
        print("  -> 请仔细检查 UserKey、加密 data 是否匹配，以及 protos_pb2.py 是否为最新版本。")
        return None

# ==============================================================================
# 4. 主程序入口
# ==============================================================================
if __name__ == "__main__":
    if "在这里粘贴" in DYNAMIC_USER_KEY or "在这里粘贴" in ENCRYPTED_GACHABUY_RESPONSE_DATA:
        print("[!] 错误: 请先将您的 `DYNAMIC_USER_KEY` 和 `ENCRYPTED_GACHABUY_RESPONSE_DATA` 粘贴到脚本中！")
        exit()

    print("--- 开始解密 GachaBuy 响应 (v4 - 核心+物品版) ---")
    
    parsed_response = decrypt_server_response(ENCRYPTED_GACHABUY_RESPONSE_DATA, DYNAMIC_USER_KEY)

    if parsed_response:
        print("\n" + "="*50)
        print("🎉🎉🎉 GachaBuyResponse 解密并解析成功！ 🎉🎉🎉")
        print("="*50)
        
        reward_bundle = parsed_response.reward_info_bundle
        
        print(f"\n  本次获得保底点数 (get_point): {parsed_response.get_point}")
        
        print("\n" + "-"*15 + " [ 抽 卡 结 果 ] " + "-"*15)
        
        # --- 打印时装列表 ---
        print("\n  [时装 (costume_info)]")
        if not reward_bundle.costume_info:
            print("    (本次未获得时装)")
        else:
            for item in reward_bundle.costume_info:
                print(f"    - 时装ID: {item.costume_id}, 角色ID: {item.char_id}, {'(New!)' if item.is_new else ''}")

        # --- 打印武器/装备列表 ---
        print("\n  [武器/装备 (equip_info)]")
        if not reward_bundle.equip_info:
            print("    (本次未获得武器/装备)")
        else:
            for item in reward_bundle.equip_info:
                print(f"    - 装备模板ID: {item.equip_id}, 装备唯一ID: {item.inven_index}, {'(New!)' if item.is_new else ''}")

        # --- [新增] 打印普通物品列表 (金线等) ---
        print("\n  [普通物品 (item_info)]")
        if not reward_bundle.item_info:
            print("    (本次未获得普通物品)")
        else:
            for item in reward_bundle.item_info:
                print(f"    - 物品ID: {item.item_id}, 数量: {item.item_count}, 唯一ID: {item.item_unique_id}")

        print("\n" + "-"*47)