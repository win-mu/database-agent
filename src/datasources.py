"""
数据源管理：让平台可接入"别人的 MySQL 数据库"（多数据源 NL2SQL）

安全三原则（面试就讲这三条）：
1. 密码 Fernet 加密落库，密钥由 NL2SQL_SECRET 派生（环境变量），接口永不回显密码
2. 只读双保险：应用层三层 SQL 校验（AST/关键字/LIMIT）+ 建议对方创建只读账号
   （GRANT SELECT ON ...），平台绝不提供任何写能力
3. 连接先测试再入库——坏连接进不来；仅支持 MySQL 协议（pymysql），收敛攻击面

存储：与查询历史同一个 SQLite 文件（表 datasources），每次操作独立连接（跨线程安全）。
账户隔离：owner 列记录创建者；list/get/delete 按属主过滤，admin 可见全部。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict, Any

from cryptography.fernet import Fernet, InvalidToken


def _fernet() -> Fernet:
    """密钥派生：SHA256(NL2SQL_SECRET) → Fernet key
    换 NL2SQL_SECRET 会导致旧密码解不开（fail loud，不是静默失败）"""
    secret = os.getenv("NL2SQL_SECRET", "dev-secret-change-me-32bytes!!")
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
    return Fernet(key)


class DatasourceStore:
    def __init__(self, path: str):
        self.path = path
        self._ensure()

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10, check_same_thread=False)

    def _ensure(self):
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS datasources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    host TEXT NOT NULL,
                    port INTEGER NOT NULL DEFAULT 3306,
                    username TEXT NOT NULL,
                    password_enc TEXT NOT NULL,      -- Fernet 密文
                    dbname TEXT NOT NULL,
                    last_test_at TEXT,               -- 最近测试时间
                    last_test_ok INTEGER,            -- 最近测试结果
                    last_test_msg TEXT,              -- 最近测试信息(表数/错误)
                    created_at TEXT NOT NULL
                )
            """)
            # 旧库平滑迁移：属主列、DuckDB 大小、30天有效期、延期审批字段
            cols = {r[1] for r in conn.execute("PRAGMA table_info(datasources)")}
            migrations = [
                ("owner", "ALTER TABLE datasources ADD COLUMN owner TEXT DEFAULT 'admin'"),
                ("size_bytes", "ALTER TABLE datasources ADD COLUMN size_bytes INTEGER DEFAULT 0"),
                ("expires_at", "ALTER TABLE datasources ADD COLUMN expires_at TEXT"),
                ("extend_status", "ALTER TABLE datasources ADD COLUMN extend_status TEXT DEFAULT ''"),
                ("extend_reason", "ALTER TABLE datasources ADD COLUMN extend_reason TEXT DEFAULT ''"),
                ("extend_requested_at", "ALTER TABLE datasources ADD COLUMN extend_requested_at TEXT DEFAULT ''"),
            ]
            for col_name, ddl in migrations:
                if col_name not in cols:
                    conn.execute(ddl)

    # ---------- 加解密 ----------
    @staticmethod
    def encrypt(password: str) -> str:
        return _fernet().encrypt(password.encode()).decode()

    @staticmethod
    def decrypt(password_enc: str) -> str:
        try:
            return _fernet().decrypt(password_enc.encode()).decode()
        except InvalidToken:
            raise ValueError("密码解密失败：NL2SQL_SECRET 是否已变更？")

    # ---------- CRUD ----------
    def create(self, name: str, host: str, port: int, username: str,
               password: str, dbname: str, owner: str = "admin",
               size_bytes: int = 0, expires_at: Optional[str] = None) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO datasources "
                "(name, host, port, username, password_enc, dbname, owner, "
                "size_bytes, expires_at, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (name, host, int(port), username, self.encrypt(password),
                 dbname, owner, int(size_bytes or 0), expires_at,
                 datetime.now().isoformat(timespec="seconds")))
            return cur.lastrowid

    PUBLIC_OWNER = "__public__"

    def purge_expired(self) -> int:
        """自动清理已超过保存期的 DuckDB 文件及记录"""
        now_iso = datetime.now().isoformat(timespec="seconds")
        removed = 0
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, dbname FROM datasources "
                "WHERE host='duckdb' AND expires_at IS NOT NULL AND expires_at < ?",
                (now_iso,)).fetchall()
            for ds_id, db_path in rows:
                conn.execute("DELETE FROM datasources WHERE id=?", (ds_id,))
                if db_path:
                    try:
                        p = Path(db_path)
                        if p.exists() and p.suffix == ".duckdb":
                            p.unlink()
                    except OSError:
                        pass
                removed += 1
        return removed

    def user_disk_bytes(self, owner: str) -> int:
        """统计某用户当前所有 DuckDB 库总磁盘占用（优先取真实文件大小，回退 size_bytes）"""
        total = 0
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT dbname, size_bytes FROM datasources WHERE owner=? AND host='duckdb'",
                (owner,)).fetchall()
        for db_path, sz in rows:
            if db_path and os.path.exists(db_path):
                try:
                    total += os.path.getsize(db_path)
                    continue
                except OSError:
                    pass
            total += int(sz or 0)
        return total

    def request_extend(self, ds_id: int, owner: str, reason: str) -> bool:
        """用户为自己的 DuckDB 库发起延期保存申请"""
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE datasources SET extend_status='pending', extend_reason=?, extend_requested_at=? "
                "WHERE id=? AND owner=? AND host='duckdb'",
                ((reason or "").strip()[:120], now_iso, ds_id, owner))
            return cur.rowcount > 0

    def review_extend(self, ds_id: int, approve: bool, days: int = 30) -> Optional[dict]:
        """管理员审批延期保存申请：同意则在较晚的到期日基础上顺延 days 天"""
        from datetime import timedelta

        with self._conn() as conn:
            row = conn.execute(
                "SELECT id, host, expires_at FROM datasources WHERE id=?", (ds_id,)
            ).fetchone()
            if not row or row[1] != "duckdb":
                return None
            now = datetime.now()
            new_exp = row[2]
            if approve:
                base = now
                if row[2]:
                    try:
                        cur_exp = datetime.fromisoformat(row[2])
                        if cur_exp > now:
                            base = cur_exp
                    except ValueError:
                        pass
                new_exp = (base + timedelta(days=max(1, min(int(days), 365)))).isoformat(timespec="seconds")
                conn.execute(
                    "UPDATE datasources SET expires_at=?, extend_status='approved' WHERE id=?",
                    (new_exp, ds_id))
            else:
                conn.execute(
                    "UPDATE datasources SET extend_status='rejected' WHERE id=?",
                    (ds_id,))
        return {"id": ds_id, "approved": approve, "expires_at": new_exp}

    def list(self, owner: Optional[str] = None) -> List[dict]:
        """列表：★密码永不回显（只给掩码占位，前端也不该拿到密文）。
        owner 给定返回该用户的 + 全员公共只读体验库；None（admin 语义）返回全部。"""
        self.purge_expired()
        fields = (
            "id, name, host, port, username, dbname, owner, "
            "last_test_ok, last_test_msg, last_test_at, created_at, "
            "size_bytes, expires_at, extend_status, extend_reason, extend_requested_at"
        )
        with self._conn() as conn:
            if owner is None:
                rows = conn.execute(
                    f"SELECT {fields} FROM datasources "
                    "ORDER BY CASE WHEN extend_status='pending' THEN 0 WHEN owner=? THEN 1 ELSE 2 END, id DESC",
                    (self.PUBLIC_OWNER,)).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT {fields} FROM datasources WHERE owner=? OR owner=? "
                    "ORDER BY CASE WHEN owner=? THEN 0 ELSE 1 END, id DESC",
                    (owner, self.PUBLIC_OWNER, self.PUBLIC_OWNER)).fetchall()
        cols = [c.strip() for c in fields.split(",")]
        items = []
        for r in rows:
            d = dict(zip(cols, r))
            d["password_mask"] = "****"     # 明确占位，杜绝密文外泄
            d["is_public"] = (d["owner"] == self.PUBLIC_OWNER)
            items.append(d)
        return items

    def get(self, ds_id: int, owner: Optional[str] = None) -> Optional[dict]:
        """详情（含 password_enc，仅服务端内部用）；owner 给定允许读自己的与公共只读库"""
        with self._conn() as conn:
            if owner is None:
                cur = conn.execute(
                    "SELECT * FROM datasources WHERE id=?", (ds_id,))
            else:
                cur = conn.execute(
                    "SELECT * FROM datasources WHERE id=? AND (owner=? OR owner=?)",
                    (ds_id, owner, self.PUBLIC_OWNER))
            row = cur.fetchone()
            if row is None:
                return None
            cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))          # 含 password_enc，仅服务端内部用

    def count_by_owner(self, owner: str, host: Optional[str] = None) -> int:
        with self._conn() as conn:
            if host:
                row = conn.execute(
                    "SELECT COUNT(*) FROM datasources WHERE owner=? AND host=?",
                    (owner, host)).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) FROM datasources WHERE owner=?",
                    (owner,)).fetchone()
            return int(row[0]) if row else 0

    def delete(self, ds_id: int, owner: Optional[str] = None) -> bool:
        """删除：非 admin 仅可删除自己名下的，绝不可删除公共只读库"""
        with self._conn() as conn:
            if owner is None:
                cur = conn.execute(
                    "DELETE FROM datasources WHERE id=?", (ds_id,))
            else:
                cur = conn.execute(
                    "DELETE FROM datasources WHERE id=? AND owner=?",
                    (ds_id, owner))
            return cur.rowcount > 0

    def record_test(self, ds_id: int, ok: bool, msg: str):
        with self._conn() as conn:
            conn.execute(
                "UPDATE datasources SET last_test_ok=?, last_test_msg=?, "
                "last_test_at=? WHERE id=?",
                (1 if ok else 0, msg[:200],
                 datetime.now().isoformat(timespec="seconds"), ds_id))


