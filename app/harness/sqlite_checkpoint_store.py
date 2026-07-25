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
                    run_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    user_id TEXT,
                    task_fingerprint TEXT,
                    workflow_schema_version INTEGER NOT NULL DEFAULT 1,
                    current_step TEXT,
                    workflow_state TEXT NOT NULL,
                    status TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
                """
            )
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(workflow_checkpoints)"
                ).fetchall()
            }
            if "run_id" not in columns:
                connection.execute(
                    "ALTER TABLE workflow_checkpoints RENAME TO workflow_checkpoints_legacy"
                )
                connection.execute(
                    """
                    CREATE TABLE workflow_checkpoints (
                        run_id TEXT PRIMARY KEY,
                        request_id TEXT NOT NULL,
                        user_id TEXT,
                        task_fingerprint TEXT,
                        workflow_schema_version INTEGER NOT NULL DEFAULT 1,
                        current_step TEXT,
                        workflow_state TEXT NOT NULL,
                        status TEXT NOT NULL,
                        version INTEGER NOT NULL DEFAULT 0,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO workflow_checkpoints (
                        run_id,
                        request_id,
                        user_id,
                        task_fingerprint,
                        workflow_schema_version,
                        current_step,
                        workflow_state,
                        status,
                        version,
                        updated_at
                    )
                    SELECT
                        request_id,
                        request_id,
                        NULL,
                        NULL,
                        1,
                        current_step,
                        workflow_state,
                        status,
                        0,
                        updated_at
                    FROM workflow_checkpoints_legacy
                    """
                )
                connection.execute("DROP TABLE workflow_checkpoints_legacy")
            else:
                if "user_id" not in columns:
                    connection.execute(
                        "ALTER TABLE workflow_checkpoints ADD COLUMN user_id TEXT"
                    )
                if "task_fingerprint" not in columns:
                    connection.execute(
                        "ALTER TABLE workflow_checkpoints ADD COLUMN task_fingerprint TEXT"
                    )
                if "workflow_schema_version" not in columns:
                    connection.execute(
                        "ALTER TABLE workflow_checkpoints ADD COLUMN workflow_schema_version INTEGER NOT NULL DEFAULT 1"
                    )
                if "version" not in columns:
                    connection.execute(
                        "ALTER TABLE workflow_checkpoints ADD COLUMN version INTEGER NOT NULL DEFAULT 0"
                    )

    def save_checkpoint(
        self,
        run_id: str,
        request_id: str,
        user_id: str | None,
        task_fingerprint: str | None,
        workflow_schema_version: int,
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
                    run_id,
                    request_id,
                    user_id,
                    task_fingerprint,
                    workflow_schema_version,
                    current_step,
                    workflow_state,
                    status,
                    version,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                ON CONFLICT(run_id)
                DO UPDATE SET
                    request_id = excluded.request_id,
                    user_id = excluded.user_id,
                    task_fingerprint = excluded.task_fingerprint,
                    workflow_schema_version = excluded.workflow_schema_version,
                    current_step = excluded.current_step,
                    workflow_state = excluded.workflow_state,
                    status = excluded.status,
                    version = workflow_checkpoints.version + 1,
                    updated_at = excluded.updated_at
                """,
                (
                    run_id,
                    request_id,
                    user_id,
                    task_fingerprint,
                    workflow_schema_version,
                    current_step,
                    state_json,
                    status,
                    updated_at,
                ),
            )

    def compare_and_update_checkpoint(
        self,
        run_id: str,
        expected_version: int,
        expected_status: str,
        request_id: str,
        workflow_state: dict[str, Any],
        status: str,
        current_step: str | None = None,
    ) -> bool:
        updated_at = datetime.now(timezone.utc).isoformat()
        state_json = json.dumps(
            workflow_state,
            ensure_ascii=False,
        )

        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE workflow_checkpoints
                SET
                    request_id = ?,
                    current_step = ?,
                    workflow_state = ?,
                    status = ?,
                    version = version + 1,
                    updated_at = ?
                WHERE run_id = ?
                  AND version = ?
                  AND status = ?
                """,
                (
                    request_id,
                    current_step,
                    state_json,
                    status,
                    updated_at,
                    run_id,
                    expected_version,
                    expected_status,
                ),
            )

        return cursor.rowcount == 1

    def load_checkpoint(
        self,
        run_id: str,
    ) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT
                    run_id,
                    request_id,
                    user_id,
                    task_fingerprint,
                    workflow_schema_version,
                    current_step,
                    workflow_state,
                    status,
                    version,
                    updated_at
                FROM workflow_checkpoints
                WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()

        if row is None:
            return None

        return {
            "run_id": row["run_id"],
            "request_id": row["request_id"],
            "user_id": row["user_id"],
            "task_fingerprint": row["task_fingerprint"],
            "workflow_schema_version": row["workflow_schema_version"],
            "current_step": row["current_step"],
            "workflow_state": json.loads(row["workflow_state"]),
            "status": row["status"],
            "version": row["version"],
            "updated_at": row["updated_at"],
        }
