import base64
import json
import os
import sys
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
import blackboxprotobuf  # pip install blackboxprotobuf

# ==============================================================================
# ⚙️ 配置区域
# ==============================================================================

# 在此处填入你登录成功后获得的 UserKey (32位字符串)
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# 输入和输出文件名
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INPUT_FILE = os.path.join(BASE_DIR, "input.txt")
OUTPUT_FILE = os.path.join(BASE_DIR, "output.json")

# 默认 IV
DEFAULT_IV = b'\x00' * 16

# ==============================================================================

def json_bytes_converter(o):
    """辅助函数：处理 bytes 类型，转为 UTF-8 或 Base64"""
    if isinstance(o, bytes):
        try:
            return o.decode('utf-8')
        except:
            return f"base64:{base64.b64encode(o).decode('utf-8')}"
    raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")

def decrypt_double_layer(encrypted_b64_string, key_string, iv_bytes):
    try:
        key_bytes = key_string.encode('utf-8')
        
        # 1. Base64 Decode
        try:
            encrypted_bytes = base64.b64decode(encrypted_b64_string)
        except Exception:
            return None, "Base64 解码失败"

        # 2. AES Decrypt
        try:
            cipher = AES.new(key_bytes, AES.MODE_CBC, iv_bytes)
            decrypted_padded = cipher.decrypt(encrypted_bytes)
        except Exception as e:
            return None, f"AES 解密失败: {e}"

        # 3. Unpad
        decrypted_data = b""
        try:
            decrypted_data = unpad(decrypted_padded, AES.block_size)
        except ValueError:
            decrypted_data = decrypted_padded.rstrip(b'\x00')

        if not decrypted_data:
            return None, "数据为空"

        # 4. Inner Base64 Decode
        try:
            proto_bytes = base64.b64decode(decrypted_data)
            return proto_bytes, None
        except Exception:
            return decrypted_data, None

    except Exception as e:
        return None, f"未知错误: {e}"

def main():
    print("="*50)
    print(f" 📂 文件解密模式")
    print(f" 读取: {INPUT_FILE}")
    print(f" 写入: {OUTPUT_FILE}")
    print("="*50)

    # 1. 读取 input.txt
    if not os.path.exists(INPUT_FILE):
        # 如果文件不存在，自动创建一个空的
        with open(INPUT_FILE, "w", encoding="utf-8") as f:
            pass
        print(f"❌ 未找到 {INPUT_FILE}！已自动创建该文件。")
        print("👉 请把加密字符串粘贴到 input.txt 中并保存，然后重新运行脚本。")
        return

    try:
        with open(INPUT_FILE, "r", encoding="utf-8") as f:
            raw_content = f.read().strip()
    except Exception as e:
        print(f"❌ 读取文件失败: {e}")
        return

    if not raw_content:
        print(f"⚠️ {INPUT_FILE} 是空的！请填入加密数据。")
        return

    # 清理数据 (去掉多余的引号、换行符)
    encrypted_data = raw_content.strip('"').strip("'").replace("\n", "").replace("\r", "")

    print(f"[*] 正在解密 ({len(encrypted_data)} 字符)...")

    # 2. 解密
    proto_bytes, error_msg = decrypt_double_layer(encrypted_data, DYNAMIC_USER_KEY, DEFAULT_IV)

    if error_msg:
        print(f"❌ 解密失败: {error_msg}")
        return

    # 3. 解析并写入 output.json
    print("[*] 解密成功，正在解析 Protobuf...")
    try:
        message, typedef = blackboxprotobuf.decode_message(proto_bytes)
        
        json_output = json.dumps(message, indent=4, ensure_ascii=False, default=json_bytes_converter)
        
        with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
            f.write(json_output)
            
        print(f"\n✅ 成功！结果已保存到: {os.path.abspath(OUTPUT_FILE)}")
        
    except Exception as e:
        print(f"⚠️ Protobuf 解析失败: {e}")
        # 即使解析失败，把原始二进制存下来也不错，方便手动分析
        with open("output_raw.bin", "wb") as f:
            f.write(proto_bytes)
        print("   (已将解密后的原始二进制保存为 output_raw.bin)")

if __name__ == "__main__":
    main()