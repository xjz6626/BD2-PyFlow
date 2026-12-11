# decrypt_pack_preview_request.py
import base64
import logging
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

# 确保 protos_pb2.py 是最新的，并包含了 PackPreviewInfoRequest
try:
    from protos_pb2 import PackPreviewInfoRequest
except (ImportError, AttributeError):
    logging.error("错误: 无法导入 PackPreviewInfoRequest。")
    logging.error("请确保您已经将 PackPreviewInfoRequest 添加到 .proto 文件并重新生成了 protos_pb2.py。")
    exit()

# ==============================================================================
# 步骤 1: 请在这里粘贴您需要解密的信息
# ==============================================================================

# 粘贴您在抓取此请求时，与之对应的动态 UserKey
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# 粘贴您抓包获取到的 PackPreviewInfo 请求的加密数据
# 这通常是发送给服务器的 PostData 内容
ENCRYPTED_PACK_PREVIEW_REQUEST_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# ==============================================================================
# 步骤 2: 解密函数 (与项目中使用的解密逻辑一致)
# ==============================================================================
IV = b'\x00' * 16

def decrypt_request_data(encrypted_base64_data, key_string):
    """
    专门用于解密客户端请求的函数。
    流程: Base64 -> AES -> Base64 -> Protobuf Parse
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
        
        request_message = PackPreviewInfoRequest()
        request_message.ParseFromString(proto_bytes)
        print("[+] Protobuf 解析成功！")

        return request_message

    except Exception as e:
        print(f"\n[!] 解密或解析过程中发生错误: {e}")
        print("  -> 请仔细检查 UserKey、加密数据是否匹配，以及 protos_pb2.py 是否为最新版本。")
        return None

# ==============================================================================
# 步骤 3: 主程序入口
# ==============================================================================
if __name__ == "__main__":
    if "请在这里粘贴" in DYNAMIC_USER_KEY or "请在这里粘贴" in ENCRYPTED_PACK_PREVIEW_REQUEST_DATA:
        print("[!] 错误: 请先将您的 `DYNAMIC_USER_KEY` 和 `ENCRYPTED_PACK_PREVIEW_REQUEST_DATA` 粘贴到脚本中！")
        exit()

    print("--- 开始解密 PackPreviewInfo 请求 ---")
    
    parsed_request = decrypt_request_data(ENCRYPTED_PACK_PREVIEW_REQUEST_DATA, DYNAMIC_USER_KEY)

    if parsed_request:
        print("\n" + "="*50)
        print("✅✅✅ PackPreviewInfoRequest 解密并解析成功！ ✅✅✅")
        print("="*50)
        
        print("\n--- 解密后的请求内容 ---")
        print(f"  - 请求序列号 (seq): {parsed_request.seq}")
        if parsed_request.pack_id == 0:
            print("  - 地图ID (pack_id): 0 (这通常意味着请求所有地图列表)")
        else:
            print(f"  - 地图ID (pack_id): {parsed_request.pack_id} (这通常意味着请求特定地图的详细信息)")

        print("\n--- 完整解析内容 ---")
        print(parsed_request)