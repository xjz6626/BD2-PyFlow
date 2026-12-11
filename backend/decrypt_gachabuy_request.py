import base64
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

# 确保 protos_pb2.py 与此脚本在同一目录下
try:
    from protos_pb2 import GachaBuyRequest
except ImportError:
    print("错误: 无法导入 protos_pb2.py。请确保它与此脚本在同一个文件夹中。")
    exit()

# ==============================================================================
# 请在这里填入您的信息
# ==============================================================================

# 1. 您确认与密文匹配的 UserKey
USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# 2. 需要解密的抽卡请求密文
ENCRYPTED_GACHABUY_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# ==============================================================================
# 最终修正：使用静态IV
# ==============================================================================
STATIC_IV = b'\x00' * 16

# ==============================================================================
# 最终修正版的解密函数
# ==============================================================================
def final_final_decrypt(encrypted_data, user_key_string):
    """
    最终修正解密流程:
    使用动态 UserKey 和 静态 IV
    """
    print(f"--- 准备使用 UserKey: {user_key_string[:8]}... 和 静态IV 进行最终解密 ---")
    
    try:
        # 准备密钥和 AES 解密器
        key_bytes = user_key_string.encode('utf-8')
        
        # [最终修正]: 使用静态IV，而不是从Key派生
        cipher = AES.new(key_bytes, AES.MODE_CBC, STATIC_IV)

        # [步骤 1: Base64 解码密文]
        encrypted_bytes = base64.b64decode(encrypted_data)

        # [步骤 2: AES 解密]
        decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
        decrypted_base64_string_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
        
        # [步骤 3: 尝试将字节解码为 UTF-8 字符串]
        decrypted_base64_string = decrypted_base64_string_bytes.decode('utf-8')

        # [步骤 4: Base64 解码原文]
        proto_bytes = base64.b64decode(decrypted_base64_string)

        # [步骤 5: Protobuf 解析]
        gacha_request = GachaBuyRequest()
        gacha_request.ParseFromString(proto_bytes)
        
        print("\n" + "="*50)
        print("🎉🎉🎉 恭喜！解密完全成功！ 🎉🎉🎉")
        print("="*50)
        print("解密出的 GachaBuy 请求参数为:")
        print("-" * 30)
        print(gacha_request)
        
    except Exception as e:
        print(f"\n[!] 解密或解析过程中发生意外错误: {e}")
        print("  -> 如果依然失败，请确认 Key/IV/加密模式 (AES/CBC/PKCS7) 是否有其他未知变化。")

# ==============================================================================
# 主程序入口
# ==============================================================================
if __name__ == "__main__":
    final_final_decrypt(ENCRYPTED_GACHABUY_DATA, USER_KEY)


#seq: 83
#id: 10100108
#buy_type: 1
#use_gacha_ticket_info {
 # item_unique_id: 340463035
 # item_id: 1000
 # item_count: 8
#}
#
#
#seq: 80
#id: 10100078
#seq: 81
#id: 20100072
#
#seq: 82
#id: 20100051