import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.core.schemas import UserProfile

USER_ID_PATTERN = re.compile(
    r"^[A-Za-z0-9_-]{1,64}$"
)

class SQLiteProfileRepository:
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
                CREATE TABLE IF NOT EXISTS user_profiles (
                    user_id TEXT PRIMARY KEY,
                    profile_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def _validate_user_id(self, user_id: str) -> None:
        if not USER_ID_PATTERN.fullmatch(user_id):
            raise ValueError("非法 user_id")

    def save_profile(
        self,
        profile: UserProfile,
    ) -> None:
        self._validate_user_id(profile.user_id)

        profile_json = profile.model_dump_json()
        now = datetime.now(timezone.utc).isoformat()

        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO user_profiles (
                    user_id,
                    profile_json,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id)
                DO UPDATE SET
                    profile_json = excluded.profile_json,
                    updated_at = excluded.updated_at
                """,
                (
                    profile.user_id,
                    profile_json,
                    now,
                    now,
                ),
            )

    def load_profile(
        self,
        user_id: str,
    ) -> UserProfile | None:
        self._validate_user_id(user_id)

        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT profile_json
                FROM user_profiles
                WHERE user_id = ?
                """,
                (user_id,),
            ).fetchone()

        if row is None:
            return None

        return UserProfile.model_validate_json(
            row["profile_json"]
        )