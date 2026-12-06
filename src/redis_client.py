"""
Redis 客户端封装：连接池 + 全链路降级

设计要点（与 shixi 平台同款思路，面试可讲）：
- 单例连接池，避免每请求建连
- 任何 Redis 故障都返回 None，调用方降级为"直查数据库"，业务不中断
- RESP2 协议：兼容 Redis < 6 的老版本（如 Windows 3.2 移植版无 HELLO 命令）
- REDIS_URL 可用环境变量覆盖（测试可指向无效端口强制走降级路径）
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Optional

import redis as redis_lib

logger = logging.getLogger("nl2sql.redis")

DEFAULT_REDIS_URL = "redis://127.0.0.1:6379/0"

_pool: Optional[redis_lib.Redis] = None
_available = True          # 负缓存：探活失败后冷却，避免每次请求都超时重连


def get_redis() -> Optional[redis_lib.Redis]:
    """获取共享客户端；不可用返回 None（调用方自行降级）"""
    global _pool, _available
    if not _available:
        return None
    if _pool is None:
        url = os.getenv("REDIS_URL", DEFAULT_REDIS_URL)
        try:
            _pool = redis_lib.Redis.from_url(
                url,
                socket_connect_timeout=1,
                socket_timeout=1,
                decode_responses=True,
                protocol=2,      # RESP2：兼容老版本 Redis
            )
            _pool.ping()
            logger.info("Redis connected: %s", url)
        except Exception as e:
            logger.warning("Redis 不可用，进入降级模式: %s", e)
            _pool = None
            _available = False
            return None
    return _pool


def cache_get(key: str) -> Optional[Any]:
    """读缓存（JSON）；失败返回 None"""
    r = get_redis()
    if r is None:
        return None
    try:
        raw = r.get(key)
        return json.loads(raw) if raw else None
    except Exception as e:
        logger.warning("cache_get(%s) 失败: %s", key, e)
        return None


def cache_set(key: str, value: Any, ttl: int = 300) -> None:
    """写缓存（JSON + TTL）；失败静默——缓存永远是锦上添花，不是必需品"""
    r = get_redis()
    if r is None:
        return
    try:
        r.setex(key, ttl, json.dumps(value, ensure_ascii=False, default=str))
    except Exception as e:
        logger.warning("cache_set(%s) 失败: %s", key, e)


def cache_delete(key: str) -> None:
    r = get_redis()
    if r is None:
        return
    try:
        r.delete(key)
    except Exception:
        pass
