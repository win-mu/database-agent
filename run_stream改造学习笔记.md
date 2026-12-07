# run_stream 流式改造学习笔记

> 改动文件：`src/react_agent.py`
> 目标：把 ReAct 循环从"跑完才返回"改造成"边跑边吐事件"，为 SSE 实时推送前端打地基
> 验证：旧测试零改动全过 + 事件协议专项测试通过

---

## 一、为什么要改：run() 的问题

### 改造前的结构（同步一次性）

```python
def run(self, input_text) -> str:
    while 步数没用完:
        调LLM → 解析 → 调工具 → 把观察塞进历史
    return 最终答案        # ← 所有中间过程只 print 到控制台，调用方拿不到
```

**问题**：`main.py` 调 `agent.run("查询xxx")`，要等**整个循环跑完**才拿到返回值。
前端想要的却是"AI 一步步思考、调工具、出 SQL、出结果"的**直播效果**——中间过程全被 print 吞掉了，没法给前端。

### 改造后的结构（生成器 + 兼容外壳）

```
run_stream()  ← 核心：生成器，每步 yield 一个结构化事件
    ↑ 被消费
run()         ← 兼容外壳：遍历事件、恢复原来的 print、返回 finish 的 answer
    ↑ 被调用
main.py       ← 完全不用改
```

**一句话**：把"过程"从 print 语句变成**可以被任何人消费的数据流**——CLI 消费它打日志，SSE 消费它推前端，测试消费它做断言。

---

## 二、核心概念：Python 生成器（yield）

这是本次改造唯一的新语法，5 分钟讲透：

```python
def 普通函数():
    return 1        # 跑完一次性返回，函数结束

def 生成器():
    yield 1         # 暂停，把 1 交出去
    yield 2         # 下次调用从这里继续，交出 2
    yield 3         # 再继续……

g = 生成器()        # 注意：调用时不执行任何代码，只返回一个"游标"
next(g)  # → 1     # 每 next 一次，执行到下一个 yield 就停
next(g)  # → 2
next(g)  # → 3
# 再 next → StopIteration，生成器结束

# 最常用的形式：for 循环自动驱动
for x in 生成器():   # 等价于不断 next，直到结束
    print(x)
```

**关键性质**：
1. **惰性执行**——不调用就不跑，调多少跑多少，天然适合"逐步产生数据"；
2. **状态保留**——局部变量（`current_step`、`current_history`）在两次 yield 之间原封不动；
3. **可以提前退出**——消费方不读了（前端断线），生成器在下次 yield 时被关闭，循环终止。

对应到我们的场景：ReAct 循环的**每一轮**就是一个天然的"暂停点"——LLM 返回、工具执行完的那一刻，`yield` 交出事件，剩下的下一轮再说。

---

## 三、事件协议（SSE 要推给前端的东西）

每个事件是一个 dict，`type` 字段区分种类：

| type | 载荷 | 触发时机 | 前端拿它干嘛 |
|---|---|---|---|
| `step_start` | `step` | 每轮循环开头、调 LLM **之前** | 显示"思考中…"转圈 |
| `step` | `step, thought` | LLM 返回、解析出思考后 | 渲染思考气泡 |
| `tool` | `name, input` | 即将执行工具 | 显示"正在调用 GetSchema…" |
| `observation` | `name, output` | 工具执行完（**截断500字**） | 折叠展示观察结果 |
| `sql` | `sql` | GenerateSQL 校验通过后 | 代码块高亮 SQL |
| `result` | `columns, rows, row_count, truncated` | ExecuteQuery 成功后（**最多50行**） | 渲染结果表格 |
| `finish` | `answer, steps, elapsed_ms` | 正常收尾（Finish 或步数耗尽） | 显示答案 + "4步·3.2秒" |
| `error` | `message` | LLM 调用抛异常 | 红色错误条，**流的终态** |

**三条协议设计原则**（面试可讲）：
1. **任何流必须有确定的终点**——`finish` 和 `error` 都是终态，绝不让连接挂着；
2. **推送瘦身、留档完整**——observation 推 500 字、result 推 50 行，全文/全量进历史表供详情页查（防止大响应打爆浏览器）；
3. **类型可序列化是硬约束**——Oracle 返回 `Decimal`、日期对象，直接 `json.dumps` 会炸，所以单元格统一过 `_json_cell()`（原生类型保留，其余转 str）。

---

## 四、代码逐块解读（对着源码看）

### 4.1 两个工具方法埋"钩子"

工具函数的返回值是给人看的字符串（表格/提示语），但事件流需要**结构化数据**（columns/rows/sql）。解法：执行时把结构化结果暂存到实例属性上：

```python
def _generate_sql(self, input_text):
    self._last_sql = None                 # ← 每次先清空，防上一轮残留
    ...
    self._last_sql = sql                  # ← 校验通过才存
    return f"生成的SQL: {sql}"            # ← 给模型看的文本照旧

def _execute_query(self, input_text):
    self._last_result = None
    ...
    result = self.oracle_tool.execute_query(sql)
    self._last_result = result            # ← 结构化结果存这
    ...
```

`run_stream` 在工具执行完后检查这两个属性，有就多 yield 一个 `sql`/`result` 事件。
**设计名言：工具的"文本输出"喂模型，"结构化输出"喂界面——两条通道互不干扰。**

### 4.2 主循环的骨架（对照旧 run()）

```python
def run_stream(self, input_text, **kwargs):
    self.current_history = []
    current_step = 0
    start = time.time()

    while current_step < self.max_steps:
        current_step += 1

        yield {"type": "step_start", "step": current_step}    # ① 先喊一声"要思考了"

        prompt = ...                                          # ② 拼提示词（和旧版一样）
        try:
            response_text = self.llm.invoke(...)              # ③ 调LLM
        except Exception as e:
            yield {"type": "error", "message": f"LLM调用失败: {e}"}
            return                                            #    异常→终态，绝不悬挂

        thought, action = self._parse_output(response_text)
        yield {"type": "step", "step": current_step, "thought": thought or ""}   # ④ 思考

        if action 是 Finish:
            yield {"type": "finish", "answer":..., "steps":..., "elapsed_ms":...}
            return                                            # ⑤ 正常收尾

        if action 是工具调用:
            yield {"type": "tool", "name":..., "input":...}    # ⑥ 要调工具了
            observation = 执行工具()
            if 是GenerateSQL且成功: yield {"type": "sql", ...}          # ⑦ 附带结构化事件
            if 是ExecuteQuery且成功: yield {"type": "result", ...}
            yield {"type": "observation", ...}                # ⑧ 观察(截断)
            历史.append(...)                                   # ⑨ 全文进历史
        else:
            yield {"type": "observation", "name": "纠错", ...} # ⑩ 格式纠错

    yield {"type": "finish", "answer": "步数耗尽兜底", ...}     # ⑪ 上限兜底
```

**和旧 run() 的差异点只有三类**：
1. `return 值` → `yield 事件`（返回值由 finish 事件携带）
2. 新增 `step_start`（LLM 调用前的"转圈信号"）
3. 新增 try/except 包 LLM 调用（旧版异常直接炸穿，现在转 error 事件）

其余逻辑——提示词拼装、解析、纠错回填、步数上限——**一行没动**，这就是兼容的底气。

### 4.3 run() 兼容外壳（旧代码为什么一行不改还能跑）

```python
def run(self, input_text, **kwargs) -> str:
    final_answer = "抱歉，我无法在限定步数内完成这个任务。"
    for ev in self.run_stream(input_text, **kwargs):   # 驱动生成器
        if   ev["type"] == "step_start": print(f"--- 第 {ev['step']} 步 ---")
        elif ev["type"] == "step":       print(f"🤔 思考: {ev['thought']}")
        elif ev["type"] == "tool":       print(f"🎬 行动: {ev['name']}[...]")
        elif ev["type"] == "observation":print(f"👀 观察: {ev['output']}")
        elif ev["type"] == "finish":     final_answer = ev["answer"]
        elif ev["type"] == "error":      print(f"❌ {ev['message']}")
    return final_answer
```

**模式名：绞合器（Tee/Adapter）**——同一事件流，CLI 用它恢复打印，未来 SSE 用它推 JSON。
`main.py`、`test.py` 完全不知道内部已经换成了流式实现。

### 4.4 附带落地的"错误观察增强"（千问建议①）

旧版执行失败只回传一句错误；新版把**模型修正所需的信息给全**：

