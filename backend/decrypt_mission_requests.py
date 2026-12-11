# decrypt_mission_clear_request.py
import base64
import logging
import sys
import os
import google.protobuf.descriptor # 导入 descriptor 以检查字段类型

# 导入加解密库
try:
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import unpad
except ImportError as e:
    logging.error(f"错误: 缺少 'pycryptodome' 库: {e}")
    logging.error("请运行: pip install pycryptodome")
    sys.exit()

# 导入 MissionClear 相关的 Protobuf 定义
try:
    # 确保 protos_pb2.py 在 Python 搜索路径中
    from protos_pb2 import (
        MissionClearRequest
    )
except ImportError as e:
    logging.error(f"错误: 无法从 protos_pb2.py 导入 MissionClearRequest: {e}")
    logging.error("请确保:")
    logging.error("  1. protos.proto 文件已更新并包含 MissionClearRequest 定义。")
    logging.error("  2. protos_pb2.py 文件已通过 protoc 重新生成。")
    logging.error(f"  3. protos_pb2.py 文件存在于当前目录或 Python 搜索路径中 (当前尝试的路径: {sys.path})。")
    script_dir = os.path.dirname(os.path.abspath(__file__))
    expected_path = os.path.join(script_dir, "protos_pb2.py")
    if not os.path.exists(expected_path):
        logging.error(f"  -> 错误: 未在预期位置找到 protos_pb2.py: {expected_path}")
    else:
        logging.error(f"  -> 提示: 在预期位置找到了 protos_pb2.py，但导入失败。可能文件已损坏或存在其他 Python 环境问题（如版本冲突）。")
    sys.exit()

# ==============================================================================
# 解密客户端请求的函数 (双重Base64解码)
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
        print(f"    - 输入的密文长度: {len(encrypted_base64_data)}")
        print(f"    - 使用的 Key (前8位): {key_string[:8]}...")
        return None

# ==============================================================================
# 步骤 1: 请在这里粘贴您需要解密的信息
# ==============================================================================

# 粘贴您在抓取请求时，与之对应的动态 UserKey
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# --- MissionClear (领取已完成任务奖励) ---
# 使用你之前提供的加密数据
ENCRYPTED_MISSION_CLEAR_REQUEST = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# ==============================================================================
# 步骤 2: 主程序入口
# ==============================================================================
if __name__ == "__main__":
    # 配置日志记录器
    logging.basicConfig(level=logging.INFO, format='%(levelname)s:%(name)s:%(message)s')

    if "请在这里粘贴" in DYNAMIC_USER_KEY:
        print("[!] 错误: 请先将您的 `DYNAMIC_USER_KEY` 粘贴到脚本中！")
        sys.exit()

    # --- 测试 MissionClear 请求 ---
    print("\n" + "="*20 + " [测试 MissionClear 请求] " + "="*20)
    if "请在这里粘贴" not in ENCRYPTED_MISSION_CLEAR_REQUEST:
        print("\n--- 正在解密 MissionClear 请求 ---")
        request_bytes = decrypt_client_request(ENCRYPTED_MISSION_CLEAR_REQUEST, DYNAMIC_USER_KEY)
        if request_bytes:
            try:
                parsed_request = MissionClearRequest()
                parsed_request.ParseFromString(request_bytes)
                print("✅ MissionClearRequest 解析成功:")

                # --- 修正后的打印逻辑 (兼容新版 protobuf) ---
                output_str = ""
                for field_descriptor in parsed_request.DESCRIPTOR.fields:
                    field_name = field_descriptor.name
                    field_value = getattr(parsed_request, field_name)

                    # 检查字段是否为标量类型 (非 message, 非 repeated)
                    is_scalar = not (field_descriptor.type == google.protobuf.descriptor.FieldDescriptor.TYPE_MESSAGE or
                                     field_descriptor.label == google.protobuf.descriptor.FieldDescriptor.LABEL_REPEATED)

                    # 判断是否应该打印该字段
                    should_print = False
                    if is_scalar:
                        # 对于 bool 类型，True 值应该打印
                        if field_descriptor.type == google.protobuf.descriptor.FieldDescriptor.TYPE_BOOL:
                            if field_value: # 只打印 True
                                should_print = True
                        # 对于其他标量类型，如果值不是默认值，则打印
                        elif field_value != field_descriptor.default_value:
                             should_print = True
                    # 可以根据需要添加对 message 和 repeated 类型的处理逻辑
                    # elif field_descriptor.type == google.protobuf.descriptor.FieldDescriptor.TYPE_MESSAGE:
                    #    # 对 message 类型，可能需要检查 HasField (如果 proto 定义是 optional) 或递归打印
                    #    pass
                    # elif field_descriptor.label == google.protobuf.descriptor.FieldDescriptor.LABEL_REPEATED:
                    #    if field_value: # 如果列表不为空
                    #        should_print = True
                    #        field_value = list(field_value) # 转换为列表方便查看

                    if should_print:
                        output_str += f"  {field_name}: {field_value}\n"
                # --- 打印逻辑修正结束 ---

                if not output_str:
                    print("  (所有字段均为默认值或未设置)")
                else:
                    print(output_str.strip()) # strip() 移除末尾可能多余的换行符


                # 额外检查，看是否符合 blackboxprotobuf 的结果 (只有 seq 和 is_all=True)
                # 这个检查逻辑本身没问题
                if parsed_request.is_all and \
                   parsed_request.group_type == 0 and \
                   parsed_request.group_id == 0 and \
                   parsed_request.id == 0 and \
                   parsed_request.event_id == 0:
                   print("\n  -> 结构符合预期 (仅包含 seq 和 is_all=True)")
                else:
                   print("\n  -> 警告: 结构与 blackboxprotobuf 解析结果不完全一致，请仔细检查 protos.proto 定义。")
                   print(f"     is_all: {parsed_request.is_all}")
                   print(f"     group_type: {parsed_request.group_type}")
                   print(f"     group_id: {parsed_request.group_id}")
                   print(f"     id: {parsed_request.id}")
                   print(f"     event_id: {parsed_request.event_id}")


            except Exception as e:
                # 捕获更具体的解析错误可能更有帮助
                import google.protobuf.message
                if isinstance(e, google.protobuf.message.DecodeError):
                     print(f"[!] MissionClearRequest Protobuf 解析失败: {e}")
                else:
                    print(f"[!] 处理 MissionClearRequest 时发生意外错误: {e}")
                print(f"    原始二进制 (Hex): {request_bytes.hex()}")
    else:
        print("\n--- 未提供 MissionClear 请求密文 ---")

    print("\n--- 测试脚本执行完毕 ---")