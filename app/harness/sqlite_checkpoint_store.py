import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class SQLiteCheckpointStore:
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
                CREATE TABLE IF NOT EXISTS workflow_checkpoints (
                    request_id TEXT PRIMARY KEY,
                    current_step TEXT,
                    workflow_state TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def save_checkpoint(
        self,
        request_id: str,
        current_step: str | None,
        workflow_state: dict[str, Any],
        status: str,
    ) -> None:
        updated_at = datetime.now(timezone.utc).isoformat()
        state_json = json.dumps(
            workflow_state,
            ensure_ascii=False,
        )

        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO workflow_checkpoints (
                    request_id,
                    current_step,
                    workflow_state,
                    status,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(request_id)
                DO UPDATE SET
                    current_step = excluded.current_step,
                    workflow_state = excluded.workflow_state,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (
                    request_id,
                    current_step,
                    state_json,
                    status,
                    updated_at,
                ),
            )

    def load_checkpoint(
        self,
        request_id: str,
    ) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT request_id, current_step, workflow_state, status, updated_at
                FROM workflow_checkpoints
                WHERE request_id = ?
                """,
                (request_id,),
            ).fetchone()

        if row is None:
            return None

        return {
            "request_id": row["request_id"],
            "current_step": row["current_step"],
            "workflow_state": json.loads(row["workflow_state"]),
            "status": row["status"],
            "updated_at": row["updated_at"],
        }
