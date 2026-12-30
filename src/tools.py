"""
数据库查询工具集
"""
import os
import re
import unicodedata
from typing import Dict, Any, Tuple

import pymysql
import sqlglot
from sqlglot import exp
from hello_agents import HelloAgentsLLM

from .config import DatabaseConfig
from .redis_client import cache_get, cache_set

# 危险关键字（词边界匹配，避免误伤 UPDATED_AT / CREATED_AT 等常见列名）
DANGEROUS_KEYWORDS = (
    "DROP", "DELETE", "UPDATE", "INSERT", "TRUNCATE",
    "ALTER", "CREATE", "GRANT", "REVOKE", "MERGE",
    "EXEC", "EXECUTE", "CALL", "LOCK",
    "OUTFILE", "DUMPFILE", "LOAD_FILE", "SLEEP",
    "BENCHMARK", "GET_LOCK", "RELEASE_LOCK",
    "HANDLER", "PREPARE", "DEALLOCATE",
)

# 禁止访问的系统库（防止读取权限表/元信息泄露）
_FORBIDDEN_SYSTEM_SCHEMAS = {
    "information_schema", "mysql", "performance_schema", "sys",
}

# 禁止调用的危险函数（文件读写、延迟 DoS、系统命令）
_FORBIDDEN_FUNCTIONS = {
    "load_file", "load_extension", "sleep", "benchmark",
    "get_lock", "release_lock", "is_free_lock", "is_used_lock",
    "sys_eval", "sys_exec",
}

# AST 层禁止的语句节点（sqlglot 白名单的反面：出现即拒绝）
# 用 getattr 构建，版本间不存在的类型自动跳过
_FORBIDDEN_AST_NODES = tuple(
    t for t in (
        getattr(exp, name, None)
        for name in (
            "Insert", "Update", "Delete", "Drop", "Alter", "Create",
            "Merge", "Grant", "Revoke", "TruncateTable", "Use", "Kill",
            "Command", "Transaction", "Set", "Into", "LoadData",
            "Pragma", "Attach", "Detach",
        )
    )
    if t is not None
)

# 允许的顶层查询节点白名单
_ALLOWED_ROOT_NODES = tuple(
    t for t in (
        getattr(exp, name, None)
        for name in ("Select", "Union", "Subquery")
    )
    if t is not None
)

DEFAULT_MAX_ROWS = int(os.getenv("SQL_MAX_ROWS", "100"))   # 强制行数上限（MySQL: LIMIT n）
DEFAULT_READ_TIMEOUT = int(os.getenv("DB_READ_TIMEOUT", "15"))  # 单条查询读取超时（秒）


def _validate_ast(sql: str) -> Tuple[bool, str]:
    """AST 级纵深校验：单语句 + 顶层只读白名单 + 禁止节点/系统库/危险函数
    - 解析失败或多语句 → 拒绝（fail closed，交给模型重写）
    - 遍历整棵树，出现 DML/DDL/INTO OUTFILE/系统库/危险函数 → 拒绝
    """
    try:
        trees = [t for t in sqlglot.parse(sql, dialect="mysql") if t is not None]
    except Exception as e:
        return False, f"SQL无法解析(已拦截): {str(e)[:120]}"
    if not trees:
        return False, "SQL无法解析(已拦截)"
    if len(trees) > 1:
        return False, "不允许执行多条SQL语句"

    tree = trees[0]
    if _ALLOWED_ROOT_NODES and not isinstance(tree, _ALLOWED_ROOT_NODES):
        return False, f"只允许只读SELECT查询，检测到: {type(tree).__name__}"

    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_AST_NODES):
            return False, f"检测到禁止的语句类型: {type(node).__name__}"

        # 拦截系统库与 sqlite 系统表
        if isinstance(node, exp.Table):
            db_name = str(node.db or "").strip().lower()
            tbl_name = str(node.name or "").strip().lower()
            if db_name in _FORBIDDEN_SYSTEM_SCHEMAS or tbl_name in _FORBIDDEN_SYSTEM_SCHEMAS:
                return False, f"禁止访问系统库或元数据表: {db_name or tbl_name}"
            if tbl_name.startswith("sqlite_"):
                return False, f"禁止访问系统表: {tbl_name}"

        # 拦截危险函数（如 SLEEP / BENCHMARK / LOAD_FILE）
        if isinstance(node, (exp.Func, exp.Anonymous)):
            fn_name = ""
            if isinstance(node, exp.Anonymous):
                fn_name = str(getattr(node, "name", "") or "").lower()
            else:
                try:
                    fn_name = str(node.sql_name() or "").lower()
                except Exception:
                    fn_name = type(node).__name__.lower()
            if fn_name in _FORBIDDEN_FUNCTIONS:
                return False, f"禁止调用危险函数: {fn_name}"

    return True, "AST校验通过"


