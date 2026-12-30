"""
数据库Agent助手 - 测试脚本
用于测试各个组件的功能
"""
from dotenv import load_dotenv
from hello_agents import HelloAgentsLLM

from src.react_agent import DatabaseAgent
from src.config import DatabaseConfig
from src.tools import DatabaseQueryTool, SQLGeneratorTool, validate_sql

load_dotenv()


def test_database_connection():
    """测试数据库连接"""
    print("=" * 60)
    print("测试1: 数据库连接")
    print("=" * 60)

    db_config = DatabaseConfig()

    if not db_config.validate():
        print("❌ 数据库配置不完整")
        return False

    # 连接串脱敏，避免密码打印到终端/日志
    print(f"配置信息: {db_config.username}/****@{db_config.host}:{db_config.port}/{db_config.database}")

    db_tool = DatabaseQueryTool(db_config)

    if db_tool.connect():
        print("✅ 数据库连接成功")
        schema_info = db_tool.get_schema_info()
        print("\n数据库表结构:")
        print(schema_info)
        db_tool.disconnect()
        return True
    else:
        print("❌ 数据库连接失败")
        return False


def test_sql_validation():
    """测试SQL校验（词边界匹配，不再误伤 UPDATED_AT 等列名）"""
    print("\n" + "=" * 60)
    print("测试2: SQL校验")
    print("=" * 60)

    cases = [
        # (sql, 期望通过)
        ("SELECT * FROM EMPLOYEES", True),
        ("SELECT ID, CREATED_AT, UPDATED_AT FROM EMPLOYEES", True),   # 列名含关键字子串，应通过
        ("SELECT * FROM EMPLOYEES WHERE NAME = 'DROP'", True),        # 字符串字面量，应通过
        ("WITH T AS (SELECT 1 FROM DUAL) SELECT * FROM T", True),
        ("DROP TABLE EMPLOYEES", False),
        ("DELETE FROM EMPLOYEES", False),
        ("SELECT * FROM EMPLOYEES; DROP TABLE EMPLOYEES", False),     # 多语句，应拒绝
        ("UPDATE EMPLOYEES SET SALARY = 0", False),
        # ── AST 层新增用例 ──
        ("INSERT INTO EMPLOYEES VALUES (1, 'x')", False),             # DML，AST白名单拦截
        ("SELECT (( FROM WHERE", False),                              # 语法残缺，解析失败拒绝(fail closed)
        ("SELECT * FROM EMPLOYEES WHERE COALESCE(SALARY, 0) > 5000", True),  # MySQL方言函数应放行
        ("SELECT * FROM EMPLOYEES WHERE DATE_FORMAT(HIRE_DATE, '%Y-%m-%d') > '2020-01-01'", True),
        ("SELECT * FROM EMPLOYEES LIMIT 10", True),          # 已带上限应放行
    ]

    all_passed = True
    for sql, expected in cases:
        passed, msg = validate_sql(sql)
        ok = passed == expected
        all_passed = all_passed and ok
        status = "✅" if ok else "❌"
        print(f"{status} 期望{'通过' if expected else '拒绝'} | {msg} | {sql}")

    if all_passed:
        print("✅ SQL校验测试全部通过")
    else:
        print("❌ SQL校验测试存在失败项")
    return all_passed


class FakeLLM:
    """离线假LLM：按脚本顺序应答，SQL生成提示词单独处理。
    模块级共享——ReAct循环测试与SSE流测试复用。"""
    model = "fake-model"

    def __init__(self, script):
        self.script = script
        self.calls = 0

    def invoke(self, messages, **kwargs):
        # SQL生成提示词（system角色）单独应答
        if any("SQL查询生成助手" in (m.get("content") or "") for m in messages):
            class R:
                content = "SELECT NAME, SALARY FROM EMPLOYEES"
            return R()
        resp = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        class R:
            pass
        r = R()
        r.content = resp
        return r


