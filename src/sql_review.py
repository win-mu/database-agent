"""
SQL 审查层：自然语言摘要 + 复杂度判定 + Schema 一致性校验

设计定位（三层审查里的一、二层，全部确定性、零LLM调用）：
- sql_to_nl()              SQL → 自然语言摘要，给用户核对"查的是不是我想要的"
- is_complex_sql()         判断是否需要人工确认（JOIN/子查询/聚合/分组）
- validate_against_schema() 字段/表是否真实存在——防幻觉列名，100%可信的尺子

第三层（LLM独立重推裁判）刻意不做：
同模型自检有自我偏好偏差，系统性误解查不出来，且每次多烧一次调用——
不如把预算花在"NL回环 + 人工确认"上，人是最终裁判。
"""
from typing import Optional, Tuple, Dict, Set

import sqlglot
from sqlglot import exp

DIALECT = "mysql"


# ================= 1. SQL → 自然语言 =================

def _split_and(e: exp.Expression):
    """顶层 AND 条件拆分（OR 保持整体，避免语义拼错）"""
    if isinstance(e, exp.And):
        return _split_and(e.left) + _split_and(e.right)
    return [e]


def sql_to_nl(sql: str) -> Optional[str]:
    """AST 反推自然语言摘要——从"要执行的语句"倒推，忠实、免费、瞬时。
    解析失败返回 None（调用方回退展示原始SQL）。"""
    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECT)
    except Exception:
        return None
    if tree is None:
        return None

    select = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    if select is None:
        return None   # 非常规查询（复合语句等）→ 交回原始SQL展示

    # CTE 名字（后续表名过滤用）
    cte_names = set()
    for cte in tree.find_all(exp.CTE):
        alias = getattr(cte, "alias", "") or ""
        cte_names.add(str(alias).lower())

    # 表
    tables = []
    for t in tree.find_all(exp.Table):
        name = str(t.name)
        if name.lower() in cte_names:
            continue
        if name.lower() not in [x.lower() for x in tables]:
            tables.append(name)

    parts = []
    if tables:
        parts.append("从【" + "】【".join(tables) + "】表")
        if tree.find(exp.Join):
            parts.append("做多表关联查询")

    # 筛选条件
    where = select.args.get("where")
    if where is not None:
        cond_list = _split_and(where.this)
        conds = [c.sql(dialect=DIALECT) for c in cond_list]
        parts.append("筛选条件：" + " 且 ".join(conds))

    # 返回字段
    cols = []
    has_star = False
    for p in select.expressions:
        if isinstance(p, exp.Star) or isinstance(getattr(p, "this", None), exp.Star):
            has_star = True
            break
        alias = getattr(p, "alias", "") or ""
        cols.append(str(alias) if alias else p.sql(dialect=DIALECT))
    if has_star:
        parts.append("返回全部字段")
    elif cols:
        parts.append("返回字段：" + "、".join(cols))

    # 排序 / 行数上限
    order = select.args.get("order")
    if order is not None:
        order_cols = [e.sql(dialect=DIALECT) for e in order.expressions]
        parts.append("按 " + "、".join(order_cols) + " 排序")
    limit = select.args.get("limit")
    if limit is not None:
        parts.append(f"最多 {limit.expression.sql(dialect=DIALECT)} 行")

    if not parts:
        return None
    return "，".join(parts) + "。"


# ================= 2. 复杂度判定（决定要不要人工确认） =================

def is_complex_sql(sql: str) -> bool:
    """含 JOIN/子查询/UNION/分组/聚合 → 视为复杂查询，建议人工确认。
    解析失败也按复杂处理（安全默认：拿不准就问人）。"""
    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECT)
    except Exception:
        return True
    if tree is None:
        return True

    for marker in (exp.Join, exp.Subquery, exp.Union, exp.Group, exp.Having):
        if tree.find(marker):
            return True

    # 聚合函数（COUNT/SUM/AVG/MAX/MIN）
    agg_names = {"count", "sum", "avg", "max", "min"}
    for cls_name in ("Count", "Sum", "Avg", "Max", "Min"):
        cls = getattr(exp, cls_name, None)
        if cls is not None and tree.find(cls):
            return True
    for fn in tree.find_all(exp.Anonymous):
        if str(getattr(fn, "name", "")).lower() in agg_names:
            return True
    return False


# ================= 3. Schema 一致性校验（防幻觉列名） =================

def _table_real_and_alias(t: exp.Table) -> Tuple[str, str]:
    """返回 (真实表名, 别名) 小写；兼容 alias 是 str 或 Identifier"""
    real = str(t.name).lower()
    alias = ""
    try:
        a = t.alias
        if isinstance(a, str):
            alias = a
        elif a is not None and hasattr(a, "name"):
            alias = str(a.name)
    except Exception:
        alias = ""
    return real, (alias or real).lower()


def validate_against_schema(sql: str, schema_map: Dict[str, Set[str]]) -> Tuple[bool, str]:
    """确定性校验：SQL 引用的表/字段必须存在于 Schema 中（防 LLM 幻觉列名）。

    schema_map: {表名小写: {字段名小写集合}}
    - 表：排除 CTE 名称后必须存在
    - 限定字段 e.salary：别名解析回真实表后校验
    - 非限定字段：全表字段并集 + 查询别名（防 AS 别名误杀）
    任何解析失败 → 拒绝（fail closed，与 AST 安全校验同一策略）
    """
    if not schema_map:
        return True, "Schema不可用，跳过一致性校验"

    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECT)
    except Exception as e:
        return False, f"SQL无法解析(已拦截): {str(e)[:80]}"
    if tree is None:
        return False, "SQL无法解析(已拦截)"

    # CTE 名单
    cte_names = set()
    for cte in tree.find_all(exp.CTE):
        alias = getattr(cte, "alias", "") or ""
        cte_names.add(str(alias).lower())

    # 表别名映射：{别名或表名 → 真实表名}
    alias_map: Dict[str, str] = {}
    for t in tree.find_all(exp.Table):
        real, alias = _table_real_and_alias(t)
        alias_map[alias] = real
        alias_map[real] = real

    # ① 表必须存在
    for t in tree.find_all(exp.Table):
        real = str(t.name).lower()
        if real in cte_names:
            continue
        if real not in schema_map:
            return False, f"表不存在: {t.name}"

    # ② 查询别名收集（SELECT ... AS NM 的 NM 不是库字段）
    aliases: Set[str] = set()
    select = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    if select is not None:
        for p in select.expressions:
            if isinstance(p, exp.Star):
                continue
            a = str(getattr(p, "alias", "") or "")
            if a:
                aliases.add(a.lower())

    # ③ 字段必须存在
    all_cols: Set[str] = set()
    for cols in schema_map.values():
        all_cols |= cols

    for col in tree.find_all(exp.Column):
        cname = str(col.name).lower()
        if cname == "*":
            continue
        tbl = ""
        try:
            tbl = str(col.table or "").lower()
        except Exception:
            tbl = ""
        if tbl:
            real = alias_map.get(tbl, tbl)
            if real in cte_names:
                continue                      # CTE 输出列不校验
            if real in schema_map and cname not in schema_map[real]:
                return False, f"字段不存在: {tbl}.{col.name}"
        else:
            if cname not in all_cols and cname not in aliases:
                return False, f"字段不存在或无法识别: {col.name}"

    return True, "Schema校验通过"