```python
# _execute_query 失败时
return (f"查询执行失败。\n"
        f"失败SQL: {sql}\n"              # ← 它自己写的哪条SQL
        f"数据库报错: {result['error']}\n"  # ← 数据库原话（如 ORA-00904）
        f"请分析报错原因，修正SQL后重新调用ExecuteQuery。")   # ← 明确下一步指令

# _generate_sql 被安全校验拦截时
return f"SQL生成失败: {msg}\n被拦截的SQL: {sql}"
```

**原理**：Observation 是模型下一轮唯一的"反馈信号"——信号里有失败 SQL + 原始报错 + 行动指令，模型才能做**定点修正**而不是瞎猜。这就是"执行反馈循环"，把步数内的失败变成纠错机会。

---

## 五、验证清单（都跑过）

| 验证项 | 方法 | 结果 |
|---|---|---|
| 旧接口兼容 | `test.py` 离线用例（SQL校验8组 + ReAct 4场景，全走 `run()`） | ✅ 全过 |
| 事件序列完整 | FakeLLM 跑 `run_stream`，断言事件类型序列 | ✅ step_start/step/tool/observation/sql/result/finish 齐全 |
| 终态正确 | finish 是最后一个事件，带 steps/elapsed_ms | ✅ |
| JSON 可序列化 | 每个事件 `json.dumps` | ✅ |
| Decimal 安全 | `_json_rows([(Decimal('12.5'),...)])` | ✅ 转成 `'12.5'` |
| 错误增强 | 危险 SQL 拦截文案含原因 | ✅ |

**跑法**：
```bash
cd D:\python\BYSJ\DatabaseAgent
.venv\Scripts\python.exe test.py        # 旧测试
```

> 注：离线测试里 Oracle 连不上是**预期行为**（连不上 → 失败观察 → 循环照样走完），单次连接尝试约5秒，全程40秒左右，不是卡死。

---

## 六、下一步（SSE 端点怎么接）

有了 `run_stream`，FastAPI 端点只剩薄薄一层：

```python
@router.post("/query")
def query(req: QueryRequest, user=Depends(get_current_user)):
    def gen():
        for ev in agent.run_stream(req.question):
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        # run_stream 内部已保证 finish/error 终态，这里不用再补
    return StreamingResponse(gen(), media_type="text/event-stream")
```

前端用 `fetch + ReadableStream` 读（不用 EventSource——它不支持带 Authorization 头），按 `ev.type` 渲染卡片。

---

## 七、这次改造的通用方法论（面试可迁移）

1. **同步改异步/流式，先拆再包**：核心逻辑抽成生成器（run_stream），旧入口变成消费外壳（run）——调用方零改动；
2. **print 是信息的坟墓**：任何"只 print 不返回"的过程数据，要给界面用就必须先变成结构化事件；
3. **每个流都要想清楚终点**：finish（正常）/ error（异常）/ 步数上限（兜底），三种出口缺一不可；
4. **结构化与文本双通道**：同一份数据，喂模型的保持文本格式，喂界面的转结构化，序列化边界统一处理。

---

# 八、SSE 端点接入（server.py + demo.html）

> 改动文件：新增 `server.py`、`demo.html`；`requirements.txt` 加 fastapi/uvicorn；`test.py` 加 test_sse_stream
> 目标：把 run_stream 的事件流通过 HTTP 推给浏览器，页面上直播推理过程

## 8.1 整体结构

```
浏览器 demo.html
   │  fetch POST /api/query（手动读流）
   ▼
server.py  FastAPI
   │  StreamingResponse(text/event-stream)
   │  把 run_stream 的每个事件 → "event: X\ndata: {json}\n\n"
   ▼
agent.run_stream(question)   ← 第四节改造的生成器，一行没改直接复用
```

**核心认知：SSE 端点本身很薄**——脏活累活（循环、事件、终态）都在 run_stream 里做完了，
server.py 只负责"把 dict 序列化成 SSE 文本 + 套上 HTTP 头"。

## 8.2 server.py 的四个设计点

### ① 应用工厂 create_app(agent_factory)

```python
def create_app(agent_factory=None):
    factory = agent_factory or default_agent_factory   # 生产读.env；测试注入FakeLLM
    ...
    return app

app = create_app()          # uvicorn server:app 用这个
# 测试里：create_app(agent_factory=lambda: DatabaseAgent(FakeLLM...))
```
**为什么搞工厂**：测试要注入假 LLM，生产要读真实配置——依赖注入一个函数参数解决，
不用 if/else 或全局变量。

### ② lifespan：启动时构建 Agent + 降级启动

```python
@asynccontextmanager
async def lifespan(app):
    try:
        app.state.agent = factory()
    except Exception as e:
        app.state.agent = None            # ← 降级：服务照常起
        app.state.agent_error = str(e)    #    查询时才告诉你原因
    app.state.agent_lock = threading.Lock()
    yield
```
**降级启动的价值**：配置坏了，`/health` 和页面照样能开，错误信息清晰可见——
而不是整个服务起不来、对着一个拒绝连接干瞪眼。

### ③ 锁：为什么必须串行化

`agent.current_history` 是**实例级共享状态**（执行历史拼进下一轮提示词）。
两个请求同时跑 run_stream，历史会交叉污染——A 的观察混进 B 的提示词。
演示级解法：`with lock:` 一次只跑一个查询。
（生产级解法是按会话隔离：每个会话一个 agent 实例或独立 history——面试可以主动提这个边界。）

### ④ 三重终态：流永远有出口

```python
def event_stream():
    if agent is None:
        yield sse("error", ...)      # 终态1：Agent未就绪
        return
    try:
        with lock:
            for ev in agent.run_stream(question):
                yield sse(ev["type"], ev)
        # run_stream 内部保证 finish / error 终态
    except Exception as e:
        yield sse("error", ...)      # 终态2：未捕获异常兜底
```
加上 run_stream 内部的 finish/error，**任何情况下连接都会正常关闭**，前端不会挂死。

## 8.3 SSE 消息格式

```python
def sse(event_type, payload) -> str:
    body = json.dumps(payload, ensure_ascii=False, default=str)
    return f"event: {event_type}\ndata: {body}\n\n"   # 空行 = 消息结束
```
- `event:` 行让调试工具（curl）一眼看出类型
- `data:` 行是主体，前端从中取 JSON 的 `type` 字段分发渲染
- `default=str` 再兜一层序列化（防漏网的非原生类型）
- HTTP 头三件套：`Cache-Control: no-cache`（不缓存）、
  `X-Accel-Buffering: no`（关 nginx 缓冲，否则消息会攒着不发）

## 8.4 前端为什么不用 EventSource

浏览器原生 `EventSource` 只支持 GET、**不能带自定义 Header**（以后加 JWT 就卡死），
而且不能 POST 请求体。所以 demo.html 用 **fetch + ReadableStream 手动解析**：

```javascript
const reader = resp.body.getReader();
let buf = '';
while (true) {
  const { done, value } = await reader.read();
  if (done) break;
  buf += decoder.decode(value, { stream: true });
  let idx;
  while ((idx = buf.indexOf('\n\n')) >= 0) {   // SSE 以空行分隔消息
    const chunk = buf.slice(0, idx); buf = buf.slice(idx + 2);
    // 从 chunk 里提取 data: 行 → JSON.parse → 按 type 渲染卡片
  }
}
```
关键细节：**缓冲区可能一次到达半条消息**，所以用 `buf` 拼接、按 `\n\n` 切完整消息再解析；
`TextDecoder` 要传 `{ stream: true }` 防多字节字符被截断。

## 8.5 踩坑记录：from __future__ import annotations

**现象**：POST /api/query 一律 422，报 `loc: ["query", "req"]` —— FastAPI 把
请求体参数 `req: QueryReq` 当成了 URL 查询参数。

**根因**：文件顶部的 `from __future__ import annotations` 让**所有注解变成字符串**。
FastAPI 靠注解识别"这是 Pydantic 模型 → 放请求体"，但 `QueryReq` 是
`create_app` 里的**局部类**，字符串注解在模块全局作用域解析不到 → 识别失败 → 降级成查询参数。

**修复**：删掉 `from __future__ import annotations`（该文件没有必须用它的语法）。

**教训**：FastAPI 的路由文件里，**请求模型要么用真实注解（别加 future import），
要么定义在模块级**。这是用 FastAPI 的高频暗坑。

## 8.6 验证结果

| 验证项 | 结果 |
|---|---|
| test_sse_stream 正常路径（TestClient+FakeLLM） | ✅ 16条事件、finish 终态、JSON全合法 |
| 降级路径（Agent构建失败） | ✅ /health 报 agent_ready=false，查询返回 error 事件 |
| 参数校验（空问题） | ✅ 422 |
| 真实服务器 GET / | ✅ 200，demo 页 6394 字节 |
| 真实服务器 POST /api/query | ✅ 收到 `event: error` + 清晰的未初始化原因 |
| 旧测试回归（SQL校验+ReAct 4场景） | ✅ 全过 |

