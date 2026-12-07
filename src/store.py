"""
查询历史存储（SQLite，标准库 sqlite3 实现，零额外依赖）

每条记录：归属用户 / 问题 / 答案 / 状态 / 步数 / 耗时 / SQL / 行数 / 完整事件流
- 账户隔离：list/get 按 username 过滤，普通用户只见自己的记录
- 软删除：delete 只置 deleted_at（用户视角消失），admin 仍可见并可 restore 恢复
- 事件流以 JSON 文本存储，详情页可完整回放当次推理过程
- 每次操作独立开连接（线程安全：SSE 生成器与 HTTP 端点跑在不同线程池）

旧库迁移：query_history 无 username/deleted_at 列时自动 ALTER（旧行归 admin）。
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
            # 旧库迁移：账户隔离 + 软删除（旧行视为 admin 的）
            cols = {r[1] for r in conn.execute("PRAGMA table_info(query_history)")}
            if "username" not in cols:
                conn.execute(
                    "ALTER TABLE query_history ADD COLUMN username TEXT DEFAULT 'admin'")
            if "deleted_at" not in cols:
                conn.execute(
                    "ALTER TABLE query_history ADD COLUMN deleted_at TEXT")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_qh_created "
                "ON query_history(created_at DESC)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_qh_user "
                "ON query_history(username, deleted_at)")

    def save(self, question: str, answer: Optional[str], status: str,
             steps: Optional[int], elapsed_ms: Optional[int],
             sql: Optional[str], row_count: Optional[int],
             events: List[Dict[str, Any]], username: str = "admin") -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO query_history "
                "(question, answer, status, steps, elapsed_ms, sql, row_count, "
                " events, username, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (question, answer, status, steps, elapsed_ms, sql, row_count,
                 json.dumps(events, ensure_ascii=False, default=str),
                 username, datetime.now().isoformat(timespec="seconds")))
            return cur.lastrowid

    def list(self, page: int = 1, page_size: int = 10,
             username: Optional[str] = None,
             include_deleted: bool = False) -> Tuple[List[dict], int]:
        """分页列表。
        - username 给定且非 admin 语义时只返回该用户的未删记录
        - admin（username=None + include_deleted=True）可见全部含已删
        """
        where, params = [], []
        if username is not None:
            where.append("username = ?")
            params.append(username)
        if not include_deleted:
            where.append("deleted_at IS NULL")
        clause = (" WHERE " + " AND ".join(where)) if where else ""

        with self._conn() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM query_history{clause}",
                params).fetchone()[0]
            rows = conn.execute(
                f"SELECT id, question, answer, status, steps, elapsed_ms, sql, "
                f"row_count, created_at, username, deleted_at "
                f"FROM query_history{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
                params + [page_size, (page - 1) * page_size]).fetchall()
        cols = _COLUMNS + ["username", "deleted_at"]
        items = [dict(zip(cols, r)) for r in rows]
        for it in items:
            it["deleted"] = it["deleted_at"] is not None
        return items, total

    def get(self, hid: int, username: Optional[str] = None,
            include_deleted: bool = False) -> Optional[dict]:
        """详情。username 给定则校验归属（且默认看不到已删）"""
        where, params = ["id = ?"], [hid]
        if username is not None:
            where.append("username = ?")
            params.append(username)
        if not include_deleted:
            where.append("deleted_at IS NULL")
        with self._conn() as conn:
            cur = conn.execute(
                f"SELECT * FROM query_history WHERE {' AND '.join(where)}", params)
            row = cur.fetchone()
            if row is None:
                return None
            cols = [d[0] for d in cur.description]
        detail = dict(zip(cols, row))
        detail["events"] = json.loads(detail.get("events") or "[]")
        detail["deleted"] = detail.get("deleted_at") is not None
        return detail

    def delete(self, hid: int, username: Optional[str] = None) -> bool:
        """软删除：置 deleted_at。username 给定则只能删自己的。"""
        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as conn:
            if username is not None:
                cur = conn.execute(
                    "UPDATE query_history SET deleted_at=? "
                    "WHERE id=? AND username=? AND deleted_at IS NULL",
                    (now, hid, username))
            else:
                cur = conn.execute(
                    "UPDATE query_history SET deleted_at=? "
                    "WHERE id=? AND deleted_at IS NULL",
                    (now, hid))
            return cur.rowcount > 0

    def clear(self, username: str) -> int:
        """清空某用户的全部历史（软删），返回受影响条数"""
        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE query_history SET deleted_at=? "
                "WHERE username=? AND deleted_at IS NULL",
                (now, username))
            return cur.rowcount

    def restore(self, hid: int) -> bool:
        """恢复（仅 admin 调用方使用）：清 deleted_at"""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE query_history SET deleted_at=NULL WHERE id=?",
                (hid,))
            return cur.rowcount > 0