def test_react_loop():
    """离线测试ReAct循环（mock LLM，不依赖数据库和真实API）"""
    print("\n" + "=" * 60)
    print("测试3: ReAct循环(离线)")
    print("=" * 60)

    try:
        cfg = DatabaseConfig(
            host="localhost", port=3306, database="nl2sql",
            username="root", password="tiger"
        )

        # 场景1: 正常流程 GetSchema -> GenerateSQL -> ExecuteQuery -> Finish
        script = [
            "Thought: 先获取表结构\nAction: GetSchema[]",
            "Thought: 生成SQL\nAction: GenerateSQL[查询所有员工的姓名和工资]",
            "Thought: 执行查询\nAction: ExecuteQuery[生成的SQL: SELECT NAME, SALARY FROM EMPLOYEES]",
            "Thought: 拿到结果了\nFinish[共查询到员工姓名与工资数据]",
        ]
        agent = DatabaseAgent(name="OfflineTest", llm=FakeLLM(script), db_config=cfg, max_steps=8)
        result = agent.run("查询所有员工的姓名和工资")
        assert result == "共查询到员工姓名与工资数据", f"正常流程失败: {result!r}"
        print("✅ 场景1 通过: 正常四步流程")

        # 场景2: LLM 不按格式输出 -> 纠错观察 -> 恢复
        script2 = [
            "抱歉，我不知道该怎么做。",
            "Action: Finish[最终答案A]",
        ]
        agent.llm = FakeLLM(script2)
        result2 = agent.run("随便问点什么")
        assert result2 == "最终答案A", f"格式纠错失败: {result2!r}"
        print("✅ 场景2 通过: 格式错误自动纠错")

        # 场景3: 危险SQL在执行端被拦截
        inj = agent._execute_query("DROP TABLE EMPLOYEES")
        assert "失败" in inj and "SELECT" in inj, f"危险SQL未拦截: {inj!r}"
        print("✅ 场景3 通过: 执行端拦截危险SQL")

        # 场景4: 步数耗尽兜底
        agent.llm = FakeLLM(["Thought: 想想\nAction: GetSchema[]"] * 20)
        result4 = agent.run("永远做不完")
        assert "无法在限定步数" in result4, f"步数耗尽兜底失败: {result4!r}"
        print("✅ 场景4 通过: 步数耗尽兜底")

        return True
    except Exception as e:
        print(f"❌ ReAct循环测试失败: {e}")
        return False


def test_sql_generation():
    """测试SQL生成功能（需要真实LLM API）"""
    print("\n" + "=" * 60)
    print("测试4: SQL生成")
    print("=" * 60)

    try:
        llm = HelloAgentsLLM()

        sql_generator = SQLGeneratorTool(llm)

        test_queries = [
            "查询所有员工信息",
            "查询工资大于5000的员工",
            "统计各部门的员工数量"
        ]

        for query in test_queries:
            print(f"\n自然语言: {query}")
            sql = sql_generator.generate_sql(query, "表 EMPLOYEES: ID (NUMBER), NAME (VARCHAR2), SALARY (NUMBER), DEPARTMENT (VARCHAR2)")
            print(f"生成的SQL: {sql}")

            is_valid, msg = sql_generator.validate_sql(sql)
            print(f"验证结果: {msg}")

        return True
    except Exception as e:
        print(f"❌ SQL生成测试失败: {e}")
        return False


def test_agent_query():
    """测试Agent查询功能（需要真实LLM API和数据库）"""
    print("\n" + "=" * 60)
    print("测试5: Agent查询")
    print("=" * 60)

    try:
        llm = HelloAgentsLLM()

        db_config = DatabaseConfig()

        if not db_config.validate():
            print("❌ 数据库配置不完整")
            return False

        agent = DatabaseAgent(
            name="TestAgent",
            llm=llm,
            db_config=db_config,
            max_steps=8
        )

        test_query = "查询所有员工的信息"
        print(f"\n测试查询: {test_query}")
        result = agent.run(test_query)
        print(f"\n查询结果:\n{result}")

        return True
    except Exception as e:
        print(f"❌ Agent查询测试失败: {e}")
        return False