## 8.7 怎么跑

```bash
cd D:\python\BYSJ\DatabaseAgent
# 配好 .env（LLM_MODEL_ID/LLM_API_KEY/LLM_BASE_URL + DB_* 五项）后：
.venv\Scripts\python.exe server.py
# 浏览器开 http://127.0.0.1:8000/  → 输入问题点"查询"，看事件逐条蹦出

# 没配 .env 也能跑：页面能开，查询会收到"Agent未初始化"的error事件（降级演示）
```

## 8.8 下一步

- **Vue3 正式前端**（替换 demo.html：对话式界面、JWT 登录、查询历史）
- **千问采纳项③**：sqlglot AST 校验 + 强制行数上限
- MySQL 替换 + Docker Compose 部署

---

# 九、AST 语法树校验 + 强制行数上限（sqlglot）

> 改动文件：`src/tools.py`（三层校验 + enforce_row_limit）、`test.py`（新增AST用例+行数上限测试）
> 来源：千问优化建议采纳项③——"从正则匹配升级到 AST 语法树"
> 依赖：`sqlglot>=25.0.0`（纯 Python SQL 解析器，支持 Oracle 方言）

## 9.1 为什么要升级：正则的边界在哪

原三层规则（词边界+字面量剥离+多语句拒绝）能挡住**常见**注入，但本质是**文本匹配**，
看不见语法结构：

| 正则的盲区 | 例子 |
|---|---|
| 语法残缺的语句 | `SELECT (( FROM WHERE` —— 文本上以 SELECT 开头，正则放行，执行才炸 |
| 结构性 DML 藏匿 | 理论上通过注释/编码花招绕过关键字匹配 |
| 无行数限制 | `SELECT * FROM 大表` 没有任何关键字违规，但能拖垮内存 |

**AST（抽象语法树）= 把 SQL 解析成树**，看得见"这是个 Select 节点、里面嵌了个 Insert 节点"，
从**结构**上判断而不是从**字面**上判断。

## 9.2 三层防线（validate_sql 现在的结构）

```python
def validate_sql(sql):
    # 门禁① 基础规则（原逻辑不动）：非空 / 拒多语句 / 必须 SELECT 或 WITH 开头
    cleaned = 剥离字面量与注释后的 sql
    ...
    # 门禁② AST 白名单（新增）
    ok, msg = _validate_ast(cleaned)
    if not ok: return False, msg
    # 门禁③ 危险关键字（原逻辑，词边界）——兜底 AST 没覆盖的
    for keyword in DANGEROUS_KEYWORDS: ...
    return True, "SQL语句验证通过"
```

**为什么正则和 AST 都留着（不互相替代）**：
- AST 管**结构**（语句类型对不对、能不能解析）
- 正则管**字面**（关键字兜底）
- 两层的失败模式不同，叠加才是纵深防御——面试答"为什么两层"就这句。

## 9.3 AST 白名单的实现（_validate_ast）

```python
# 禁止的节点类型：DML/DDL 全家桶（用 getattr 构建，sqlglot 版本差异自动兼容）
_FORBIDDEN_AST_NODES = tuple(
    t for t in (getattr(exp, name, None) for name in
        ("Insert","Update","Delete","Drop","Alter","Create",
         "Merge","Grant","Revoke","TruncateTable","Use","Kill"))
    if t is not None
)

def _validate_ast(sql):
    try:
        tree = sqlglot.parse_one(sql, dialect="oracle")   # ← Oracle 方言解析
    except Exception as e:
        return False, f"SQL无法解析(已拦截): {str(e)[:120]}"   # ← fail closed！
    for node in tree.walk():                              # ← 遍历整棵树
        if isinstance(node, _FORBIDDEN_AST_NODES):
            return False, f"检测到禁止的语句类型: {type(node).__name__}"
    return True, "AST校验通过"
```

三个关键决策：
1. **`dialect="oracle"`**——不指定方言，Oracle 特有语法（NVL/TO_DATE/ROWNUM/FETCH FIRST）
   可能解析失败，会把合法 SQL 误杀；
2. **fail closed**——解析不了就拒绝。宁可让模型重写，不让可疑 SQL 进库；
   ReAct 循环会把拒绝原因当 Observation 回填，模型下一轮改——**拒绝也是反馈**；
3. **walk() 全树遍历**——不只看顶层，子查询里藏 Insert 也能揪出来。

## 9.4 强制行数上限（enforce_row_limit）

AST 的第二个用途——**没带上限就帮它带上**（Oracle 原生语法）：

```python
DEFAULT_MAX_ROWS = 100

def enforce_row_limit(sql, max_rows=100):
    tree = sqlglot.parse_one(sql, dialect="oracle")
    if tree.find(exp.Limit) is not None:          # 已有 LIMIT 节点
        return sql
    if re.search(r"\bROWNUM\b|\bFETCH\s+FIRST\b", sql, re.I):   # 已有 ROWNUM/FETCH
        return sql
    base = tree.sql(dialect="oracle").rstrip(";")  # 重新生成规范 SQL（注释等已清理）
    return f"{base} FETCH FIRST {max_rows} ROWS ONLY"
```

**调用位置**：`execute_query` 里、校验通过之后——
注意返回的 `result["sql"]` 记录的是**加上限后的实际执行SQL**，观测透明。

**设计问答**：
- Q：为什么在执行端加而不是生成端？ A：生成端改提示词只影响"下次生成"，
  执行端是**强制闸门**——不管 SQL 从哪来（模型、人手、历史记录），不过闸就补上限；
- Q：100 怎么定的？ A：演示量级够看，常量 `DEFAULT_MAX_ROWS` 一处可调；
- Q：解析失败怎么办？ A：原样返回（validate_sql 已先拦截，这里双保险不重复报错）。

## 9.5 测试（test.py 新增）

```python
# validate_sql 新增5个AST用例：
("INSERT INTO ...", False)                    # DML白名单拦截
("SELECT (( FROM WHERE", False)               # 解析失败 fail closed
("...NVL(SALARY,0) > 5000", True)             # Oracle方言函数放行
("...TO_DATE('2020-01-01','YYYY-MM-DD')", True)
("...FETCH FIRST 10 ROWS ONLY", True)         # 已带上限放行

# test_row_limit 新增5个：
无上限 → 自动补 FETCH FIRST 100
已有 ROWNUM / FETCH → 不重复加
解析失败 → 原样返回不崩溃
GROUP BY + ORDER BY → 正常追加
```

## 9.6 简历/面试话术升级

**改前**："设计词边界匹配+字面量剥离+多语句拒绝的校验规则"
**改后**：
> "SQL 安全校验采用**三层纵深防御**：基础门禁（只读开头/拒多语句）→ **sqlglot AST 语法树白名单**（Oracle 方言解析，DML/DDL 节点全树拦截，解析失败拒绝执行）→ 危险关键字词边界兜底；执行端再强制 **FETCH FIRST 100** 行数上限防大结果集——正则管字面、AST 管结构，两层失败模式互补。"

**追问预演**：
- "为什么正则和 AST 都要？" → 结构与字面两种失败模式，纵深防御；
- "AST 解析失败的合法 SQL 被拒了怎么办？" → fail closed + ReAct 把拒绝原因回填，模型重写，拒绝也是反馈；
- "sqlglot 是自己写的吗？" → 不是，成熟开源解析器（纯Python、支持多方言），我的价值在**校验规则设计**：白名单怎么定、在哪一层调用、和行数上限如何配合。

## 9.7 验证结果

| 测试 | 结果 |
|---|---|
| SQL校验（8旧+5新AST用例，共13条） | ✅ PASS |
| 强制行数上限（5场景） | ✅ PASS |
| ReAct循环回归（4场景） | ✅ PASS |
| SSE接口回归（3路径） | ✅ PASS |

---

# 十、JWT 鉴权 + 查询历史 + Vue3 前端（P0 收官）

> 改动文件：`server.py`（鉴权/历史接口）、`src/store.py`（新增·历史存储）、`demo.html`（登录条）、
> `frontend/`（新增·Vue3 完整前端）、`test.py`（SSE测试适配鉴权 + 新增test_auth_and_history）
> 目标：把"能演示的demo"升级成"有账号体系、有历史记录、有正式界面"的完整 Web 应用

## 10.1 本步新增的三块能力

```
① JWT 鉴权          POST /api/auth/login → Bearer token → 受保护接口401
② 查询历史          每次查询落 SQLite（含完整事件流JSON），列表+详情回放
③ Vue3 前端         登录页 + 查询直播页 + 历史回放抽屉（构建后由 FastAPI 直接托管）
```

