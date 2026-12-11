import inspect
import google.protobuf.message
from google.protobuf.internal.decoder import _DecodeVarint32

# 动态导入 protos_pb2.py 中所有定义的消息类型
try:
    import protos_pb2
    # 使用 inspect 模块自动查找所有在 protos_pb2.py 中定义的消息类
    PROTO_MESSAGE_CLASSES = {
        name: cls for name, cls in inspect.getmembers(protos_pb2, inspect.isclass)
        if issubclass(cls, google.protobuf.message.Message)
    }
except ImportError:
    print("错误: 无法导入 protos_pb2.py。")
    print("请确保此脚本与 protos_pb2.py 在同一个文件夹中。")
    exit()

# 定义要读取的文件路径
MASTER_FILE_PATH = "asslist/TextAsset/Master.bytes"

def explore_master_bytes_advanced():
    """
    高级解析函数：
    尝试将 Master.bytes 文件作为一系列 length-delimited 的 Protobuf 消息来解析。
    并对每个数据块尝试所有已知的消息类型。
    """
    print(f"--- [高级模式] 正在尝试解析文件: {MASTER_FILE_PATH} ---")
    print(f"--- 将会尝试用 {len(PROTO_MESSAGE_CLASSES)} 种已知消息类型进行匹配 ---")

    try:
        with open(MASTER_FILE_PATH, 'rb') as f:
            buffer = f.read()
            print(f"[1] 成功读取文件，总大小: {len(buffer)} 字节。\n")
    except FileNotFoundError:
        print(f"[!] 错误: 找不到文件 '{MASTER_FILE_PATH}'。请检查路径。")
        return

    position = 0
    message_count = 0
    
    # 循环，直到缓冲区末尾
    while position < len(buffer):
        try:
            # Protobuf 通常使用 Varint 来编码消息的长度
            # 我们先解码出下一个消息的长度
            msg_len, next_pos = _DecodeVarint32(buffer, position)
            
            # 确定消息数据的范围
            msg_end = next_pos + msg_len
            if msg_end > len(buffer):
                print(f"警告: 在位置 {position} 发现一个不完整的消息，已停止解析。")
                break
                
            # 提取出当前消息的二进制数据
            message_data = buffer[next_pos:msg_end]
            message_count += 1
            
            print(f"--- 发现第 {message_count} 个数据块 (位置: {position}, 长度: {msg_len} 字节) ---")

            # --- 核心：尝试用所有已知类型去匹配 ---
            found_match = False
            for name, msg_class in PROTO_MESSAGE_CLASSES.items():
                try:
                    # 创建一个消息实例并尝试解析
                    instance = msg_class()
                    instance.ParseFromString(message_data)
                    
                    # 如果能成功解析且不是空的（有些消息体为空也能解析成功）
                    if instance.ByteSize() > 0:
                        print(f"  -> 🎉 匹配成功! 类型可能是: {name}")
                        # 打印部分内容以供预览
                        # print(str(instance)[:200] + "...") # 打印前200个字符
                        found_match = True
                        # 找到一个匹配后就可以停止尝试其他类型了
                        break 
                except Exception:
                    # 解析失败，继续尝试下一个类型
                    continue
            
            if not found_match:
                print("  -> 未能匹配任何已知的消息类型。")

            # 移动到下一个消息的起始位置
            position = msg_end

        except IndexError:
            print("解析到达文件末尾或发生错误。")
            break
            
    if message_count == 0:
        print("\n[!] 最终结论: 未能从文件中解析出任何符合 length-delimited 格式的数据块。")
        print("  -> 这意味着文件的格式可能更特殊，例如：")
        print("     1. 它可能不是 Protobuf 格式，或者经过了额外的加密/压缩。")
        print("     2. 它可能是一个自定义的二进制格式，需要更深入的逆向分析。")
    else:
        print(f"\n--- 解析完成，共发现 {message_count} 个数据块 ---")


# --- 脚本主入口 ---
if __name__ == "__main__":
    if not PROTO_MESSAGE_CLASSES:
        print("[!] 错误: 未能在 protos_pb2.py 中找到任何 Protobuf 消息定义。")
    else:
        explore_master_bytes_advanced()