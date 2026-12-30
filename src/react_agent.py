"""
数据库Agent - 基于ReAct框架的智能数据库查询助手

流式设计：run_stream() 是核心生成器，每步 yield 结构化事件（供 SSE 推送前端）；
run() 是兼容外壳，消费事件流并保持原有控制台输出与返回值，旧测试无需改动。
人工确认闸门：GenerateSQL 之后可暂停（sql_preview 事件 + /api/confirm），
由用户核对"自然语言摘要"后再执行——人是最终裁判。
"""
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Tuple, Iterator, Any

from hello_agents import ReActAgent, HelloAgentsLLM, Config, Message, ToolRegistry

from .tools import DatabaseQueryTool, SQLGeneratorTool, format_query_result, validate_sql
from .config import DatabaseConfig
from .sql_review import sql_to_nl, is_complex_sql, validate_against_schema

DATABASE_AGENT_PROMPT = """你是一个专业的数据库查询助手。你可以理解用户的自然语言查询，将其转换为SQL语句，从MySQL数据库中获取数据并格式化输出。

## 可用工具
{tools}

## 工作流程
请严格按照以下格式进行回应：

Thought: 你的思考过程，分析用户需求并规划下一步行动。
Action: 你决定采取的行动，必须是以下格式之一：
- `{{tool_name}}[{{tool_input}}]` - 调用指定工具
- `AskUser[澄清问题|选项1|选项2]` - 当表结构与用户问题存在明显歧义、缺少对应表/字段或口径不明确时，主动向用户反问并给出 2~4 个快捷选项（选项用 `|` 分隔，可省略）
- `Finish[最终答案]` - 当你有足够信息给出最终答案时

## 使用指南
1. 当前日期为 {today}（涉及“今年/去年/本月/最近N天”时以此为准，与数据库 CURDATE() 保持一致）
2. 当用户提出查询需求时，首先使用 GetSchema 工具获取数据库表结构
3. 若查完表结构发现库里没有直接对应的表/字段，或需求存在多种合理口径（如“支出”可能指员工薪资或项目预算），请立即使用 `AskUser[简明问题|候选口径1|候选口径2]` 向用户确认，切勿盲目猜测并反复执行空查询；若表结构已明确匹配（或用户刚在上下文中补充过），则直接查库回答，不要多余反问
4. 使用 GenerateSQL 工具将自然语言转换为SQL语句，再用 ExecuteQuery 执行并获取结果
5. 若工具返回错误，请分析 Observation 中的原因，修正后重试
6. 拿到足够信息后，用 Finish[最终答案] 给出完整回答

## 当前任务
**Question:** {question}

## 执行历史
{history}

现在开始你的推理和行动：
"""

# ---------- SSE 事件协议常量 ----------
OBS_TRUNCATE = 500  # 观察文本推给前端时的截断长度（全文进历史）
TOOL_INPUT_TRUNCATE = 500  # 工具入参截断
RESULT_ROWS_LIMIT = 50  # 结果事件最多携带的行数（完整结果由历史接口查）


def _json_cell(v: Any):
    """单元格转 JSON 安全类型（数据库返回的 Decimal/日期等一律转 str）"""
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def _json_rows(rows, limit: int = RESULT_ROWS_LIMIT) -> list:
    return [[_json_cell(c) for c in row] for row in list(rows)[:limit]]