def test_sse_stream():
    """测试 SSE 流式接口（FakeLLM + TestClient，不起真实网络/数据库）"""
    print("\n" + "=" * 60)
    print("测试6: SSE流式接口(离线)")
    print("=" * 60)

    try:
        import os
        import tempfile
        from fastapi.testclient import TestClient
        from server import create_app

        script = [
            "Thought: 先获取表结构\nAction: GetSchema[]",
            "Thought: 生成SQL\nAction: GenerateSQL[查询员工]",
            "Thought: 执行查询\nAction: ExecuteQuery[生成的SQL: SELECT NAME FROM EMPLOYEES]",
            "Thought: 完成\nFinish[查询到员工数据]",
        ]
        cfg = DatabaseConfig(host="localhost", port=3306, database="nl2sql",
                             username="root", password="tiger")

        def factory():
            return DatabaseAgent(name="SSETest", llm=FakeLLM(script),
                                 db_config=cfg, max_steps=8)

        # 历史库指向临时文件，避免污染项目目录
        os.environ["HISTORY_DB"] = tempfile.mktemp(suffix=".db")

        # ── 正常路径 ──
        app = create_app(agent_factory=factory)
        with TestClient(app) as client:
            h = client.get("/health").json()
            assert h["agent_ready"] is True, f"health异常: {h}"

            # 先登录拿JWT（接口已加鉴权）
            lr = client.post("/api/auth/login",
                             json={"username": "admin", "password": "admin123"})
            assert lr.status_code == 200, lr.text
            headers = {"Authorization": f"Bearer {lr.json()['access_token']}"}

            resp = client.post("/api/query", json={"question": "查询员工"},
                               headers=headers)
            assert resp.status_code == 200, resp.text
            assert resp.headers["content-type"].startswith("text/event-stream")
            body = resp.text
            assert "event: step_start" in body, "缺少 step_start"
            assert "event: finish" in body, "缺少 finish 终态"
            assert "event: sql" in body, "缺少 sql 事件"
            # 每条 data 行都是合法 JSON
            import json as _json
            datas = [l[6:] for l in body.split("\n") if l.startswith("data: ")]
            events = [_json.loads(d) for d in datas]
            assert events[-1]["type"] == "finish", "finish 必须是最后一条"
            assert "elapsed_ms" in events[-1]
            print(f"✅ 正常路径: {len(events)}条事件, 终态finish, 全部JSON合法")

        # ── Agent未就绪降级路径 ──
        def broken_factory():
            raise RuntimeError("模拟配置缺失")

        app2 = create_app(agent_factory=broken_factory)
        with TestClient(app2) as client:
            h = client.get("/health").json()
            assert h["agent_ready"] is False
            lr = client.post("/api/auth/login",
                             json={"username": "admin", "password": "admin123"})
            headers = {"Authorization": f"Bearer {lr.json()['access_token']}"}
            resp = client.post("/api/query", json={"question": "任意"},
                               headers=headers)
            assert "Agent未初始化" in resp.text, resp.text
            print("✅ 降级路径: Agent未就绪时返回error终态")

        # ── 参数校验 ──
        with TestClient(app) as client:
            lr = client.post("/api/auth/login",
                             json={"username": "admin", "password": "admin123"})
            headers = {"Authorization": f"Bearer {lr.json()['access_token']}"}
            r = client.post("/api/query", json={"question": ""}, headers=headers)
            assert r.status_code == 422, f"空问题应422, 实际{r.status_code}"
            print("✅ 参数校验: 空问题返回422")

        return True
    except Exception as e:
        print(f"❌ SSE测试失败: {e}")
        return False


def test_auth_and_history():
    """测试 JWT 鉴权与查询历史（离线）"""
    print("\n" + "=" * 60)
    print("测试8: JWT鉴权与查询历史(离线)")
    print("=" * 60)

    try:
        import os
        import tempfile
        from fastapi.testclient import TestClient
        from server import create_app

        script = [
            "Thought: 取表结构\nAction: GetSchema[]",
            "Thought: 生成SQL\nAction: GenerateSQL[查员工]",
            "Thought: 执行\nAction: ExecuteQuery[生成的SQL: SELECT NAME FROM EMPLOYEES]",
            "Thought: 完成\nFinish[共查到数据]",
        ]
        cfg = DatabaseConfig(host="localhost", port=3306, database="nl2sql",
                             username="root", password="tiger")

        def factory():
            return DatabaseAgent(name="AuthTest", llm=FakeLLM(script),
                                 db_config=cfg, max_steps=8)

        os.environ["HISTORY_DB"] = tempfile.mktemp(suffix=".db")
        os.environ["QUERY_LOG"] = tempfile.mktemp(suffix=".jsonl")   # 结构化日志指向临时文件
        app = create_app(agent_factory=factory)

        with TestClient(app) as client:
            # 1) 未登录访问受保护接口 → 401
            r = client.get("/api/history")
            assert r.status_code == 401, f"未登录应401, 实际{r.status_code}"
            r = client.post("/api/query", json={"question": "x"})
            assert r.status_code == 401, f"未登录查询应401"
            print("✅ 未登录: history/query 均401")

            # 2) 错误密码 → 401
            r = client.post("/api/auth/login",
                            json={"username": "admin", "password": "wrong"})
            assert r.status_code == 401
            print("✅ 错误密码: 401")

            # 3) 无效token → 401
            r = client.get("/api/history",
                           headers={"Authorization": "Bearer fake.token.here"})
            assert r.status_code == 401
            print("✅ 无效令牌: 401")

            # 4) 正常登录 → 查询 → 历史可见
            lr = client.post("/api/auth/login",
                             json={"username": "admin", "password": "admin123"})
            assert lr.status_code == 200
            headers = {"Authorization": f"Bearer {lr.json()['access_token']}"}

            resp = client.post("/api/query", json={"question": "查询员工数据"},
                               headers=headers)
            assert resp.status_code == 200 and "event: finish" in resp.text

            hl = client.get("/api/history", headers=headers)
            assert hl.status_code == 200
            d = hl.json()
            assert d["total"] >= 1, "查询后历史应有记录"
            item = d["items"][0]
            assert item["status"] == "success"
            assert item["question"] == "查询员工数据"
            assert item["answer"] == "共查到数据"
            assert item["sql"] is not None, "历史应记录SQL"
            print(f"✅ 查询历史落库: total={d['total']}, status={item['status']}, "
                  f"steps={item['steps']}")

            # 5) 详情含完整事件回放
            hid = item["id"]
            detail = client.get(f"/api/history/{hid}", headers=headers).json()
            assert isinstance(detail["events"], list) and len(detail["events"]) >= 4
            types = [e["type"] for e in detail["events"]]
            assert "finish" in types
            print(f"✅ 历史详情: {len(detail['events'])}条事件可回放")

            # 6) 不存在的记录 → 404
            r = client.get("/api/history/999999", headers=headers)
            assert r.status_code == 404
            print("✅ 不存在记录: 404")

            # 7) 结构化日志 jsonl（千问采纳项④）
            import json as _json
            log_path = os.environ["QUERY_LOG"]
            assert os.path.exists(log_path), "jsonl日志未生成"
            with open(log_path, encoding="utf-8") as f:
                lines = [_json.loads(l) for l in f if l.strip()]
            assert len(lines) >= 1
            rec = lines[-1]
            assert rec["question"] == "查询员工数据"
            assert rec["status"] == "success" and rec["steps"] >= 4
            assert rec["sql"] is not None
            assert isinstance(rec["events"], list)
            print(f"✅ 结构化日志: jsonl {len(lines)}条, 字段齐全(question/steps/sql/events)")

        return True
    except Exception as e:
        print(f"❌ 鉴权/历史测试失败: {e}")
        return False


