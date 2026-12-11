# decrypt_hunt_requests.py
import argparse
import base64
import logging
import sys

# 导入加解密库和 login_module 中的解密函数
try:
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import unpad
    # 假设你的 login_module.py 与此脚本在同一目录或 PYTHONPATH 中
    # decrypt_data 用于解密服务器响应 (Base64 -> AES -> Base64 -> ProtoBytes)
    # 我们还需要一个解密客户端请求的函数 (Base64 -> AES -> Base64 -> ProtoBytes)
    # 这里我们直接从 login_module.py 导入，或者你可以复制粘贴过来
    from login_module import decrypt_data as decrypt_server_response
    # 注意：客户端请求的解密流程通常是双重Base64解码
    # 我们需要一个相应的函数，这里暂时借用 decrypt_dispatch_request.py 里的逻辑
    # 或者你需要确保 login_module.py 中有一个通用的请求解密函数
except ImportError as e:
    logging.error(f"错误: 缺少必要的库或无法导入 login_module.py: {e}")
    logging.error("请确保已安装 'pycryptodome' 并且 login_module.py 可访问。")
    sys.exit()

# 导入新添加的 Protobuf 定义
try:
    from protos_pb2 import (
        HuntingGroundInfoRequest, HuntingGroundInfoResponse,
        HuntDispatchRequest, HuntDispatchResponse
        # 可能需要导入 HuntingGroundDBInfo，如果它不是空的
    )
except ImportError:
    logging.error("错误: 无法从 protos_pb2.py 导入狩猎派遣相关的消息。")
    logging.error("请确保 protos.proto 文件已更新，并且 protos_pb2.py 已重新生成。")
    sys.exit()

# ==============================================================================
# 解密客户端请求的函数 (通常是双重Base64解码)
# (这个逻辑仿照 decrypt_dispatch_request.py)
# ==============================================================================
IV = b'\x00' * 16

def decrypt_client_request(encrypted_base64_data, key_string):
    """
    解密客户端API请求的函数，采用双重解码流程。
    流程: Base64 Decode -> AES Decrypt -> Base64 Decode -> Protobuf Bytes
    """
    try:
        key = key_string.encode('utf-8')
        cipher = AES.new(key, AES.MODE_CBC, IV)
        encrypted_bytes = base64.b64decode(encrypted_base64_data)
        decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
        unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
        proto_base64_string = unpadded_bytes.decode('utf-8')
        proto_bytes = base64.b64decode(proto_base64_string)
        print("[+] 客户端请求解密流程成功。")
        return proto_bytes
    except Exception as e:
        print(f"\n[!] 客户端请求解密过程中发生错误: {e}")
        return None

# ==============================================================================
# 步骤 1: 请在这里粘贴您需要解密的信息
# ==============================================================================

# 粘贴您在抓取这些请求/响应时，与之对应的动态 UserKey
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# --- HuntingGroundInfo (获取狩猎场信息) ---
#ENCRYPTED_HUNTING_GROUND_INFO_REQUEST = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交
#ENCRYPTED_HUNTING_GROUND_INFO_RESPONSE = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# --- HuntDispatch (执行扫荡) ---
ENCRYPTED_HUNT_DISPATCH_REQUEST = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交
#ENCRYPTED_HUNT_DISPATCH_RESPONSE = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# ==============================================================================
# 步骤 2: 主程序入口
# ==============================================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="解密狩猎相关请求/响应（支持只提供 HuntDispatch 请求密文）。")
    parser.add_argument('-k', '--key', help='动态 UserKey（如果未提供，将使用文件中 DYNAMIC_USER_KEY）')
    parser.add_argument('-d', '--data', help='要解密的密文（Base64）。如果提供，将针对 HuntDispatch 请求进行解析）')
    args = parser.parse_args()

    user_key = args.key.strip() if args.key else DYNAMIC_USER_KEY
    if not user_key or '请在这里粘贴' in user_key:
        # 如果文件中没有有效 key，则提示输入
        user_key = input('请输入动态 UserKey (UserKey): ').strip()
        if not user_key:
            print('[!] 未提供 UserKey，程序退出。')
            sys.exit()

    # 如果用户通过命令行提供了数据，优先使用它；否则使用文件中 ENCRYPTED_HUNT_DISPATCH_REQUEST
    provided_data = args.data.strip() if args.data else None
    encrypted_dispatch = provided_data or ENCRYPTED_HUNT_DISPATCH_REQUEST

    if not encrypted_dispatch:
        print('\n--- 未提供任何 HuntDispatch 请求密文，退出 ---')
        sys.exit()

    print('\n' + '='*20 + ' [解析 HuntDispatch 请求] ' + '='*20)
    print('\n--- 正在解密 HuntDispatch 请求 ---')
    request_bytes = decrypt_client_request(encrypted_dispatch, user_key)
    if request_bytes:
        try:
            parsed_request = HuntDispatchRequest()
            parsed_request.ParseFromString(request_bytes)
            print('✅ HuntDispatchRequest 解析成功:')
            print(parsed_request)
        except Exception as e:
            print(f"[!] HuntDispatchRequest 解析失败: {e}")
            try:
                print(f"    原始二进制 (Hex): {request_bytes.hex()}")
            except Exception:
                pass
    else:
        print('\n--- 解密失败或返回空数据 ---')

    print('\n--- 脚本执行完毕 ---')