def enforce_row_limit(sql: str, max_rows: int = DEFAULT_MAX_ROWS) -> str:
    """AST 层强制外层行数上限：
    - 仅检查最外层 LIMIT（子查询里的 LIMIT 不能绕过外层保护）
    - 缺失外层 LIMIT 时自动补 LIMIT max_rows
    - 已有外层 LIMIT 但数值超过 max_rows 时强制封顶为 max_rows
    """
    try:
        tree = sqlglot.parse_one(sql, dialect="mysql")
    except Exception:
        return sql
    if tree is None:
        return sql

    outer_limit = tree.args.get("limit")
    if outer_limit is not None:
        # 检查是否超过上限
        try:
            lim_expr = outer_limit.expression
            if isinstance(lim_expr, exp.Literal) and lim_expr.is_int:
                val = int(lim_expr.this)
                if val > max_rows:
                    tree.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
                    return tree.sql(dialect="mysql")
        except Exception:
            pass
        return sql

    try:
        if isinstance(tree, (exp.Select, exp.Union)):
            return tree.limit(max_rows).sql(dialect="mysql")
        base = tree.sql(dialect="mysql").rstrip().rstrip(";")
    except Exception:
        base = sql.strip().rstrip(";")
    return f"{base} LIMIT {max_rows}"


def validate_sql(sql: str) -> Tuple[bool, str]:
    """校验 SQL 是否为安全的只读查询，生成端与执行端共用同一校验。
    三层防线：①基础门禁（空/多语句/只读开头）②AST 白名单与系统库/函数拦截 ③危险关键字兜底"""
    raw = (sql or "").strip()
    if not raw:
        return False, "SQL语句为空"

    # ---- 门禁①：基础规则 ----
    # 剥离字符串字面量（兼容转义引号 \' 与 ''）与注释，避免字符串内容误判
    cleaned = re.sub(r"'(?:\\.|''|[^'\\])*'", "''", raw)
    cleaned = re.sub(r"--[^\n]*", " ", cleaned)
    cleaned = re.sub(r"/\*.*?\*/", " ", cleaned, flags=re.DOTALL)
    cleaned = cleaned.strip().rstrip(";").strip()

    if not cleaned:
        return False, "SQL语句为空"
    if ";" in cleaned:
        return False, "不允许执行多条SQL语句"

    if not cleaned.upper().startswith(("SELECT", "WITH")):
        return False, "只允许SELECT查询语句"

    # ---- 门禁②：AST 语法树白名单（使用原始 SQL 的去注释版，保证 AST 解析完整） ----
    ok, msg = _validate_ast(raw.rstrip(";").strip())
    if not ok:
        return False, msg

    # ---- 门禁③：危险关键字（词边界，兜底 AST 未覆盖的场景） ----
    for keyword in DANGEROUS_KEYWORDS:
        if re.search(rf"\b{keyword}\b", cleaned.upper()):
            return False, f"不允许使用 {keyword} 语句"

    return True, "SQL语句验证通过"


