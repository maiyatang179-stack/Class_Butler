"""本地 SQLite 收发日志：事件重传与出站命令去重需要本地持久化。"""

import json
import sqlite3
from datetime import UTC, datetime


def _now() -> str:
    return datetime.now(UTC).isoformat()


class Journal:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path)
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS outbound_log (
                command_id TEXT PRIMARY KEY,
                state TEXT NOT NULL,
                executed_at TEXT,
                error_code TEXT,
                result_json TEXT
            )"""
        )
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS inbound_log (
                event_id TEXT PRIMARY KEY,
                reported_at TEXT,
                status_code INTEGER,
                response_json TEXT
            )"""
        )
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )"""
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def get_meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()

    def next_epoch(self) -> int:
        current = int(self.get_meta("epoch", "0"))
        epoch = current + 1
        self.set_meta("epoch", str(epoch))
        return epoch

    def mark_executing(self, command_id: str) -> None:
        self.conn.execute(
            "INSERT INTO outbound_log(command_id, state) VALUES(?, 'executing') "
            "ON CONFLICT(command_id) DO UPDATE SET state='executing'",
            (command_id,),
        )
        self.conn.commit()

    def mark_result(self, command_id: str, result: dict) -> None:
        self.conn.execute(
            "UPDATE outbound_log SET state=?, executed_at=?, error_code=?, result_json=? WHERE command_id=?",
            (result["status"], result.get("executed_at"), result.get("error_code"), json.dumps(result), command_id),
        )
        self.conn.commit()

    def get_state(self, command_id: str) -> str | None:
        row = self.conn.execute("SELECT state FROM outbound_log WHERE command_id=?", (command_id,)).fetchone()
        return row[0] if row else None

    def unfinished_commands(self) -> list[str]:
        rows = self.conn.execute("SELECT command_id FROM outbound_log WHERE state='executing'").fetchall()
        return [r[0] for r in rows]

    def pending_results(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT command_id, result_json FROM outbound_log WHERE result_json IS NOT NULL AND reported=0"
        ).fetchall() if self._has_reported_column() else []
        return [{"command_id": r[0], "result": json.loads(r[1])} for r in rows]

    def _has_reported_column(self) -> bool:
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(outbound_log)").fetchall()]
        if "reported" not in cols:
            self.conn.execute("ALTER TABLE outbound_log ADD COLUMN reported INTEGER DEFAULT 0")
            self.conn.commit()
        return True

    def mark_reported(self, command_id: str) -> None:
        self._has_reported_column()
        self.conn.execute("UPDATE outbound_log SET reported=1 WHERE command_id=?", (command_id,))
        self.conn.commit()

    def record_inbound(self, event_id: str, status_code: int, response: dict) -> None:
        self.conn.execute(
            "INSERT INTO inbound_log(event_id, reported_at, status_code, response_json) VALUES(?,?,?,?) "
            "ON CONFLICT(event_id) DO UPDATE SET reported_at=excluded.reported_at, "
            "status_code=excluded.status_code, response_json=excluded.response_json",
            (event_id, _now(), status_code, json.dumps(response)),
        )
        self.conn.commit()

    def was_reported(self, event_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM inbound_log WHERE event_id=?", (event_id,)).fetchone() is not None

    def enqueue_outbox(self, kind: str, payload: dict) -> None:
        self.conn.execute(
            "INSERT INTO outbox(kind, payload_json, created_at) VALUES(?,?,?)",
            (kind, json.dumps(payload), _now()),
        )
        self.conn.commit()

    def dequeue_outbox(self, limit: int = 20) -> list[tuple[int, str, dict]]:
        rows = self.conn.execute(
            "SELECT id, kind, payload_json FROM outbox ORDER BY id LIMIT ?", (limit,)
        ).fetchall()
        return [(r[0], r[1], json.loads(r[2])) for r in rows]

    def drop_outbox(self, row_id: int) -> None:
        self.conn.execute("DELETE FROM outbox WHERE id=?", (row_id,))
        self.conn.commit()
