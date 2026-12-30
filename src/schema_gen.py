"""
一键建库：贴任意文本 → LLM 提案结构化 schema → 用户确认 → 建库入库 → 注册为数据源

安全约定（与查询侧同款思路）：
1. LLM 只产出 JSON 提案，不直接产出可执行 SQL——DDL/INSERT 由本模块用
   白名单拼装，表名/列名过正则，值全部参数化，杜绝注入；
2. 表名/列名限制 ^[A-Za-z_][A-Za-z0-9_0-9]{0,63}$，类型走白名单；
3. 行数/表数上限（10表/50行/20列），防 LLM 幻觉灌爆库；
4. 库名固定前缀 ingest_ + 用户名 + 时间戳，互不冲突。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Dict, List, Tuple

# ---- 白名单 ----
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_TYPE_WHITELIST = {
    "INT": "INT", "BIGINT": "BIGINT", "FLOAT": "FLOAT",
    "DECIMAL": "DECIMAL(18,2)", "VARCHAR": "VARCHAR(500)",
    "TEXT": "TEXT", "DATE": "DATE", "DATETIME": "DATETIME",
    "TINYINT": "TINYINT",
}
MAX_TABLES = 10
MAX_COLUMNS = 20
MAX_ROWS = 50
MAX_CONTENT = 20000          # 输入文本上限（字符）

PROPOSE_PROMPT = """你是数据库架构师。用户会给你一段日常文本（笔记/账单/清单/日记等），\
请把它建模成关系型表结构，只输出 JSON，不要任何其他文字、不要 markdown 代码块。

JSON 格式：
{{
  "tables": [
    {{
      "name": "表名英文小写下划线",
      "columns": [
        {{"name": "列名", "type": "INT|VARCHAR|TEXT|DATE|DATETIME|DECIMAL|FLOAT", "comment": "中文注释"}}
      ],
      "rows": [
        ["值1", "值2", ...]
      ]
    }}
  ]
}}

规则：
1. 表名/列名只用英文字母数字下划线，表名含义可从文本推断（如 expense_log）
2. type 只能从白名单选；金额用 DECIMAL，日期用 DATE/DATETIME，长文本用 TEXT
3. rows 是从文本提取的真实数据，每行值的数量必须等于 columns 数量；最多 50 行
4. 最多 3 张表；能一张表就别拆两张
5. 第一列通常是 id（INT，从1递增）
6. 只输出 JSON

