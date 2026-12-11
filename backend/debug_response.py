import base64
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

try:
    from protos_pb2 import LoginUserResponse
except ImportError:
    print("错误: 无法导入 protos_pb2.py。")
    exit()

# ==============================================================================
# 关键信息
# ==============================================================================
FIXED_KEY = "gamefixedkey"
IV = b'\x00' * 16
ENCRYPTED_RESPONSE_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# ==============================================================================
# 解密函数
# ==============================================================================
def decrypt_data(encrypted_base64_data, key_string):
    """解密服务器返回的数据"""
    key = key_string.encode('utf-8')
    cipher = AES.new(key, AES.MODE_CBC, IV)
    encrypted_bytes = base64.b64decode(encrypted_base64_data)
    decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
    return unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')

# ==============================================================================
# 主分析程序 (带头部探测功能)
# ==============================================================================
if __name__ == "__main__":
    print("--- 响应数据深度分析工具 (v2 - 带头部探测) ---")

    # --- 步骤 1: 解密 ---
    print("\n[步骤 1: 正在解密服务器返回的 data...]")
    try:
        decrypted_bytes = decrypt_data(ENCRYPTED_RESPONSE_DATA, FIXED_KEY)
        print(" -> 解密成功!")
        print(f" -> 原始数据长度: {len(decrypted_bytes)} 字节")
    except Exception as e:
        print(f" [!] 解密失败: {e}")
        exit()

    # --- 步骤 2: 探测数据头并尝试解析 ---
    print("\n[步骤 2: 正在探测数据头并尝试解析 Protobuf...]")
    
    success = False
    # 假设头部长度不会超过32字节
    for offset in range(32):
        if offset >= len(decrypted_bytes):
            break
            
        print(f"  -> 尝试偏移量 {offset}...")
        data_to_parse = decrypted_bytes[offset:]
        
        login_response = LoginUserResponse()
        try:
            login_response.ParseFromString(data_to_parse)
            
            # 检查解析出的内容是否合理
            # 根据 LoginUserResponse.cs，user_info 是第一个字段，它必须存在
            if login_response.HasField('user_info'):
                print("\n" + "="*50)
                print(f"🎉🎉🎉 解析成功! 发现头部长度为: {offset} 字节 🎉🎉🎉")
                print("="*50)
                
                user_key = login_response.user_info.user_key
                if user_key:
                    print(f"\n -> 最终成功提取 UserKey: {user_key}")
                else:
                    print("\n -> 警告: 'user_info' 字段中没有找到 user_key。")

                print("\n -> 完整的 LoginUserResponse 内容:")
                print(login_response)
                
                success = True
                break # 成功解析，退出循环
        except Exception:
            # 解析失败，继续尝试下一个偏移量
            continue

    if not success:
        print("\n[!] 所有偏移量均解析失败。")
        print("可能原因：")
        print("  - 我们对 LoginUserResponse 的 .proto 定义仍然不正确。")
        print("  - 加密或解密流程可能还有其他未知步骤。")
        print(f"  - 解密后的原始数据 (十六进制): {decrypted_bytes.hex()}")