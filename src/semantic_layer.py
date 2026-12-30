"""轻量语义层（业务术语/指标字典）与收藏查询存储（SQLite WAL）

借鉴 WrenAI MDL / Cube 语义层思路：
- 按数据源维护业务术语、指标公式与标准 JOIN 规则，自动注入 SQL 生成提示词
- 支持用户收藏高频查询与图表配置，便于一键复用
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional


class SemanticAndSavedStore:
    def __init__(self, path: str):
        self.path = path
        self._ensure()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _ensure(self):
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS semantic_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    datasource_key TEXT NOT NULL DEFAULT 'default',
                    term TEXT NOT NULL,
                    definition TEXT NOT NULL,
                    sql_hint TEXT DEFAULT '',
                    owner TEXT NOT NULL DEFAULT 'admin',
                    updated_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS saved_queries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner TEXT NOT NULL,
                    title TEXT NOT NULL,
                    question TEXT NOT NULL,
                    sql TEXT NOT NULL,
                    datasource_id INTEGER,
                    chart_type TEXT DEFAULT 'table',
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sem_ds ON semantic_rules(datasource_key)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_saved_q_owner ON saved_queries(owner, id DESC)"
            )

    # ---------- 语义层规则 ----------
    def list_rules(self, datasource_key: str = "default") -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, datasource_key, term, definition, sql_hint, owner, updated_at "
                "FROM semantic_rules WHERE datasource_key=? ORDER BY id DESC",
                (datasource_key or "default",),
            ).fetchall()
        cols = ["id", "datasource_key", "term", "definition", "sql_hint", "owner", "updated_at"]
        return [dict(zip(cols, r)) for r in rows]

    def add_rule(self, datasource_key: str, term: str, definition: str,
                 sql_hint: str = "", owner: str = "admin") -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO semantic_rules (datasource_key, term, definition, sql_hint, owner, updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (datasource_key or "default", term.strip()[:80], definition.strip()[:500],
                 (sql_hint or "").strip()[:500], owner, now),
            )
            return cur.lastrowid

    def delete_rule(self, rule_id: int, owner: Optional[str] = None) -> bool:
        with self._conn() as conn:
            if owner is None:
                cur = conn.execute("DELETE FROM semantic_rules WHERE id=?", (rule_id,))
            else:
                cur = conn.execute("DELETE FROM semantic_rules WHERE id=? AND owner=?", (rule_id, owner))
            return cur.rowcount > 0

    def render_prompt_context(self, datasource_key: str = "default") -> str:
        rules = self.list_rules(datasource_key)
        if not rules:
            return ""
        lines = ["# 业务语义字典与指标口径（请严格遵守）:"]
        for r in rules[:20]:
            hint = f" | 参考写法: {r['sql_hint']}" if r.get("sql_hint") else ""
            lines.append(f"- {r['term']}: {r['definition']}{hint}")
        return "\n".join(lines)

    # ---------- 收藏查询 ----------
    def list_saved_queries(self, owner: str) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, title, question, sql, datasource_id, chart_type, created_at "
                "FROM saved_queries WHERE owner=? ORDER BY id DESC LIMIT 100",
                (owner,),
            ).fetchall()
        cols = ["id", "title", "question", "sql", "datasource_id", "chart_type", "created_at"]
        return [dict(zip(cols, r)) for r in rows]

    def add_saved_query(self, owner: str, title: str, question: str, sql: str,
                        datasource_id: Optional[int] = None, chart_type: str = "table") -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO saved_queries (owner, title, question, sql, datasource_id, chart_type, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (owner, title.strip()[:80], question.strip()[:500], sql.strip()[:8000],
                 datasource_id, chart_type or "table", now),
            )
            return cur.lastrowid

    def delete_saved_query(self, qid: int, owner: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM saved_queries WHERE id=? AND owner=?", (qid, owner))
            return cur.rowcount > 0
