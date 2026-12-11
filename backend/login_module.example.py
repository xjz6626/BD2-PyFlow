# login_module.py
import requests
import json
import base64
import time
import logging
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

# 从 config 模块导入统一的配置
from config import GAME_API_URL, APP_VERSION, get_default_headers
from login_support import login_credential

try:
    from protos_pb2 import LoginUserRequest, LoginUserResponse
except ImportError:
    logging.error("无法导入 protos_pb2.py。请确保已正确生成。")
    exit()

# ==============================================================================
# 1. 配置信息
# ==============================================================================
FIXED_KEY = "gamefixedkey"
IV = b'\x00' * 16

# ⚠️ 敏感信息：请替换为你抓包获取的 Access Token
CACHED_ACCESS_TOKEN = "YOUR_ACCESS_TOKEN_HERE"

# ==============================================================================
# 2. 核心工具函数 (恢复到原始的、能正常工作的版本)
# ==============================================================================

def encrypt_data(proto_bytes, key_string):
    """
    统一的请求加密流程: Protobuf -> Base64 -> AES -> Base64
    这个流程对登录和所有后续API请求都有效。
    """
    proto_base64_string = base64.b64encode(proto_bytes).decode('utf-8')
    key = key_string.encode('utf-8')
    cipher = AES.new(key, AES.MODE_CBC, IV)
    padded_data = pad(proto_base64_string.encode('utf-8'), AES.block_size, style='pkcs7')
    encrypted_bytes = cipher.encrypt(padded_data)
    return base64.b64encode(encrypted_bytes).decode('utf-8')

def decrypt_data(encrypted_base64_data, key_string):
    """
    统一的响应解密流程: (JSON中的data) -> Base64 -> AES -> Base64 -> Protobuf Bytes
    """
    key = key_string.encode('utf-8')
    cipher = AES.new(key, AES.MODE_CBC, IV)
    encrypted_bytes = base64.b64decode(encrypted_base64_data)
    decrypted_padded_bytes = cipher.decrypt(encrypted_bytes)
    unpadded_bytes = unpad(decrypted_padded_bytes, AES.block_size, style='pkcs7')
    proto_base64_string = unpadded_bytes.decode('utf-8')
    return base64.b64decode(proto_base64_string)

# ==============================================================================
# 3. 登录函数
# ==============================================================================

def perform_game_login(access_token=None):
    """Use an explicit credential or the game's latest local SDK credential."""
    perform_game_login.last_response = None
    perform_game_login.last_owner_index = None
    access_token, source = login_credential(access_token, legacy=CACHED_ACCESS_TOKEN)
    perform_game_login.last_result = {"path": "/LoginUser", "credential_source": source}
    logging.info("Attempting to login to the game server...")
    
    login_request = LoginUserRequest()
    login_request.seq = int(time.time())
    perform_game_login.last_result["request_seq"] = login_request.seq
    login_request.access_token = access_token
    login_request.market_type = 4
    login_request.version = APP_VERSION
    login_request.user_os = "pc"
    login_request.language_type = 1
    login_request.env_info.is_live = True
    login_request.env_info.use_sdk = True
    
    # 使用统一的加密函数，但传入固定的 KEY
    encrypted_payload_data = encrypt_data(login_request.SerializeToString(), FIXED_KEY)
    raw_data = encrypted_payload_data.encode('utf-8')
    
    headers = get_default_headers()
    
    try:
        response = requests.put(f"{GAME_API_URL}/LoginUser", data=raw_data, headers=headers, timeout=(10, 25))
        perform_game_login.last_result["http_status"] = response.status_code
        response.raise_for_status()
        
        session_cookie = response.headers.get('Set-Cookie')
        if session_cookie:
            logging.info("Successfully obtained session Cookie (redacted).")

        response_json = response.json()
        perform_game_login.last_result["error_type"] = response_json.get("errorType")
        
        if response_json.get("errorType") == 0:
            logging.info("Login response successful! Decrypting data...")
            # 解密时使用统一解密函数和固定 KEY
            decrypted_proto_bytes = decrypt_data(response_json["data"], FIXED_KEY)
            
            login_response = LoginUserResponse()
            login_response.ParseFromString(decrypted_proto_bytes)
            
            perform_game_login.last_response = login_response
            dynamic_user_key = login_response.user_info.user_key
            if dynamic_user_key:
                logging.info("Successfully obtained dynamic UserKey (redacted).")
                perform_game_login.last_owner_index = login_response.user_info.owner_index
                return dynamic_user_key, session_cookie
            else:
                logging.warning("Login successful, but dynamic UserKey not found.")
                return None, session_cookie
        else:
            logging.error("Game server login failed: business code %s", response_json.get("errorType"))
            return None, None
    except Exception as e:
        perform_game_login.last_result["failure_type"] = type(e).__name__
        perform_game_login.last_result["transport_error"] = isinstance(e, requests.RequestException)
        logging.error("Game login failed (%s); credentials and raw response omitted.", type(e).__name__)
        return None, None