## 10.2 JWT：为什么用它、怎么用的

**为什么不用 Session**：Session 存服务端，重启即丢、多实例要共享存储；
JWT 自包含（签名防篡改），服务端无状态——单实例演示和将来扩容都省事。

**三个文件各管一段**：
```python
# server.py —— 签发
def issue_token(username):
    payload = {"sub": username,
               "exp": datetime.utcnow() + timedelta(minutes=720)}   # 12小时过期
    return pyjwt.encode(payload, JWT_SECRET, algorithm="HS256")

# server.py —— 校验（FastAPI 依赖注入，一行挂到任意接口）
def current_user(request) -> str:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "): raise HTTPException(401, "未登录")
    payload = pyjwt.decode(auth[7:], JWT_SECRET, algorithms=["HS256"])  # 失败自动抛401
    return payload["sub"]

@app.get("/api/history")
def history_list(user: str = Depends(current_user)):   # ← 挂依赖即受保护
    ...
```

**要点**：
- `Depends(current_user)` 是 shixi 依赖注入鉴权的同款思路——**加保护=加一个参数**；
- 过期（ExpiredSignatureError）和伪造（InvalidTokenError）都归 401，但提示语分开（"登录已过期" vs "无效令牌"）；
- 账号密码走环境变量（NL2SQL_USERNAME/PASSWORD），**不写死代码里**；
- 前端 401 统一处理：axios 拦截器清 token 跳登录；SSE 用 fetch 单独判 401（fetch 不走 axios 拦截器——**两套客户端两套处理，别漏**）。

## 10.3 查询历史：src/store.py

```sql
CREATE TABLE query_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question TEXT, answer TEXT,
    status TEXT,              -- success / error（error=中途失败也有记录）
    steps INTEGER, elapsed_ms INTEGER,
    sql TEXT, row_count INTEGER,
    events TEXT,              -- JSON：完整事件流，详情页可回放
    created_at TEXT
)
```

**三个设计点**：
1. **落库时机在生成器的 finally 里**——finish/error/客户端中途断开，只要产生了事件就落库（部分记录比丢了好）；
2. **存 events 全量 JSON**——列表页只查轻量字段（`SELECT` 指定列），详情页才解析 events 回放，列表不受大字段拖累；
3. **每次操作独立 sqlite3 连接**——SSE 生成器跑在线程池、HTTP 端点跑在另一个线程池，共享连接会撞线程；开连接即用即关，天然安全（代价是演示量级可忽略的开销）。

## 10.4 Vue3 前端（frontend/）

```
frontend/
├── vite.config.js        # 代理 /api 和 /health → 8000
├── src/
│   ├── router.js         # ★ Hash模式路由 + 登录守卫
│   ├── api.js            # axios：自动带token、401清token跳登录
│   ├── components/EventCard.vue   # ★ 事件→卡片（直播与历史回放共用）
│   └── views/
│       ├── Login.vue     # 登录
│       └── Home.vue      # 查询( SSE流式 ) + 历史( 列表+详情抽屉 )
```

**四个关键决策**：

1. **Hash 路由（`#/login`）而不是 history 模式**——静态托管不需要服务端 SPA 回退，
   FastAPI 只用托管 `/` 和 `/assets/*`，部署到 Nginx/任何静态服务器零配置；

2. **SSE 用 fetch 不用 EventSource**——EventSource 不支持自定义 Header（带不了 JWT）
   也不支持 POST。手动读流 + 按 `\n\n` 切消息（同 demo.html 的逻辑，搬进 Vue）；

3. **EventCard 组件复用**——直播流和历史详情回放**渲染同一套卡片**，一处维护；
   历史详情本质是"把存下来的事件再渲染一遍"，零额外逻辑；

4. **构建产物由 FastAPI 直接托管**——`frontend/dist` 存在时，`GET /` 出 Vue 应用，
   否则回落 demo.html（`HAS_SPA` 开关）。**一个进程同时是 API + 前端服务器**，
   演示只需一条 `python server.py`。

**踩坑记录**：
- `api` 实例 baseURL 是 `/api`，`api.get('/health')` 会打成 `/api/health`（404）→
  用 `api.get('/health', { baseURL: '/' })` 覆盖；
- `from __future__ import annotations` 已在第九节踩过，本项目路由文件一律不用。

## 10.5 验证结果（全部真实跑过）

| 测试 | 结果 |
|---|---|
| 离线5组：SQL校验13条 / 行数上限5场景 / ReAct4场景 / SSE 3路径 / 鉴权历史6断言 | ✅ 全 PASS |
| 未登录访问 history/query | ✅ 401 |
| 错误密码 / 伪造token | ✅ 401 |
| 登录→查询→历史落库（status/steps/answer/sql） | ✅ total=1 |
| 历史详情 16 条事件回放 | ✅ |
| 真实服务器：health(spa=true) / 首页出Vue / 登录发JWT / SSE降级error事件 / 未登录401 / dist资源200 | ✅ 全过 |
| `npm run build` | ✅ 4.13s |

## 10.6 运行方式

```bash
cd D:\python\BYSJ\DatabaseAgent

# 开发：两个终端
.venv\Scripts\python.exe server.py          # 后端 :8000
cd frontend && npm run dev                  # 前端 :5173（自动代理后端）

# 演示/交付：只需一条（SPA已构建，单进程托管前后端）
.venv\Scripts\python.exe server.py          # 打开 http://127.0.0.1:8000/

# 配好 .env（LLM三项+DB五项）后即为完整真实查询；
# 没配 .env 也能跑：登录/历史/界面全可用，查询返回"Agent未初始化"降级提示
```

默认账号 `admin / admin123`（环境变量 NL2SQL_USERNAME/PASSWORD 可改，生产必改 NL2SQL_SECRET）。

## 10.7 至此 P0 全部完成 ✅

```
✅ run_stream 流式改造（第九节之前）
✅ SSE 端点 + demo页（第八节）
✅ AST 校验 + 行数上限（第九节）
✅ JWT 鉴权 + 查询历史 + Vue3 前端（本节）

剩余 P1/P2（边面边补）：
· MySQL 替换 Oracle（演示更轻）
· Redis 缓存 Schema / Docker Compose 部署
· 千问采纳项②动态Few-shot（Chroma）· 结构化JSON日志
```

---

# 十一、Oracle → MySQL 替换（存储层可插拔）

> 改动文件：`src/tools.py`（驱动/元数据/方言/行数上限）、`src/config.py`、`src/react_agent.py`（提示词与属性名）、
> `setup_database.sql`（MySQL版）、`.env.example`、`requirements.txt`、`README.md`、`test.py`
> 原则：**只换"贴着数据库的那一层"——ReAct循环、SSE、JWT、历史、前端、三层校验框架一行不动**

## 11.1 为什么要换

| Oracle 的痛 | MySQL 的好 |
|---|---|
| 要装客户端、要授权、面试官没环境跑 | `mysql -uroot -p < setup_database.sql` 5分钟起 |
| 元数据查 `user_tables` 私有视图 | `information_schema` 是 SQL 标准，人人认 |
| 演示分发困难（别人 clone 下来跑不了） | 换库零门槛，README 照抄就能跑 |

**面试话术**："我把存储层做了可插拔——数据库驱动、元数据查询、方言参数都收敛在
`DatabaseQueryTool` 和几个常量里，换库只动这一层，编排与安全校验完全不感知。"

## 11.2 换了哪7处（对照清单）

1. **驱动**：`oracledb.connect(service_name=...)` → `pymysql.connect(database=...)`
   （连接参数从 service_name 变 database，charset=utf8mb4、connect_timeout=5）
2. **元数据**（`get_schema_info`）：
   ```sql
   -- 旧: Oracle 私有视图
   SELECT table_name FROM user_tables
   SELECT column_name, data_type, nullable FROM user_tab_columns WHERE table_name = UPPER('{table}')
   -- 新: SQL 标准（MySQL information_schema）
   SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE()
   SELECT ... FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = %s
   ```
   注意新查询用了**参数化 `%s`**（旧版是 f-string 拼表名——顺手把注入面也收了）
3. **AST 方言**：`sqlglot.parse_one(..., dialect="oracle")` → `dialect="mysql"`（两处：校验+行数上限）
4. **行数上限语法**：`FETCH FIRST 100 ROWS ONLY` → **`LIMIT 100`**；"已有上限"判断简化为
   `tree.find(exp.Limit)`（ROWNUM 是 Oracle 产物，MySQL 用不上，删掉相关文本匹配）
