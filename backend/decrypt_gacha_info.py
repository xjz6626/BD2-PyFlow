import base64
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
import time
from datetime import datetime

try:
    from protos_pb2 import GachaInfoResponse
except ImportError:
    print("错误: 无法导入 protos_pb2.py。请确保它与此脚本在同一个文件夹中。")
    exit()

# ==============================================================================
# 1. 请在这里填入您的信息
# ==============================================================================

# 粘贴您在抓取 GachaInfo 响应时所使用的动态 UserKey
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# 粘贴您抓包获取到的 GachaInfo 响应体中的加密 data 字段内容
ENCRYPTED_GACHA_INFO_DATA = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# ==============================================================================
# 2. 解密参数 (与 login_module.py 保持一致)
# ==============================================================================
IV = b'\x00' * 16

# ==============================================================================
# 3. 核心解密与解析函数 (完全学习自 login_module.py)
# ==============================================================================
def decrypt_and_parse_gacha_info(encrypted_data, user_key_string):
    """
    完全遵照 main.py/login_module.py 的解密流程:
    (JSON中的data) -> Base64 Decode -> AES Decrypt -> Base64 Decode -> Protobuf Parse
    """
    if "在这里粘贴" in encrypted_data or "在这里粘贴" in user_key_string:
        print("[!] 错误: 请先将您的 `DYNAMIC_USER_KEY` 和 `ENCRYPTED_GACHA_INFO_DATA` 粘贴到脚本中！")
        return

    print("--- 开始解密 GachaInfo 响应 (使用双重解码流程) ---")
    
    try:
        # [步骤 1: 准备密钥和解密器]
        key_bytes = user_key_string.encode('utf-8')
        cipher = AES.new(key_bytes, AES.MODE_CBC, IV)
        
        # [步骤 2: 第一次 Base64 解码] (解码服务器返回的原始密文)
        encrypted_bytes = base64.b64decode(encrypted_data)
        print("[1] 第一次 Base64 解码成功。")

        # [步骤 3: AES 解密]
        decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
        unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
        print("[2] AES 解密并移除填充成功。")

        # [步骤 4: 第二次 Base64 解码] (将AES解密后的内容再次当作Base64解码)
        # 这一步是成功的关键！
        proto_base64_string = unpadded_bytes.decode('utf-8')
        proto_bytes = base64.b64decode(proto_base64_string)
        print(f"[3] 第二次 Base64 解码成功，得到最终 Protobuf 数据，长度: {len(proto_bytes)} 字节。")
        
        # [步骤 5: Protobuf 解析]
        gacha_info_response = GachaInfoResponse()
        gacha_info_response.ParseFromString(proto_bytes)
        print("[4] Protobuf 解析成功！")

        # [步骤 6: 打印结果]
        print("\n" + "="*50)
        print("🎉🎉🎉 恭喜！GachaInfoResponse 解密完全成功！ 🎉🎉🎉")
        print("="*50)
        print("\n解密后的内容如下：\n" + "-"*30)
        print(gacha_info_response)

        # ----- 额外：根据 schedule_info 计算当前应输出的项 -----
        try:
            now_ms = int(time.time() * 1000)

            # 尝试读取 schedule_info 字段（大多数 proto 使用 repeated schedule_info {})
            schedules = []
            if hasattr(gacha_info_response, 'schedule_info'):
                schedules = list(gacha_info_response.schedule_info)
            elif hasattr(gacha_info_response, 'schedules'):
                schedules = list(gacha_info_response.schedules)

            if not schedules:
                print('\n[!] 未发现任何 schedule_info 字段，无法计算当前活动时间段。')
            else:
                active = []
                for s in schedules:
                    # 兼容不同 proto 命名与类型
                    start = getattr(s, 'start_date', None) or getattr(s, 'start', None)
                    end = getattr(s, 'end_date', None) or getattr(s, 'end', None)

                    try:
                        start = int(start)
                        end = int(end)
                    except Exception:
                        # 忽略无法解析的条目
                        continue

                    if start <= now_ms <= end:
                        active.append((s, start, end))

                # 打印结果
                print('\n' + '='*40)
                print('🔎 当前时间活动 (根据 schedule_info):')
                print(f'  当前时间 (ms): {now_ms} -> {datetime.fromtimestamp(now_ms/1000)}')

                if not active:
                    print('  (当前没有匹配的活动)')
                else:
                    for s, start, end in active:
                        sid = getattr(s, 'id', getattr(s, 'schedule_id', '(unknown)'))
                        print(f"  - id: {sid}")
                        print(f"    start: {start} ({datetime.fromtimestamp(start/1000)})")
                        print(f"    end:   {end} ({datetime.fromtimestamp(end/1000)})")
                print('='*40)
        except Exception as e:
            print(f"[!] 在处理 schedule_info 时发生错误: {e}")

    except Exception as e:
        print(f"\n[!] 解密或解析过程中发生错误: {e}")
        print("  -> 请仔细检查 UserKey 和加密 data 是否完全正确且对应。")

# ==============================================================================
# 4. 主程序入口
# ==============================================================================
if __name__ == "__main__":
    decrypt_and_parse_gacha_info(ENCRYPTED_GACHA_INFO_DATA, DYNAMIC_USER_KEY)