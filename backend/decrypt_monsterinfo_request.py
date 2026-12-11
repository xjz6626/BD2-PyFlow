# decrypt_monsterinfo_request.py
import base64
import logging
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

# 确保 protos_pb2.py 是最新的，并包含了 MonsterInfoRequest
try:
    from protos_pb2 import MonsterInfoRequest
except (ImportError, AttributeError):
    logging.error("错误: 无法导入 MonsterInfoRequest。")
    logging.error("请确保您已经将 MonsterInfoRequest 添加到 .proto 文件并重新生成了 protos_pb2.py。")
    exit()

# ==============================================================================
# 步骤 1: 请在这里粘贴您需要解密的信息
# ==============================================================================

# 粘贴您在抓取此请求时，与之对应的动态 UserKey
# 警告：请确保这个 UserKey 与生成下方密文的会话是同一个！
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# 粘贴您抓包获取到的 MonsterInfo 请求的加密数据
# 这通常是发送给服务器的 PostData 内容
ENCRYPTED_MONSTER_INFO_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# ==============================================================================
# 步骤 2: 解密函数 (与项目中使用的解密逻辑一致)
# ==============================================================================
IV = b'\x00' * 16

def decrypt_api_request_double_decode(encrypted_base64_data, key_string):
    """
    解密客户端API请求的函数，采用双重解码流程。
    流程: Base64 -> AES -> Base64 -> Protobuf Parse
    """
    try:
        key = key_string.encode('utf-8')
        cipher = AES.new(key, AES.MODE_CBC, IV)

        encrypted_bytes = base64.b64decode(encrypted_base64_data)
        print("[1] 第一次 Base64 解码成功。")

        decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
        unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
        print("[2] AES 解密并移除填充成功。")

        proto_base64_string = unpadded_bytes.decode('utf-8')
        proto_bytes = base64.b64decode(proto_base64_string)
        print("[3] 第二次 Base64 解码成功，得到最终 Protobuf 数据。")

        request_message = MonsterInfoRequest()
        request_message.ParseFromString(proto_bytes)
        print("[4] Protobuf 解析成功！")

        return request_message

    except Exception as e:
        print(f"\n[!] 解密或解析过程中发生错误: {e}")
        print("  -> 请仔细检查 UserKey 是否与该密文完全对应。")
        return None

# ==============================================================================
# 步骤 3: 主程序入口
# ==============================================================================
if __name__ == "__main__":
    if "请在这里粘贴" in DYNAMIC_USER_KEY or "请在这里粘贴" in ENCRYPTED_MONSTER_INFO_DATA:
        print("[!] 错误: 请先将您的 `DYNAMIC_USER_KEY` 和 `ENCRYPTED_MONSTER_INFO_DATA` 粘贴到脚本中！")
        exit()

    print("--- 开始解密 MonsterInfo 请求 (采用双重解码) ---")

    parsed_request = decrypt_api_request_double_decode(ENCRYPTED_MONSTER_INFO_DATA, DYNAMIC_USER_KEY)

    if parsed_request:
        print("\n" + "="*50)
        print("✅✅✅ MonsterInfoRequest 解密成功！ ✅✅✅")
        print("="*50)

        print(f"\n  请求序列号 (seq): {parsed_request.seq}")

        print("\n  [请求的怪物组ID (group_id) 列表]")
        if not parsed_request.group_id:
            print("    (列表为空)")
        else:
            for group_id in parsed_request.group_id:
                print(f"    - {group_id}")

        print("\n--- 完整解析内容 ---")
        print(parsed_request)