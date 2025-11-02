import json
import os
from typing import Optional, Tuple

_DB_FILE = "welcome_state.json"

def init_welcome_db() -> None:
    if not os.path.exists(_DB_FILE):
        with open(_DB_FILE, "w", encoding="utf-8") as f:
            json.dump({"channel_id": None, "text": ""}, f)

def set_welcome(channel_id: int, text: str) -> None:
    init_welcome_db()
    with open(_DB_FILE, "w", encoding="utf-8") as f:
        json.dump({"channel_id": int(channel_id), "text": text}, f)

def get_welcome() -> Tuple[Optional[int], str]:
    if not os.path.exists(_DB_FILE):
        return None, ""
    with open(_DB_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data.get("channel_id"), data.get("text", "")