def test_row_limit():
    """测试 AST 强制行数上限（千问采纳项③）"""
    print("\n" + "=" * 60)
    print("测试7: 强制行数上限(离线)")
    print("=" * 60)

    try:
        from src.tools import enforce_row_limit

        # 1) 无上限 → 自动补 LIMIT 100（MySQL语法）
        s1 = enforce_row_limit("SELECT * FROM EMPLOYEES")
        assert s1.upper().endswith("LIMIT 100"), s1
        print(f"✅ 无上限自动补: {s1}")

        # 2) 子查询里已有 LIMIT → 最外层仍须强制补 LIMIT 100（防止子查询绕过外层保护）
        s2 = enforce_row_limit("SELECT * FROM (SELECT * FROM T LIMIT 10) X")
        assert s2.upper().endswith("LIMIT 100"), s2
        print("✅ 子查询不绕过外层 LIMIT 100")

        # 2b) 外层 LIMIT 超出上限 → 自动封顶为 LIMIT 100
        s2b = enforce_row_limit("SELECT * FROM T LIMIT 999999")
        assert s2b.upper().endswith("LIMIT 100"), s2b
        print("✅ 超大 LIMIT 自动封顶为 100")

        # 3) 显式 LIMIT → 原样返回
        raw3 = "SELECT * FROM T LIMIT 5"
        s3 = enforce_row_limit(raw3)
        assert s3 == raw3, s3
        print("✅ 显式LIMIT原样返回")

        # 4) 解析失败 → 原样返回不炸
        s4 = enforce_row_limit("SELECT (( FROM WHERE")
        assert isinstance(s4, str) and "LIMIT" not in s4.upper()
        print("✅ 解析失败原样返回不崩溃")

        # 5) 复杂查询：ORDER BY + GROUP BY 也能正确追加
        s5 = enforce_row_limit("SELECT DEPARTMENT, COUNT(*) CNT FROM EMPLOYEES GROUP BY DEPARTMENT ORDER BY CNT DESC")
        assert s5.upper().endswith("LIMIT 100"), s5
        print(f"✅ GROUP BY/ORDER BY正常追加")

        return True
    except Exception as e:
        print(f"❌ 行数上限测试失败: {e}")
        return False


