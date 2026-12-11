# decrypt_pack_preview.py
import base64
import logging
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

# 确保 protos_pb2.py 是最新的，并包含了 PackPreviewInfoResponse
try:
    from protos_pb2 import PackPreviewInfoResponse
except (ImportError, AttributeError):
    logging.error("错误: 无法导入 PackPreviewInfoResponse。")
    logging.error("请确保您已经将 PackPreviewInfoRequest/Response 添加到 .proto 文件并重新生成了 protos_pb2.py。")
    exit()

# ==============================================================================
# 步骤 1: 请在这里粘贴您需要解密的信息
# ==============================================================================

# 粘贴您在抓取此请求时，与之对应的动态 UserKey
# 这个 key 必须与生成下方密文的会话是同一个！
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# 粘贴您抓包获取到的 PackPreviewInfo 响应体中的加密 data 字段内容
ENCRYPTED_PACK_PREVIEW_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# ==============================================================================
# 步骤 2: 解密函数 (与你的项目中使用的解密逻辑完全一致)
# ==============================================================================
IV = b'\x00' * 16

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
        print("[+] 解密流程成功，得到最终 Protobuf 数据。")
        
        response_message = PackPreviewInfoResponse()
        response_message.ParseFromString(proto_bytes)
        print("[+] Protobuf 解析成功！")

        return response_message

    except Exception as e:
        print(f"\n[!] 解密或解析过程中发生错误: {e}")
        print("  -> 请仔细检查 UserKey、加密 data 是否匹配，以及 protos_pb2.py 是否为最新版本。")
        return None

# ==============================================================================
# 步骤 3: 主程序入口
# ==============================================================================
if __name__ == "__main__":
    if "请在这里粘贴" in DYNAMIC_USER_KEY or "请在这里粘贴" in ENCRYPTED_PACK_PREVIEW_DATA:
        print("[!] 错误: 请先将您的 `DYNAMIC_USER_KEY` 和 `ENCRYPTED_PACK_PREVIEW_DATA` 粘贴到脚本中！")
        exit()

    print("--- 开始解密 PackPreviewInfo 响应 ---")
    
    parsed_response = decrypt_server_response(ENCRYPTED_PACK_PREVIEW_DATA, DYNAMIC_USER_KEY)

    if parsed_response:
        print("\n" + "="*50)
        print("🎉🎉🎉 PackPreviewInfoResponse 解密并解析成功！ 🎉🎉🎉")
        print("="*50)
        
        # 打印解析后的完整内容
        print("\n--- 完整解析内容 ---")
        print(parsed_response)

        # 尝试提取关键信息 (基于C#源码分析)
        print("\n--- 关键信息提取 ---")
        if parsed_response.quest_info:
            print(f"✅ 成功解析到 {len(parsed_response.quest_info)} 条任务/地图信息 (QuestInfo)。")
            # 注意：如果QuestDBInfo在.proto中为空，这里只会显示空括号
        else:
            print("🟡 未在响应中找到任务/地图信息 (QuestInfo)。")

        if parsed_response.quest_title_info:
            print(f"✅ 成功解析到 {len(parsed_response.quest_title_info)} 条任务标题信息 (QuestTitleInfo)。")
        else:
            print("🟡 未在响应中找到任务标题信息 (QuestTitleInfo)。")