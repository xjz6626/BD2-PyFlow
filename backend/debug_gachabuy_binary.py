import base64
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
# --- 核心修正: 导入正确的解码函数 ---
from google.protobuf.internal.decoder import _DecodeVarint32

# 确保 protos_pb2.py 存在
try:
    from protos_pb2 import GachaBuyResponse
except ImportError:
    print("错误: 无法导入 protos_pb2.py。")
    exit()

# ==============================================================================
# 1. 您确认无误的数据
# ==============================================================================
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交
ENCRYPTED_GACHABUY_RESPONSE_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# ==============================================================================
# 2. 解密函数 (与之前一致)
# ==============================================================================
IV = b'\x00' * 16

def get_decrypted_protobuf_bytes(encrypted_base64_data, key_string):
    """只执行解密，返回最原始的 protobuf 二进制数据"""
    try:
        key = key_string.encode('utf-8')
        cipher = AES.new(key, AES.MODE_CBC, IV)
        encrypted_bytes = base64.b64decode(encrypted_base64_data)
        decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
        unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
        proto_base64_string = unpadded_bytes.decode('utf-8')
        proto_bytes = base64.b64decode(proto_base64_string)
        return proto_bytes
    except Exception as e:
        print(f"[!] 解密过程中发生错误: {e}")
        return None

# ==============================================================================
# 3. 侦探主程序
# ==============================================================================
if __name__ == "__main__":
    print("--- GachaBuy 响应二进制侦探工具 (修正版) ---")
    
    proto_bytes = get_decrypted_protobuf_bytes(ENCRYPTED_GACHABUY_RESPONSE_DATA, DYNAMIC_USER_KEY)
    
    if proto_bytes:
        print(f"\n[1] 成功解密得到 Protobuf 原始二进制数据 (长度: {len(proto_bytes)} 字节)")
        print(f"    十六进制表示: {proto_bytes.hex()}")

        try:
            # GachaResultDBInfo 是嵌套在 GachaBuyResponse -> RewardDBInfoBundle 里的
            # 字段编号都是 1，tag 都是 0a
            if proto_bytes.startswith(b'\x0a'):
                # --- 核心修正: 使用 _DecodeVarint32 ---
                bundle_len, bundle_pos = _DecodeVarint32(proto_bytes, 1)
                bundle_bytes = proto_bytes[bundle_pos : bundle_pos + bundle_len]
                
                if bundle_bytes.startswith(b'\x0a'):
                    result_len, result_pos = _DecodeVarint32(bundle_bytes, 1)
                    result_bytes = bundle_bytes[result_pos : result_pos + result_len]
                    
                    print("\n[2] 成功定位到代表 'GachaResultDBInfo' 的二进制数据块!")
                    print(f"    十六进制表示: {result_bytes.hex()}")

                    print("\n[3] 正在分析该数据块中包含的整数...")
                    
                    pos = 0
                    while pos < len(result_bytes):
                        try:
                            tag = result_bytes[pos]
                            field_number = tag >> 3
                            wire_type = tag & 0b111
                            
                            print(f"\n  发现 Tag: 0x{tag:02x}")
                            print(f"    -> 字段编号 (Field Number): {field_number}")
                            print(f"    -> 数据类型 (Wire Type): {wire_type} (0=Varint, ...)")

                            if wire_type == 0:
                                # --- 核心修正: 使用 _DecodeVarint32 ---
                                value, next_pos = _DecodeVarint32(result_bytes, pos + 1)
                                print(f"    -> 解码出的整数值: {value}")
                                pos = next_pos
                            else:
                                print("    -> (非整数类型，跳过)")
                                if wire_type == 2:
                                    length, next_pos = _DecodeVarint32(result_bytes, pos + 1)
                                    pos = next_pos + length
                                else: # 简化处理，跳出循环
                                    break
                        except IndexError:
                            break
                            
                    print("\n--- 分析完成 ---")

        except Exception as e:
            print(f"\n[!] 尝试解析时出错: {e}")