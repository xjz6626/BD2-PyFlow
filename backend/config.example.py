# config.py
# 应用程序的集中化配置模块
import os

# --- 新增代码 ---
# 获取 config.py 文件所在的目录的绝对路径
# 这确保无论从哪里运行脚本，都能正确定位到 backend 目录下的文件
_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
# --- 新增代码结束 ---


# ==============================================================================
# 文件路径 & 缓存配置 (已修改)
# ==============================================================================
# 使用 os.path.join 来创建跨平台兼容的绝对路径
SESSION_CACHE_FILE = os.path.join(_BACKEND_DIR, "session_cache.json")
GACHA_MAPPING_FILE = os.path.join(_BACKEND_DIR, "gacha_mapping.json")
CACHE_DURATION_SECONDS = 30 * 60  # 30分钟

# ==============================================================================
# 核心 API 地址
# ==============================================================================
GAME_API_URL = "https://api.bd2.pmang.cloud"
LOKI_API_URL = "https://loki.bd2.pmang.cloud/loki/api/v1/push" # 新增Loki URL

# ==============================================================================
# 游戏版本与客户端信息
# ==============================================================================
APP_VERSION = "2.12.46"
BUNDLE_VERSION = "20251216194125"

# Prepared local content bundles take effect on the next service restart.
from runtime_content import versions as _content_versions
APP_VERSION, BUNDLE_VERSION = _content_versions(APP_VERSION, BUNDLE_VERSION)
UNITY_VERSION = "2022.3.62f2"
MARKET_TYPE = "4"
USER_AGENT = f'UnityPlayer/{UNITY_VERSION}  (UnityWebRequest/1.0, libcurl/8.10.1-DEV)'

# ==============================================================================
# Loki 日志遥测配置 (新增部分)
# ==============================================================================
LOKI_STREAM_CONFIG = {
    "job": "client-appevent",
    "event": "enterPack",
    "country": "JP",
    "os": "PC",
    "version": APP_VERSION,  # 自动使用上面定义的版本
    "lowMem": "False",
    "resolution": "FHD",
    "device": "Desktop PC (Generic)"
}

# ==============================================================================
# 派遣模块配置
# ==============================================================================
DISPATCH_IDS_TO_CLAIM = [2, 12, 21, 1022, 1031, 1033]

# ⚠️ 敏感信息：请替换为你自己的角色库存ID (char_inven_index)
DISPATCH_GROUPS_TO_RESET = [
    {"char_inven_index": 000000000, "dispatch_ids": [1033, 1031, 1022]},
    {"char_inven_index": 000000000, "dispatch_ids": [21, 12, 2]}
]


# ==============================================================================
# 狩猎派遣 / 日常材料扫荡 配置 (新增部分)
# ==============================================================================
# 定义可供扫荡的狩猎派遣目标列表
# 每个字典包含：
#   - group_id: 狩猎派遣组ID
#   - hunt_id: 狩猎派遣ID
#   - name: 你为这个扫荡任务起的中文名称
HUNT_DISPATCH_TARGETS = [
    { "group_id": 1, "hunt_id": 21, "name": "铁矿"},
    { "group_id": 1, "hunt_id": 30, "name": "木材"},
    { "group_id": 2, "hunt_id": 3, "name": "金币"},
    { "group_id": 2, "hunt_id": 6, "name": "经验"},
    { "group_id": 2, "hunt_id": 9, "name": "火石头"},
    { "group_id": 2, "hunt_id": 12, "name": "水石头"},
    { "group_id": 2, "hunt_id": 15, "name": "风石头"},
    { "group_id": 2, "hunt_id": 18, "name": "光石头"},
    { "group_id": 2, "hunt_id": 21, "name": "暗石头"},
]

# ==============================================================================
# 任务与通行证配置 (新增部分)
# ==============================================================================
# 当前需要领取的通行证 ID (根据你的抓包数据填写)
# 注意：这个 ID 可能会随着游戏更新而改变，需要定期确认
CURRENT_BATTLE_PASS_GROUP_ID = 2045
CURRENT_BATTLE_PASS_EVENT_ID = 2045
BATTLE_PASS_GROUPS = [2049, 2050, 2051]
# ==============================================================================
# 统一的 Headers 生成函数
# ==============================================================================
def get_default_headers(session_cookie=None):
    """生成用于API请求的默认headers字典。"""
    headers = {
        'User-Agent': USER_AGENT,
        'Content-type': 'multipart/form-datas',
        'b2_app_version': APP_VERSION,
        'b2_bundle_version': BUNDLE_VERSION,
        'market_type': MARKET_TYPE,
        'X-Unity-Version': UNITY_VERSION
    }
    if session_cookie:
        headers['cookie'] = session_cookie
    return headers

# ==============================================================================
# 本机私有覆盖（可选）：在 backend/config_local.py 中定义同名变量即可覆盖，
# 该文件已被 .gitignore 忽略，切勿提交个人角色 ID 或设备信息。
# ==============================================================================
try:
    import config_local as _local_config
except ImportError:
    _local_config = None
if _local_config is not None:
    DISPATCH_GROUPS_TO_RESET = getattr(_local_config, "DISPATCH_GROUPS_TO_RESET", DISPATCH_GROUPS_TO_RESET)
    LOKI_STREAM_CONFIG["device"] = getattr(_local_config, "LOKI_DEVICE", LOKI_STREAM_CONFIG["device"])
