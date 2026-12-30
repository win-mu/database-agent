"""
平台留言板存储（与用户/查询历史共用 history.db，SQLite WAL 事务安全）

规则：
1. 仅纯文本，1~100 字符（剔除控制字符）
2. 全站最多保留 50 条（满 50 条时拒绝新提交，等待每周自动清空或管理员清理）
3. 每周一 00:00（北京时间 UTC+8）自动跨周清空；同时支持云服 cron 定时物理清空
4. 每次登录会话留言上限：
   - admin 管理员：不限次数，且可清空全部留言
   - demo 演示账号（role=demo 或 username=demo）：每次登录最多 2 次
   - 普通注册用户：每次登录最多 5 次
"""
from __future__ import annotations

import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

MAX_TOTAL_MESSAGES = 50
MAX_CONTENT_LENGTH = 100
DEMO_SESSION_LIMIT = 2
USER_SESSION_LIMIT = 5
_CN_TZ = timezone(timedelta(hours=8))
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _cn_now() -> datetime:
    return datetime.now(_CN_TZ)


def current_week_key(now: Optional[datetime] = None) -> str:
    dt = now or _cn_now()
    iso = dt.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def session_limit_for(username: str, role: str) -> Optional[int]:
    """返回单次登录的留言上限；None 表示不限次数"""
    if role == "admin":
        return None
    if role == "demo" or (username or "").strip().lower() == "demo":
        return DEMO_SESSION_LIMIT
    return USER_SESSION_LIMIT


def sanitize_text(raw: str) -> str:
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _CTRL_RE.sub("", text)
    # 合并多余连续空行，保持纯文本整洁
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


class GuestbookStore:
    def __init__(self, path: str):
        self.path = path
        self._ensure()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _ensure(self):
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS guestbook_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS guestbook_session_quota (
                    session_key TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    used_count INTEGER NOT NULL DEFAULT 0,
                    exp_ts INTEGER NOT NULL DEFAULT 0
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS guestbook_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            wk = current_week_key()
            conn.execute(
                "INSERT OR IGNORE INTO guestbook_meta (key, value) VALUES ('last_week_key', ?)",
                (wk,),
            )

    def _ensure_weekly_reset(self, conn: sqlite3.Connection, now: Optional[datetime] = None) -> bool:
        """若当前北京时间已跨入新的一周（周一 00:00 后），自动清空留言板并清理过期会话计数"""
        wk = current_week_key(now)
        row = conn.execute(
            "SELECT value FROM guestbook_meta WHERE key = 'last_week_key'"
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO guestbook_meta (key, value) VALUES ('last_week_key', ?)",
                (wk,),
            )
            return False
        if row["value"] != wk:
            conn.execute("DELETE FROM guestbook_messages")
            conn.execute(
                "UPDATE guestbook_meta SET value = ? WHERE key = 'last_week_key'",
                (wk,),
            )
            # 顺手清理已过期的会话配额行
            conn.execute(
                "DELETE FROM guestbook_session_quota WHERE exp_ts > 0 AND exp_ts < ?",
                (int(time.time()),),
            )
            return True
        return False

    def _get_session_used(self, conn: sqlite3.Connection, session_key: str) -> int:
        row = conn.execute(
            "SELECT used_count FROM guestbook_session_quota WHERE session_key = ?",
            (session_key,),
        ).fetchone()
        return int(row["used_count"]) if row else 0

    def list_messages(self, username: str, role: str, session_key: str,
                      now: Optional[datetime] = None) -> Dict[str, Any]:
        with self._conn() as conn:
            self._ensure_weekly_reset(conn, now)
            rows = conn.execute(
                "SELECT id, username, role, content, created_at "
                "FROM guestbook_messages ORDER BY id DESC LIMIT ?",
                (MAX_TOTAL_MESSAGES,),
            ).fetchall()
            total = int(conn.execute("SELECT COUNT(*) AS c FROM guestbook_messages").fetchone()["c"])
            used = self._get_session_used(conn, session_key)

        limit = session_limit_for(username, role)
        remaining = None if limit is None else max(0, limit - used)
        items: List[Dict[str, Any]] = [
            {
                "id": r["id"],
                "username": r["username"],
                "role": r["role"],
                "content": r["content"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
        return {
            "items": items,
            "total": total,
            "max_total": MAX_TOTAL_MESSAGES,
            "max_length": MAX_CONTENT_LENGTH,
            "session_used": used,
            "session_limit": limit,
            "remaining": remaining,
            "is_admin": role == "admin",
            "weekly_clear_hint": "每周一 00:00 自动清空",
        }

    def add_message(self, username: str, role: str, session_key: str,
                    exp_ts: int, raw_content: str,
                    now: Optional[datetime] = None) -> Tuple[int, Dict[str, Any]]:
        """原子校验并写入留言，返回 (http_status, payload)"""
        content = sanitize_text(raw_content)
        if not content:
            return 400, {"detail": "留言内容不能为空"}
        if len(content) > MAX_CONTENT_LENGTH:
            return 400, {"detail": f"留言最多 {MAX_CONTENT_LENGTH} 字（当前 {len(content)} 字）"}

        limit = session_limit_for(username, role)
        dt = now or _cn_now()
        created_at = dt.strftime("%Y-%m-%d %H:%M")

        conn = self._conn()
        try:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            self._ensure_weekly_reset(conn, dt)

            total = int(conn.execute("SELECT COUNT(*) AS c FROM guestbook_messages").fetchone()["c"])
            if total >= MAX_TOTAL_MESSAGES:
                conn.execute("ROLLBACK")
                return 400, {"detail": f"留言板已满（上限 {MAX_TOTAL_MESSAGES} 条），请等待每周清空或管理员清理"}

            used = self._get_session_used(conn, session_key)
            if limit is not None and used >= limit:
                conn.execute("ROLLBACK")
                who = "演示账号" if limit == DEMO_SESSION_LIMIT else "普通用户"
                return 429, {"detail": f"{who}每次登录最多留言 {limit} 条，重新登录后可继续"}

            cur = conn.execute(
                "INSERT INTO guestbook_messages (username, role, content, created_at) "
                "VALUES (?, ?, ?, ?)",
                (username, role, content, created_at),
            )
            msg_id = cur.lastrowid
            new_used = used + 1
            conn.execute(
                """
                INSERT INTO guestbook_session_quota (session_key, username, used_count, exp_ts)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(session_key) DO UPDATE SET used_count = used_count + 1, exp_ts = excluded.exp_ts
                """,
                (session_key, username, int(exp_ts or 0)),
            )
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

        remaining = None if limit is None else max(0, limit - new_used)
        return 200, {
            "ok": True,
            "item": {
                "id": msg_id,
                "username": username,
                "role": role,
                "content": content,
                "created_at": created_at,
            },
            "total": total + 1,
            "max_total": MAX_TOTAL_MESSAGES,
            "session_used": new_used,
            "session_limit": limit,
            "remaining": remaining,
        }

    def clear_all(self, now: Optional[datetime] = None) -> int:
        """清空全部留言并返回删除条数"""
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM guestbook_messages")
            conn.execute(
                "INSERT INTO guestbook_meta (key, value) VALUES ('last_week_key', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (current_week_key(now),),
            )
            conn.execute(
                "DELETE FROM guestbook_session_quota WHERE exp_ts > 0 AND exp_ts < ?",
                (int(time.time()),),
            )
            return int(cur.rowcount or 0)
