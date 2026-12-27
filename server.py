"""
数据库Agent Web 服务：SSE 流式查询 + JWT 鉴权 + 多账户 + 查询历史

启动:  .venv\\Scripts\\python.exe server.py
页面:  http://127.0.0.1:8000/           （已构建 SPA 时出 Vue 应用，否则出 demo 页）
接口:  GET  /api/auth/challenge          注册挑战（签发含时间戳的 token，公开）
       POST /api/auth/register          开放注册（蜜罐+挑战耗时+IP限流，pbkdf2 散列）
       POST /api/auth/login             登录拿 JWT（含 role）
       POST /api/auth/password          修改自己的密码
       POST /api/query                  SSE 事件流（需 Authorization）
       GET  /api/history?page=1         查询历史（按账户隔离；admin 可见全部含已删）
       DELETE /api/history/{id}         删除单条（软删，admin 可见可恢复）
       DELETE /api/history              清空"我的"历史（软删）
       POST /api/history/{id}/restore   恢复已删记录（仅 admin）
       GET  /health                     探活（公开）

注册防滥用（低成本三件套）：
       1. 蜜罐字段 website 非空 → 静默 400（不告知机器人失败原因）
       2. 挑战 token：GET challenge 签发，提交时要求 now-iat >= 8s（防脚本秒提）
       3. 可信代理白名单取真实 IP + 内存滑动窗口限流：
          单 IP 每天最多 2 次注册尝试、全站每天最多 10 次成功注册

环境变量（均有默认值，开箱即跑）：
       NL2SQL_USERNAME / NL2SQL_PASSWORD   admin 账号（启动播种进 users 表）
       NL2SQL_SECRET                       JWT 密钥（生产必改）
       HISTORY_DB                          历史/用户/数据源库路径（默认 ./history.db）
       REGISTER_MIN_INTERVAL               最短注册耗时秒（默认 8）
       REGISTER_IP_DAILY                   单 IP 每日注册尝试上限（默认 2）
       REGISTER_DAILY_TOTAL                全站每日成功注册上限（默认 10）
       REGISTER_CHALLENGE_TTL              挑战 token 有效期秒（默认 600）
       TRUSTED_PROXIES                     额外可信代理 IP，逗号分隔
"""
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from ipaddress import ip_address, ip_network
from pathlib import Path
from typing import Callable, Optional

import jwt as pyjwt
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.store import HistoryStore
from src.datasources import DatasourceStore, test_connection as ds_test_connection
from src.users import UserStore

load_dotenv()

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("nl2sql")

ROOT = Path(__file__).parent
DEMO_HTML_PATH = ROOT / "demo.html"
DIST = ROOT / "frontend" / "dist"
HAS_SPA = (DIST / "index.html").exists()      # 构建过 Vue 就优先出 SPA

# 鉴权配置（演示默认值，生产用环境变量覆盖）
AUTH_USERNAME = os.getenv("NL2SQL_USERNAME", "admin")
AUTH_PASSWORD = os.getenv("NL2SQL_PASSWORD", "admin123")
JWT_SECRET = os.getenv("NL2SQL_SECRET", "dev-secret-change-me-32bytes!!")
JWT_EXPIRE_MIN = int(os.getenv("NL2SQL_JWT_EXPIRE_MIN", "720"))

# ================= 真实客户端 IP（注册限流用） =================
# 可信代理：Docker 默认网段 + 本机（nginx/vite 反代）+ TRUSTED_PROXIES 显式白名单
_TRUSTED_NETS = [
    ip_network("172.16.0.0/12"),    # Docker 容器网段
    ip_network("127.0.0.0/8"),      # 本机 nginx/直连
]
for _p in filter(None, (x.strip() for x in
                        os.getenv("TRUSTED_PROXIES", "").split(","))):
    try:
        _TRUSTED_NETS.append(ip_network(_p, strict=False))
    except ValueError:
        logger.warning("TRUSTED_PROXIES 忽略非法网段: %s", _p)


def _is_trusted_proxy(host: str) -> bool:
    try:
        addr = ip_address(host)
    except ValueError:
        return False
    return any(addr in net for net in _TRUSTED_NETS)


