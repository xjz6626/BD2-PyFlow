import base64
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

# 确保 protos_pb2.py 与此脚本在同一目录下
try:
    # 从 protos_pb2.py 导入 LoginUserResponse 的定义
    from protos_pb2 import LoginUserResponse
except ImportError:
    print("错误: 无法导入 protos_pb2.py。请确保它与此脚本在同一个文件夹中。")
    exit()

# ==============================================================================
# 1. 请将您抓包获取到的加密 data 字符串粘贴到下方
# ==============================================================================

# 现在脚本不再包含示例密文，运行时会提示你粘贴加密的 data 字段（避免在代码中保存很长的字符串）
# ==============================================================================
# 2. 固定解密参数 (来自 login_module.py)
# ==============================================================================
FIXED_KEY = "gamefixedkey"
IV = b'\x00' * 16

# ==============================================================================
# 3. 核心解密与解析函数
# ==============================================================================
def decrypt_and_extract_userkey(encrypted_data, key_string):
    """
    专门用于解密登录响应并提取 UserKey 的函数。
    流程: (JSON中的data) -> Base64 Decode -> AES Decrypt -> Base64 Decode -> Protobuf Parse
    """
    if "请在这里粘贴" in encrypted_data:
        print("[!] 错误: 请先将抓包获取到的加密 data 字符串粘贴到脚本的变量中！")
        return

    print("--- 开始解密流程 ---")
    
    try:
        # 准备密钥和 AES 解密器
        key = key_string.encode('utf-8')
        cipher = AES.new(key, AES.MODE_CBC, IV)
        
        # [步骤 1: 第一次 Base64 解码]
        encrypted_bytes = base64.b64decode(encrypted_data)
        print("[1] 第一次 Base64 解码成功。")

        # [步骤 2: AES 解密]
        decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
        unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
        print("[2] AES 解密并移除填充成功。")

        # [步骤 3: 第二次 Base64 解码]
        # AES 解密后的结果是一个 Base64 编码的字符串，需要再次解码
        proto_base64_string = unpadded_bytes.decode('utf-8')
        proto_bytes = base64.b64decode(proto_base64_string)
        print("[3] 第二次 Base64 解码成功，得到 Protobuf 数据。")
        
        # [步骤 4: Protobuf 解析]
        login_response = LoginUserResponse()
        login_response.ParseFromString(proto_bytes)
        print("[4] Protobuf 解析成功！")

        # [步骤 5: 提取 UserKey]
        # 根据 protos.proto 的定义，user_key 在 user_info 字段中
        if login_response.HasField('user_info') and login_response.user_info.user_key:
            user_key = login_response.user_info.user_key
            print("\n" + "="*50)
            print("🎉🎉🎉 成功提取 UserKey! 🎉🎉🎉")
            print("="*50)
            print(f"\nUserKey: {user_key}\n")
        else:
            print("\n[!] 警告: 成功解密并解析，但在响应中未找到 UserKey。")
            print(" -> 请检查您的 protos.proto 定义是否正确。")
            print("\n完整解密内容如下：\n" + "-"*30)
            print(login_response)

    except Exception as e:
        print(f"\n[!] 解密或解析过程中发生错误: {e}")
        print("  -> 请检查您粘贴的加密 data 是否完整且正确。")

# ==============================================================================
# 4. 主程序入口
# ==============================================================================
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="解密 LoginUser 响应并提取 UserKey")
    parser.add_argument('-d', '--data', help='加密的 data 字段（Base64 字符串）。如果未提供，将在运行时提示输入。')
    args = parser.parse_args()

    if args.data:
        encrypted_data = args.data.strip()
    else:
        # 使用 input 提示用户粘贴密文，避免将长密文写入代码
        print("请粘贴 LoginUser 响应中的加密 data 字段（回车结束）：")
        encrypted_data = input().strip()

    if not encrypted_data:
        print("[!] 未提供加密数据，程序退出。")
    else:
        decrypt_and_extract_userkey(encrypted_data, FIXED_KEY)