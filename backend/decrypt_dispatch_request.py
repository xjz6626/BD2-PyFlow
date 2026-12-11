# decrypt_dispatch_request.py
import base64
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

# 确保 protos_pb2.py 是最新的，并包含了 DispatchRewardRequest
try:
    from protos_pb2 import DispatchRewardRequest
except (ImportError, AttributeError):
    print("错误: 无法导入 DispatchRewardRequest。")
    print("请确保您已经将 DispatchRewardRequest 添加到 .proto 文件并重新生成了 protos_pb2.py。")
    exit()

# ==============================================================================
# 1. 请在这里填入您的信息
# ==============================================================================

# 您确信与密文匹配的动态 UserKey
USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# 需要解密的派遣请求密文
ENCRYPTED_DISPATCH_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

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
        
        # [步骤 1] 第一次 Base64 解码
        encrypted_bytes = base64.b64decode(encrypted_base64_data)
        print("[1] 第一次 Base64 解码成功。")

        # [步骤 2] AES 解密
        decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
        unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
        print("[2] AES 解密并移除填充成功。")

        # [步骤 3] 第二次 Base64 解码 (关键步骤)
        proto_base64_string = unpadded_bytes.decode('utf-8')
        proto_bytes = base64.b64decode(proto_base64_string)
        print("[3] 第二次 Base64 解码成功，得到最终 Protobuf 数据。")
        
        # [步骤 4] Protobuf 解析
        dispatch_request = DispatchRewardRequest()
        dispatch_request.ParseFromString(proto_bytes)
        print("[4] Protobuf 解析成功！")

        return dispatch_request

    except Exception as e:
        print(f"\n[!] 解密或解析过程中发生错误: {e}")
        print("  -> 这通常意味着 UserKey 错误，或者加密流程并非双重解码。")
        return None

# ==============================================================================
# 4. 主程序入口
# ==============================================================================
if __name__ == "__main__":
    print("--- 开始解密 DispatchReward 请求 (采用双重解码) ---")
    
    parsed_request = decrypt_api_request_double_decode(ENCRYPTED_DISPATCH_DATA, USER_KEY)

    if parsed_request:
        print("\n" + "="*50)
        print("✅✅✅ DispatchRewardRequest 解密成功！ ✅✅✅")
        print("="*50)
        
        print(f"\n  请求序列号 (seq): {parsed_request.seq}")
        
        print("\n  [请求领取的派遣ID (dispatch_id) 列表]")
        if not parsed_request.dispatch_id:
            print("    (列表为空，表示请求领取所有已完成的任务)")
        else:
            for dispatch_id in parsed_request.dispatch_id:
                print(f"    - {dispatch_id}")
        
        print("\n--- 完整解析内容 ---")
        print(parsed_request)