def test_schema_cache():
    """测试 Schema 的 Redis 缓存与降级（P1-②）"""
    print("\n" + "=" * 60)
    print("测试9: Schema缓存与降级(离线)")
    print("=" * 60)

    try:
        import os
        import src.redis_client as rc
        from src.tools import DatabaseQueryTool

        marker = "__SCHEMA_CACHE_MARKER__"
        old_url = os.environ.get("REDIS_URL")
        try:
            # ── 路径1: 缓存命中（预埋值，不碰数据库） ──
            os.environ["REDIS_URL"] = "redis://127.0.0.1:6379/0"   # 本机真Redis
            rc._pool, rc._available = None, True                   # 重置连接状态
            tool = DatabaseQueryTool(DatabaseConfig(
                host="localhost", port=3306, database="nl2sql",
                username="root", password="wrong-password"))       # 故意错密码：证明没走数据库
            rc.cache_set(tool._schema_cache_key, marker, ttl=60)
            got = tool.get_schema_info()
            assert got == marker, f"应命中缓存, 实际: {got[:80]}"
            print("✅ 缓存命中: 预埋值直接返回，未触碰数据库")

            # ── 路径2: Redis 故障 → 降级直查（真MySQL） ──
            rc.cache_delete(tool._schema_cache_key)
            os.environ["REDIS_URL"] = "redis://127.0.0.1:1/0"     # 指向无效端口
            rc._pool, rc._available = None, True                   # 重置，强制重连
            tool2 = DatabaseQueryTool(DatabaseConfig())            # 用.env里的真实配置
            got2 = tool2.get_schema_info()
            assert "表 employees" in got2, f"降级应直查真库, 实际: {got2[:120]}"
            assert marker not in got2
            print("✅ Redis故障降级: 直查MySQL拿到真实Schema")

            # ── 路径3: 降级状态下缓存写入静默失败，不影响返回 ──
            assert rc.get_redis() is None
            print("✅ 降级状态: get_redis()=None, 业务不中断")
        finally:
            # 恢复现场
            if old_url is None:
                os.environ.pop("REDIS_URL", None)
            else:
                os.environ["REDIS_URL"] = old_url
            rc._pool, rc._available = None, True
            rc.cache_delete(f"cache:schema:localhost:3306:nl2sql")

        return True
    except Exception as e:
        print(f"❌ Schema缓存测试失败: {e}")
        return False


def test_dynamic_fewshot():
    """动态Few-shot检索与降级（P2·千问采纳项②）"""
    print("\n" + "=" * 60)
    print("测试10: 动态Few-shot检索(离线)")
    print("=" * 60)

    import os
    import shutil
    import tempfile
    import src.fewshot as fs

    old_dir = os.environ.get("CHROMA_DIR")
    old_en = os.environ.get("CHROMA_ENABLED")
    tmp = tempfile.mkdtemp(prefix="chroma_test_")
    try:
        # 1) 关闭开关 → None（回退路径存在）
        os.environ["CHROMA_ENABLED"] = "0"
        fs.reset_store_for_test()
        assert fs.retrieve_examples("任意查询") is None
        print("✅ 关闭开关: 返回None，调用方回退静态示例")

        # 2) 开启 + 临时目录 → 向量检索 top1 精确命中
        os.environ["CHROMA_ENABLED"] = "1"
        os.environ["CHROMA_DIR"] = tmp
        fs.reset_store_for_test()
        hits = fs.retrieve_examples("查询工资大于5000的员工", k=3)
        assert hits, "检索无结果"
        assert hits[0]["question"] == "查询工资大于5000的员工", f"top1未命中: {hits[0]}"
        assert len(hits) <= 3
        print(f"✅ 向量检索: top1精确命中，返回{len(hits)}条")

        # 3) 动态示例注入提示词（捕获型LLM）
        from src.tools import SQLGeneratorTool

        class CaptureLLM:
            model = "fake"

            def __init__(self):
                self.captured = ""

            def invoke(self, messages, **kwargs):
                self.captured = "\n".join(m.get("content", "") for m in messages)
                class R:
                    content = "SELECT NAME FROM EMPLOYEES"
                return R()

        llm = CaptureLLM()
        gen = SQLGeneratorTool(llm)
        sql = gen.generate_sql("查询工资大于5000的员工", "表 EMPLOYEES: ID(NUMBER), NAME(VARCHAR2), SALARY(NUMBER)")
        assert sql == "SELECT NAME FROM EMPLOYEES"
        assert "查询工资大于5000" in llm.captured, "动态示例未注入prompt"
        assert "SQL查询生成助手" in llm.captured
        print("✅ 提示词注入: 动态命中示例进入prompt")

        # 4) Chroma禁用 → 静态示例兜底，生成不中断
        os.environ["CHROMA_ENABLED"] = "0"
        fs.reset_store_for_test()
        llm2 = CaptureLLM()
        gen2 = SQLGeneratorTool(llm2)
        gen2.generate_sql("查一下员工总数", "表 EMPLOYEES: ID(NUMBER)")
        assert "查询员工总数" in llm2.captured or "SELECT COUNT" in llm2.captured
        print("✅ 降级回退: 静态示例注入，生成流程不中断")

        return True
    except Exception as e:
        print(f"❌ Fewshot测试失败: {e}")
        return False
    finally:
        if old_dir is None:
            os.environ.pop("CHROMA_DIR", None)
        else:
            os.environ["CHROMA_DIR"] = old_dir
        if old_en is None:
            os.environ.pop("CHROMA_ENABLED", None)
        else:
            os.environ["CHROMA_ENABLED"] = old_en
        fs.reset_store_for_test()
        shutil.rmtree(tmp, ignore_errors=True)


