# api_client.py
import requests
import time
import logging
import json
import base64
import protos_pb2
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

# 从 config 导入所有需要的配置
from config import (
    GAME_API_URL, LOKI_API_URL, LOKI_STREAM_CONFIG,
    USER_AGENT, UNITY_VERSION, get_default_headers
)
try:
    from login_module import encrypt_data, decrypt_data, FIXED_KEY
except ModuleNotFoundError as exc:
    if exc.name != 'login_module': raise
    from login_transport import encrypt_data, decrypt_data, FIXED_KEY
from request_sequence import next_sequence, DEFAULT_STORE

READ_ENDPOINTS = {"/DeckInfo", "/GachaInfo", "/GachaLog", "/MailInfo", "/EventMissionInfo",
                  "/PackPreviewInfo", "/MonsterInfo", "/TodayQuestInfo", "/WaypointInfo",
                  "/FieldDeckInfo", "/FieldObjectInfo", "/FieldTrapInfo", "/PackInGameInfo",
                  "/ItemInfo", "/CharInfo", "/CostumeInfo", "/EquipInfo", "/DispatchInfo",
                  "/HuntDispatchInfo", "/MissionInfo", "/CafeteriaInfo"}
PUBLIC_ENDPOINTS = {"/MaintenanceInfo", "/ServerInfo", "/ServerNowTime", "/NoticeInfo"}
FIXED_LOGIN_ENDPOINTS = {"/LoginUser", "/JoinUser"}
PUBLIC_CONFIG_BASE = 'https://mt.bd2.pmang.cloud'
PUBLIC_CONFIG_ENDPOINTS = {'/MaintenanceInfo','/ServerInfo'}
MAX_READ_ATTEMPTS = 3


def _attempt_limit(read_only, retries):
    """The caller cannot opt a mutation/login or an unknown route into retries."""
    if not read_only:
        return 1
    if retries is None:
        return MAX_READ_ATTEMPTS
    if type(retries) is not int or retries < 1:
        raise ValueError('retries must be a positive integer attempt limit')
    return min(retries, MAX_READ_ATTEMPTS)


def _transient_transport_error(error):
    # Certificate/proxy configuration errors need intervention, not replay.
    # HTTP, business and decoding failures are deliberately excluded.
    return (isinstance(error, requests.exceptions.Timeout) or
            isinstance(error, requests.exceptions.ConnectionError) and
            not isinstance(error, (requests.exceptions.SSLError, requests.exceptions.ProxyError)))

# 导入所有已知的响应类型以供映射
try:
    from protos_pb2 import (
        DeckInfoResponse,
        FieldObjectInfoResponse,
        FieldTrapInfoResponse,
        PackInGameInfoResponse
    )
except ImportError:
    # 允许在没有最新 proto 的情况下运行
    DeckInfoResponse = FieldObjectInfoResponse = FieldTrapInfoResponse = PackInGameInfoResponse = None

