# gacha_id_parser.py
import base64
import sys
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

# 动态导入 Protobuf 定义，确保能找到 protos_pb2
try:
    from protos_pb2 import LoginUserResponse, GachaBuyRequest
except (ImportError, ModuleNotFoundError):
    print("[!] 错误: 无法导入 protos_pb2.py。")
    print("    请确保此脚本与 protos_pb2.py 在同一个文件夹中，并且 protos.proto 已被正确编译。")
    sys.exit()

# ==============================================================================
# 固定的解密参数 (来自 login_module.py)
# ==============================================================================
FIXED_KEY = "gamefixedkey"
IV = b'\x00' * 16

# ==============================================================================
# 核心解密函数
# ==============================================================================

def decrypt_data(encrypted_base64_data, key_string):
    """
    统一的响应解密流程: (JSON中的data) -> Base64 -> AES -> Base64 -> Protobuf Bytes
    """
    key = key_string.encode('utf-8')
    cipher = AES.new(key, AES.MODE_CBC, IV)
    encrypted_bytes = base64.b64decode(encrypted_base64_data)
    decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
    unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
    proto_base64_string = unpadded_bytes.decode('utf-8')
    return base64.b64decode(proto_base64_string)

def decrypt_gacha_request_data(encrypted_base64_data, key_string):
    """
    专门用于解密客户端抽卡请求的函数 (双重解码)。
    流程: Base64 -> AES -> Base64 -> Protobuf Parse
    """
    key = key_string.encode('utf-8')
    cipher = AES.new(key, AES.MODE_CBC, IV)
    encrypted_bytes = base64.b64decode(encrypted_base64_data)
    decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
    unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
    proto_base64_string = unpadded_bytes.decode('utf-8')
    return base64.b64decode(proto_base64_string)

# ==============================================================================
# 主程序
# ==============================================================================
def main():
    """主函数，引导用户完成解密流程。"""
    print("\n" + "="*50)
    print("  Brown Dust 2 卡池ID解析工具")
    print("="*50)

    # --- 步骤 1: 获取 UserKey ---
    print("\n--- 步骤 1: 提取 UserKey ---")
    try:
        login_response_data = input(" > 请粘贴登录响应(LoginUser)中的加密 data 字段内容:\n   ")
        
        # 使用固定密钥解密登录响应
        decrypted_login_bytes = decrypt_data(login_response_data, FIXED_KEY)
        
        login_response = LoginUserResponse()
        login_response.ParseFromString(decrypted_login_bytes)
        
        user_key = login_response.user_info.user_key
        if not user_key:
            print("\n[!] 错误: 成功解密登录响应，但在其中未找到 UserKey。")
            sys.exit()
            
        print(f"\n   ✅ 成功提取 UserKey: {user_key}")

    except Exception as e:
        print(f"\n[!] 错误: 解密登录响应或提取 UserKey 时失败: {e}")
        print("    请确保您粘贴的是 /LoginUser 响应中的 'data' 字段内容。")
        sys.exit()

    # --- 步骤 2: 解析卡池ID ---
    print("\n--- 步骤 2: 解析卡池ID ---")
    try:
        gacha_request_data = input(" > 请粘贴抽卡请求(GachaBuy)的加密 PostData 内容:\n   ")

        # 使用上一步获得的动态 user_key 解密抽卡请求
        decrypted_gacha_bytes = decrypt_gacha_request_data(gacha_request_data, user_key)
        
        gacha_request = GachaBuyRequest()
        gacha_request.ParseFromString(decrypted_gacha_bytes)
        
        gacha_id = gacha_request.id
        
        print("\n" + "="*50)
        print("  🎉🎉🎉 解析成功! 🎉🎉🎉")
        print("="*50)
        print(f"\n   本次请求的卡池ID (gacha_id) 是: {gacha_id}\n")

    except Exception as e:
        print(f"\n[!] 错误: 解密抽卡请求或解析卡池ID时失败: {e}")
        print(f"    请确保 UserKey '{user_key}' 与您提供的抽卡密文是对应的。")
        sys.exit()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n操作已取消。")