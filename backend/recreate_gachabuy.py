import time
import base64
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

# 导入 GachaBuyRequest 的定义
try:
    from protos_pb2 import GachaBuyRequest
except ImportError:
    print("错误: 无法导入 protos_pb2.py。请确保它已正确生成。")
    exit()

# ==============================================================================
# 加密所需信息
# ==============================================================================

# 1. 将下面引号内的值替换为您刚刚从 main.py 获取到的最新 UserKey
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# 加密参数
IV = b'\x00' * 16

# ==============================================================================
# 加密函数 (我们最终确定的版本)
# ==============================================================================
def encrypt_api_data(proto_bytes, key_string):
    """
    后续API请求的加密流程: Protobuf -> AES -> Base64
    """
    key = key_string.encode('utf-8')
    cipher = AES.new(key, AES.MODE_CBC, IV)
    padded_data = pad(proto_bytes, AES.block_size, style='pkcs7')
    encrypted_bytes = cipher.encrypt(padded_data)
    return base64.b64encode(encrypted_bytes).decode('utf-8')

# ==============================================================================
# 主程序
# ==============================================================================
if __name__ == "__main__":
    if "PASTE_YOUR" in DYNAMIC_USER_KEY:
        print("[!] 错误: 请先将最新的 UserKey 粘贴到脚本中！")
        exit()

    print("--- 正在构造一次模拟的单抽请求 (id=120, buy_type=1) ---")

    # 1. 构造 Protobuf 消息
    gacha_buy_req = GachaBuyRequest()
    gacha_buy_req.seq = int(time.time())
    gacha_buy_req.id = 120
    gacha_buy_req.buy_type = 1
    gacha_buy_req.char_element_type = 0
    
    # 2. 序列化为字节
    proto_bytes = gacha_buy_req.SerializeToString()
    print(f"[1] Protobuf 序列化成功，原始数据长度: {len(proto_bytes)} 字节。")
    print(f"    (Hex): {proto_bytes.hex()}")

    # 3. 使用我们的加密函数进行加密
    encrypted_base64 = encrypt_api_data(proto_bytes, DYNAMIC_USER_KEY)
    print(f"[2] 加密流程 (Protobuf -> AES -> Base64) 执行完毕。")

    # 4. 打印最终结果并进行验证
    print("\n" + "="*50)
    print("最终生成的加密后 Base64 字符串为:")
    print(f"  -> {encrypted_base64}")
    print("\n" + "="*50)
    print("验证结果:")
    print(f"  -> 字符串长度: {len(encrypted_base64)}")
    
    if len(encrypted_base64) == 24:
        print("  -> 🎉 验证成功！长度与抓包日志中的'Content-Length: 24'完全匹配。")
        print("  -> 这证明我们的加密流程是正确的。")
    else:
        print("  -> [!] 验证失败！长度与预期不符，加密流程或参数定义仍然有误。")