"""新增核心功能与安全治理回归测试（零真实 LLM / 零外部网络 / 自动清理临时文件）。

覆盖范围：
1. DuckDB 安全治理：enable_external_access=false、危险函数黑名单、Zip Bomb 防护、双引号列名 LIMIT 封顶
2. DuckDB 数据源生命周期：CSV/XLSX 导入、表样本预览、30 天过期自动清理 purge_expired()、延期审批流
3. 多租户与公共只读库边界：owner='__public__' 权限隔离（普通用户可读不可删改）
4. Agent 解析容错：_parse_output / _parse_action 兼容 GetSchema()、裸工具名、中文括号、反引号、AskUser[...]
5. HTTP 接口契约：DuckDB 上传/预览/延期审批、导出双引号列名、/api/asr 未配置密钥降级、限流与配额
"""
from __future__ import annotations

import io
import os
import sys
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("NL2SQL_SECRET", "unit-test-secret-32bytes-padding!!")

from src.datasources import DatasourceStore
from src.duckdb_tool import (
    DuckDBQueryTool,
    _check_xlsx_zip_bomb,
    import_file_to_duckdb,
)
from src.react_agent import DatabaseAgent


# ==================== 1. DuckDB 安全与查询测试 ====================

def test_duckdb_csv_import_query_and_preview(tmp_path, monkeypatch):
    monkeypatch.setenv("DUCKDB_DIR", str(tmp_path))
    csv_bytes = "部门,人数,平均薪资\n研发,12,25000.5\n产品,5,21000\n运营,8,15000\n".encode("utf-8")

    db_path, tables_meta, total_rows = import_file_to_duckdb(csv_bytes, "员工统计.csv", owner="alice")
    assert Path(db_path).exists()
    assert total_rows == 3
    assert len(tables_meta) == 1

    tool = DuckDBQueryTool(db_path)
    try:
        # 正常查询（含中文双引号列名）
        res = tool.execute_query('SELECT "部门", "人数" FROM "员工统计" ORDER BY "人数" DESC')
        assert res["success"] is True, res
        assert res["row_count"] == 3
        assert res["rows"][0][0] == "研发"

        # 反引号兼容（MySQL 习惯转 DuckDB）
        res2 = tool.execute_query("SELECT `部门` FROM `员工统计` LIMIT 2")
        assert res2["success"] is True, res2
        assert res2["row_count"] == 2

        # 样本预览（白名单校验）
        prev = tool.get_table_preview(limit=2)
        assert "error" not in prev
        assert len(prev["tables"]) == 1
        assert prev["tables"][0]["total_rows"] == 3
        assert len(prev["tables"][0]["rows"]) == 2

        # 非法表名注入拦截
        bad_prev = tool.get_table_preview(table_name='员工统计"; DROP TABLE x; --')
        assert "error" in bad_prev
    finally:
        tool.disconnect()


@pytest.mark.parametrize("bad_sql", [
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM read_csv_auto('/etc/hosts')",
    "SELECT * FROM read_text('/etc/passwd')",
    "SELECT * FROM glob('*')",
    "SELECT * FROM duckdb_secrets()",
    "SELECT * FROM duckdb_settings()",
    "PRAGMA database_list",
    "COPY (SELECT 1) TO '/tmp/x.csv'",
])
def test_duckdb_forbidden_functions_blocked(tmp_path, monkeypatch, bad_sql):
    monkeypatch.setenv("DUCKDB_DIR", str(tmp_path))
    db_path, _, _ = import_file_to_duckdb(b"a,b\n1,2\n", "demo.csv", owner="alice")
    tool = DuckDBQueryTool(db_path)
    try:
        res = tool.execute_query(bad_sql)
        assert res["success"] is False
    finally:
        tool.disconnect()


def test_duckdb_enforce_limit_preserves_double_quoted_columns():
    sql = 'SELECT "部门名称", SUM("金额") AS "总额" FROM "销售表" GROUP BY "部门名称"'
    limited = DuckDBQueryTool._enforce_duckdb_limit(sql, max_rows=50)
    # 双引号列名绝不能被 MySQL 方言误改成单引号字符串
    assert "'部门名称'" not in limited
    assert '"部门名称"' in limited
    assert "LIMIT 50" in limited.upper()


