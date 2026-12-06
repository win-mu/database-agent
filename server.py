"""
数据库Agent Web 服务：SSE 流式查询 + JWT 鉴权 + 查询历史

启动:  .venv\\Scripts\\python.exe server.py
页面:  http://127.0.0.1:8000/           （已构建 SPA 时出 Vue 应用，否则出 demo 页）
接口:  POST /api/auth/login             登录拿 JWT
       POST /api/query                  SSE 事件流（需 Authorization）
       GET  /api/history?page=1         查询历史列表（需鉴权）
       GET  /api/history/{id}           历史详情含完整事件回放（需鉴权）
       GET  /health                     探活（公开）

环境变量（均有默认值，开箱即跑）：
       NL2SQL_USERNAME / NL2SQL_PASSWORD   登录账号（默认 admin/admin123）
       NL2SQL_SECRET                       JWT 密钥（生产必改）
       HISTORY_DB                          历史库路径（默认 ./history.db）
"""
import json
import logging
import os
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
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


def default_agent_factory():
    """默认工厂：读取 .env 构建真实 Agent。失败抛异常，由 lifespan 捕获降级。"""
    from hello_agents import HelloAgentsLLM
    from src.config import DatabaseConfig
    from src.react_agent import DatabaseAgent

    llm = HelloAgentsLLM()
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
        # 查询历史 + 数据源（同一 SQLite 文件，线程安全：每次操作独立连接）
        db_path = os.getenv("HISTORY_DB", str(ROOT / "history.db"))
        app.state.history = HistoryStore(db_path)
        app.state.datasources = DatasourceStore(db_path)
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

    # ================= JWT =================
    def issue_token(username: str) -> str:
        payload = {
            "sub": username,
            "exp": datetime.utcnow() + timedelta(minutes=JWT_EXPIRE_MIN),
        }
        return pyjwt.encode(payload, JWT_SECRET, algorithm="HS256")

    def current_user(request: Request) -> str:
        """鉴权依赖：Bearer JWT → 用户名；失败 401"""
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise HTTPException(401, "未登录")
        try:
            payload = pyjwt.decode(auth[7:], JWT_SECRET, algorithms=["HS256"])
        except pyjwt.ExpiredSignatureError:
            raise HTTPException(401, "登录已过期")
        except Exception:
            raise HTTPException(401, "无效令牌")
        return payload.get("sub", "")

    # ================= 路由 =================
    @app.post("/api/auth/login")
    def login(req: LoginReq):
        if req.username != AUTH_USERNAME or req.password != AUTH_PASSWORD:
            raise HTTPException(401, "用户名或密码错误")
        return {"access_token": issue_token(req.username),
                "token_type": "bearer", "role": "admin"}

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
              user: str = Depends(current_user)):
        agent = app.state.agent
        agent_error = getattr(app.state, "agent_error", None)
        lock: threading.Lock = app.state.agent_lock
        store: HistoryStore = app.state.history
        ds_store: DatasourceStore = app.state.datasources
        question = req.question.strip()
        ds_id = req.datasource_id

        def switch_datasource() -> Optional[str]:
            """在锁内切换数据源；返回 None=成功，否则返回错误信息。
            换库必须同步重置 Schema 缓存——表结构是上一个库的。"""
            if agent is None or not hasattr(agent, "db_tool"):
                return None
            if ds_id is None:
                # 回到 .env 默认数据源
                target_cfg = app.state.default_db_config
            else:
                ds = ds_store.get(ds_id)
                if ds is None:
                    return "数据源不存在"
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
            except Exception as e:
                logger.exception("查询流异常")
                yield push({"type": "error", "message": f"服务异常: {e}"})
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

    # ================= 数据源管理（多数据源 NL2SQL） =================
    def _build_config_from_ds(ds: dict, password: str):
        """数据源记录 → DatabaseConfig（查询切换用）"""
        from src.config import DatabaseConfig
        return DatabaseConfig(
            host=ds["host"], port=int(ds["port"]), database=ds["dbname"],
            username=ds["username"], password=password)

    @app.get("/api/datasources")
    def datasource_list(user: str = Depends(current_user)):
        # ★密码永不回显：列表只含掩码占位
        return {"items": app.state.datasources.list()}

    @app.post("/api/datasources")
    def datasource_create(req: DatasourceReq, user: str = Depends(current_user)):
        """添加数据源：先测试连通（连不上不入库），密码 Fernet 加密落库"""
        result = ds_test_connection(req.host, req.port, req.username,
                                    req.password, req.dbname)
        if not result["ok"]:
            raise HTTPException(400, result["message"])
        ds_id = app.state.datasources.create(
            name=req.name, host=req.host, port=req.port,
            username=req.username, password=req.password, dbname=req.dbname)
        app.state.datasources.record_test(ds_id, True, result["message"])
        logger.info("数据源新增: %s@%s:%s/%s by %s",
                    req.username, req.host, req.port, req.dbname, user)
        return {"id": ds_id, "ok": True, **result}

    @app.post("/api/datasources/{ds_id}/test")
    def datasource_test(ds_id: int, user: str = Depends(current_user)):
        """重新测试已有数据源连通性"""
        ds = app.state.datasources.get(ds_id)
        if ds is None:
            raise HTTPException(404, "数据源不存在")
        try:
            password = DatasourceStore.decrypt(ds["password_enc"])
        except ValueError as e:
            raise HTTPException(400, str(e))
        result = ds_test_connection(ds["host"], ds["port"], ds["username"],
                                    password, ds["dbname"])
        app.state.datasources.record_test(ds_id, result["ok"], result["message"])
        return {"id": ds_id, **result}

    @app.delete("/api/datasources/{ds_id}")
    def datasource_delete(ds_id: int, user: str = Depends(current_user)):
        if not app.state.datasources.delete(ds_id):
            raise HTTPException(404, "数据源不存在")
        logger.info("数据源删除: id=%s by %s", ds_id, user)
        return {"ok": True}

    @app.post("/api/confirm")
    def confirm(req: ConfirmReq, user: str = Depends(current_user)):
        """人工确认闸门：前端拿 sql_preview 里的 confirm_id 来批准/取消执行。
        SSE 是单向的——确认走独立 HTTP 通道，置位 Event 唤醒等待中的生成器。"""
        agent = app.state.agent
        if agent is None:
            raise HTTPException(400, "Agent未初始化")
        if not agent.confirm(req.confirm_id, req.approve):
            raise HTTPException(404, "确认令牌不存在或已过期")
        logger.info("确认回执: id=%s approve=%s by %s",
                    req.confirm_id, req.approve, user)
        return {"ok": True, "approved": req.approve}

    @app.get("/api/history")
    def history_list(page: int = 1, page_size: int = 10,
                     user: str = Depends(current_user)):
        page = max(1, page)
        page_size = min(max(1, page_size), 50)
        items, total = app.state.history.list(page, page_size)
        return {"items": items, "total": total,
                "page": page, "page_size": page_size}

    @app.get("/api/history/{hid}")
    def history_get(hid: int, user: str = Depends(current_user)):
        detail = app.state.history.get(hid)
        if detail is None:
            raise HTTPException(404, "记录不存在")
        return detail

    # ================= 静态资源（已构建的 Vue SPA） =================
    if HAS_SPA:
        app.mount("/assets", StaticFiles(directory=str(DIST / "assets")),
                  name="spa_assets")

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="127.0.0.1", port=8000, reload=True)