class DatabaseQueryTool:
    """MySQL 数据库查询工具"""

    def __init__(self, config: DatabaseConfig):
        self.config = config
        self.connection = None

    def connect(self) -> bool:
        """连接到 MySQL 数据库（带读写超时与会话只读/执行时间保护）"""
        try:
            self.connection = pymysql.connect(
                host=self.config.host,
                port=int(self.config.port),
                user=self.config.username,
                password=self.config.password,
                database=self.config.database,
                charset="utf8mb4",
                connect_timeout=5,
                read_timeout=DEFAULT_READ_TIMEOUT,
                write_timeout=10,
            )
            # 尽力开启会话级只读与最大执行时间保护（部分旧版 MySQL/代理不支持则静默跳过）
            try:
                with self.connection.cursor() as cur:
                    cur.execute("SET SESSION TRANSACTION READ ONLY")
                    cur.execute(f"SET SESSION MAX_EXECUTION_TIME = {DEFAULT_READ_TIMEOUT * 1000}")
            except Exception:
                pass
            return True
        except Exception as e:
            print(f"数据库连接失败: {e}")
            self.connection = None
            return False

    def _ensure_connected(self) -> bool:
        """确保连接存活（断线自动重连，避免 2006 MySQL server has gone away）"""
        if self.connection is None:
            return self.connect()
        try:
            self.connection.ping(reconnect=True)
            return True
        except Exception:
            self.disconnect()
            return self.connect()

    def disconnect(self):
        """断开数据库连接"""
        if self.connection:
            try:
                self.connection.close()
            except Exception:
                pass
            self.connection = None

    def execute_query(self, sql: str) -> Dict[str, Any]:
        """执行SQL查询并返回结果（执行端强制校验，防止绕过）"""
        is_valid, msg = validate_sql(sql)
        if not is_valid:
            return {"success": False, "error": f"SQL校验失败: {msg}", "sql": sql}

        # AST 层强制外层行数上限：缺 LIMIT 自动补，超上限强制封顶
        sql = enforce_row_limit(sql)

        if not self._ensure_connected():
            return {"success": False, "error": "无法连接到数据库"}

        try:
            cursor = self.connection.cursor()
            cursor.execute(sql.strip().rstrip(";").strip())

            columns = [col[0] for col in (cursor.description or [])]
            rows = cursor.fetchall()

            cursor.close()

            return {
                "success": True,
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "sql": sql            # 记录实际执行的SQL（含强制上限）
            }
        except Exception as e:
            return {"success": False, "error": str(e), "sql": sql}

    @property
    def _schema_cache_key(self) -> str:
        """Schema 缓存键：按 连接目标+库名 隔离（不同库不串缓存）"""
        c = self.config
        return f"cache:schema:v3:{c.host}:{c.port}:{c.database}"

    def get_schema_map(self) -> dict:
        """获取结构化 Schema：{表名小写: {字段名小写}} —— 供字段一致性校验用
        （与 get_schema_info 的文本版同源：都查 information_schema）"""
        if not self._ensure_connected():
            return {}
        try:
            cursor = self.connection.cursor()
            cursor.execute("""
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE table_schema = DATABASE()
                ORDER BY table_name, ordinal_position
            """)
            schema_map: dict = {}
            for table, col in cursor.fetchall():
                schema_map.setdefault(str(table).lower(), set()).add(str(col).lower())
            cursor.close()
            return schema_map
        except Exception as e:
            print(f"获取Schema映射失败: {e}")
            return {}

    def get_schema_info(self) -> str:
        """获取数据库表结构信息（单次聚合查询：含表注释、列注释、主键与外键关系）
        带 Redis 缓存：表结构变化不频繁，查一次缓存 TTL 秒数，
        省去每轮 ReAct 都读系统表的开销；Redis 故障自动降级直查。"""
        ttl = int(os.getenv("SCHEMA_CACHE_TTL", "300"))

        cached = cache_get(self._schema_cache_key)
        if isinstance(cached, str) and cached:
            return cached

        if not self._ensure_connected():
            return "无法连接到数据库"

        try:
            cursor = self.connection.cursor()

            # 1) 表注释（单次查询）
            cursor.execute("""
                SELECT table_name, COALESCE(table_comment, '')
                FROM information_schema.tables
                WHERE table_schema = DATABASE()
                ORDER BY table_name
            """)
            table_comments = {row[0]: str(row[1] or "").strip() for row in cursor.fetchall()}

            # 2) 所有列及注释/主键标记（单次查询，消除 N+1）
            cursor.execute("""
                SELECT table_name, column_name, data_type, is_nullable,
                       column_key, COALESCE(column_comment, '')
                FROM information_schema.columns
                WHERE table_schema = DATABASE()
                ORDER BY table_name, ordinal_position
            """)
            # 低基数枚举值采样（事前 Value Grounding，让模型自动将“吃饭/花销”对齐到库内真实取值）
            # 跳过明显高基数/敏感/自由文本列，且仅保留去重值 <= 15 个且单值 <= 24 字符的列
            _skip_sample_cols = {
                "id", "name", "title", "email", "phone", "password", "password_enc",
                "note", "notes", "highlight", "feedback", "takeaway", "output_desc",
                "bed_time", "wake_time", "company", "merchant", "sub_topic", "creator",
            }
            cols_by_table: Dict[str, list] = {}
            for tbl, col, dtype, nullable, ckey, comment in cursor.fetchall():
                flags = [dtype]
                if ckey == "PRI":
                    flags.append("PK")
                if nullable != "YES":
                    flags.append("NOT NULL")
                desc = f"{col} ({' '.join(flags)})"
                c_str = str(comment or "").strip()
                if c_str:
                    desc += f" /* {c_str[:60]} */"

                # 对 enum / varchar / char 做轻量枚举采样（最多查 16 个不同值，失败静默降级）
                col_lower = str(col).lower()
                dtype_lower = str(dtype or "").lower()
                if (
                    dtype_lower in ("enum", "varchar", "char")
                    and col_lower not in _skip_sample_cols
                    and not str(tbl).lower().startswith("v_")
                ):
                    try:
                        safe_col = str(col).replace("`", "``")
                        safe_tbl = str(tbl).replace("`", "``")
                        cursor.execute(
                            f"SELECT /*+ MAX_EXECUTION_TIME(500) */ DISTINCT `{safe_col}` "
                            f"FROM `{safe_tbl}` "
                            f"WHERE `{safe_col}` IS NOT NULL AND `{safe_col}` <> '' LIMIT 16"
                        )
                        vals = [str(r[0]).strip() for r in cursor.fetchall() if r and r[0] is not None]
                        if 1 <= len(vals) <= 15 and all(len(v) <= 24 for v in vals):
                            desc += f" [可选值: {', '.join(vals)}]"
                    except Exception:
                        pass

                cols_by_table.setdefault(tbl, []).append(desc)

            # 3) 外键关联关系（辅助模型正确 JOIN）
            fk_lines = []
            try:
                cursor.execute("""
                    SELECT table_name, column_name, referenced_table_name, referenced_column_name
                    FROM information_schema.key_column_usage
                    WHERE table_schema = DATABASE()
                      AND referenced_table_name IS NOT NULL
                    ORDER BY table_name, column_name
                """)
                for t, c, rt, rc in cursor.fetchall():
                    fk_lines.append(f"  {t}.{c} -> {rt}.{rc}")
            except Exception:
                pass

            cursor.close()

            schema_info = []
            for table, cols in cols_by_table.items():
                t_comment = table_comments.get(table, "")
                header = f"表 {table}" + (f" ({t_comment[:60]})" if t_comment else "")
                schema_info.append(f"{header}: " + ", ".join(cols))

            if fk_lines:
                schema_info.append("外键关联:\n" + "\n".join(fk_lines))

            result = "\n".join(schema_info)
            # 只缓存成功结果；失败不缓存（修好库立即生效）
            if result:
                cache_set(self._schema_cache_key, result, ttl=ttl)
            return result
        except Exception as e:
            return f"获取表结构失败: {e}"

    def get_schema_structured(self) -> Dict[str, Any]:
        """获取结构化 Schema（供前端交互式 Schema 浏览器与 ER 图展示）"""
        if not self._ensure_connected():
            return {"tables": [], "foreign_keys": [], "error": "无法连接到数据库"}
        try:
            cursor = self.connection.cursor()
            cursor.execute("""
                SELECT table_name, COALESCE(table_comment, '')
                FROM information_schema.tables
                WHERE table_schema = DATABASE()
                ORDER BY table_name
            """)
            table_comments = {row[0]: str(row[1] or "").strip() for row in cursor.fetchall()}

            cursor.execute("""
                SELECT table_name, column_name, data_type, is_nullable,
                       column_key, COALESCE(column_comment, '')
                FROM information_schema.columns
                WHERE table_schema = DATABASE()
                ORDER BY table_name, ordinal_position
            """)
            tables_map: Dict[str, dict] = {}
            for tbl, col, dtype, nullable, ckey, comment in cursor.fetchall():
                t_obj = tables_map.setdefault(tbl, {
                    "name": tbl,
                    "comment": table_comments.get(tbl, ""),
                    "columns": [],
                })
                t_obj["columns"].append({
                    "name": col,
                    "type": dtype,
                    "nullable": nullable == "YES",
                    "primary_key": ckey == "PRI",
                    "comment": str(comment or "").strip(),
                })

            fks = []
            try:
                cursor.execute("""
                    SELECT table_name, column_name, referenced_table_name, referenced_column_name
                    FROM information_schema.key_column_usage
                    WHERE table_schema = DATABASE()
                      AND referenced_table_name IS NOT NULL
                    ORDER BY table_name, column_name
                """)
                for t, c, rt, rc in cursor.fetchall():
                    fks.append({"table": t, "column": c, "ref_table": rt, "ref_column": rc})
            except Exception:
                pass
            cursor.close()
            return {"tables": list(tables_map.values()), "foreign_keys": fks}
        except Exception as e:
            return {"tables": [], "foreign_keys": [], "error": str(e)}