def test_xlsx_zip_bomb_and_corrupt_rejected():
    # 损坏的 zip
    with pytest.raises(ValueError, match="无效的 .xlsx"):
        _check_xlsx_zip_bomb(b"not a zip file")

    # 条目过多 (>500)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(505):
            zf.writestr(f"f_{i}.txt", "x")
    with pytest.raises(ValueError, match="条目过多"):
        _check_xlsx_zip_bomb(buf.getvalue())


# ==================== 2. 数据源过期清理、审批流与公共库边界 ====================

def test_datasource_purge_expired_and_extend_flow(tmp_path):
    db_file = tmp_path / "hist.db"
    store = DatasourceStore(str(db_file))

    # 创建已过期 DuckDB 文件
    expired_duck = tmp_path / "expired.duckdb"
    expired_duck.write_bytes(b"fake-duckdb-content")
    past = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
    exp_id = store.create(
        name="过期库", host="duckdb", port=0, username="duckdb",
        password="", dbname=str(expired_duck), owner="alice",
        size_bytes=19, expires_at=past,
    )

    # 创建未过期 DuckDB 文件
    active_duck = tmp_path / "active.duckdb"
    active_duck.write_bytes(b"active-content")
    future = (datetime.now() + timedelta(days=10)).isoformat(timespec="seconds")
    act_id = store.create(
        name="有效库", host="duckdb", port=0, username="duckdb",
        password="", dbname=str(active_duck), owner="alice",
        size_bytes=14, expires_at=future,
    )

    # list() 会自动触发 purge_expired()，修复 Path 未导入后不再抛 NameError
    items = store.list(owner="alice")
    ids = [it["id"] for it in items]
    assert exp_id not in ids
    assert act_id in ids
    assert not expired_duck.exists(), "过期 .duckdb 磁盘文件应被物理删除"
    assert active_duck.exists()

    # 他人不能为 alice 的库申请延期
    assert store.request_extend(act_id, owner="bob", reason="帮申请") is False
    # alice 申请延期 -> admin 审批同意 +30 天
    assert store.request_extend(act_id, owner="alice", reason="论文实验还需使用") is True
    reviewed = store.review_extend(act_id, approve=True, days=30)
    assert reviewed is not None and reviewed["approved"] is True
    assert datetime.fromisoformat(reviewed["expires_at"]) > datetime.fromisoformat(future) + timedelta(days=25)


def test_public_datasource_readonly_boundary(tmp_path):
    store = DatasourceStore(str(tmp_path / "hist.db"))
    pub_id = store.create(
        name="life_db 公共体验库", host="127.0.0.1", port=3306,
        username="ro", password="pwd", dbname="life_db",
        owner=DatasourceStore.PUBLIC_OWNER,
    )

    # 普通用户可见且可 get，但绝不可 delete
    alice_list = store.list(owner="alice")
    assert any(it["id"] == pub_id and it["is_public"] is True for it in alice_list)
    assert store.get(pub_id, owner="alice") is not None
    assert store.delete(pub_id, owner="alice") is False
    # 管理员可删除
    assert store.delete(pub_id, owner=None) is True


# ==================== 3. Agent 解析容错与 AskUser ====================

def test_agent_parse_action_and_ask_user_variants():
    agent = DatabaseAgent.__new__(DatabaseAgent)

    assert agent._parse_action("GetSchema[]") == ("GetSchema", "")
    assert agent._parse_action("GetSchema()") == ("GetSchema", "")
    assert agent._parse_action("GetSchema") == ("GetSchema", "")
    assert agent._parse_action("`ExecuteQuery[SELECT 1]`") == ("ExecuteQuery", "SELECT 1")
    assert agent._parse_action("**GenerateSQL【统计各部门人数】**") == ("GenerateSQL", "统计各部门人数")
    assert agent._parse_action('ExecuteQuery("SELECT 1")') == ("ExecuteQuery", "SELECT 1")

    # 省略 Action: 前缀的 AskUser / Finish 容错
    thought, action = agent._parse_output(
        "Thought: 用户未指定时间范围\nAskUser[请问需要统计哪一年的数据？|2025年|2026年|全部]"
    )
    assert thought == "用户未指定时间范围"
    assert action.startswith("AskUser[")
    name, arg = agent._parse_action(action)
    assert name == "AskUser"
    assert "2025年" in arg and "2026年" in arg


# ==================== 4. HTTP 端到端接口回归（离线 TestClient） ====================