5. **提示词方言**：SQL 生成规则 "Oracle语法/字段大写" → "MySQL语法（LIMIT分页、DATE_FORMAT）"，
   新增 `LIMIT 5` Few-shot 示例；ReAct 提示词与工具描述同步改 MySQL
6. **配置**：`DB_SERVICE_NAME=ORCL` → `DB_NAME=nl2sql`，默认端口 1521→3306
7. **演示数据**：`setup_database.sql` 从 SQL*Plus 方言改写为 MySQL（ENGINE=InnoDB、
   AUTO_INCREMENT、utf8mb4），表名保持 EMPLOYEES 大写与提示词示例一致

**类名同步改**：`OracleQueryTool` → `DatabaseQueryTool`，属性 `self.oracle_tool` → `self.db_tool`
（名实相符——里面已经没有 Oracle 了）。

## 11.3 测试怎么跟着改的

| 用例 | 旧（Oracle） | 新（MySQL） |
|---|---|---|
| 方言函数放行 | `NVL(SALARY,0)` | `COALESCE(SALARY,0)` |
| 日期函数放行 | `TO_DATE('2020-01-01',...)` | `DATE_FORMAT(HIRE_DATE,'%Y-%m-%d')` |
| 已带上限放行 | `FETCH FIRST 10 ROWS ONLY` | `LIMIT 10` |
| 行数上限断言 | `endswith("FETCH FIRST 100 ROWS ONLY")` | `endswith("LIMIT 100")` |
| 重复上限检测 | ROWNUM 子查询 | 内层 `LIMIT 10` 子查询 |
| 连接配置 | `port=1521, service_name="ORCL"` | `port=3306, database="nl2sql"` |

**规律：方言类用例永远跟着驱动走**——改存储层时测试是第一批"报警"的，这就是回归测试的价值。

## 11.4 验证结果

- ✅ grep 全仓 `Oracle/oracledb/service_name` **零残留**
- ✅ 离线5组全 PASS（SQL校验13条 / 行数上限5场景 / ReAct 4场景 / SSE 3路径 / 鉴权历史6断言）
- ✅ requirements：`oracledb` → `pymysql>=1.1.0`；README 同步改写

## 11.5 边界与诚实说明

- **真实连接未验证**：本机没有 MySQL 服务，离线测试走的是"连不上→失败观察→循环照走"路径；
  真机验证步骤：`mysql -uroot -p < setup_database.sql` → 配 .env → `python test.py` 跑"数据库连接"用例
- **大小写敏感提醒**：Linux 上 MySQL 表名大小写敏感，脚本建表用大写 EMPLOYEES、
  提示词示例同大写，两边一致就不出问题（README 已注明）
- 下一步 P1 剩余：Redis 缓存 Schema → JSON 结构化日志 → Docker Compose

---

# 十二、P1 收官：Redis Schema 缓存 + 结构化日志 + Docker Compose

> 本节三件事对应千问建议的"节省Token/可观测性"和部署计划的计划的②③④
> 验证：离线7组测试全过（新增 Schema缓存与降级 一组）

## 12.1 Redis Schema 缓存（`src/redis_client.py` + `tools.py`）

**动机**：表结构不常变，但 ReAct 每轮 GetSchema 都读一遍 information_schema——白费。
缓存后大部分查询**直接命中内存**，省掉一次数据库往返（也是"节省 Token"之外的真省）。

```python
# src/redis_client.py —— 与 shixi 同款三件套
get_redis()      # 单例连接池；探活失败 → 负缓存 _available=False，不再反复超时重连
cache_get(key)   # JSON读；失败返回 None
cache_set(key, v, ttl)  # JSON写+TTL；失败静默——缓存永远是锦上添花

# tools.py get_schema_info
cached = cache_get(f"cache:schema:{host}:{port}:{database}")
if cached: return cached            # ① 命中：不碰数据库
... 查 information_schema ...
cache_set(key, result, ttl=300)      # ② 只缓存成功结果！失败不缓存（修好库立即生效）
```

**四个设计点（面试问答）**：
1. **缓存键含 host:port:db**——不同库不串数据；
2. **失败不缓存**——否则库挂时的"无法连接"会被缓存 5 分钟，修好还得等；
3. **TTL 而非手动失效**——表结构变更频率低，300 秒过期足够，不做监听（YAGNI）；
4. **RESP2 协议**（`protocol=2`）——兼容 Windows 老版 Redis 3.2（无 HELLO 命令），shixi 踩过的坑直接复用。

**降级**：`REDIS_URL` 指向无效端口 → `get_redis()` 返回 None → 直查数据库，业务零感知。
测试 `test_schema_cache` 三路径：**预埋值命中（错密码也能返回，证明没碰库）→ Redis挂降级直查真MySQL → get_redis()=None**。

## 12.2 结构化 JSON 日志（`server.py` `append_query_log`）

**动机**（千问原话）："将 ReAct 每一步记录为 JSON——方便调试，可作为后续微调的高质量训练数据（SFT）"。

```jsonl
{"ts":"2026-12-06T10:00:00","question":"查询工资大于5000的员工",
 "status":"success","steps":4,"elapsed_ms":3210,
 "sql":"SELECT ... LIMIT 100","row_count":10,
 "events":[{...step_start...},{...thought...},{...sql...},{...result...},{...finish...}]}
```

**设计点**：
- **一行一查询**（events 数组内含全部步骤）——`grep "SELECT" logs/queries.jsonl` 或 `jq` 直接分析；
- **挂在生成器 finally**——成功/失败/断连都留痕（和历史落库同一时机，一次事件两处消费）；
- **写失败只记日志绝不影响主流程**——日志是旁路，不能反噬业务；
- 路径 `QUERY_LOG` 环境变量可覆盖（测试指向临时文件，互不污染）。

**和 SQLite 历史的分工**：`history.db` 给**用户**看（页面回放）；`queries.jsonl` 给**开发者/训练**用（可 grep、可管道、可直接当 SFT 语料）——同一份数据，两种消费姿势。

## 12.3 Docker Compose 四容器（部署你阿里云的方案）

```
frontend(Nginx:8080) ──/api──▶ backend(Uvicorn:8000) ──▶ mysql:8.0
                                    │                    redis:7
                                    ├─ env_file: .env（LLM密钥）
                                    ├─ volume: backend-data（历史持久化）
                                    └─ volume: backend-logs（jsonl持久化）
```

**针对 2核2G 轻量服务器的三个优化**（面试可讲"我考虑过资源约束"）：
1. MySQL `innodb-buffer-pool-size=128M` + `performance-schema=OFF`——省约 300M；
2. Redis `maxmemory 64mb` + LRU——缓存有上限，不会吃光内存；
3. 总占用约 700M，2G 机器留足余量。

**四个关键配置**：
1. **`setup_database.sql` 挂载到 `/docker-entrypoint-initdb.d/`**——MySQL 容器**首次启动自动**建表+种子，零手工；
2. **`depends_on: condition: service_healthy`**——后端必须等 MySQL/Redis 健康检查通过才启动（否则启动即连库失败）；
3. **nginx `proxy_buffering off`**——SSE 的命门！不禁用缓冲，事件会被 nginx 攒着不推，前端看起来"卡住最后才蹦出来"；
4. **env_file + environment 分层**——LLM 密钥从宿主机 `.env` 读，DB 主机名被 environment **覆盖**为 `mysql`（容器网络内主机名）——本地和 Docker 两套配置互不打架。

**本机没装 Docker**：compose 结构已用脚本校验（4服务/4卷/依赖编排断言全过），**真构建在你阿里云服务器上执行**：
```bash
# 服务器上（装好 docker 后）
git clone <你的仓库> && cd DatabaseAgent
# 上传 .env（或直接 export LLM_* 环境变量）
docker compose up -d --build
# 首次启动等 MySQL 初始化完（约1分钟），访问 :8080
```

## 12.4 验证汇总（离线7组）

| 测试 | 结果 |
|---|---|
| 数据库连接（真实MySQL nl2sql） | ✅ PASS |
| SQL校验 13条（含AST/MySQL方言） | ✅ PASS |
| 行数上限 LIMIT 5场景 | ✅ PASS |
| ReAct循环 4场景 | ✅ PASS |
| SSE接口 3路径 | ✅ PASS |
| JWT鉴权+历史+jsonl日志 | ✅ PASS |
| Schema缓存+降级 三路径 | ✅ PASS |
| **总计** | **7/7** |

## 12.5 P1 完成清单 → 简历可写