def test_sql_review():
    """测试SQL审查层：NL摘要 / 复杂度判定 / Schema一致性校验（全确定性）"""
    print("\n" + "=" * 60)
    print("测试11: SQL审查层(离线)")
    print("=" * 60)

    try:
        from src.sql_review import sql_to_nl, is_complex_sql, validate_against_schema

        # ① SQL → 自然语言摘要
        nl = sql_to_nl("SELECT NAME, SALARY FROM EMPLOYEES "
                       "WHERE SALARY > 5000 ORDER BY SALARY DESC LIMIT 100")
        assert nl and "EMPLOYEES" in nl and "SALARY > 5000" in nl and "100" in nl, nl
        print(f"✅ NL摘要: {nl}")
        assert sql_to_nl("SELECT (( FROM WHERE") is None
        print("✅ 解析失败返回None（回退原始SQL展示）")

        # ② 复杂度判定（决定要不要人工确认）
        assert not is_complex_sql("SELECT NAME FROM EMPLOYEES"), "简单查询应判非复杂"
        assert is_complex_sql(
            "SELECT D.NAME, COUNT(*) FROM DEPARTMENTS D "
            "JOIN EMPLOYEES E ON D.NAME = E.DEPARTMENT GROUP BY D.NAME"), "JOIN+聚合应判复杂"
        assert is_complex_sql("垃圾 ((("), "解析失败按复杂处理(安全默认)"
        print("✅ 复杂度判定: 简单/JOIN聚合/解析失败 三态正确")

        # ③ Schema 一致性校验（防幻觉列名）
        smap = {"employees": {"id", "name", "salary", "department"},
                "departments": {"id", "name", "location", "budget"}}
        assert validate_against_schema("SELECT NAME FROM EMPLOYEES", smap)[0]
        assert not validate_against_schema("SELECT * FROM NOPE", smap)[0], "幻觉表应拦"
        ok, msg = validate_against_schema("SELECT FOO FROM EMPLOYEES", smap)
        assert not ok and "FOO" in msg, f"幻觉字段应拦: {msg}"
        print(f"✅ 幻觉拦截: {msg}")
        assert validate_against_schema("SELECT NAME AS NM FROM EMPLOYEES", smap)[0], "别名不应误杀"
        assert validate_against_schema("SELECT e.NAME FROM EMPLOYEES e", smap)[0], "表别名应解析"
        cte = "WITH T AS (SELECT ID FROM EMPLOYEES) SELECT * FROM T"
        assert validate_against_schema(cte, smap)[0], "CTE不应误杀"
        assert validate_against_schema("SELECT WHATEVER FROM WHATEVER", {})[0], "空Schema应跳过"
        print("✅ 不误伤: 别名/表别名/CTE/空Schema 全放行")

        return True
    except Exception as e:
        print(f"❌ SQL审查层测试失败: {e}")
        return False


