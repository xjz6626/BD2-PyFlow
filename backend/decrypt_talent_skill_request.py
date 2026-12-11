# decrypt_talent_skill_request.py
import base64
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

# 确保 protos_pb2.py 是最新的，并包含了 TalentSkillUseRequest
try:
    from protos_pb2 import TalentSkillUseRequest
except (ImportError, AttributeError):
    print("错误: 无法导入 TalentSkillUseRequest。")
    print("请确保您已经将 TalentSkillUseRequest 添加到 .proto 文件并重新生成了 protos_pb2.py。")
    exit()

# ==============================================================================
# 1. 请在这里填入您的信息
# ==============================================================================

# 粘贴您在抓取此请求时，与之对应的动态 UserKey
# 警告：请确保这个 UserKey 与生成下方密文的会话是同一个！
USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# 需要解密的天赋技能请求密文
ENCRYPTED_TALENT_SKILL_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交
#   900000201 查找
#seq: 83
#inven_index: 900000201
#  吸收材料：
#  seq: 84
#inven_index: 900000202
#object_id: 129
#object_id: 223
#object_id: 121

#object_id: 224
#object_id: 221
#object_id: 226

#object_id: 228

#object_id: 227

#object_id: 222
#object_id: 225
#吸收金币
#seq: 107
#inven_index: 900000203
#object_id: 4002
#object_id: 4001
# ==============================================================================
# 2. 解密参数
# ==============================================================================
IV = b'\x00' * 16

# ==============================================================================
# 3. 核心解密函数 (采用双重解码)
# ==============================================================================
def decrypt_api_request_double_decode(encrypted_base64_data, key_string):
    """
    解密客户端API请求的函数，采用双重解码流程。
    流程: Base64 Decode -> AES Decrypt -> Base64 Decode -> Protobuf Parse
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
        
        request_message = TalentSkillUseRequest()
        request_message.ParseFromString(proto_bytes)
        print("[4] Protobuf 解析成功！")

        return request_message

    except Exception as e:
        print(f"\n[!] 解密或解析过程中发生错误: {e}")
        print("  -> 请仔细检查 UserKey 是否与该密文完全对应。")
        return None

# ==============================================================================
# 4. 主程序入口
# ==============================================================================
if __name__ == "__main__":
    if "粘贴" in USER_KEY or "示例" in USER_KEY:
        print("[!] 警告: 请在脚本中填入正确的 UserKey！")
    
    print("--- 开始解密 TalentSkillUse 请求 (采用双重解码) ---")
    
    parsed_request = decrypt_api_request_double_decode(ENCRYPTED_TALENT_SKILL_DATA, USER_KEY)

    if parsed_request:
        print("\n" + "="*50)
        print("✅✅✅ TalentSkillUseRequest 解密成功！ ✅✅✅")
        print("="*50)
        
        print(f"\n  请求序列号 (seq): {parsed_request.seq}")
        print(f"\n  使用技能的角色唯一ID (inven_index): {parsed_request.inven_index}")
        
        print("\n  [目标对象ID (object_id) 列表]")
        if not parsed_request.object_id:
            print("    (列表为空)")
        else:
            for obj_id in parsed_request.object_id:
                print(f"    - {obj_id}")

        print(f"\n  消耗的食物ID (food_index): {parsed_request.food_index if parsed_request.food_index != 0 else '(无)'}")

        print("\n--- 完整解析内容 ---")
        print(parsed_request)