class DatabaseAgent(ReActAgent):
    """数据库查询Agent"""

    def __init__(
            self,
            name: str,  # 智能体名称
            llm: HelloAgentsLLM,  # 大语言模型实例
            db_config: DatabaseConfig,  # 数据库配置信息
            system_prompt: Optional[str] = None,  # 可选的系统提示
            config: Optional[Config] = None,  # 可选的配置对象
            max_steps: int = 8  # 最大执行步数，默认为8
    ):
        # 先创建工具注册表并传入父类，避免父类与子类各持一份
        tool_registry = ToolRegistry()
        super().__init__(
            name=name,
            llm=llm,
            tool_registry=tool_registry,
            system_prompt=system_prompt,
            config=config,
            max_steps=max_steps,
        )

        self.db_config = db_config  # 存储数据库配置
        self.current_history: List[str] = []  # 当前对话历史记录列表
        self.prompt_template = DATABASE_AGENT_PROMPT  # 设置提示模板

        # 初始化数据库查询工具和SQL生成工具
        self.db_tool = DatabaseQueryTool(db_config)
        self.sql_generator = SQLGeneratorTool(llm)

        # 注册三个工具函数到工具注册表
        self.tool_registry.register_function(
            "GetSchema",  # 工具名称：获取数据库表结构
            "获取数据库表结构信息，包括所有表名和字段定义。",  # 工具描述
            self._get_schema  # 工具实现方法
        )
        self.tool_registry.register_function(
            "GenerateSQL",  # 工具名称：生成SQL语句
            "将自然语言查询转换为MySQL SQL语句。",  # 工具描述
            self._generate_sql  # 工具实现方法
        )
        self.tool_registry.register_function(
            "ExecuteQuery",  # 工具名称：执行查询
            "执行SQL查询并返回结果。",  # 工具描述
            self._execute_query  # 工具实现方法
        )



        # 初始化缓存和映射变量
        self.schema_cache = None  # 数据库模式缓存
        self.schema_map: Optional[dict] = None  # {表:{字段}} 结构化Schema（一致性校验用）
        # 工具执行痕迹：供 run_stream 提取结构化事件（sql/result）
        self._last_sql: Optional[str] = None
        self._last_result: Optional[dict] = None
        self.datasource_key: str = "default"
        # 人工确认闸门：confirm_id → Event/结果/归属人（线程安全，支持并发请求共享注册表）
        self._confirm_lock = threading.Lock()
        self._confirm_events: dict = {}
        self._confirm_results: dict = {}
        self._confirm_owners: dict = {}
        print(f"✅ {name} 初始化完成，最大步数: {max_steps}")

    def fork(self, db_config: Optional[DatabaseConfig] = None,
             datasource_key: str = "default") -> "DatabaseAgent":
        """创建每请求独立的轻量 Agent 实例，彻底消除全局互斥锁瓶颈：
        - 共享无状态 LLM 客户端与线程安全的确认闸门注册表
        - 隔离数据库连接、Schema 缓存、数据源 Few-shot 命名空间、推理历史与中间状态"""
        child = DatabaseAgent(
            name=self.name,
            llm=self.llm,
            db_config=db_config or self.db_config,
            system_prompt=self.system_prompt,
            config=self.config,
            max_steps=self.max_steps,
        )
        effective_cfg = db_config or self.db_config
        if effective_cfg is not None and getattr(effective_cfg, "host", "") == "duckdb":
            from .duckdb_tool import DuckDBQueryTool
            child.db_tool = DuckDBQueryTool(effective_cfg.database)
        child.datasource_key = datasource_key or "default"
        child._confirm_lock = self._confirm_lock
        child._confirm_events = self._confirm_events
        child._confirm_results = self._confirm_results
        child._confirm_owners = self._confirm_owners
        return child

    # ================= 工具实现 =================

    def _get_schema(self, input_text: str) -> str:
        """获取数据库表结构信息，包括所有表名和字段定义"""
        schema_info = self.db_tool.get_schema_info()
        self.schema_cache = schema_info
        self.schema_map = self.db_tool.get_schema_map()  # 同步刷新结构化映射
        return schema_info

    def _generate_sql(self, input_text: str) -> str:
        """将自然语言查询转换为MySQL SQL语句"""
        self._last_sql = None
        if not self.schema_cache:
            self.schema_cache = self.db_tool.get_schema_info()
            self.schema_map = self.db_tool.get_schema_map()

        sql = self.sql_generator.generate_sql(
            input_text, self.schema_cache, datasource_key=self.datasource_key)

        is_valid, msg = validate_sql(sql)
        if not is_valid:
            # 错误观察增强：把被拦截的SQL一并回填，模型才能针对性修正
            return f"SQL生成失败: {msg}\n被拦截的SQL: {sql}"

        # Schema 一致性校验（确定性尺子）：表/字段必须真实存在，防幻觉列名
        if self.schema_map:
            ok, msg2 = validate_against_schema(sql, self.schema_map)
            if not ok:
                return f"SQL生成失败: {msg2}\n被拦截的SQL: {sql}"

        self._last_sql = sql
        return f"生成的SQL: {sql}"

    def _execute_query(self, input_text: str) -> str:
        """执行SQL查询并返回结果"""
        self._last_result = None
        sql = input_text.strip()

        if sql.startswith("生成的SQL: "):
            sql = sql.replace("生成的SQL: ", "")

        # 执行端再校验一次（DatabaseQueryTool.execute_query 内强制执行同一规则）
        is_valid, msg = validate_sql(sql)
        if not is_valid:
            return f"查询执行失败: {msg}"

        result = self.db_tool.execute_query(sql)
        self._last_result = result

        if not result["success"]:
            # 错误观察增强（千问建议①）：失败SQL + 数据库原始报错回填，
            # 让模型下一轮能精确定位修正——步数内的"自愈"机会
            return (
                f"查询执行失败。\n"
                f"失败SQL: {sql}\n"
                f"数据库报错: {result['error']}\n"
                f"请分析报错原因，修正SQL后重新调用ExecuteQuery。"
            )

        formatted_result = format_query_result(result)
        # 空结果自探查引导：当 SQL 含文本字面量过滤且查出 0 行时，引导 Agent 先查真实枚举值或近义词/LIKE 重试
        if result.get("row_count") == 0 and "'" in sql:
            formatted_result += (
                "\n提示：查询返回 0 行。若筛选条件涉及分类/状态/部门/商户等文本值且可能是近义词或别称，"
                "可先用 ExecuteQuery 执行 `SELECT DISTINCT 目标列 FROM 表名 LIMIT 30` 查看库内真实取值，"
                "再映射到真实值或改用 LIKE 重试一次；若确认确实无匹配数据再 Finish。"
            )
        return formatted_result

    # ================= 人工确认闸门 =================

    def _register_confirm(self, owner: Optional[str] = None) -> Tuple[str, threading.Event]:
        """注册确认事件（含归属人）。⚠️ 必须在 yield 之前注册——
        消费者拿到 confirm_id 的瞬间就可能来确认，晚一步就 404。"""
        cid = uuid.uuid4().hex[:12]
        ev = threading.Event()
        with self._confirm_lock:
            self._confirm_events[cid] = ev
            if owner:
                self._confirm_owners[cid] = owner
        return cid, ev

    def confirm_for_user(self, confirm_id: str, approve: bool,
                         username: Optional[str] = None,
                         is_admin: bool = False) -> str:
        """带归属校验的确认置位，返回 'ok' / 'not_found' / 'forbidden'"""
        with self._confirm_lock:
            ev = self._confirm_events.get(confirm_id)
            if ev is None:
                return "not_found"
            owner = self._confirm_owners.get(confirm_id)
            if owner and username and not is_admin and owner != username:
                return "forbidden"
            self._confirm_results[confirm_id] = bool(approve)
        ev.set()
        return "ok"

    def confirm(self, confirm_id: str, approve: bool) -> bool:
        """外部（/api/confirm）置位确认结果（向后兼容旧签名）"""
        return self.confirm_for_user(confirm_id, approve) == "ok"

    def _await_confirm(self, cid: str, ev: threading.Event, timeout: int) -> bool:
        """等待用户决定；超时返回 False（安全默认=取消，绝不默认执行）"""
        try:
            if not ev.wait(timeout=timeout):
                return False  # 超时
            with self._confirm_lock:
                return self._confirm_results.get(cid, False)
        finally:
            with self._confirm_lock:
                self._confirm_events.pop(cid, None)
                self._confirm_results.pop(cid, None)
                self._confirm_owners.pop(cid, None)

    # ================= 流式核心 =================

    def run_stream(self, input_text: str,
                   confirm_mode: Optional[str] = None,
                   owner: Optional[str] = None,
                   **kwargs) -> Iterator[dict]:
        """ReAct 循环生成器：逐步 yield 结构化事件，供 SSE 实时推送给前端。

        事件协议（data 均为 JSON）：
          step_start  {"type":"step_start","step":N}              → 前端"思考中"转圈
          step        {"type":"step","step":N,"thought":"..."}    → 思考内容
          tool        {"type":"tool","name":"...","input":"..."}  → 调用工具
          observation {"type":"observation","name":"...","output":"..."} → 观察(截断500字)
          sql         {"type":"sql","sql":"SELECT ..."}           → 生成的SQL(高亮展示)
          result      {"type":"result","columns":[],"rows":[],"row_count":N} → 查询结果
          finish      {"type":"finish","answer":"...","steps":N,"elapsed_ms":N} → 正常结束
          error       {"type":"error","message":"..."}            → 异常终止(终态)
        """
        self.current_history = []
        current_step = 0
        start = time.time()
        self._last_sql = None
        self._last_result = None

        # 确认模式：显式参数 > 环境变量 > 默认 complex_only
        #   off=不拦截 / complex_only=复杂SQL才问 / always=每条都问
        mode = confirm_mode or os.getenv("CONFIRM_MODE", "complex_only")
        confirm_timeout = int(os.getenv("CONFIRM_TIMEOUT", "120"))

        while current_step < self.max_steps:
            current_step += 1

            # 1) 思考中信号（前端先转圈，再等 thought）
            yield {"type": "step_start", "step": current_step}

            # 2) 构建提示词（注入当前北京时间日期，避免模型误判今年/去年）
            tools_desc = self.tool_registry.get_tools_description()
            history_str = "\n".join(self.current_history)
            today_str = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
            prompt = self.prompt_template.format(
                tools=tools_desc,
                question=input_text,
                history=history_str,
                today=today_str,
            )

            # 3) 调用LLM（失败→error终态，不让连接悬挂）
            messages = [{"role": "user", "content": prompt}]
            try:
                response_text = self._response_text(self.llm.invoke(messages, **kwargs))
            except Exception as e:
                yield {"type": "error", "message": f"LLM调用失败: {e}"}
                return

            # 4) 解析
            thought, action = self._parse_output(response_text)
            yield {"type": "step", "step": current_step, "thought": thought or ""}

            # 5) Finish 收尾
            if action and action.startswith("Finish"):
                final_answer = self._parse_action_input(action)
                if not final_answer.strip():
                    obs = "Finish[] 内容为空，请在方括号内给出完整最终答案。"
                    self.current_history.append(f"Observation: {obs}")
                    yield {"type": "observation", "name": "纠错", "output": obs}
                    continue
                self.add_message(Message(input_text, "user"))
                self.add_message(Message(final_answer, "assistant"))
                yield {
                    "type": "finish",
                    "answer": final_answer,
                    "steps": current_step,
                    "elapsed_ms": int((time.time() - start) * 1000),
                }
                return

            # 5.5) AskUser 主动回问澄清（终态：等待用户在下一轮补充，不阻塞 SSE 线程）
            if action and action.startswith("AskUser"):
                raw_ask = self._parse_action_input(action).strip()
                parts = [p.strip() for p in re.split(r"[|｜]", raw_ask) if p.strip()]
                if not parts:
                    obs = "AskUser[] 内容为空，请在方括号内写出向用户确认的问题（可用 | 附带快捷选项）。"
                    self.current_history.append(f"Observation: {obs}")
                    yield {"type": "observation", "name": "纠错", "output": obs}
                    continue
                ask_q = parts[0]
                ask_opts = parts[1:5]
                self.add_message(Message(input_text, "user"))
                self.add_message(Message(ask_q, "assistant"))
                yield {
                    "type": "ask_user",
                    "question": ask_q,
                    "options": ask_opts,
                    "steps": current_step,
                    "elapsed_ms": int((time.time() - start) * 1000),
                }
                return

            # 6) 工具调用
            if action:
                tool_name, tool_input = self._parse_action(action)
                if not tool_name or tool_input is None:
                    # 格式纠错：回填观察，让下一轮提示词变化（防空转）
                    obs = ("无法解析工具调用，请严格使用 ToolName[input] 格式，"
                           "或用 Finish[最终答案] 结束。")
                    self.current_history.append(f"Action: {action}")
                    self.current_history.append(f"Observation: {obs}")
                    yield {"type": "observation", "name": "纠错", "output": obs}
                    continue

                self._last_sql = None
                self._last_result = None

                yield {"type": "tool", "name": tool_name,
                       "input": tool_input[:TOOL_INPUT_TRUNCATE]}
                try:
                    resp = self.tool_registry.execute_tool(tool_name, tool_input)
                    observation = self._observation_from_response(resp)
                except Exception as e:
                    observation = f"工具执行异常: {e}"

                # 结构化事件：SQL 生成成功（附自然语言摘要供用户核对）
                if tool_name == "GenerateSQL" and self._last_sql:
                    yield {"type": "sql", "sql": self._last_sql,
                           "nl": sql_to_nl(self._last_sql) or ""}

                # 结构化事件：查询结果（仅成功时；行数截断，防大结果集打爆前端）
                if tool_name == "ExecuteQuery" and self._last_result \
                        and self._last_result.get("success"):
                    r = self._last_result
                    yield {
                        "type": "result",
                        "columns": [str(c) for c in r.get("columns", [])],
                        "rows": _json_rows(r.get("rows", [])),
                        "row_count": r.get("row_count", 0),
                        "truncated": r.get("row_count", 0) > RESULT_ROWS_LIMIT,
                    }

                yield {"type": "observation", "name": tool_name,
                       "output": observation[:OBS_TRUNCATE]}
                self.current_history.append(f"Action: {action}")
                self.current_history.append(f"Observation: {observation}")

                # ---- 人工确认闸门（GenerateSQL 之后、执行之前） ----
                if tool_name == "GenerateSQL" and self._last_sql and mode != "off":
                    need = (mode == "always") or (
                            mode == "complex_only" and is_complex_sql(self._last_sql))
                    if need:
                        cid, ev = self._register_confirm(owner=owner)  # ⚠️ 先注册再yield
                        nl = sql_to_nl(self._last_sql) or self._last_sql
                        yield {"type": "sql_preview",
                               "confirm_id": cid,
                               "sql": self._last_sql,
                               "nl": nl,
                               "timeout": confirm_timeout}
                        approved = self._await_confirm(cid, ev, confirm_timeout)
                        if not approved:
                            # 取消：回填观察，模型改需求或收尾——绝不执行
                            obs = ("用户取消了本次SQL执行。请询问用户是否修改查询需求，"
                                   "或用 Finish 直接结束。")
                            self.current_history.append(f"Observation: {obs}")
                            yield {"type": "observation", "name": "用户操作",
                                   "output": "已取消执行，等待新指令"}
                            continue
                        yield {"type": "observation", "name": "用户操作",
                               "output": "用户已确认，继续执行查询"}
            else:
                # LLM 未按格式输出：纠错观察（历史变化 → 下轮提示词变化）
                obs = ("未检测到 Action 行，请严格按照 "
                       "Thought: ... / Action: ToolName[input] 格式输出。")
                self.current_history.append(f"Observation: {obs}")
                yield {"type": "observation", "name": "纠错", "output": obs}

        # 7) 步数耗尽兜底
        final_answer = "抱歉，我无法在限定步数内完成这个任务。"
        self.add_message(Message(input_text, "user"))
        self.add_message(Message(final_answer, "assistant"))
        yield {
            "type": "finish",
            "answer": final_answer,
            "steps": current_step,
            "elapsed_ms": int((time.time() - start) * 1000),
        }

    # ================= 兼容外壳 =================

    def run(self, input_text: str, **kwargs) -> str:
        """运行数据库Agent（兼容旧接口：消费事件流，返回最终答案）
        CLI 无确认 UI → confirm_mode="off" 直接执行（SQL本来就会打印给用户看）"""
        print(f"\n🤖 {self.name} 开始处理问题: {input_text}")
        final_answer = "抱歉，我无法在限定步数内完成这个任务。"

        for ev in self.run_stream(input_text, confirm_mode="off", **kwargs):
            etype = ev.get("type")
            if etype == "step_start":
                print(f"\n--- 第 {ev['step']} 步 ---")
            elif etype == "step":
                if ev.get("thought"):
                    print(f"🤔 思考: {ev['thought']}")
            elif etype == "tool":
                print(f"🎬 行动: {ev['name']}[{ev['input']}]")
            elif etype == "observation":
                print(f"👀 观察: {ev['output']}")
            elif etype == "sql":
                print(f"🧾 SQL: {ev['sql']}")
            elif etype == "finish":
                final_answer = ev["answer"]
            elif etype == "ask_user":
                final_answer = ev["question"]
            elif etype == "error":
                print(f"❌ {ev['message']}")

        return final_answer

    # ================= 解析 helpers =================

    @staticmethod
    def _response_text(response) -> str:
        """兼容 hello-agents 的 LLMResponse 对象与普通字符串"""
        return getattr(response, "content", None) or str(response)

    @staticmethod
    def _observation_from_response(resp) -> str:
        """将 ToolResponse 转为观察文本；兼容普通字符串"""
        text = getattr(resp, "text", None)
        if text is None:
            return str(resp)
        if getattr(resp, "success", True):
            return text
        return f"工具执行失败: {text}"

    def _parse_output(self, text: str) -> Tuple[Optional[str], Optional[str]]:
        thought_match = re.search(
            r"Thought:\s*(.*?)(?=\nAction:|\n(?:Finish|AskUser)[\[\(【]|$)", text, re.DOTALL
        )
        action_match = re.search(r"Action:\s*(.*?)$", text, re.DOTALL)
        thought = thought_match.group(1).strip() if thought_match else None
        action = action_match.group(1).strip() if action_match else None
        if action is None:
            # 容错：模型常省略 "Action:" 前缀直接输出 Finish[...] / AskUser[...]
            direct_match = re.search(r"(?:^|\n)\s*((?:Finish|AskUser)[\[\(【].*)", text, re.DOTALL)
            if direct_match:
                action = direct_match.group(1).strip()
        if action:
            # 剥离模型偶发包裹的 Markdown 反引号或加粗符号
            action = action.strip().strip("`").strip()
            if action.startswith("**") and action.endswith("**") and len(action) > 4:
                action = action[2:-2].strip()
        return thought, action

    def _parse_action(self, action_text: str) -> Tuple[Optional[str], Optional[str]]:
        s = (action_text or "").strip().strip("`").strip()
        if s.startswith("**") and s.endswith("**") and len(s) > 4:
            s = s[2:-2].strip()
        # 1) 标准格式 ToolName[input]
        m = re.match(r"(\w+)\s*\[(.*)\]", s, re.DOTALL)
        if m:
            return m.group(1), m.group(2)
        # 2) 中文方括号 ToolName【input】
        m = re.match(r"(\w+)\s*【(.*)】", s, re.DOTALL)
        if m:
            return m.group(1), m.group(2)
        # 3) 函数调用括号 ToolName(input) / GetSchema()
        m = re.match(r"(\w+)\s*\((.*)\)", s, re.DOTALL)
        if m:
            arg = m.group(2).strip()
            if (arg.startswith('"') and arg.endswith('"')) or (arg.startswith("'") and arg.endswith("'")):
                arg = arg[1:-1]
            return m.group(1), arg
        # 4) 裸无参工具名（如仅输出 GetSchema）
        m = re.match(r"^(\w+)\s*$", s)
        if m and m.group(1) in ("GetSchema", "GenerateSQL", "ExecuteQuery"):
            return m.group(1), ""
        return None, None

    def _parse_action_input(self, action_text: str) -> str:
        s = (action_text or "").strip().strip("`").strip()
        for pat in (r"\w+\s*\[(.*)\]", r"\w+\s*【(.*)】", r"\w+\s*\((.*)\)"):
            m = re.match(pat, s, re.DOTALL)
            if m:
                return m.group(1)
        return ""
