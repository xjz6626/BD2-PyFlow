"""Client table values extracted from the installed game; refresh after game updates."""
import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def load_client_data():
    from runtime_content import client_data_path
    return json.loads(client_data_path().read_text(encoding='utf-8'))