class SQLGeneratorTool:
    """SQL生成工具 - 使用LLM将自然语言转换为SQL"""

    def __init__(self, llm: HelloAgentsLLM):
        self.llm = llm
        self.system_prompt = """你是一个专业的SQL查询生成助手。你的任务是将用户的自然语言查询转换为准确的MySQL SQL语句。

# 规则:
1. 只返回SQL语句，不要包含任何解释或额外文字
2. 使用 MySQL 语法（分页用 LIMIT，日期函数用 DATE_FORMAT）
3. 表名和字段名保持与下方表结构完全一致（含大小写）
4. 日期格式 'YYYY-MM-DD'
5. 字符串使用单引号
6. 确保SQL语句安全，避免SQL注入
7. 若表结构字段后附带 `[可选值: ...]`，必须将用户的口语/近义词映射到最匹配的真实可选值（如“吃饭/外卖”→'餐饮'，“花销/消费”→'支出'，“人力”→'HR'），严禁生造库里不存在的枚举值

# 数据库表结构:
{schema_info}

# 示例（参考其结构与写法，不要照抄与本次问题无关的条件）:
{examples}

现在，请根据用户的自然语言输入生成对应的SQL语句。
"""

    def generate_sql(self, natural_query: str, schema_info: str,
                     datasource_key: str = "default") -> str:
        """生成SQL语句（按数据源隔离的动态Few-shot：非默认数据源绝不混入演示表示例）"""
        from .fewshot import FEW_SHOT_PAIRS, retrieve_examples, render_examples

        ds_key = datasource_key or "default"
        hits = retrieve_examples(natural_query, k=3, datasource_key=ds_key)
        if hits:
            examples_text = render_examples([(h["question"], h["sql"]) for h in hits])
        elif ds_key == "default":
            examples_text = render_examples(FEW_SHOT_PAIRS)
        else:
            examples_text = render_examples([])

        prompt = self.system_prompt.format(
            schema_info=schema_info, examples=examples_text)

        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": natural_query}
        ]

        response = self.llm.invoke(messages)
        # hello-agents 的 invoke 返回 LLMResponse 对象，取其 content 文本
        sql = (getattr(response, "content", None) or str(response)).strip()

        if sql.startswith("```sql"):
            sql = sql[6:]
        if sql.startswith("```"):
            sql = sql[3:]
        if sql.endswith("```"):
            sql = sql[:-3]

        return sql.strip()

    def validate_sql(self, sql: str) -> Tuple[bool, str]:
        """验证SQL语句（委托给模块级校验，与执行端同一套规则）"""
        return validate_sql(sql)