def _client_ip(request: Request) -> str:
    """真实客户端 IP（服务器经 nginx 反代，本地 vite/直连）。

    防伪造要点（服务器与本地的核心差异）：
    - 直连方不在可信代理白名单 → 一律忽略转发头，防外部伪造 XFF 换限流配额；
    - 可信代理（Docker 网段/本机）→ 优先 X-Real-IP：nginx 用 $remote_addr
      覆写，客户端改不了；XFF 退而取**最后一段**（$proxy_add_x_forwarded_for
      是追加，末位才是反代看到的真实对端，取首位会被客户端预埋的假 IP 骗过）。
    """
    peer = request.client.host if request.client else ""
    if peer and _is_trusted_proxy(peer):
        real = request.headers.get("x-real-ip", "").strip()
        if real:
            try:
                ip_address(real)
                return real
            except ValueError:
                pass
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            last = xff.split(",")[-1].strip()   # ★ 取末位，不取首位
            try:
                ip_address(last)
                return last
            except ValueError:
                pass
    return peer or "unknown"


def default_agent_factory():
    """默认工厂：读取 .env 构建真实 Agent。失败抛异常，由 lifespan 捕获降级。"""
    from hello_agents import HelloAgentsLLM
    from src.config import DatabaseConfig
    from src.react_agent import DatabaseAgent

    llm = HelloAgentsLLM(temperature=float(os.getenv("LLM_TEMPERATURE", "0")))
    db_config = DatabaseConfig()
    if not db_config.validate():
        raise RuntimeError(
            "数据库配置不完整：需要 DB_HOST/DB_PORT/DB_NAME/DB_USERNAME/DB_PASSWORD")
    return DatabaseAgent(name="NL2SQL-Web", llm=llm, db_config=db_config, max_steps=8)


def sse(event_type: str, payload: dict) -> str:
    """构造一条 SSE 消息：event 行 + data 行 + 空行分隔"""
    body = json.dumps(payload, ensure_ascii=False, default=str)
    return f"event: {event_type}\ndata: {body}\n\n"


def append_query_log(question: str, events: list) -> str:
    """结构化日志（千问采纳项④）：每次查询追加一行 JSON 到 jsonl。

    - 每行一条完整记录（问题/状态/步数/SQL/事件流），grep/jq 即可分析
    - 也是天然的"轨迹数据资产"：将来做提示词优化或 SFT 训练直接可用
    - 路径可用环境变量 QUERY_LOG 覆盖（测试指向临时文件）
    任何写入失败只记日志，绝不影响查询主流程。
    """
    try:
        path = Path(os.getenv("QUERY_LOG", str(ROOT / "logs" / "queries.jsonl")))
        path.parent.mkdir(parents=True, exist_ok=True)

        finish = next((e for e in reversed(events) if e.get("type") == "finish"), None)
        sql_ev = next((e for e in events if e.get("type") == "sql"), None)
        res_ev = next((e for e in events if e.get("type") == "result"), None)
        record = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "question": question,
            "status": "success" if finish else "error",
            "steps": finish.get("steps") if finish else None,
            "elapsed_ms": finish.get("elapsed_ms") if finish else None,
            "sql": sql_ev.get("sql") if sql_ev else None,
            "row_count": res_ev.get("row_count") if res_ev else None,
            "events": events,
        }
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        return str(path)
    except Exception as e:
        logger.error("查询日志写入失败: %s", e)
        return ""