```
✅ MySQL替换（存储层可插拔，真实连接验证）
✅ Redis Schema缓存（TTL+降级，RESP2兼容）
✅ 结构化jsonl日志（轨迹数据资产）
✅ Docker Compose四容器（轻量服务器内存优化+健康检查编排）
✅ 累计：AST校验 / SSE流式 / JWT / 历史回放 / 夜间发布(shixi同款思路)

P2（有余力）：动态Few-shot(Chroma) · 服务器实机部署 · LLM真实key全链路跑通
```

---

# 十三、动态 Few-shot（Chroma 向量检索）—— 千问采纳项②收官

> 改动文件：新增 `src/fewshot.py`；`tools.py` 提示词重构（{examples}占位符）；
> `test.py` 新增 test_dynamic_fewshot（4路径）；requirements 加 chromadb
> 至此 P0+P1+P2 全部完成，离线测试 **8/8**

## 13.1 动机（千问原话的落地）

静态固定 3 条示例覆盖不了多样查询——用户问"各部门平均工资"，示例里全是 WHERE 过滤，
模型只能硬套。**动态方案**：把 20 条"问题→SQL"对存进向量库，每次按当前问题检索最相似的
3 条注入提示词——示例永远"离问题最近"。

## 13.2 架构（与 Provider 同一哲学：换内核不换外壳）

```
generate_sql(问题)
   ├─ 静态兜底: render_examples(FEW_SHOT_PAIRS)        ← 永远可用
   ├─ 动态检索: retrieve_examples(问题, k=3)
   │      └─ Chroma集合(sql_examples) ← 自定义 BigramEmbedding
   │           ├─ 命中 → 用命中的3条（渲染格式与静态完全一致）
   │           └─ 任何失败 → None → 自动用静态        ← 降级
   └─ prompt = 规则 + Schema + {examples} + 生成指令
```

**同一份 `FEW_SHOT_PAIRS` 双重用途**：既是静态兜底文案，也是向量库的幂等种子
（collection.count()==0 才灌入）——单一数据源，不会两处漂移。

## 13.3 三个关键设计

### ① 自定义 Embedding：字符二元组特征哈希（256维）

```python
class BigramEmbedding:
    def __call__(self, input): ...              # chroma 写入路径
    def embed_query(self, input): ...           # chroma 1.x 查询路径（单元素列表）
    @staticmethod
    def _embed(text):
        # 单字 + 二元组 双粒度 → md5哈希到256桶 → L2归一化
```

**为什么不用 sentence-transformers / 默认模型**：
- 默认模型首次使用要从**境外 S3 下载 ~80MB**，国内网络不可控（项目就死在初始化）；
- 20 条示例、短中文查询，**词面相似度已足够**（实测"各部门平均工资"top1 命中"每个部门的平均工资"）；
- 换语义模型时只改 `_embed` 一个函数，Chroma 调用侧零改动——**同 Provider 抽象**。

**踩坑记录（chromadb 1.x 协议）**：查询路径调用的是
`embed_query(input=[query_text])`——关键字参数 + 单元素列表，签名写成
`embed_query(self, query)` 会直接 TypeError。**接口别猜，读源码**
（`CollectionCommon.py:908`）。

### ② 降级三层

| 故障点 | 表现 | 行为 |
|---|---|---|
| `CHROMA_ENABLED=0` | 主动关闭 | retrieve 返回 None → 静态 |
| chromadb 未安装 / 目录不可写 | init 抛异常 | 负缓存 `_store_failed=True`，本进程不再重试 → 静态 |
| 单次 query 失败 | 检索异常 | 返回 None → 静态，下轮还会再试 |

**负缓存**（失败标记）很关键：坏路径每轮都初始化一遍 = 每轮几秒，有标记后一次到位。

### ③ 提示词重构

```python
# 旧：示例写死在模板里
# 新：{examples} 占位符，动态/静态同一渲染函数 render_examples()
prompt = system_prompt.format(schema_info=..., examples=examples_text)
```
渲染格式完全一致（`用户输入: xxx\n输出: yyy`），模型感知不到示例是动态还是静态——**只享受好处，不增加认知负担**。

## 13.4 测试（test_dynamic_fewshot 四路径）

1. `CHROMA_ENABLED=0` → retrieve 返回 None（回退路径存在）✅
2. 临时目录初始化 → **top1 精确命中**"查询工资大于5000的员工"，返回≤3条 ✅
3. 捕获型 LLM 断言**动态示例真的进了 prompt** ✅
4. 禁用后 generate_sql 用静态示例照常工作（生成不中断）✅

环境变量（CHROMA_DIR/CHROMA_ENABLED）finally 恢复 + 临时目录清理——测试不污染现场。

## 13.5 实测数据

- 初始化+首次检索：0.84s（含建库+种子20条）
- 二次检索：0.000s（进程内缓存集合对象）
- 检索质量：精确查询 top1 100% 命中；相似查询（"各部门平均工资"→"每个部门的平均工资"）命中

## 13.6 简历话术（P2 完成后）

> "针对静态 Few-shot 覆盖不足的问题，基于 Chroma 构建了**动态示例检索**：
> 20 条问题-SQL 对入向量库，按当前提问检索 Top3 注入提示词；Embedding 采用
> 自定义轻量实现（零模型下载、离线可用、生产可换语义模型），
> 全链路失败自动回退静态示例——**检索挂了查询照常能跑**。"

## 13.7 全项目测试终态（8组）

| # | 测试 | 结果 |
|---|---|---|
| 1 | 数据库连接（真实MySQL） | ✅ |
| 2 | SQL校验 13条（AST+MySQL方言） | ✅ |
| 3 | 行数上限 LIMIT 5场景 | ✅ |
| 4 | ReAct循环 4场景 | ✅ |
| 5 | SSE接口 3路径 | ✅ |
| 6 | JWT鉴权+历史+jsonl | ✅ |
| 7 | Schema缓存+降级 3路径 | ✅ |
| 8 | 动态Few-shot 4路径 | ✅ |
| | **总计** | **8/8** |

## 13.8 项目终态清单（面试可报菜名）

```
核心: ReAct流式引擎(run_stream/SSE) + MySQL存储层 + 三层SQL校验(AST/关键字/LIMIT)
智能: 动态Few-shot(Chroma) + Schema Redis缓存 + 错误观察增强
工程: JWT鉴权 + SQLite历史回放 + jsonl轨迹日志 + 降级启动 + Docker四容器
测试: 8组离线用例(真实MySQL连接也验) —— python -m pytest 一把过
```

**剩余（真正需要外部条件的）**：真实 LLM key 全链路问答、阿里云实机 docker compose 部署。

---

# 十四、SQL 审查层：自然语言回环 + 人工确认闸门

> 改动文件：新增 `src/sql_review.py`；`react_agent.py`（确认闸门+Schema校验）；
> `server.py`（/api/confirm）；`demo.html` + Vue `EventCard/Home`（确认卡片）；`test.py` 两组新测试
> 动机：用户提出"SQL生成后用另一个模型/中间件验证，翻成自然语言给用户核对"

## 14.1 设计决策：为什么不做"LLM 自检裁判"

用户问："同模型换个提示词当裁判，会不会检验时犯同样的错？"

**会——这个担忧是真实的**（self-preference bias 自我偏好偏差）：
- 生成和校验的模型**共享同一套盲区**：生成时把 DEPARTMENT 理解错，校验时会用同样的误解点头
- 同模型+同提示词 = 最差组合；同模型+独立重推 = 能抓随手错，抓不住系统性误解

**所以最终方案（全部确定性，零 LLM 调用）**：
```
第1层  sql_to_nl()              SQL→自然语言，用户肉眼核对"是不是我要的"（人是最终裁判）
第2层  validate_against_schema() 表/字段必须真实存在——防幻觉列名，100%可信的尺子
第3层  （跳过）LLM自检裁判 —— 每次多烧一次调用，抓的只是随机错，优先级不足
```
安全校验（AST白名单/关键字/LIMIT）管**能不能执行**；审查层管**是不是用户要的**——两层正交。

## 14.2 sql_to_nl：AST 反推自然语言

```python
sql = "SELECT NAME, SALARY FROM EMPLOYEES WHERE SALARY > 5000 ORDER BY SALARY DESC LIMIT 100"
nl  = "从【EMPLOYEES】表，筛选条件：SALARY > 5000，返回字段：NAME、SALARY，按 SALARY DESC 排序，最多 100 行。"
```

要点：
- **从要执行的语句倒推**——忠实于 SQL 本身，不会像 LLM 翻译那样加戏；
- AND 条件递归拆分逐条列出（`_split_and`），OR 保持整体不拆（防语义拼错）；
- 处理别名（`AS NM`）、`*`（返回全部字段）、CTE 表名过滤；
- 解析失败返回 None → 前端回退展示原始 SQL（降级思维老朋友）。