def _display_width(text: str) -> int:
    """计算终端显示宽度，东亚全角字符按2列计"""
    width = 0
    for ch in str(text):
        width += 2 if unicodedata.east_asian_width(ch) in ("F", "W") else 1
    return width


def _pad_center(text: str, width: int) -> str:
    """按显示宽度居中对齐"""
    text = str(text)
    padding = max(0, width - _display_width(text))
    left = padding // 2
    return " " * left + text + " " * (padding - left)


def format_query_result(result: Dict[str, Any]) -> str:
    """格式化查询结果为表格（按显示宽度对齐，兼容中文）"""
    if not result["success"]:
        return f"查询失败: {result['error']}"

    if result["row_count"] == 0:
        return "查询成功，但没有找到匹配的数据。"

    columns = result["columns"]
    rows = result["rows"]

    col_widths = []
    for i, col in enumerate(columns):
        max_width = max(_display_width(col), max(_display_width(row[i]) for row in rows))
        col_widths.append(max_width + 2)

    separator = "+" + "+".join("-" * width for width in col_widths) + "+"

    header = "|" + "|".join(
        _pad_center(col, width) for col, width in zip(columns, col_widths)
    ) + "|"

    data_rows = []
    for row in rows:
        data_row = "|" + "|".join(
            _pad_center(cell, width) for cell, width in zip(row, col_widths)
        ) + "|"
        data_rows.append(data_row)

    table = [separator, header, separator] + data_rows + [separator]

    return "\n".join(table)
