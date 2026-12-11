# decrypt_login_request.py
import base64
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

# 确保 protos_pb2.py 是最新的，并包含了 LoginUserRequest
try:
    from protos_pb2 import LoginUserRequest
except (ImportError, AttributeError):
    print("错误: 无法导入 LoginUserRequest。")
    print("请确保您已经将 LoginUserRequest 添加到 .proto 文件并重新生成了 protos_pb2.py。")
    exit()

# ==============================================================================
# 登录请求使用的固定密钥和解密参数
# ==============================================================================
FIXED_KEY = "gamefixedkey"
IV = b'\x00' * 16

# ==============================================================================
# 步骤 1: 请在这里粘贴您需要解密的登录请求密文
# ==============================================================================
# 这应该是您脚本加密后，准备发送给 /LoginUser 的那一长串 Base64 字符串
ENCRYPTED_LOGIN_REQUEST_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交


# ==============================================================================
# 步骤 2: 核心解密与解析函数
# ==============================================================================

def decrypt_and_parse_access_token(encrypted_data, key_string):
    """
    根据登录请求的密文，解密并解析出内部的 access_token。

    Args:
        encrypted_data (str): 加密后的 Base64 字符串。
        key_string (str): 用于解密的密钥。

    Returns:
        str: 解析出的 access_token，如果失败则返回 None。
    """
    print("--- 开始解密登录请求并解析 Access Token ---")
    try:
        # 准备密钥和 AES 解密器
        key = key_string.encode('utf-8')
        cipher = AES.new(key, AES.MODE_CBC, IV)

        # [流程 1: 第一次 Base64 解码] (解码最外层的密文)
        encrypted_bytes = base64.b64decode(encrypted_data)
        print("[1] 第一次 Base64 解码成功。")

        # [流程 2: AES 解密]
        decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
        unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
        print("[2] AES 解密并移除填充成功。")

        # [流程 3: 第二次 Base64 解码] (登录请求的加密流程是 Protobuf -> Base64 -> AES -> Base64)
        proto_base64_string = unpadded_bytes.decode('utf-8')
        proto_bytes = base64.b64decode(proto_base64_string)
        print("[3] 第二次 Base64 解码成功，得到最终 Protobuf 数据。")

        # [流程 4: Protobuf 解析]
        login_request = LoginUserRequest()
        login_request.ParseFromString(proto_bytes)
        print("[4] Protobuf 解析成功！")

        # [流程 5: 提取 Access Token]
        access_token = login_request.access_token
        
        print("\n" + "="*50)
        print("✅✅✅ 成功从密文中解析出 Access Token！ ✅✅✅")
        print("="*50)
        print(f"\n  Access Token: {access_token}")
        
        return access_token

    except Exception as e:
        print(f"\n[!] 解密或解析过程中发生错误: {e}")
        print("  -> 请检查您粘贴的加密数据是否完整且正确。")
        return None

# ==============================================================================
# 步骤 3: 主程序入口
# ==============================================================================
if __name__ == "__main__":
    if "请在这里粘贴" in ENCRYPTED_LOGIN_REQUEST_DATA:
        print("[!] 错误: 请先将您的 `ENCRYPTED_LOGIN_REQUEST_DATA` 粘贴到脚本中！")
        exit()

    decrypt_and_parse_access_token(ENCRYPTED_LOGIN_REQUEST_DATA, FIXED_KEY)