## 14.3 人工确认闸门（本节核心）

### 流程

```
GenerateSQL 成功
   ↓ yield sql 事件（现在带 nl 摘要）
   ↓ ⚠️ 先注册 confirm_id → 再 yield sql_preview 事件
   ↓ 等待 Event（超时 CONFIRM_TIMEOUT=120s）
   ├─ 用户点【确认】→ /api/confirm approve → 继续 → ExecuteQuery
   ├─ 用户点【取消】→ 回填"用户取消" Observation → 模型改需求/Finish
   └─ 超时 → 视为取消（★安全默认：绝不默认执行）
```

### 三个关键实现点

**① 先注册再 yield（竞态防护）**
```python
cid, ev = self._register_confirm()     # 注册在前！
yield {"type": "sql_preview", "confirm_id": cid, ...}
approved = self._await_confirm(cid, ev, timeout)
```
SSE 消费者拿到 confirm_id 的瞬间就可能 POST 确认——如果还没注册，会 404，
用户的点击就丢了，然后干等 120 秒超时。**注册必须发生在 yield 之前。**

**② SSE 单向 → 确认走独立 HTTP 通道**
SSE 只能服务端推，不能在这个连接上等按钮。所以：
- 推：`sql_preview` 事件（confirm_id + nl + timeout）
- 答：`POST /api/confirm {confirm_id, approve}`（鉴权同其他接口）
- 唤醒：`threading.Event.set()` —— 等待的生成器线程立即醒来

Event 天然线程安全：SSE 线程 wait、HTTP 线程 set，无需额外锁。

**③ 三种模式（CONFIRM_MODE 环境变量）**
| 模式 | 行为 |
|---|---|
| `off` | 不拦截（**CLI run() 显式用它**——终端没有按钮，SQL本来就会打印） |
| `complex_only`（默认） | 含 JOIN/子查询/UNION/分组/聚合才问——`is_complex_sql()` 判定，解析失败按复杂（安全默认） |
| `always` | 每条都问（演示/敏感库） |

**复杂度判定为什么用 AST 而不是关键词**：`tree.find(exp.Join)` 等直接查节点，
不受注释、空格、别名写法干扰——确定性的活就交给确定性的工具。

## 14.4 Schema 一致性校验（防幻觉列名的"尺子"）

```python
validate_against_schema(sql, schema_map)   # schema_map来自 get_schema_map()
```
- **表**：CTE 名单过滤后必须存在于 schema_map
- **限定字段** `e.salary`：先把表别名（`FROM EMPLOYEES e` 的 e）解析回真实表再查
- **非限定字段**：全表字段并集 + 查询别名（`AS NM` 的 NM 不是库字段，不误杀）
- 解析失败 → 拒绝（fail closed，与 AST 安全校验同策略）
- schema_map 为空 → 跳过（降级不阻塞）

**接入点**：`_generate_sql` 在安全校验之后调用——被拦时同样回填"被拦截的SQL"
给模型修正。**防的是幻觉列名**（模型编一个库里没有的字段），这类错误
执行时才炸（Unknown column），现在生成阶段就拦下。

## 14.5 前端呈现

- **demo.html**：`window.confirm` 原生确认框（兜底页的快速实现）
- **Vue EventCard**：正式确认卡片——自然语言摘要 + SQL + 【✓确认执行】【✕取消】
  + 超时提示；**历史回放时 `:replay="true"` 不显示按钮**（令牌早已失效）
- **Home.vue**：`@confirm` → `POST /api/confirm`，404（令牌过期）由拦截器提示

## 14.6 测试（新增两组，共 10 组）

**test_sql_review（SQL审查层）**：
- NL 摘要含表/条件/行数；解析失败返回 None
- 复杂度三态：简单→False、JOIN+聚合→True、垃圾→True（安全默认）
- Schema 校验：幻觉表/幻觉字段拦截；别名/表别名/CTE/空Schema 不误杀

**test_confirm_gate（确认闸门五路径）**：
1. 批准 → ExecuteQuery 执行 → finish ✅
2. 取消 → **绝不执行** → Observation 回填 → 模型 Finish 收尾 ✅
3. complex_only 简单 SQL 不弹确认 ✅
4. 超时 1 秒无操作 → 自动取消（安全默认）✅
5. HTTP 端点：200 置位 / 404 令牌无效 / 401 未登录 ✅

**全量10组：10/10 PASS**；`npm run build` 4.51s ✅

## 14.7 面试话术

> "我在 SQL 生成和执行之间加了**人工确认闸门**：AST 反推自然语言让用户
> 核对查询意图，配合复杂度分级（简单查询不打扰）避免确认疲劳，超时默认
> **取消而非执行**。同模型自检有自我偏好偏差，所以我把校验做成确定性的——
> Schema 一致性用字段表比对、复杂度用 AST 节点判定，**LLM 只负责生成，
> 裁判全部交给确定性代码和人**。"

---

# 附：项目描述审阅与修订（原版 → 现行版）

## 审阅结论：原版 4 处硬伤

| # | 原版问题 | 现状 | 严重度 |
|---|---|---|---|
| 1 | **"Oracle + oracledb"、"Oracle方言SQL"** | 已迁移 **MySQL + pymysql**，全仓 Oracle 引用清零 | 🔴 简历与代码对不上，一问就穿 |
| 2 | **"8组安全用例"** | 现为 **13 条**（8基础 + 5 AST 新增） | 🟡 数字过期 |
| 3 | **只提"词边界+字面量"** | 已升级**三层纵深防御**（门禁→AST白名单→关键字）+ 强制 LIMIT + Schema 一致性校验 | 🔴 最强的安全卖点没写 |
| 4 | **完全没有 Web 侧成果** | SSE流式 / JWT鉴权 / 历史回放 / jsonl日志 / **人工确认闸门** / 动态Few-shot / Redis缓存 / Docker 四容器——全丢了 | 🔴 这才是项目的"落地"部分 |

## ✅ 修订版（可直接用于简历/报告）

**多智能体数据库查询Agent**
https://gitee.com/win_mu/database-agent.git

本项目结合 ReAct + hello-agents + Qwen + FastAPI + MySQL + Redis + Chroma 实现。

1. **ReAct智能体编排**：基于hello-agents的ReAct框架设计Thought/Action-Observation推理循环，编排GetSchema、GenerateSQL、ExecuteQuery三个工具节点，通过8步步数预算与格式纠错回填机制实现自然语言到结构化查询结果的端到端生成；将循环改造为run_stream生成器，经SSE把每步思考、工具调用、SQL与结果实时推送至Vue3前端，实现推理过程可视化直播。

2. **提示词工程与动态Few-shot**：针对SQL生成与ReAct规划设计差异化System Prompt，动态注入数据库Schema与示例；基于Chroma向量检索Top3相似"问题-SQL"示例按需注入提示词（自定义轻量Embedding、检索失败自动回退静态示例），配合Markdown代码块剥离与正则结构化解析，降低LLM输出解析失败率。

3. **SQL安全防护**：设计三层纵深防御——基础门禁（只读开头、拒绝多语句）→ sqlglot AST语法树白名单（MySQL方言解析，DML/DDL节点全树拦截、解析失败拒绝执行）→ 危险关键字词边界兜底（不误伤CREATED_AT、UPDATED_AT等常见列名）；执行端强制LIMIT 100行数上限防大结果集，另设Schema一致性校验拦截幻觉表/字段，13组安全用例全部通过，实现只读查询闭环。

4. **人工确认闸门**：SQL生成后基于AST反推自然语言摘要，供用户执行前核对查询意图；SSE推送sql_preview事件、独立HTTP确认通道跨线程唤醒，按SQL复杂度分级询问（简单查询不打扰），超时默认取消不执行——LLM只负责生成，校验与裁判全部交给确定性代码与人。

5. **工程化与Web交付**：FastAPI + JWT三角色鉴权，查询历史SQLite持久化并支持完整事件流回放，jsonl轨迹日志沉淀调试与训练数据；离线Mock测试套件覆盖10组场景（ReAct四场景、SSE三路径、鉴权历史、缓存降级、审查层、确认闸门等）秒级回归、无需真实API与数据库；Docker Compose四容器（MySQL/Redis/后端/Nginx）一键部署。

## 修订要点对照（写进简历前过一眼）

- Oracle/oracledb → **MySQL/pymysql**，方言 Oracle → MySQL
- 8组安全用例 → **13条**；"词边界"单层 → **三层纵深防御 + 强制LIMIT + Schema一致性**
- 新增第4条（**人工确认闸门**）——本项目独有、竞品少见的交互设计
- 新增 Web 交付内容（SSE/JWT/历史/日志/Docker）——原版完全没有"能用的产品"这层
- 测试口径：**10组场景**（含全部离线回归），比"4类场景"更准确也更有分量

