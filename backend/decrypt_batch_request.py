# decrypt_batch_request.py
import base64
import json
import logging

# 导入你的项目中所有已知的 Protobuf 请求类型
try:
    from protos_pb2 import (
        DeckInfoRequest,
        FieldObjectInfoRequest,
        FieldTrapInfoRequest,
        PackInGameInfoRequest
    )
except ImportError as e:
    logging.error(f"导入 protos_pb2.py 出错: {e}")
    logging.error("请确保你的 protos.proto 文件包含了所有需要的请求类型，并已重新生成 protos_pb2.py。")
    exit()

# 导入你的项目中的核心解密函数
from login_module import decrypt_data

# ==============================================================================
# 步骤 1: 请在这里粘贴您需要解密的信息
# ==============================================================================
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# 粘贴你抓包获取到的 BatchRequest 请求的加密 PostData
ENCRYPTED_BATCH_REQUEST_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交


# ==============================================================================
# 步骤 2: 核心解密与解析逻辑
# ==============================================================================

# 核心：创建一个从 API 路径到 Protobuf 解析类的映射
# ！！！现在已经补全了所有已发现的请求类型！！！
REQUEST_CLASS_MAP = {
    "/DeckInfo": DeckInfoRequest,
    "/FieldObjectInfo": FieldObjectInfoRequest,
    "/FieldTrapInfo": FieldTrapInfoRequest,
    "/PackInGameInfo": PackInGameInfoRequest,
}


def decrypt_batch_request(encrypted_data, user_key):
    """
    解密并解析 BatchRequest 的完整流程。
    """
    print("--- 开始解密 BatchRequest ---")
    
    # ... (解密和JSON解析部分与之前相同，此处省略以保持简洁) ...
    # 为了代码完整性，这里重新粘贴一遍
    try:
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import unpad
        import json
        
        key = user_key.encode('utf-8')
        cipher = AES.new(key, AES.MODE_CBC, b'\x00' * 16)
        encrypted_bytes = base64.b64decode(encrypted_data)
        decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
        unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
        json_string = unpadded_bytes.decode('utf-8')
        print("[+] AES 解密成功，得到内部 JSON 字符串。")
    except Exception as e:
        print(f"\n[!] AES 解密失败: {e}")
        return

    try:
        batched_requests = json.loads(json_string)
        print(f"[+] JSON 解析成功，发现 {len(batched_requests)} 个打包的请求。")
    except json.JSONDecodeError as e:
        print(f"\n[!] JSON 解析失败: {e}")
        return

    print("\n" + "="*50)
    print("📦📦📦 BatchRequest 内部请求详情 📦📦📦")
    print("="*50)
    
    for i, req_data in enumerate(batched_requests):
        path = req_data.get("path")
        request_data_b64 = req_data.get("requestData")
        
        print(f"\n--- 请求 #{i+1} ---")
        print(f"  - API 路径 (path): {path}")
        
        if not path or not request_data_b64:
            print("  -> [错误] 缺少 'path' 或 'requestData' 字段。")
            continue
            
        RequestClass = REQUEST_CLASS_MAP.get(path)
        if not RequestClass:
            print(f"  -> [警告] 未在 REQUEST_CLASS_MAP 中找到路径 '{path}' 对应的解析类，跳过解析。")
            continue
            
        try:
            proto_bytes = base64.b64decode(request_data_b64)
            parsed_request = RequestClass()
            parsed_request.ParseFromString(proto_bytes)
            
            print("  - [成功] Protobuf 解析成功！内容如下:")
            indented_proto_str = "\n".join(["    " + line for line in str(parsed_request).strip().split("\n")])
            print(indented_proto_str)
            
        except Exception as e:
            print(f"  -> [错误] 解析 '{path}' 的数据时失败: {e}")


# ==============================================================================
# 步骤 3: 主程序入口
# ==============================================================================
if __name__ == "__main__":
    if "请在这里粘贴" in DYNAMIC_USER_KEY or "请在这里粘贴" in ENCRYPTED_BATCH_REQUEST_DATA:
        print("[!] 错误: 请先将您的 `DYNAMIC_USER_KEY` 和 `ENCRYPTED_BATCH_REQUEST_DATA` 粘贴到脚本中！")
        exit()

    decrypt_batch_request(ENCRYPTED_BATCH_REQUEST_DATA, DYNAMIC_USER_KEY)