用户文本：
{text}
"""


def _extract_json(text: str) -> dict:
    """从 LLM 回复中抠出 JSON（容错：代码块/前后废话）"""
    text = text.strip()
    # 去 markdown 围栏
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if m:
        text = m.group(1).strip()
    # 首个 { 到最后一个 }
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("LLM 未返回 JSON")
    return json.loads(text[start:end + 1])


def _normalize_type(t: str) -> str:
    t = (t or "VARCHAR").strip().upper().split("(")[0]
    return _TYPE_WHITELIST.get(t, "VARCHAR")


def validate_proposal(proposal: dict) -> Tuple[bool, str, dict]:
    """校验+归一化 LLM 提案。返回 (ok, msg, clean_proposal)"""
    tables = proposal.get("tables")
    if not isinstance(tables, list) or not tables:
        return False, "提案为空", {}
    if len(tables) > MAX_TABLES:
        return False, f"表数超上限（{len(tables)}>{MAX_TABLES}）", {}

    clean = {"tables": []}
    seen_names = set()
    for t in tables:
        name = str(t.get("name", "")).strip()
        if not _IDENT_RE.match(name):
            return False, f"非法表名: {name[:40]}", {}
        if name.lower() in seen_names:
            return False, f"重复表名: {name}", {}
        seen_names.add(name.lower())

        cols = t.get("columns")
        if not isinstance(cols, list) or not cols:
            return False, f"表 {name} 无列", {}
        if len(cols) > MAX_COLUMNS:
            return False, f"表 {name} 列数超上限", {}

        clean_cols = []
        col_names = set()
        for c in cols:
            cn = str(c.get("name", "")).strip()
            if not _IDENT_RE.match(cn):
                return False, f"非法列名: {cn[:40]}", {}
            if cn.lower() in col_names:
                return False, f"表 {name} 重复列: {cn}", {}
            col_names.add(cn.lower())
            clean_cols.append({
                "name": cn,
                "type": _normalize_type(str(c.get("type", ""))),
                "comment": str(c.get("comment", ""))[:100],
            })

        rows = t.get("rows") or []
        if not isinstance(rows, list):
            return False, f"表 {name} rows 格式错误", {}
        clean_rows = []
        for r in rows[:MAX_ROWS]:
            if not isinstance(r, list) or len(r) != len(clean_cols):
                continue        # 跳过列数不匹配的行（LLM 常见错误），不整案拒绝
            clean_rows.append([("" if v is None else v) for v in r])

        clean["tables"].append({
            "name": name, "columns": clean_cols, "rows": clean_rows,
        })
    return True, "ok", clean


def build_ddl(db_name: str, proposal: dict) -> List[Tuple[str, list]]:
    """生成 (SQL, params) 列表——全部白名单拼装/参数化，不含 LLM 原文 SQL"""
    stmts: List[Tuple[str, list]] = []
    stmts.append(
        (f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
         f"CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci", []))
    stmts.append((f"USE `{db_name}`", []))
    for t in proposal["tables"]:
        col_defs = ", ".join(
            f"`{c['name']}` {c['type']}"
            + (f" COMMENT '{c['comment'].replace(chr(39), '')}'" if c["comment"] else "")
            for c in t["columns"]
        )
        stmts.append((
            f"CREATE TABLE IF NOT EXISTS `{t['name']}` ({col_defs}) "
            f"ENGINE=InnoDB DEFAULT CHARSET=utf8mb4", []))
        if t["rows"]:
            placeholders = ", ".join(["%s"] * len(t["columns"]))
            insert = (f"INSERT INTO `{t['name']}` VALUES ({placeholders})")
            for row in t["rows"]:
                stmts.append((insert, list(row)))
    return stmts


def propose_schema(llm, content: str) -> Dict[str, Any]:
    """调 LLM 生成提案 → 校验归一化。失败抛 ValueError"""
    content = content.strip()[:MAX_CONTENT]
    if len(content) < 10:
        raise ValueError("文本太短，至少 10 个字")
    prompt = PROPOSE_PROMPT.format(text=content)
    resp = llm.invoke([{"role": "user", "content": prompt}])
    text = getattr(resp, "content", None) or str(resp)
    proposal = _extract_json(text)
    ok, msg, clean = validate_proposal(proposal)
    if not ok:
        raise ValueError(f"提案校验失败: {msg}")
    return clean


def make_db_name(username: str) -> str:
    """ingest_{user}_{ts}——只含安全字符"""
    safe_user = re.sub(r"[^A-Za-z0-9_]", "_", username)[:20] or "user"
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    return f"ingest_{safe_user}_{ts}"


def _infer_col_type(values: List[str]) -> str:
    """根据样例值自动推断安全 MySQL 字段类型（全部落在白名单内）"""
    non_empty = [v.strip() for v in values if v is not None and str(v).strip() != ""]
    if not non_empty:
        return "VARCHAR(500)"
    if all(re.match(r"^-?\d+$", v) for v in non_empty):
        return "BIGINT"
    if all(re.match(r"^-?\d+(?:\.\d+)?$", v) for v in non_empty):
        return "DECIMAL(18,2)"
    if all(re.match(r"^\d{4}-\d{2}-\d{2}$", v) for v in non_empty):
        return "DATE"
    if all(re.match(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}", v) for v in non_empty):
        return "DATETIME"
    if max(len(v) for v in non_empty) > 250:
        return "TEXT"
    return "VARCHAR(500)"


def propose_from_csv(csv_text: str, table_name: str = "uploaded_data",
                     max_rows: int = 500) -> Dict[str, Any]:
    """将 CSV 文本安全解析并推断为白名单表结构提案（无需 LLM，零幻觉，最高 500 行）"""
    import csv
    import io

    raw = (csv_text or "").lstrip("\ufeff").strip()
    if not raw:
        raise ValueError("CSV 内容为空")

    reader = list(csv.reader(io.StringIO(raw)))
    if len(reader) < 2:
        raise ValueError("CSV 至少需要包含表头与 1 行数据")

    headers = reader[0][:MAX_COLUMNS]
    data_rows = reader[1:1 + max_rows]

    safe_tname = re.sub(r"[^A-Za-z0-9_]", "_", (table_name or "uploaded_data").strip())[:50]
    if not safe_tname or not safe_tname[0].isalpha():
        safe_tname = "t_" + safe_tname

    clean_cols = []
    seen = set()
    for idx, h in enumerate(headers):
        orig = (h or "").strip()
        cand = re.sub(r"[^A-Za-z0-9_]", "_", orig)[:50]
        if not cand or not cand[0].isalpha():
            cand = f"col_{idx + 1}"
        while cand.lower() in seen:
            cand = f"{cand}_{idx + 1}"
        seen.add(cand.lower())
        sample_vals = [r[idx] for r in data_rows if idx < len(r)]
        clean_cols.append({
            "name": cand,
            "type": _infer_col_type(sample_vals),
            "comment": orig[:100] if orig != cand else "",
        })

    clean_rows = []
    col_n = len(clean_cols)
    for r in data_rows:
        padded = [("" if (i >= len(r) or r[i] is None) else str(r[i]).strip()) for i in range(col_n)]
        clean_rows.append(padded)

    return {"tables": [{"name": safe_tname, "columns": clean_cols, "rows": clean_rows}]}
