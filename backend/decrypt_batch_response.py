# decrypt_batch_response.py
import base64
import logging
import json

# Import all known Protobuf response types
try:
    from protos_pb2 import (
        DeckInfoResponse,
        FieldObjectInfoResponse,
        FieldTrapInfoResponse,
        PackInGameInfoResponse
    )
except ImportError as e:
    logging.error(f"Import protos_pb2.py error: {e}")
    logging.error("Please ensure your protos.proto file includes all necessary response types and that protos_pb2.py has been regenerated.")
    exit()

# Import the core decryption function from your project
from login_module import decrypt_data

# ==============================================================================
# 步驟 1: 請在這裡粘貼您需要解密的信息
# ==============================================================================
# Paste the dynamic UserKey corresponding to the request
DYNAMIC_USER_KEY = ""  # 已脱敏：仅在本机填入你自己的抓包值，切勿提交

# Paste the entire JSON response body from the BatchRequest response
# It should start with '[' and end with ']'
BATCH_RESPONSE_JSON_STRING = ""  # 已脱敏：仅在本机粘贴你自己的抓包响应，切勿提交

# ==============================================================================
# 步驟 2: 核心解密與解析邏輯
# ==============================================================================

# Map API paths to their corresponding Protobuf response classes
RESPONSE_CLASS_MAP = {
    "/DeckInfo": DeckInfoResponse,
    "/FieldObjectInfo": FieldObjectInfoResponse,
    "/FieldTrapInfo": FieldTrapInfoResponse,
    "/PackInGameInfo": PackInGameInfoResponse,
}


def decrypt_batch_response(json_string, user_key):
    """
    Parses the JSON response of a BatchRequest and decrypts each individual sub-response.
    """
    print("--- Starting to decrypt BatchRequest response ---")

    # 1. Parse the top-level JSON string
    try:
        response_list = json.loads(json_string)
        print(f"[+] Top-level JSON parsed successfully, found {len(response_list)} bundled responses.")
    except json.JSONDecodeError as e:
        print(f"\n[!] Failed to parse JSON string: {e}")
        print("  -> Please ensure you copied the entire JSON response, starting with '[' and ending with ']'.")
        return

    print("\n" + "="*50)
    print("📦📦📦 BatchRequest Individual Response Details 📦📦📦")
    print("="*50)

    # 2. Iterate through each response object in the list
    for i, res_item in enumerate(response_list):
        path = res_item.get("path")
        response_data = res_item.get("responseData", {})
        encrypted_data = response_data.get("data")
        error_type = response_data.get("errorType")

        print(f"\n--- Response #{i+1} ---")
        print(f"  - API Path (path): {path}")

        if error_type != 0:
            print(f"  -> [Error] Server returned errorType: {error_type}. Message: {response_data.get('errorMessage')}")
            continue
        
        if not encrypted_data:
            print("  -> [Info] No 'data' field to decrypt for this response.")
            continue
            
        ResponseClass = RESPONSE_CLASS_MAP.get(path)
        if not ResponseClass:
            print(f"  -> [Warning] No response class found in RESPONSE_CLASS_MAP for path '{path}'. Skipping.")
            continue

        try:
            # 3. Decrypt the 'data' field using the standard double-decode function
            decrypted_bytes = decrypt_data(encrypted_data, user_key)
            
            # 4. Parse the decrypted bytes into the corresponding Protobuf message
            parsed_response = ResponseClass()
            parsed_response.ParseFromString(decrypted_bytes)
            
            print("  - [Success] Protobuf parsed successfully! Content:")
            indented_proto_str = "\n".join(["    " + line for line in str(parsed_response).strip().split("\n")])
            print(indented_proto_str)
            
        except Exception as e:
            print(f"  -> [FAIL] Failed to decrypt or parse data for '{path}': {e}")


# ==============================================================================
# 步驟 3: 主程序入口
# ==============================================================================
if __name__ == "__main__":
    if "请在这里粘贴" in DYNAMIC_USER_KEY or "请在这里粘贴" in BATCH_RESPONSE_JSON_STRING:
        print("[!] Error: Please paste your `DYNAMIC_USER_KEY` and `BATCH_RESPONSE_JSON_STRING` into the script first!")
        exit()

    decrypt_batch_response(BATCH_RESPONSE_JSON_STRING, DYNAMIC_USER_KEY)