def test_confirm_gate():
    """测试人工确认闸门：批准/取消/复杂度分流/超时/HTTP端点"""
    print("\n" + "=" * 60)
    print("测试12: 人工确认闸门(离线)")
    print("=" * 60)

    try:
        import os
        import threading
        from fastapi.testclient import TestClient
        from server import create_app

        cfg = DatabaseConfig(host="localhost", port=3306, database="nl2sql",
                             username="root", password="tiger")

        def make(script):
            return DatabaseAgent(name="GateTest", llm=FakeLLM(script),
                                 db_config=cfg, max_steps=8)

        # ── 路径1: 批准 → 执行 → finish ──
        script_ok = [
            "Thought: 取表\nAction: GetSchema[]",
            "Thought: 生成\nAction: GenerateSQL[查工资]",
            "Thought: 执行\nAction: ExecuteQuery[生成的SQL: SELECT NAME FROM EMPLOYEES WHERE SALARY > 5000]",
            "Thought: 完成\nFinish[查询完成]",
        ]
        agent = make(script_ok)
        gen = agent.run_stream("查询工资", confirm_mode="always")
        events, approved = [], False
        while True:
            try:
                ev = next(gen)
            except StopIteration:
                break
            events.append(ev)
            if ev["type"] == "sql_preview" and not approved:
                approved = True
                assert agent.confirm(ev["confirm_id"], True), "确认应成功"
        types = [e["type"] for e in events]
        assert "sql_preview" in types, "应弹出确认"
        assert any(e["type"] == "observation" and "已确认" in e.get("output", "")
                   for e in events), "应有确认观察"
        tools = [e.get("name") for e in events if e["type"] == "tool"]
        assert "ExecuteQuery" in tools, "批准后应执行"
        assert types[-1] == "finish"
        print("✅ 批准路径: sql_preview → 执行 → finish")

        # ── 路径2: 取消 → 不执行 → 模型收尾 ──
        script_cancel = [
            "Thought: 取表\nAction: GetSchema[]",
            "Thought: 生成\nAction: GenerateSQL[查工资]",
            "Thought: 好的\nFinish[已按您的要求取消]",
        ]
        agent2 = make(script_cancel)
        gen2 = agent2.run_stream("查询", confirm_mode="always")
        events2, canceled = [], False
        while True:
            try:
                ev = next(gen2)
            except StopIteration:
                break
            events2.append(ev)
            if ev["type"] == "sql_preview" and not canceled:
                canceled = True
                agent2.confirm(ev["confirm_id"], False)
        tools2 = [e.get("name") for e in events2 if e["type"] == "tool"]
        assert "ExecuteQuery" not in tools2, "取消后绝不执行"
        assert any("已取消" in e.get("output", "")
                   for e in events2 if e["type"] == "observation")
        assert events2[-1]["type"] == "finish"
        print("✅ 取消路径: 不执行 → Observation回填 → Finish收尾")

        # ── 路径3: complex_only 分流——简单SQL不弹确认 ──
        agent3 = make(script_ok)
        gen3 = agent3.run_stream("查询", confirm_mode="complex_only")
        types3 = []
        for ev in gen3:
            types3.append(ev["type"])
        assert "sql_preview" not in types3, "简单SQL不应弹确认"
        assert "finish" in types3
        print("✅ complex_only: 简单SQL直接执行不打扰")

        # ── 路径4: 超时 → 默认取消（安全侧） ──
        old_to = os.environ.get("CONFIRM_TIMEOUT")
        os.environ["CONFIRM_TIMEOUT"] = "1"
        try:
            agent4 = make(script_cancel)
            gen4 = agent4.run_stream("查询", confirm_mode="always")
            events4 = list(gen4)     # 不确认，等1秒超时
        finally:
            if old_to is None:
                os.environ.pop("CONFIRM_TIMEOUT", None)
            else:
                os.environ["CONFIRM_TIMEOUT"] = old_to
        tools4 = [e.get("name") for e in events4 if e["type"] == "tool"]
        assert "ExecuteQuery" not in tools4, "超时不应执行"
        assert any("已取消" in e.get("output", "")
                   for e in events4 if e["type"] == "observation")
        print("✅ 超时路径: 1秒无操作 → 自动取消（安全默认）")

        # ── 路径5: HTTP /api/confirm 端点 ──
        import tempfile as _tf
        os.environ["HISTORY_DB"] = _tf.mktemp(suffix=".db")
        app = create_app(agent_factory=lambda: make(script_ok))
        with TestClient(app) as client:
            lr = client.post("/api/auth/login",
                             json={"username": "admin", "password": "admin123"})
            H = {"Authorization": f"Bearer {lr.json()['access_token']}"}

            # 伪造一个待确认令牌
            ev = threading.Event()
            app.state.agent._confirm_events["testtok"] = ev
            r = client.post("/api/confirm",
                            json={"confirm_id": "testtok", "approve": True},
                            headers=H)
            assert r.status_code == 200 and ev.is_set(), r.text

            # 不存在的令牌 → 404
            r2 = client.post("/api/confirm",
                             json={"confirm_id": "nope", "approve": True},
                             headers=H)
            assert r2.status_code == 404

            # 未登录 → 401
            r3 = client.post("/api/confirm",
                             json={"confirm_id": "x", "approve": True})
            assert r3.status_code == 401
            print("✅ HTTP端点: 200置位 / 404令牌无效 / 401未登录")

        return True
    except Exception as e:
        print(f"❌ 确认闸门测试失败: {e}")
        return False