class APIClient:
    def __init__(self, user_key, session_cookie, owner_index=None, sequence_store=DEFAULT_STORE, allow_anonymous=False,
                 http_transport=None):
        self.user_key = user_key or ''
        self.session_cookie = session_cookie or ''
        # 增加一个 owner_index 属性，用于Loki日志
        self.owner_index = str(owner_index) if owner_index is not None else ""
        self._sequence = int(time.time())
        self._sequence_store = sequence_store
        self.last_notify = None
        self.last_batch_notifications = {}
        # Optional persistent connection transport; existing callers/tests keep
        # using requests.put. Transport adapters must not retry mutations.
        self.http_transport = http_transport if http_transport is not None else requests
        if not allow_anonymous and not (user_key and session_cookie):
            raise ValueError("APIClient 必须使用有效的 user_key 和 session_cookie进行初始化。")

    def _next_sequence(self):
        self._sequence = next_sequence(self.user_key, self.session_cookie, self._sequence, self._sequence_store)
        return self._sequence

    def send_request(self, endpoint, request_proto, response_proto_class, retries=None, delay=5):
        """Bounded transport retries apply only to audited, read-only routes."""
        logging.info(f"Preparing standard request to endpoint: {endpoint}...")
        if endpoint not in PUBLIC_ENDPOINTS | FIXED_LOGIN_ENDPOINTS and not (self.user_key and self.session_cookie):
            raise ValueError('An authenticated session is required for ' + endpoint)
        attempts = _attempt_limit(endpoint in READ_ENDPOINTS, retries)
        wire_key = FIXED_KEY if endpoint in FIXED_LOGIN_ENDPOINTS else self.user_key
        # Base64 wire format is distinct from cookie authentication. In
        # particular ServerNowTime still needs the current account cookie.
        headers = get_default_headers(None if endpoint in FIXED_LOGIN_ENDPOINTS | PUBLIC_CONFIG_ENDPOINTS else self.session_cookie)
        base_url = PUBLIC_CONFIG_BASE if endpoint in PUBLIC_CONFIG_ENDPOINTS else GAME_API_URL
        url = f"{base_url}{endpoint}"

        for attempt in range(attempts):
            # A timed-out read may already have reached the server. Allocate a
            # fresh seq for each real send and persist that exact wire payload.
            # Never leave an earlier attempt's error/status/notify on success.
            self.last_result = {"path": endpoint, "attempt_count": attempt + 1}
            self.last_notify = None
            if 'seq' in request_proto.DESCRIPTOR.fields_by_name:
                request_proto.seq = self._next_sequence()
                self.last_result['request_seq'] = request_proto.seq
            request_proto_bytes = request_proto.SerializeToString()
            encrypted_payload = (base64.b64encode(request_proto_bytes).decode('ascii') if endpoint in PUBLIC_ENDPOINTS
                                 else encrypt_data(request_proto_bytes, wire_key))
            raw_data = encrypted_payload.encode('utf-8')
            prepared = getattr(self, 'on_prepared', None)
            if prepared:
                prepared(endpoint, request_proto, raw_data)
            retry = False
            try:
                # Only failures from the actual transport call may be retried;
                # a failing evidence hook must never cause another game send.
                try:
                    response = self.http_transport.put(url, data=raw_data, headers=headers, timeout=(10, 25))
                except requests.exceptions.RequestException as error:
                    self.last_result['transport_error'] = type(error).__name__
                    retry = (endpoint in READ_ENDPOINTS and attempt + 1 < attempts
                             and _transient_transport_error(error))
                    log_failure = logging.warning if retry else logging.error
                    log_failure('Request to %s failed (%s, attempt %s/%s)',
                                endpoint, type(error).__name__, attempt + 1, attempts)
                    if not retry:
                        return None
                if retry:
                    continue
                self.last_result['http_status'] = response.status_code
                recorded = getattr(self, 'on_wire_response', None)
                if recorded:
                    recorded(endpoint, response)
                response.raise_for_status()
                response_json = response.json()
                self.last_result.update(http_status=response.status_code,
                                        error_type=response_json.get("errorType"),
                                        error_message=response_json.get("errorMessage", ""),
                                        packet_code=response_json.get('packetCode'),
                                        server_now_time=response_json.get('serverNowTime'))
                
                if response_json.get("errorType") == 0:
                    logging.info("Request successful! Decrypting response...")
                    decrypted_bytes = (base64.b64decode(response_json['data'], validate=True) if endpoint in PUBLIC_ENDPOINTS
                                       else decrypt_data(response_json["data"], wire_key))
                    
                    try:
                        response_object = response_proto_class()
                        response_object.ParseFromString(decrypted_bytes)
                        if response_json.get('notify'):
                            self.last_notify = protos_pb2.Notify.FromString(base64.b64decode(response_json['notify'], validate=True))
                            self.last_result['notify_fields'] = [f.name for f, _ in self.last_notify.ListFields()]
                        if endpoint in FIXED_LOGIN_ENDPOINTS:
                            user = getattr(response_object, 'user_info', None)
                            cookie = response.headers.get('Set-Cookie')
                            if user is not None and user.user_key and cookie:
                                self.user_key = user.user_key
                                self.session_cookie = cookie
                                self.owner_index = str(user.owner_index)
                                self.last_result['session_updated'] = True
                        self.last_result.update(decoded=True, response_bytes=len(decrypted_bytes),
                                                populated_fields=[f.name for f, _ in response_object.ListFields()])
                        logging.info("Protobuf parsing successful.")
                        return response_object
                    except Exception as parse_error:
                        self.last_result.update(decoded=False, parse_error=type(parse_error).__name__)
                        logging.error('Protobuf parsing failed for %s (%s)', endpoint, type(parse_error).__name__)
                        return None
                else:
                    length=response_json.get('length')
                    self.last_result['empty_error_payload'] = (type(length) is int and length == 0
                        and response_json.get('data') == '' and response_json.get('notify') is None)
                    logging.error('Server rejected %s: business code %s', endpoint, response_json.get('errorType'))
                    return None
            except requests.exceptions.RequestException as error:
                self.last_result['transport_error'] = type(error).__name__
                logging.error('Request response failed for %s (%s)', endpoint, type(error).__name__)
                return None
            except Exception as error:
                self.last_result['response_error'] = type(error).__name__
                logging.error('Request processing failed for %s (%s)', endpoint, type(error).__name__)
                return None
            finally:
                completed = getattr(self, 'on_attempt_complete', None)
                if completed:
                    completed(endpoint, dict(self.last_result))
                if retry:
                    time.sleep(max(0, min(delay, 5)))
        
        return None

    def send_batch_request(self, batch_list, retries=None, delay=5):
        """
        发送特殊的 BatchRequest (JSON负载)，并解析其JSON数组响应。
        """
        endpoint = "/BatchRequest"
        logging.info(f"Preparing batch request to endpoint: {endpoint}...")
        self.last_batch_result = {"path": endpoint, "checks": []}
        self.last_batch_notifications = {}
        if not (self.user_key and self.session_cookie):
            raise ValueError('An authenticated session is required for BatchRequest')

        batch_list = list(batch_list)
        read_only = bool(batch_list) and all(item['path'] in READ_ENDPOINTS for item in batch_list)
        attempts = _attempt_limit(read_only, retries)

        def prepare_batch():
            sequenced_batch = []
            for source in batch_list:
                item = dict(source)
                request_class = getattr(protos_pb2, item['path'].strip('/') + 'Request', None)
                if request_class is None:
                    raise ValueError('Unknown batch request: ' + item['path'])
                request = request_class.FromString(base64.b64decode(item['requestData']))
                if 'seq' in request.DESCRIPTOR.fields_by_name:
                    request.seq = self._next_sequence()
                    self.last_batch_result.setdefault('requests', []).append({'path': item['path'], 'seq': request.seq})
                item['requestData'] = base64.b64encode(request.SerializeToString()).decode('ascii')
                sequenced_batch.append(item)
            json_payload = json.dumps(sequenced_batch)
            cipher = AES.new(self.user_key.encode('utf-8'), AES.MODE_CBC, b'\x00' * 16)
            padded_data = pad(json_payload.encode('utf-8'), AES.block_size, style='pkcs7')
            return base64.b64encode(cipher.encrypt(padded_data)).decode('utf-8')

        headers = get_default_headers(self.session_cookie)
        url = f"{GAME_API_URL}{endpoint}"
        
        RESPONSE_CLASS_MAP = {item['path']: getattr(protos_pb2, item['path'].strip('/') + 'Response', None)
                              for item in batch_list}

        for attempt in range(attempts):
            self.last_batch_result = {"path": endpoint, "checks": [], "attempt_count": attempt + 1}
            self.last_batch_notifications = {}
            encrypted_payload = prepare_batch()
            try:
                response = self.http_transport.put(url, data=encrypted_payload, headers=headers, timeout=(10, 25))
                self.last_batch_result['http_status'] = response.status_code
                response.raise_for_status()
                response_list = response.json()
                self.last_batch_result.update(http_status=response.status_code, checks=[])
                parsed_responses = {}

                for res_item in response_list:
                    path = res_item.get("path")
                    response_data = res_item.get("responseData", {})
                    encrypted_data = response_data.get("data")
                    check = {"path": path, "error_type": response_data.get("errorType"), "decoded": False}
                    self.last_batch_result['checks'].append(check)
                    
                    if response_data.get("errorType") == 0 and encrypted_data:
                        ResponseClass = RESPONSE_CLASS_MAP.get(path)
                        if ResponseClass:
                            try:
                                decrypted_bytes = decrypt_data(encrypted_data, self.user_key)
                                parsed_obj = ResponseClass()
                                parsed_obj.ParseFromString(decrypted_bytes)
                                parsed_responses[path] = parsed_obj
                                check.update(decoded=True, response_bytes=len(decrypted_bytes))
                                if response_data.get('notify'):
                                    self.last_batch_notifications[path] = protos_pb2.Notify.FromString(
                                        base64.b64decode(response_data['notify'], validate=True))
                            except Exception as e:
                                logging.error('Batch sub-response parsing failed for %s (%s)', path, type(e).__name__)
                                parsed_responses[path] = None
                    else:
                        logging.warning(f"Sub-response for {path} had an error or no data.")
                        parsed_responses[path] = None

                logging.info("BatchRequest successfully processed.")
                return parsed_responses

            except requests.exceptions.RequestException as e:
                self.last_batch_result['transport_error'] = type(e).__name__
                if not read_only or not _transient_transport_error(e):
                    return None
                logging.warning('Batch request failed (%s, attempt %s/%s)', type(e).__name__, attempt + 1, attempts)
                if attempt < attempts - 1:
                    time.sleep(max(0, min(delay, 5)))
                else:
                    logging.error("BatchRequest failed after all retries.")
                    return None
            except Exception as e:
                logging.error('Batch request processing failed (%s)', type(e).__name__)
                return None
        return None
    
    def send_intro_touch_start_log(self, user_ip=""):
        """
        (新增) 发送游戏启动时，模拟点击屏幕进入游戏的 introTouchStart Loki 日志。
        """
        logging.info("Sending introTouchStart Loki log request...")

        timestamp = str(int(time.time() * 1_000_000_000))
        # 这些值完全基于您提供的抓包日志
        values_json_str = json.dumps({
            "totalDuration": "15808.039",
            "patchDownload": "false",
            "pauseEvent": "false",
            "userIp": user_ip,
            "ownerIndex": self.owner_index
        })
        
        # 复制基础配置，但修改 event 类型
        stream_config = LOKI_STREAM_CONFIG.copy()
        stream_config["event"] = "introTouchStart"

        payload = {
            "streams": [{
                "stream": stream_config,
                "values": [[timestamp, values_json_str]]
            }]
        }

        headers = {
            'User-Agent': USER_AGENT,
            'Content-Type': 'application/json',
            'X-Unity-Version': UNITY_VERSION
        }

        try:
            response = requests.post(LOKI_API_URL, json=payload, headers=headers, timeout=(10, 25))
            response.raise_for_status()
            logging.info("introTouchStart Loki log request sent successfully.")
            return True
        except requests.exceptions.RequestException as e:
            logging.error(f"Failed to send introTouchStart Loki log request: {e}")
            return False

    def send_loki_log_request(self, pack_id, user_ip=""):
        """
        发送进入地图时的 Loki 日志遥测请求。
        所有静态配置从 config.py 读取。
        """
        logging.info(f"Sending Loki log request for entering pack_id: {pack_id}...")

        timestamp = str(int(time.time() * 1_000_000_000))
        values_json_str = json.dumps({
            "packId": str(pack_id),
            "userIp": user_ip,
            "ownerIndex": self.owner_index
        })
        
        payload = {
            "streams": [{
                "stream": LOKI_STREAM_CONFIG,
                "values": [[timestamp, values_json_str]]
            }]
        }

        headers = {
            'User-Agent': USER_AGENT,
            'Content-Type': 'application/json',
            'X-Unity-Version': UNITY_VERSION
        }

        try:
            response = requests.post(LOKI_API_URL, json=payload, headers=headers, timeout=(10, 25))
            response.raise_for_status()
            logging.info("Loki log request sent successfully.")
            return True
        except requests.exceptions.RequestException as e:
            logging.error(f"Failed to send Loki log request: {e}")
            return False
