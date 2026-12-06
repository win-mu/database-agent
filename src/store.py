"""
查询历史存储（SQLite，标准库 sqlite3 实现，零额外依赖）

每条记录：问题 / 答案 / 状态 / 步数 / 耗时 / SQL / 行数 / 完整事件流
- 事件流以 JSON 文本存储，详情页可完整回放当次推理过程
- 每次操作独立开连接（线程安全：SSE 生成器与 HTTP 端点跑在不同线程池）
"""
import json
import sqlite3
from datetime import datetime
from typing import Optional, Tuple, List, Dict, Any

_COLUMNS = ["id", "question", "answer", "status", "steps",
            "elapsed_ms", "sql", "row_count", "created_at"]


class HistoryStore:
    def __init__(self, path: str):
        self.path = path
        self._ensure()

    def _conn(self) -> sqlite3.Connection:
        # check_same_thread=False + 每次操作独立连接：跨线程安全
        return sqlite3.connect(self.path, timeout=10, check_same_thread=False)

    def _ensure(self):
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS query_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    question TEXT NOT NULL,
                    answer TEXT,
                    status TEXT NOT NULL,          -- success / error
                    steps INTEGER,
                    elapsed_ms INTEGER,
                    sql TEXT,
                    row_count INTEGER,
                    events TEXT NOT NULL,          -- JSON: 完整事件流
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_qh_created "
                "ON query_history(created_at DESC)")

    def save(self, question: str, answer: Optional[str], status: str,
             steps: Optional[int], elapsed_ms: Optional[int],
             sql: Optional[str], row_count: Optional[int],
             events: List[Dict[str, Any]]) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO query_history "
                "(question, answer, status, steps, elapsed_ms, sql, row_count, events, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (question, answer, status, steps, elapsed_ms, sql, row_count,
                 json.dumps(events, ensure_ascii=False, default=str),
                 datetime.now().isoformat(timespec="seconds")))
            return cur.lastrowid

    def list(self, page: int = 1, page_size: int = 10) -> Tuple[List[dict], int]:
        with self._conn() as conn:
            total = conn.execute(
                "SELECT COUNT(*) FROM query_history").fetchone()[0]
            rows = conn.execute(
                "SELECT id, question, answer, status, steps, elapsed_ms, "
                "sql, row_count, created_at "
                "FROM query_history ORDER BY id DESC LIMIT ? OFFSET ?",
                (page_size, (page - 1) * page_size)).fetchall()
        items = [dict(zip(_COLUMNS, r)) for r in rows]
        return items, total

    def get(self, hid: int) -> Optional[dict]:
        with self._conn() as conn:
            cur = conn.execute(
                "SELECT * FROM query_history WHERE id = ?", (hid,))
            row = cur.fetchone()
            if row is None:
                return None
            cols = [d[0] for d in cur.description]
        detail = dict(zip(cols, row))
        detail["events"] = json.loads(detail.get("events") or "[]")
        return detail