def create_app(agent_factory: Optional[Callable] = None) -> FastAPI:
    """应用工厂：测试可注入 FakeLLM 的 agent_factory，生产用默认工厂"""
    factory = agent_factory or default_agent_factory

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            app.state.agent = factory()
            app.state.agent_error = None
            logger.info("Agent 初始化完成")
        except Exception as e:
            app.state.agent = None
            app.state.agent_error = str(e)
            logger.error("Agent 初始化失败(降级启动): %s", e)
        app.state.agent_lock = threading.Lock()
        # 用户 / 查询历史 / 数据源（同一 SQLite 文件，线程安全：每次操作独立连接）
        db_path = os.getenv("HISTORY_DB", str(ROOT / "history.db"))
        app.state.users = UserStore(db_path)
        seeded = app.state.users.seed_admin(AUTH_USERNAME, AUTH_PASSWORD)
        if seeded:
            logger.info("已播种 admin 账号: %s（口令来自 .env）", AUTH_USERNAME)
        app.state.history = HistoryStore(db_path)
        app.state.datasources = DatasourceStore(db_path)
        # 注册与登录防爆破限流状态（内存滑动窗口，重启清零）
        app.state.reg_rate = {"ip": {}, "global": []}
        app.state.login_fail = {}
        app.state.login_fail_lock = threading.Lock()
        # 记录 .env 默认数据源配置——查询不指定数据源时回到它
        app.state.default_db_config = getattr(app.state.agent, "db_tool", None)
        if app.state.default_db_config is not None:
            app.state.default_db_config = app.state.default_db_config.config
        logger.info("查询历史库: %s", db_path)
        yield

    app = FastAPI(title="NL2SQL 流式查询服务", version="0.2.0", lifespan=lifespan)

    # ================= 模型 =================
    class QueryReq(BaseModel):
        question: str = Field(min_length=1, max_length=500)
        datasource_id: Optional[int] = None   # None = 用 .env 默认数据源

    class LoginReq(BaseModel):
        username: str
        password: str

    class RegisterReq(BaseModel):
        username: str = Field(min_length=2, max_length=32)
        password: str = Field(min_length=6, max_length=128)
        website: str = Field(default="", max_length=200)       # 蜜罐：正常前端恒为空
        challenge_token: str = Field(default="", max_length=2048)

    class PasswordReq(BaseModel):
        old_password: str = Field(min_length=1, max_length=128)
        new_password: str = Field(min_length=6, max_length=128)

    class ConfirmReq(BaseModel):
        confirm_id: str
        approve: bool

    class DatasourceReq(BaseModel):
        name: str = Field(min_length=1, max_length=50)
        host: str = Field(min_length=1, max_length=255)
        port: int = Field(default=3306, ge=1, le=65535)
        username: str = Field(min_length=1, max_length=64)
        password: str = Field(min_length=1, max_length=256)
        dbname: str = Field(min_length=1, max_length=128)

    class AdminCreateUserReq(BaseModel):
        username: str = Field(min_length=2, max_length=32)
        password: str = Field(min_length=6, max_length=128)
        role: str = Field(default="user")

    class AdminRoleReq(BaseModel):
        role: str

    class AdminStatusReq(BaseModel):
        disabled: bool

    class AdminResetPwdReq(BaseModel):
        new_password: str = Field(min_length=6, max_length=128)

    # ================= JWT =================
    def issue_token(username: str, role: str = "user") -> str:
        payload = {
            "sub": username,
            "role": role,
            "exp": datetime.utcnow() + timedelta(minutes=JWT_EXPIRE_MIN),
        }
        return pyjwt.encode(payload, JWT_SECRET, algorithm="HS256")

    def current_auth(request: Request) -> dict:
        """鉴权依赖：Bearer JWT → 实时查库校验存在/未禁用/最新 role"""
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise HTTPException(401, "未登录")
        try:
            payload = pyjwt.decode(auth[7:], JWT_SECRET, algorithms=["HS256"])
        except pyjwt.ExpiredSignatureError:
            raise HTTPException(401, "登录已过期")
        except Exception:
            raise HTTPException(401, "无效令牌")
        sub = payload.get("sub", "")
        status = app.state.users.get_status(sub)
        if status is None:
            raise HTTPException(401, "账号不存在或已失效")
        if status.get("disabled"):
            raise HTTPException(403, "账号已被禁用")
        return {"username": status["username"], "role": status["role"]}

    def current_user(request: Request) -> str:
        """只要用户名的兼容依赖（日志用）"""
        return current_auth(request)["username"]

    def require_admin(auth: dict = Depends(current_auth)) -> dict:
        if auth.get("role") != "admin":
            raise HTTPException(403, "需要管理员权限")
        return auth

    # ================= 注册防滥用（蜜罐 + 挑战耗时 + IP限流） =================
    # 阈值可用环境变量覆盖；限流状态放 app.state（单进程内存，重启即清零）
    REGISTER_MIN_INTERVAL = float(os.getenv("REGISTER_MIN_INTERVAL", "8"))
    REGISTER_IP_DAILY = int(os.getenv("REGISTER_IP_DAILY", "2"))
    REGISTER_DAILY_TOTAL = int(os.getenv("REGISTER_DAILY_TOTAL", "10"))
    REGISTER_CHALLENGE_TTL = int(os.getenv("REGISTER_CHALLENGE_TTL", "600"))

    def _rate_limit_register(ip: str):
        """滑动窗口（24h）：单 IP 尝试 ≤ REGISTER_IP_DAILY；
        全站成功注册 ≤ REGISTER_DAILY_TOTAL。超限 429。"""
        now = time.time()
        window = now - 86400
        rl = app.state.reg_rate
        # 清过期
        rl["ip"][ip] = [t for t in rl["ip"].get(ip, []) if t > window]
        rl["global"] = [t for t in rl["global"] if t > window]
        if len(rl["ip"][ip]) >= REGISTER_IP_DAILY:
            logger.warning("注册限流(IP): %s", ip)
            raise HTTPException(429, "该网络今日注册次数已达上限，请明天再试")
        if len(rl["global"]) >= REGISTER_DAILY_TOTAL:
            logger.warning("注册限流(全站): 已达 %s/日", REGISTER_DAILY_TOTAL)
            raise HTTPException(429, "今日注册总量已达上限，请明天再试")
        rl["ip"][ip].append(now)       # 尝试即计数（含失败，防撞库耗尽配额）

    def _consume_global_quota():
        """注册成功后记入全站配额（成功才算"注册量"）"""
        app.state.reg_rate["global"].append(time.time())

    def _issue_challenge() -> dict:
        """签发注册挑战：JWT 含 purpose/iat，提交时校验耗时与有效期"""
        now = int(time.time())
        token = pyjwt.encode(
            {"purpose": "register", "iat": now, "exp": now + REGISTER_CHALLENGE_TTL},
            JWT_SECRET, algorithm="HS256")
        return {"token": token,
                "min_interval": REGISTER_MIN_INTERVAL,
                "ttl": REGISTER_CHALLENGE_TTL}

    def _verify_challenge(token: str):
        """校验挑战：伪造/过期 → 拒；提交过快（< min_interval）→ 拒"""
        if not token:
            raise HTTPException(400, "缺少注册挑战，请刷新页面重试")
        try:
            payload = pyjwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        except pyjwt.ExpiredSignatureError:
            raise HTTPException(400, "注册挑战已过期，请刷新页面重试")
        except Exception:
            raise HTTPException(400, "注册挑战无效，请刷新页面重试")
        if payload.get("purpose") != "register":
            raise HTTPException(400, "注册挑战无效")
        elapsed = time.time() - float(payload.get("iat", 0))
        if elapsed < REGISTER_MIN_INTERVAL:
            raise HTTPException(400, "提交过快，请稍后再试")

    # ================= 路由 =================
    @app.get("/api/auth/challenge")
    def auth_challenge():
        """注册挑战签发（公开）：前端进注册页时调一次，提交时带回 token"""
        return _issue_challenge()

    @app.post("/api/auth/register")
    def register(req: RegisterReq, request: Request):
        """开放注册：蜜罐 → 挑战耗时 → IP限流 → pbkdf2 落库"""
        ip = _client_ip(request)

        # 1) 蜜罐：正常用户表单里 website 恒为空；有值=脚本，静默拒绝
        if req.website:
            logger.warning("注册蜜罐命中: ip=%s user=%s", ip, req.username[:32])
            raise HTTPException(400, "注册失败")

        # 2) 挑战时间戳：防秒提脚本（伪造/过期/过快均拒）
        _verify_challenge(req.challenge_token)

        # 3+4) 真实 IP（可信代理白名单）+ 内存滑动窗口限流
        _rate_limit_register(ip)

        # 5) 业务：唯一性 + pbkdf2 散列
        err = app.state.users.create(req.username, req.password)
        if err:
            raise HTTPException(400 if err != "用户名已存在" else 409, err)

        _consume_global_quota()        # 成功才占全站 10/日 配额
        logger.info("用户注册: %s ip=%s", req.username.strip(), ip)
        return {"ok": True, "username": req.username.strip()}

    LOGIN_FAIL_WINDOW = 900
    LOGIN_FAIL_MAX = 8

    def _login_fail_key(ip: str, username: str) -> str:
        return f"{ip}:{(username or '').strip().lower()}"

    def _check_login_rate(key: str):
        now = time.time()
        cutoff = now - LOGIN_FAIL_WINDOW
        with app.state.login_fail_lock:
            store = app.state.login_fail
            if len(store) > 2000:
                expired_keys = [
                    k for k, ts in store.items()
                    if not ts or ts[-1] <= cutoff
                ]
                for k in expired_keys:
                    store.pop(k, None)
            recent = [t for t in store.get(key, []) if t > cutoff]
            if recent:
                store[key] = recent
            else:
                store.pop(key, None)
            if len(recent) >= LOGIN_FAIL_MAX:
                logger.warning("登录防爆破限流触发: %s", key)
                raise HTTPException(429, "登录失败次数过多，请 15 分钟后再试")

    def _record_login_fail(key: str):
        now = time.time()
        cutoff = now - LOGIN_FAIL_WINDOW
        with app.state.login_fail_lock:
            store = app.state.login_fail
            recent = [t for t in store.get(key, []) if t > cutoff]
            recent.append(now)
            store[key] = recent

    def _clear_login_fail(key: str):
        with app.state.login_fail_lock:
            app.state.login_fail.pop(key, None)

    @app.post("/api/auth/login")
    def login(req: LoginReq, request: Request):
        ip = _client_ip(request)
        key = _login_fail_key(ip, req.username)
        _check_login_rate(key)
        user = app.state.users.verify(req.username, req.password)
        if user is None:
            _record_login_fail(key)
            raise HTTPException(401, "用户名或密码错误")
        if user.get("disabled"):
            raise HTTPException(403, "账号已被禁用")
        _clear_login_fail(key)
        return {"access_token": issue_token(user["username"], user["role"]),
                "token_type": "bearer", "role": user["role"],
                "username": user["username"]}

    @app.post("/api/auth/password")
    def change_password(req: PasswordReq,
                        auth: dict = Depends(current_auth)):
        ok, msg = app.state.users.change_password(
            auth["username"], req.old_password, req.new_password)
        if not ok:
            raise HTTPException(400, msg)
        logger.info("改密成功: %s", auth["username"])
        return {"ok": True, "message": msg}

    @app.get("/health")
    def health():
        ready = getattr(app.state, "agent", None) is not None
        return {"status": "ok", "agent_ready": ready,
                "error": getattr(app.state, "agent_error", None),
                "spa": HAS_SPA}

    @app.get("/", response_class=HTMLResponse)
    def index():
        if HAS_SPA:
            return FileResponse(DIST / "index.html")
        return DEMO_HTML_PATH.read_text(encoding="utf-8")

    @app.post("/api/query")
    def query(req: QueryReq, request: Request,
              auth: dict = Depends(current_auth)):
        agent = app.state.agent
        agent_error = getattr(app.state, "agent_error", None)
        lock: threading.Lock = app.state.agent_lock
        store: HistoryStore = app.state.history
        ds_store: DatasourceStore = app.state.datasources
        question = req.question.strip()
        ds_id = req.datasource_id
        username = auth["username"]
        # 非 admin 只能用自己名下的数据源；admin 可用全部
        ds_owner = None if auth["role"] == "admin" else username

        def switch_datasource() -> Optional[str]:
            """在锁内切换数据源；返回 None=成功，否则返回错误信息。
            换库必须同步重置 Schema 缓存——表结构是上一个库的。"""
            if agent is None or not hasattr(agent, "db_tool"):
                return None
            if ds_id is None:
                # 回到 .env 默认数据源
                target_cfg = app.state.default_db_config
            else:
                ds = ds_store.get(ds_id, owner=ds_owner)
                if ds is None:
                    return "数据源不存在或无权访问"
                try:
                    password = DatasourceStore.decrypt(ds["password_enc"])
                except ValueError as e:
                    return str(e)
                target_cfg = _build_config_from_ds(ds, password)

            cur = agent.db_tool.config
            changed = (cur.host != target_cfg.host or
                       int(cur.port) != int(target_cfg.port) or
                       cur.database != target_cfg.database or
                       cur.username != target_cfg.username)
            if changed:
                agent.db_tool.disconnect()        # 断开旧库连接
                agent.db_tool.config = target_cfg
                agent.schema_cache = None         # Schema 属于上一个库
                agent.schema_map = None
                logger.info("数据源切换 -> %s:%s/%s",
                            target_cfg.host, target_cfg.port, target_cfg.database)
            return None

        def event_stream():
            events = []

            def push(ev: dict):
                events.append(ev)
                return sse(ev.get("type", "message"), ev)

            try:
                if agent is None:
                    yield push({"type": "error",
                                "message": f"Agent未初始化: {agent_error}"})
                else:
                    with lock:                      # 串行化，防执行历史交叉污染
                        err = switch_datasource()   # 锁内切库，与 run_stream 串行
                        if err:
                            yield push({"type": "error",
                                        "message": f"数据源错误: {err}"})
                        else:
                            for ev in agent.run_stream(question):
                                yield push(ev)
                # 终态由 run_stream 保证（finish/error）
            except Exception:
                logger.exception("查询流异常")
                yield push({"type": "error", "message": "查询服务异常，请稍后重试"})
            finally:
                # 落历史 + 结构化日志：有事件就存（含客户端中途断开的部分记录）
                if events:
                    try:
                        finish = next((e for e in reversed(events)
                                       if e.get("type") == "finish"), None)
                        sql_ev = next((e for e in events
                                       if e.get("type") == "sql"), None)
                        res_ev = next((e for e in events
                                       if e.get("type") == "result"), None)
                        store.save(
                            question=question,
                            answer=finish.get("answer") if finish else None,
                            status="success" if finish else "error",
                            steps=finish.get("steps") if finish else None,
                            elapsed_ms=finish.get("elapsed_ms") if finish else None,
                            sql=sql_ev.get("sql") if sql_ev else None,
                            row_count=res_ev.get("row_count") if res_ev else None,
                            events=events,
                            username=username,
                        )
                        append_query_log(question, events)   # jsonl 轨迹日志
                    except Exception as e:
                        logger.error("历史保存失败: %s", e)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # ================= 数据源管理（多数据源 NL2SQL，按账户隔离） =================
    def _build_config_from_ds(ds: dict, password: str):
        """数据源记录 → DatabaseConfig（查询切换用）"""
        from src.config import DatabaseConfig
        return DatabaseConfig(
            host=ds["host"], port=int(ds["port"]), database=ds["dbname"],
            username=ds["username"], password=password)

    def _ds_scope(auth: dict) -> Optional[str]:
        """数据源查询范围：admin→None(全部)，普通用户→自己的用户名"""
        return None if auth["role"] == "admin" else auth["username"]

    @app.get("/api/datasources")
    def datasource_list(auth: dict = Depends(current_auth)):
        # ★密码永不回显：列表只含掩码占位
        return {"items": app.state.datasources.list(owner=_ds_scope(auth))}

    @app.post("/api/datasources")
    def datasource_create(req: DatasourceReq, auth: dict = Depends(current_auth)):
        """添加数据源：先测试连通（连不上不入库），密码 Fernet 加密落库"""
        result = ds_test_connection(req.host, req.port, req.username,
                                    req.password, req.dbname)
        if not result["ok"]:
            raise HTTPException(400, result["message"])
        ds_id = app.state.datasources.create(
            name=req.name, host=req.host, port=req.port,
            username=req.username, password=req.password, dbname=req.dbname,
            owner=auth["username"])
        app.state.datasources.record_test(ds_id, True, result["message"])
        logger.info("数据源新增: %s@%s:%s/%s by %s",
                    req.username, req.host, req.port, req.dbname,
                    auth["username"])
        return {"id": ds_id, "ok": True, **result}

    @app.post("/api/datasources/{ds_id}/test")
    def datasource_test(ds_id: int, auth: dict = Depends(current_auth)):
        """重新测试已有数据源连通性（只能测自己的，admin 可测全部）"""
        ds = app.state.datasources.get(ds_id, owner=_ds_scope(auth))
        if ds is None:
            raise HTTPException(404, "数据源不存在或无权访问")
        try:
            password = DatasourceStore.decrypt(ds["password_enc"])
        except ValueError as e:
            raise HTTPException(400, str(e))
        result = ds_test_connection(ds["host"], ds["port"], ds["username"],
                                    password, ds["dbname"])
        app.state.datasources.record_test(ds_id, result["ok"], result["message"])
        return {"id": ds_id, **result}

    @app.delete("/api/datasources/{ds_id}")
    def datasource_delete(ds_id: int, auth: dict = Depends(current_auth)):
        if not app.state.datasources.delete(ds_id, owner=_ds_scope(auth)):
            raise HTTPException(404, "数据源不存在或无权访问")
        logger.info("数据源删除: id=%s by %s", ds_id, auth["username"])
        return {"ok": True}

    @app.post("/api/confirm")
    def confirm(req: ConfirmReq, auth: dict = Depends(current_auth)):
        """人工确认闸门：前端拿 sql_preview 里的 confirm_id 来批准/取消执行。
        SSE 是单向的——确认走独立 HTTP 通道，置位 Event 唤醒等待中的生成器。"""
        agent = app.state.agent
        if agent is None:
            raise HTTPException(400, "Agent未初始化")
        if not agent.confirm(req.confirm_id, req.approve):
            raise HTTPException(404, "确认令牌不存在或已过期")
        logger.info("确认回执: id=%s approve=%s by %s",
                    req.confirm_id, req.approve, auth["username"])
        return {"ok": True, "approved": req.approve}

    # ================= 查询历史（账户隔离 + 软删除 + admin 恢复） =================
    @app.get("/api/history")
    def history_list(page: int = 1, page_size: int = 10,
                     auth: dict = Depends(current_auth)):
        page = max(1, page)
        page_size = min(max(1, page_size), 50)
        is_admin = auth["role"] == "admin"
        items, total = app.state.history.list(
            page, page_size,
            username=None if is_admin else auth["username"],
            include_deleted=is_admin)      # admin 可见含已删（用户删了admin仍能看见）
        return {"items": items, "total": total,
                "page": page, "page_size": page_size,
                "role": auth["role"]}

    @app.get("/api/history/{hid}")
    def history_get(hid: int, auth: dict = Depends(current_auth)):
        is_admin = auth["role"] == "admin"
        detail = app.state.history.get(
            hid,
            username=None if is_admin else auth["username"],
            include_deleted=is_admin)
        if detail is None:
            raise HTTPException(404, "记录不存在")
        return detail

    @app.delete("/api/history/{hid}")
    def history_delete(hid: int, auth: dict = Depends(current_auth)):
        """软删除单条：普通用户只能删自己的；admin 删任意"""
        scope = None if auth["role"] == "admin" else auth["username"]
        if not app.state.history.delete(hid, username=scope):
            raise HTTPException(404, "记录不存在或无权删除")
        logger.info("历史删除(软): id=%s by %s", hid, auth["username"])
        return {"ok": True}

    @app.delete("/api/history")
    def history_clear(auth: dict = Depends(current_auth)):
        """清空"我的"历史（软删，admin 仍可见并可恢复）"""
        n = app.state.history.clear(auth["username"])
        logger.info("历史清空(软): user=%s 条数=%s", auth["username"], n)
        return {"ok": True, "cleared": n}

    @app.post("/api/history/{hid}/restore")
    def history_restore(hid: int, admin: dict = Depends(require_admin)):
        """恢复被删记录（仅 admin）"""
        if not app.state.history.restore(hid):
            raise HTTPException(404, "记录不存在")
        logger.info("历史恢复: id=%s by %s", hid, admin["username"])
        return {"ok": True}

    # ================= 一键建库（贴文本 → LLM提案 → 确认建库） =================
    class ProposeReq(BaseModel):
        content: str = Field(min_length=10, max_length=20000)

    class ApplyReq(BaseModel):
        content: str = Field(min_length=10, max_length=20000)
        proposal: dict                       # 前端确认过的提案原样回传

    @app.post("/api/schema/propose")
    def schema_propose(req: ProposeReq, auth: dict = Depends(current_auth)):
        """LLM 从文本生成表结构提案（只算不落库，供前端预览）"""
        agent = app.state.agent
        if agent is None or not hasattr(agent, "llm"):
            raise HTTPException(400, f"Agent未初始化: "
                           f"{getattr(app.state, 'agent_error', '')}")
        from src.schema_gen import propose_schema
        try:
            proposal = propose_schema(agent.llm, req.content)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except Exception:
            logger.exception("schema提案失败")
            raise HTTPException(500, "提案生成失败，请稍后重试")
        return {"proposal": proposal}

    @app.post("/api/schema/apply")
    def schema_apply(req: ApplyReq, auth: dict = Depends(current_auth)):
        """确认后建库：白名单DDL+参数化INSERT → 注册为该用户数据源"""
        from src.schema_gen import validate_proposal, build_ddl, make_db_name
        import pymysql

        ok, msg, clean = validate_proposal(req.proposal)
        if not ok:
            raise HTTPException(400, f"提案非法: {msg}")

        db_name = make_db_name(auth["username"])
        cfg = app.state.default_db_config
        if cfg is None:
            from src.config import DatabaseConfig
            cfg = DatabaseConfig()

        conn = None
        try:
            conn = pymysql.connect(
                host=cfg.host, port=int(cfg.port), user=cfg.username,
                password=cfg.password, charset="utf8mb4",
                connect_timeout=5, read_timeout=30)
            with conn.cursor() as cur:
                for sql, params in build_ddl(db_name, clean):
                    cur.execute(sql, params)
            conn.commit()
        except Exception:
            logger.exception("建库失败")
            raise HTTPException(500, "建库执行失败，请稍后重试")
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

        # 注册为用户数据源（密码=同一MySQL账号，Fernet加密落库）
        tables_n = len(clean["tables"])
        rows_n = sum(len(t["rows"]) for t in clean["tables"])
        ds_id = app.state.datasources.create(
            name=f"AI建库·{db_name[-14:]}", host=cfg.host, port=int(cfg.port),
            username=cfg.username, password=cfg.password, dbname=db_name,
            owner=auth["username"])
        app.state.datasources.record_test(
            ds_id, True, f"AI建库成功，{tables_n} 张表 / {rows_n} 行")
        logger.info("AI建库: %s by %s（%s表/%s行）",
                    db_name, auth["username"], tables_n, rows_n)
        return {"ok": True, "datasource_id": ds_id, "dbname": db_name,
                "tables": tables_n, "rows": rows_n}

    # ================= Admin 账号管理 =================
    @app.get("/api/admin/users")
    def admin_list_users(admin: dict = Depends(require_admin)):
        users = app.state.users.list_users()
        q_counts = {}
        ds_counts = {}
        try:
            with app.state.users._conn() as conn:
                for uname, cnt in conn.execute(
                    "SELECT username, COUNT(*) FROM query_history GROUP BY username"
                ).fetchall():
                    q_counts[uname] = cnt
                for owner, cnt in conn.execute(
                    "SELECT owner, COUNT(*) FROM datasources GROUP BY owner"
                ).fetchall():
                    ds_counts[owner] = cnt
        except Exception:
            logger.exception("统计账号查询数/数据源数失败")
        for u in users:
            u["query_count"] = q_counts.get(u["username"], 0)
            u["datasource_count"] = ds_counts.get(u["username"], 0)
        return {"items": users, "total": len(users)}

    @app.post("/api/admin/users")
    def admin_create_user(req: AdminCreateUserReq,
                          admin: dict = Depends(require_admin)):
        err = app.state.users.create_by_admin(req.username, req.password, req.role)
        if err:
            raise HTTPException(409 if err == "用户名已存在" else 400, err)
        uname = req.username.strip()
        logger.info("管理员创建账号: %s role=%s by %s", uname, req.role, admin["username"])
        return {"ok": True, "username": uname, "role": req.role}

    @app.patch("/api/admin/users/{username}/role")
    def admin_set_role(username: str, req: AdminRoleReq,
                       admin: dict = Depends(require_admin)):
        if username.strip() == admin["username"]:
            raise HTTPException(400, "不能修改自己的角色")
        ok, msg = app.state.users.set_role(username, req.role)
        if not ok:
            raise HTTPException(404 if msg == "用户不存在" else 400, msg)
        logger.info("管理员修改角色: %s -> %s by %s", username, req.role, admin["username"])
        return {"ok": True, "message": msg}

    @app.patch("/api/admin/users/{username}/status")
    def admin_set_status(username: str, req: AdminStatusReq,
                         admin: dict = Depends(require_admin)):
        if username.strip() == admin["username"] and req.disabled:
            raise HTTPException(400, "不能禁用当前登录的管理员账号")
        ok, msg = app.state.users.set_disabled(username, req.disabled)
        if not ok:
            raise HTTPException(404 if msg == "用户不存在" else 400, msg)
        logger.info("管理员变更状态: %s disabled=%s by %s",
                    username, req.disabled, admin["username"])
        return {"ok": True, "message": msg}

    @app.post("/api/admin/users/{username}/reset-password")
    def admin_reset_password(username: str, req: AdminResetPwdReq,
                             admin: dict = Depends(require_admin)):
        ok, msg = app.state.users.reset_password(username, req.new_password)
        if not ok:
            raise HTTPException(404 if msg == "用户不存在" else 400, msg)
        logger.info("管理员重置密码: %s by %s", username, admin["username"])
        return {"ok": True, "message": msg}

    @app.delete("/api/admin/users/{username}")
    def admin_delete_user(username: str,
                          admin: dict = Depends(require_admin)):
        if username.strip() == admin["username"]:
            raise HTTPException(400, "不能删除当前登录的管理员账号")
        ok, msg = app.state.users.delete_user(username)
        if not ok:
            raise HTTPException(404 if msg == "用户不存在" else 400, msg)
        logger.info("管理员删除账号: %s by %s", username, admin["username"])
        return {"ok": True, "message": msg}

    # ================= 静态资源（已构建的 Vue SPA） =================
    if HAS_SPA:
        app.mount("/assets", StaticFiles(directory=str(DIST / "assets")),
                  name="spa_assets")
        # 根目录静态文件（public/ 产物如 nl2.jpg）；注册在路由之后，不影响 /api
        app.mount("/", StaticFiles(directory=str(DIST), html=True),
                  name="spa_static")

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="127.0.0.1", port=8000, reload=True)
