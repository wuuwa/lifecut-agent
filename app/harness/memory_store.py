import json
from pathlib import Path
from typing import Any

class MemoryStore:

    def __init__(self, base_dir: str = "runs/memory"):
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _get_user_memory_path(self, user_id: str) -> Path:
        return self.base_dir / f"{user_id}.json"

    def load_memory(self, user_id: str) -> dict[str, Any]:
        path = self._get_user_memory_path(user_id)

        if not path.exists():
            return {}

        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def save_memory(self, user_id: str, memory: dict[str, Any]) -> None:
        path = self._get_user_memory_path(user_id)

        with open(path, "w", encoding="utf-8") as f:
            json.dump(memory, f, ensure_ascii=False, indent=2)

    def delete_memory(self, user_id: str):
        """仅删除指定用户记忆文件，不删除目录，隔离测试数据"""
        import os
        path = self._get_user_memory_path(user_id)
        if os.path.exists(path):
            os.remove(path)

