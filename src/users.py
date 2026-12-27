"""
用户账户：开放注册 + pbkdf2 口令散列（标准库 hashlib，零新依赖）

安全约定：
1. 口令只存 pbkdf2_sha256 散列（每用户随机盐 16B / 12 万轮），永不明文
2. 比对用 hmac.compare_digest，防时序侧信道
3. admin 账号启动时从 .env 播种（NL2SQL_USERNAME/PASSWORD），role=admin；
   开放注册的用户一律 role=user
4. 与查询历史/数据源同库（history.db），每次操作独立连接（跨线程安全）
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from datetime import datetime
from typing import Optional, Dict, Any

_PBKDF2_ROUNDS = 120_000
_USERNAME_RE = re.compile(r"^[\w.\-一-龥]{2,32}$")   # 中英文/数字/._-，2~32位
_ALLOWED_ROLES = {"user", "demo", "admin"}


def hash_password(password: str) -> tuple[str, str]:
    """返回 (salt_hex, hash_hex)"""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ROUNDS)
    return salt.hex(), dk.hex()


def verify_password(password: str, salt_hex: str, hash_hex: str) -> bool:
    try:
        salt = bytes.fromhex(salt_hex)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ROUNDS)
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


class UserStore:
    def __init__(self, path: str):
        self.path = path
        self._ensure()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _ensure(self):
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    disabled INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
            """)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
            if "disabled" not in cols:
                conn.execute(
                    "ALTER TABLE users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0"
                )

    @staticmethod
    def _count_active_admins(conn: sqlite3.Connection) -> int:
        row = conn.execute(
            "SELECT COUNT(*) FROM users WHERE role='admin' AND disabled=0"
        ).fetchone()
        return int(row[0]) if row else 0

    # ---------- 播种 / 注册 ----------
    def seed_admin(self, username: str, password: str) -> bool:
        """启动幂等播种：.env 管理员不存在则创建（role=admin）"""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM users WHERE username=?", (username,)).fetchone()
            if row is not None:
                return False
            salt, h = hash_password(password)
            conn.execute(
                "INSERT INTO users (username, password_salt, password_hash, role, disabled, created_at) "
                "VALUES (?,?,?,?,0,?)",
                (username, salt, h, "admin",
                 datetime.now().isoformat(timespec="seconds")))
            return True

    def create(self, username: str, password: str) -> Optional[str]:
        """注册；成功返回 None，失败返回错误信息"""
        return self.create_by_admin(username, password, role="user")

    def create_by_admin(self, username: str, password: str,
                        role: str = "user") -> Optional[str]:
        """管理员新建账号；成功返回 None，失败返回错误信息"""
        username = (username or "").strip()
        role = (role or "user").strip()
        if not _USERNAME_RE.match(username):
            return "用户名需为2~32位中文/英文/数字/._-"
        if not password or len(password) < 6 or len(password) > 128:
            return "密码长度需为6~128位"
        if role not in _ALLOWED_ROLES:
            return "角色仅允许 user、demo 或 admin"
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM users WHERE username=?", (username,)).fetchone()
            if row is not None:
                return "用户名已存在"
            salt, h = hash_password(password)
            try:
                conn.execute(
                    "INSERT INTO users (username, password_salt, password_hash, role, disabled, created_at) "
                    "VALUES (?,?,?,?,0,?)",
                    (username, salt, h, role,
                     datetime.now().isoformat(timespec="seconds")))
            except sqlite3.IntegrityError:
                return "用户名已存在"
            return None

    # ---------- 登录 / 鉴权 / 改密 ----------
    def verify(self, username: str, password: str) -> Optional[Dict[str, Any]]:
        """校验口令；通过返回 {username, role, disabled}，密码错误或不存在返回 None"""
        uname = (username or "").strip()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT password_salt, password_hash, role, disabled FROM users WHERE username=?",
                (uname,)).fetchone()
        if row is None:
            return None
        if not verify_password(password, row[0], row[1]):
            return None
        return {"username": uname, "role": row[2], "disabled": bool(row[3])}

    def get_status(self, username: str) -> Optional[Dict[str, Any]]:
        """实时查询账号状态，供 JWT 鉴权校验禁用/删除及最新角色"""
        uname = (username or "").strip()
        if not uname:
            return None
        with self._conn() as conn:
            row = conn.execute(
                "SELECT username, role, disabled FROM users WHERE username=?",
                (uname,)).fetchone()
        if row is None:
            return None
        return {"username": row[0], "role": row[1], "disabled": bool(row[2])}

    def change_password(self, username: str, old_password: str,
                        new_password: str) -> tuple[bool, str]:
        """改密码：校验旧口令后替换散列"""
        if not new_password or len(new_password) < 6 or len(new_password) > 128:
            return False, "新密码长度需为6~128位"
        with self._conn() as conn:
            row = conn.execute(
                "SELECT password_salt, password_hash FROM users WHERE username=?",
                (username,)).fetchone()
            if row is None:
                return False, "用户不存在"
            if not verify_password(old_password, row[0], row[1]):
                return False, "原密码错误"
            salt, h = hash_password(new_password)
            conn.execute(
                "UPDATE users SET password_salt=?, password_hash=? WHERE username=?",
                (salt, h, username))
            return True, "密码已更新"

    # ---------- 管理员账号管理 ----------
    def list_users(self) -> list[Dict[str, Any]]:
        """列出全部账号（严禁返回 password_salt / password_hash）"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, username, role, disabled, created_at "
                "FROM users ORDER BY id ASC"
            ).fetchall()
        return [
            {
                "id": r[0],
                "username": r[1],
                "role": r[2],
                "disabled": bool(r[3]),
                "created_at": r[4],
            }
            for r in rows
        ]

    def set_role(self, username: str, role: str) -> tuple[bool, str]:
        """修改角色（保护最后一个有效 admin 不被降级）"""
        uname = (username or "").strip()
        role = (role or "").strip()
        if role not in _ALLOWED_ROLES:
            return False, "角色仅允许 user、demo 或 admin"
        with self._conn() as conn:
            row = conn.execute(
                "SELECT role, disabled FROM users WHERE username=?",
                (uname,)).fetchone()
            if row is None:
                return False, "用户不存在"
            cur_role, cur_disabled = row[0], bool(row[1])
            if cur_role == "admin" and not cur_disabled and role != "admin":
                if self._count_active_admins(conn) <= 1:
                    return False, "不能降级最后一个有效管理员"
            conn.execute(
                "UPDATE users SET role=? WHERE username=?", (role, uname))
            return True, "角色已更新"

    def set_disabled(self, username: str, disabled: bool) -> tuple[bool, str]:
        """启用/禁用账号（保护最后一个有效 admin 不被禁用）"""
        uname = (username or "").strip()
        flag = 1 if disabled else 0
        with self._conn() as conn:
            row = conn.execute(
                "SELECT role, disabled FROM users WHERE username=?",
                (uname,)).fetchone()
            if row is None:
                return False, "用户不存在"
            cur_role, cur_disabled = row[0], bool(row[1])
            if flag == 1 and cur_role == "admin" and not cur_disabled:
                if self._count_active_admins(conn) <= 1:
                    return False, "不能禁用最后一个有效管理员"
            conn.execute(
                "UPDATE users SET disabled=? WHERE username=?", (flag, uname))
            return True, "账号已禁用" if flag else "账号已启用"

    def reset_password(self, username: str, new_password: str) -> tuple[bool, str]:
        """管理员重置密码：6~128位校验 + 重新加盐 pbkdf2"""
        uname = (username or "").strip()
        if not new_password or len(new_password) < 6 or len(new_password) > 128:
            return False, "新密码长度需为6~128位"
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM users WHERE username=?", (uname,)).fetchone()
            if row is None:
                return False, "用户不存在"
            salt, h = hash_password(new_password)
            conn.execute(
                "UPDATE users SET password_salt=?, password_hash=? WHERE username=?",
                (salt, h, uname))
            return True, "密码已重置"

    def delete_user(self, username: str) -> tuple[bool, str]:
        """删除账号（保护最后一个有效 admin 不被删除）"""
        uname = (username or "").strip()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT role, disabled FROM users WHERE username=?",
                (uname,)).fetchone()
            if row is None:
                return False, "用户不存在"
            cur_role, cur_disabled = row[0], bool(row[1])
            if cur_role == "admin" and not cur_disabled:
                if self._count_active_admins(conn) <= 1:
                    return False, "不能删除最后一个有效管理员"
            conn.execute("DELETE FROM users WHERE username=?", (uname,))
            return True, "账号已删除"