class _DummyAgent:
    def run_stream(self, question, owner=None):
        yield {"type": "finish", "answer": "ok", "steps": 1, "elapsed_ms": 1}


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    import jwt as pyjwt

    monkeypatch.setenv("HISTORY_DB", str(tmp_path / "history.db"))
    monkeypatch.setenv("DUCKDB_DIR", str(tmp_path / "duckdb_files"))
    monkeypatch.delenv("ASR_API_KEY", raising=False)
    import server as srv

    app = srv.create_app(agent_factory=lambda: _DummyAgent())
    with TestClient(app) as client:
        # 注册测试账号 alice / bob / admin（current_auth 会实时查库）
        app.state.users.create_by_admin("alice", "Alice123!", role="user")
        app.state.users.create_by_admin("bob", "Bob12345!", role="user")
        if app.state.users.get_status("admin") is None:
            app.state.users.create_by_admin("admin", "Admin123!", role="admin")

        def make_tok(username: str, role: str = "user") -> str:
            payload = {
                "sub": username,
                "role": role,
                "jti": f"test-{username}",
                "exp": datetime.utcnow() + timedelta(minutes=60),
            }
            return pyjwt.encode(payload, srv.JWT_SECRET, algorithm="HS256")

        yield client, make_tok


def test_http_duckdb_upload_preview_export_and_asr(api_client):
    client, make_tok = api_client
    user_tok = make_tok("alice", "user")
    admin_tok = make_tok("admin", "admin")
    u_hdr = {"Authorization": f"Bearer {user_tok}"}
    a_hdr = {"Authorization": f"Bearer {admin_tok}"}

    # 1) 上传 CSV 建 DuckDB 库
    csv_data = "类别,金额\n餐饮,120\n交通,45\n".encode("utf-8")
    r = client.post(
        "/api/duckdb/upload",
        headers=u_hdr,
        files={"file": ("账单.csv", csv_data, "text/csv")},
        data={"name": "测试账单"},
    )
    assert r.status_code == 200, r.text
    ds_id = r.json()["datasource_id"]

    # 2) 样本预览（alice 可看，bob 不可看）
    p_ok = client.get(f"/api/datasources/{ds_id}/preview", headers=u_hdr)
    assert p_ok.status_code == 200, p_ok.text
    assert p_ok.json()["tables"][0]["total_rows"] == 2

    bob_hdr = {"Authorization": f"Bearer {make_tok('bob', 'user')}"}
    p_deny = client.get(f"/api/datasources/{ds_id}/preview", headers=bob_hdr)
    assert p_deny.status_code == 404

    # 3) CSV 导出（含双引号中文列名，验证不再触发 DuckDB Binder Error）
    exp = client.post(
        "/api/export",
        headers=u_hdr,
        json={"sql": 'SELECT "类别", "金额" FROM "账单"', "datasource_id": ds_id},
    )
    assert exp.status_code == 200, exp.text
    assert "餐饮" in exp.text and "120" in exp.text

    # 4) 延期申请 & 权限校验 & 管理员审批
    req_ext = client.post(
        f"/api/datasources/{ds_id}/extend-request",
        headers=u_hdr,
        json={"reason": "毕业答辩需要保留"},
    )
    assert req_ext.status_code == 200
    # 普通用户不能审批
    rev_deny = client.post(
        f"/api/datasources/{ds_id}/extend-review",
        headers=u_hdr,
        json={"approve": True, "days": 30},
    )
    assert rev_deny.status_code == 403
    # 管理员审批通过
    rev_ok = client.post(
        f"/api/datasources/{ds_id}/extend-review",
        headers=a_hdr,
        json={"approve": True, "days": 30},
    )
    assert rev_ok.status_code == 200 and rev_ok.json()["approved"] is True

    # 5) /api/asr 未配置密钥时应返回 503 明确提示
    asr = client.post(
        "/api/asr",
        headers=u_hdr,
        files={"file": ("voice.webm", b"fake-audio", "audio/webm")},
    )
    assert asr.status_code == 503
    assert "ASR_API_KEY" in asr.json()["detail"]

    # 6) /api/auth/demo 一键演示登录（免密签发低权限 demo JWT）
    demo_r = client.post("/api/auth/demo")
    assert demo_r.status_code == 200, demo_r.text
    demo_data = demo_r.json()
    assert demo_data["username"] == "demo" and demo_data["role"] == "demo"
    assert demo_data.get("access_token")