def validate_datasource_host(host: str, is_admin: bool = False) -> tuple[bool, str]:
    """SSRF 防护：普通用户禁止接入回环/私网/链路本地等内网地址，防端口探测与元数据泄露。
    管理员或环境变量 ALLOW_PRIVATE_DATASOURCES=1 时允许内网地址。"""
    import ipaddress
    import socket

    h = (host or "").strip()
    if not h:
        return False, "主机地址不能为空"
    if is_admin or os.getenv("ALLOW_PRIVATE_DATASOURCES", "0") == "1":
        return True, "ok"

    lower = h.lower()
    if lower in ("localhost", "mysql", "redis", "backend", "frontend", "metadata.google.internal"):
        return False, "安全策略：普通用户禁止接入本机或内网服务地址"

    try:
        infos = socket.getaddrinfo(h, None)
    except OSError:
        # 无法解析时交由后续连接失败提示，不暴露内部 DNS 结构
        return True, "ok"

    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
            return False, "安全策略：普通用户禁止接入内网或回环地址（请联系管理员配置）"
    return True, "ok"


def test_connection(host: str, port: int, username: str,
                    password: str, dbname: str,
                    is_admin: bool = False) -> Dict[str, Any]:
    """测试连接：SSRF 校验 → 连通 + 读 Schema 试算。返回 {ok, message, tables, columns}"""
    ok, err_msg = validate_datasource_host(host, is_admin=is_admin)
    if not ok:
        return {"ok": False, "message": err_msg}

    import pymysql
    conn = None
    try:
        conn = pymysql.connect(
            host=host, port=int(port), user=username, password=password,
            database=dbname, charset="utf8mb4",
            connect_timeout=5, read_timeout=10)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM information_schema.tables "
                "WHERE table_schema = DATABASE()")
            tables = cur.fetchone()[0]
            cur.execute(
                "SELECT COUNT(*) FROM information_schema.columns "
                "WHERE table_schema = DATABASE()")
            columns = cur.fetchone()[0]
        return {"ok": True,
                "message": f"连接成功，{tables} 张表 / {columns} 个字段",
                "tables": tables, "columns": columns}
    except Exception as e:
        return {"ok": False, "message": f"连接失败: {str(e)[:150]}"}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass
