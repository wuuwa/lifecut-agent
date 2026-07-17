import json
from pathlib import Path
from typing import Any
import os
import re
from uuid import uuid4

USER_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

class MemoryStore:

    def __init__(self, base_dir: str = "runs/memory"):
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _get_user_memory_path(self, user_id: str) -> Path:
        self._validate_user_id(user_id)
        # 强制仅拼接文件名，彻底杜绝../路径穿越
        return self.base_dir / f"{user_id}.json"

    def load_memory(self, user_id: str) -> dict[str, Any]:
        path = self._get_user_memory_path(user_id)

        if not path.exists():
            return {}

        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def save_memory(self, user_id: str, memory: dict) -> None:
        path = self._get_user_memory_path(user_id)
        # 生成唯一临时文件
        temp_path = path.with_name(f".{path.name}.{uuid4().hex}.tmp")

        try:
            # 写入临时文件
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(memory, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            # 原子替换目标文件（操作系统级别原子操作，不会出现半截文件）
            os.replace(temp_path, path)
        finally:
            # 无论成功失败都清理临时文件
            temp_path.unlink(missing_ok=True)

    def delete_memory(self, user_id: str):
        """仅删除指定用户记忆文件，不删除目录，隔离测试数据"""
        import os
        path = self._get_user_memory_path(user_id)
        if os.path.exists(path):
            os.remove(path)

    def _validate_user_id(self, user_id: str) -> None:
        if not USER_ID_PATTERN.fullmatch(user_id):
            raise ValueError("user_id 只能包含字母、数字、下划线和连字符，长度为1到64")

