import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

USER_ID_PATTERN = re.compile(
    r"^[A-Za-z0-9_-]{1,64}$"
)

class SQLiteMemoryStore:
    def __init__(
        self,
        db_path: str = "runs/lifecut.db",
    ):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.db_path,
            timeout=5.0,
        )
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS user_memory (
                    user_id TEXT PRIMARY KEY,
                    memory_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def _validate_user_id(self, user_id: str) -> None:
        if not USER_ID_PATTERN.fullmatch(user_id):
            raise ValueError("非法 user_id")

    def load_memory(
        self,
        user_id: str,
    ) -> dict[str, Any]:
        self._validate_user_id(user_id)

        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT memory_json
                FROM user_memory
                WHERE user_id = ?
                """,
                (user_id,),
            ).fetchone()

        if row is None:
            return {}

        return json.loads(row["memory_json"])

    def save_memory(
        self,
        user_id: str,
        memory: dict[str, Any],
    ) -> None:
        self._validate_user_id(user_id)

        memory_json = json.dumps(
            memory,
            ensure_ascii=False,
        )
        updated_at = datetime.now(
            timezone.utc,
        ).isoformat()

        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO user_memory (
                    user_id,
                    memory_json,
                    updated_at
                )
                VALUES (?, ?, ?)
                ON CONFLICT(user_id)
                DO UPDATE SET
                    memory_json = excluded.memory_json,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    memory_json,
                    updated_at,
                ),
            )

    def delete_memory(self, user_id: str) -> None:
        self._validate_user_id(user_id)

        with self._connect() as connection:
            connection.execute(
                """
                DELETE FROM user_memory
                WHERE user_id = ?
                """,
                (user_id,),
            )