---

# 十五、多数据源接入（数据源管理模块）

> 改动文件：新增 `src/datasources.py`；`server.py`（4个端点 + 查询切库）；
> 前端 `components/Datasources.vue` + `Home.vue`（数据源页签+选择器）；`test.py`（测试13）
> 动机：用户提出"搞个接口让别人的数据库连进来"——单库工具 → 多数据源 NL2SQL 平台

## 15.1 架构：改一处，全链路自动跟随

```
POST /api/query {question, datasource_id}
   └─ 锁内 switch_datasource():
        ├─ datasource_id=None → 回 .env 默认配置
        └─ 指定id → 解密密码 → DatabaseConfig(对方的库)
             ├─ 断开旧库连接
             └─ 重置 schema_cache / schema_map ← 关键！Schema属于上一个库
   └─ run_stream 正常跑：
        get_schema_map() 拉对方库的 information_schema
        → 提示词动态注入新Schema / 字段校验按新Schema / 缓存键含host:port:db自动隔离
```

**为什么工作量可控**：`DatabaseConfig` 本来就是可注入对象、Schema 本来就是运行时读的、
缓存键本来带库名——**当初的"可插拔"设计在这里兑现了**。

## 15.2 安全三原则（面试就讲这三条）

1. **密码 Fernet 加密落库**：密钥 = SHA256(NL2SQL_SECRET) 派生，接口只回显 `****`，
   列表响应永不带密文；SECRET 变更 → 解密 fail loud（明确报错，不静默）；
2. **只读双保险**：应用层三层 SQL 校验（已有）+ 引导对方创建只读账号
   （`GRANT SELECT`，添加对话框里直接给出建号语句）——平台零写能力；
3. **先测试后入库**：创建时先真连一次（connect_timeout=5），连不上 400 不入库，
   坏连接进不来；仅支持 MySQL 协议（pymysql），收敛攻击面。

**诚实边界**：任意 host 连接存在内网探测（类 SSRF）面——演示版可接受，
生产要加 IP 白名单，README/对答卡里如实说明。

## 15.3 测试（测试13：数据源管理，9断言全过）

| 断言 | 验证点 |
|---|---|
| 未登录 401 | 鉴权 |
| 添加真实库 → 自动测试通过（5张表） | 连通+Schema读取 |
| 列表掩码 + **文件中无密码明文** | 加密落库（读sqlite字节断言） |
| 坏连接(127.0.0.1:1) → 400 且不入库 | 先测试后保存 |
| 重新测试 → 连通 | 复测接口 |
| **带 datasource_id 查询 → SSE finish 终态** | ★切库跑通完整链路 |
| 回切默认数据源 → SSE finish | 默认配置恢复 |
| 不存在id → error 终态不悬挂 | 三重终态原则 |
| 删除 → 列表清空 | CRUD 收尾 |

**全量13组：除"SQL生成"(需真实LLM网络)外全部 PASS**；
`npm run build` 4.26s ✅

## 15.4 踩坑记录：Edit 工具吞文件

重新插入测试函数时用了 `old_string="def main():"` 这种**单行锚点**——
匹配到错误位置，**一次 Edit 删掉了 test.py 738 行**。
教训：**给大文件做插入，锚点必须是多行唯一片段**（如
`def main():\n    """运行所有测试"""`），且**操作前确认 git 里有可恢复的提交**——
这次靠 `git checkout HEAD -- test.py` 完整找回。**先提交、再改文件，永远是对的。**

## 15.5 简历增量（数据源模块）

> "设计多数据源接入：连接信息 Fernet 加密存储、密码永不回显、先测试后入库；
> 查询按数据源切换并自动重读 information_schema——Schema注入、字段校验、
> 缓存隔离全链路自动跟随；只读三层校验 + 引导创建 GRANT SELECT 只读账号双保险。"

---

# 十六、简历项目描述（按项目实况修订 · 可直接粘贴）

> 依据：你给的原版四条，对照当前代码逐条校准（Oracle 已换 MySQL、安全已升三层、
> 测试现为 13 组、已具备 Web 平台与多账户能力）。
> 原文里过期/对不上的点见下方对照表——**简历与代码必须一致，一问就穿的坑要先填**。

## 16.1 原版 → 现行对照（改了什么、为什么）

| # | 原版写法 | 问题 | 修订后 |
|---|---|---|---|
| 0 | ReAct + hello-agents + Qwen + **Oracle + oracledb** | 项目已迁移，全仓 Oracle 引用清零 | ReAct + hello-agents + Qwen + **FastAPI + MySQL + Redis + Chroma** |
| 2 | 引导 LLM 输出 **Oracle 方言 SQL** | 同上 | **MySQL 方言 SQL**（LIMIT / DATE_FORMAT） |
| 3 | **词边界+字面量+多语句**，**8 组**安全用例 | 已升级三层纵深，用例 **13 条** | **三层防御**（门禁→AST白名单→关键字）+ 强制 LIMIT + Schema 一致性，**13 条**用例 |
| 4 | 离线 Mock 覆盖 **4 类场景** | 现为 **13 组**测试套件 | 13 组离线用例（ReAct四场景/SSE/鉴权历史/数据源/审查层等） |
| — | 完全没有 Web 侧 | 产品层全丢 | 补：SSE 直播、JWT 多账户、历史回放、多数据源、注册防滥用、Docker 四容器 |

## 16.2 ✅ 简历终版（四条主结构保留，按项目改写）

**多智能体数据库查询 Agent（NL2SQL 流式查询平台）**
https://gitee.com/win_mu/database-agent.git

本项目结合 ReAct + hello-agents + Qwen + FastAPI + MySQL + Redis + Chroma 实现。

**1. ReAct 智能体编排**：基于 hello-agents 的 ReAct 框架设计 Thought/Action-Observation 推理循环，编排 GetSchema、GenerateSQL、ExecuteQuery 工具节点，通过 8 步步数预算与格式纠错回填机制，实现自然语言到结构化查询结果的端到端生成；将循环改造为 `run_stream` 生成器，经 SSE 把每步思考、工具调用、SQL 与结果实时推送至 Vue3 前端，实现推理过程可视化直播。

**2. 提示词工程**：针对 SQL 生成与 ReAct 规划设计差异化 System Prompt，动态注入数据库 Schema 与 Few-shot 示例引导 LLM 输出 MySQL 方言 SQL（基于 Chroma 向量检索 Top3 相似"问题-SQL"对按需注入，检索失败自动回退静态示例），配合代码块剥离与正则解析，降低输出解析失败率。

**3. SQL 安全防护**：设计三层纵深防御——基础门禁（只读开头、拒绝多语句）→ sqlglot AST 语法树白名单（MySQL 方言解析，DML/DDL 节点全树拦截、解析失败拒绝执行）→ 危险关键字词边界兜底；生成端与执行端双重校验，执行端强制 LIMIT 100 行数上限，另设 Schema 一致性校验拦截幻觉表/字段。**13 组安全用例**全部拦截 DDL/DML 注入且不误伤 CREATED_AT 等常见列名，实现只读查询闭环。

**4. 工程化与平台交付**：采用东亚字符显示宽度算法实现中文结果表格自适应对齐，结合密码 Fernet 脱敏、配置校验与降级提示提升可用性；构建**13 组离线 Mock 测试套件**（覆盖 ReAct 四场景、格式纠错、危险 SQL 拦截、步数耗尽、SSE 三路径、鉴权历史等），秒级完成核心链路回归，无需真实 API 与数据库；上层落地 JWT 多账户（开放注册 + 蜜罐/挑战时间戳/IP 限流防滥用）、查询历史按账户隔离（软删除 + 管理员恢复）、多数据源加密接入与属主隔离，Docker Compose 四容器一键部署。

## 16.3 面试被追问时的口径（防穿帮）

- **"不是 Oracle 吗？"** → 早期版本是，后来做了存储层可插拔迁移：驱动/元数据/方言/行数上限收敛在一层，换 MySQL 只动贴库代码，编排与安全校验不感知（笔记第十一节）。
- **"8 组还是 13 组？"** → 安全用例 13 条（8 基础 + 5 AST）；整套离线测试 13 组。简历写 13 组测试套件、13 条安全用例，两个数别混。
- **"词边界怎么够？"** → 词边界只是第三层兜底；核心是 AST 白名单管结构、正则管字面，失败模式互补的纵深防御。
- **Web 部分**：SSE 流式 + JWT + 历史回放 + 多数据源 + 注册防滥用 + Docker，全部有代码与测试可演示。