def test_datasource():
    """测试数据源管理：加密/掩码/测试连接/查询切换（离线+真实本地MySQL）"""
    print("\n" + "=" * 60)
    print("测试13: 数据源管理(离线+本地MySQL)")
    print("=" * 60)

    try:
        import os
        import tempfile
        from fastapi.testclient import TestClient
        from server import create_app
        from src.config import DatabaseConfig

        script = [
            "Thought: 取表\nAction: GetSchema[]",
            "Thought: 生成\nAction: GenerateSQL[查员工]",
            "Thought: 执行\nAction: ExecuteQuery[生成的SQL: SELECT NAME FROM EMPLOYEES LIMIT 5]",
            "Thought: 完成\nFinish[查询完成]",
        ]
        cfg = DatabaseConfig()          # .env 的真实本地 MySQL 配置

        def factory():
            return DatabaseAgent(name="DSTest", llm=FakeLLM(script),
                                 db_config=cfg, max_steps=8)

        db_path = tempfile.mktemp(suffix=".db")
        os.environ["HISTORY_DB"] = db_path
        app = create_app(agent_factory=factory)

        with TestClient(app) as client:
            # 1) 未登录 → 401
            r = client.get("/api/datasources")
            assert r.status_code == 401
            print("✅ 未登录: 401")

            lr = client.post("/api/auth/login",
                             json={"username": "admin", "password": "admin123"})
            H = {"Authorization": f"Bearer {lr.json()['access_token']}"}

            # 2) 添加真实可达的数据源（本地 nl2sql）→ 自动测试通过
            r = client.post("/api/datasources", headers=H, json={
                "name": "本地演示库", "host": cfg.host, "port": cfg.port,
                "username": cfg.username, "password": cfg.password,
                "dbname": cfg.database})
            assert r.status_code == 200, r.text
            d = r.json()
            assert d["ok"] and d["tables"] >= 3, d
            ds_id = d["id"]
            print(f"✅ 添加数据源: 自动测试通过（{d['tables']}张表）")

            # 3) 列表：密码掩码、无明文落库
            r = client.get("/api/datasources", headers=H)
            items = r.json()["items"]
            assert items[0]["password_mask"] == "****"
            raw = open(db_path, "rb").read()
            assert cfg.password.encode() not in raw, "★密码明文落库!"
            print("✅ 列表掩码 + 密码加密落库（文件中无明文）")

            # 4) 坏连接 → 400 不入库
            r = client.post("/api/datasources", headers=H, json={
                "name": "坏连接", "host": "127.0.0.1", "port": 1,
                "username": "x", "password": "x", "dbname": "x"})
            assert r.status_code == 400
            assert len(client.get("/api/datasources", headers=H).json()["items"]) == 1
            print("✅ 坏连接: 400且不入库")

            # 5) 重新测试已有数据源
            r = client.post(f"/api/datasources/{ds_id}/test", headers=H)
            assert r.status_code == 200 and r.json()["ok"], r.text
            print("✅ 重新测试: 连通")

            # 6) 带 datasource_id 查询 → 完整 SSE 流程（真实连该库）
            r = client.post("/api/query", headers=H,
                            json={"question": "查询员工", "datasource_id": ds_id})
            assert r.status_code == 200 and "event: finish" in r.text, r.text[:300]
            print("✅ 切换数据源查询: SSE完整跑通(finish终态)")

            # 7) 不带 datasource_id → 回到默认数据源，同样跑通
            r = client.post("/api/query", headers=H, json={"question": "查询员工"})
            assert r.status_code == 200 and "event: finish" in r.text
            print("✅ 回切默认数据源: SSE完整跑通")

            # 8) 不存在的数据源 → error 终态不悬挂
            r = client.post("/api/query", headers=H,
                            json={"question": "x", "datasource_id": 99999})
            assert "数据源错误" in r.text or "error" in r.text
            print("✅ 不存在数据源: error终态不悬挂")

            # 9) 删除
            r = client.delete(f"/api/datasources/{ds_id}", headers=H)
            assert r.status_code == 200
            assert len(client.get("/api/datasources", headers=H).json()["items"]) == 0
            print("✅ 删除数据源")

        return True
    except Exception as e:
        print(f"❌ 数据源测试失败: {e}")
        return False


def main():
    """运行所有测试"""
    print("🧪 数据库Agent助手 - 测试套件")
    print("=" * 60)

    results = []

    results.append(("数据库连接", test_database_connection()))
    results.append(("SQL校验", test_sql_validation()))
    results.append(("ReAct循环(离线)", test_react_loop()))
    results.append(("SQL生成", test_sql_generation()))
    results.append(("Agent查询", test_agent_query()))
    results.append(("SSE流式接口(离线)", test_sse_stream()))
    results.append(("强制行数上限(离线)", test_row_limit()))
    results.append(("JWT鉴权与历史(离线)", test_auth_and_history()))
    results.append(("Schema缓存与降级", test_schema_cache()))
    results.append(("动态Few-shot检索", test_dynamic_fewshot()))
    results.append(("SQL审查层", test_sql_review))
    results.append(("人工确认闸门", test_confirm_gate))
    results.append(("数据源管理", test_datasource))

    print("\n" + "=" * 60)
    print("测试结果汇总")
    print("=" * 60)

    for test_name, result in results:
        status = "✅ 通过" if result else "❌ 失败"
        print(f"{test_name}: {status}")

    passed = sum(1 for _, result in results if result)
    total = len(results)
    print(f"\n总计: {passed}/{total} 测试通过")


if __name__ == "__main__":
    main()
