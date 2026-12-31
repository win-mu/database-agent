"""
嵌入式 DuckDB 查询引擎（与 DatabaseQueryTool 接口完全兼容）

设计亮点：
- 零独立进程、零常驻内存，适合轻量服务器与即传即查场景；
- 支持 .csv（自动探测 UTF-8/GBK）与 .xlsx（openpyxl 流式多 Sheet 导入）一键转为隔离的 .duckdb 文件；
- 复用现有 SQL AST 校验、外层 LIMIT 100 封顶与低基数枚举值采样（Value Grounding），并以 read_only=True 打开查询。
"""
import csv
import io
import os
import re
import uuid
import zipfile
from pathlib import Path
from typing import Dict, Any, List, Tuple, Optional

from .tools import validate_sql, enforce_row_limit

MAX_UPLOAD_BYTES = 5 * 1024 * 1024          # 单文件上限 5 MB
USER_DUCKDB_QUOTA_BYTES = 10 * 1024 * 1024  # 单账号总空间上限 10 MB（admin 100 MB）
ADMIN_DUCKDB_QUOTA_BYTES = 100 * 1024 * 1024
MAX_XLSX_UNZIPPED_BYTES = 50 * 1024 * 1024  # .xlsx 解压总大小上限 50 MB（防 Zip Bomb）
MAX_GLOBAL_DUCKDB_BYTES = 200 * 1024 * 1024 # 全站 DuckDB 磁盘总配额 200 MB
MAX_ROWS_PER_SHEET = 50000                  # 单表最多导入 5 万行，防止小内存机器 OOM

# 拦截 DuckDB 外部文件读取/系统元信息/扩展加载类函数与语句（配合 enable_external_access=false 双重防线）
_DUCKDB_FORBIDDEN_RE = re.compile(
    r"\b("
    r"read_csv|read_csv_auto|read_parquet|read_json|read_json_auto|read_ndjson|"
    r"read_text|read_blob|read_xlsx|sniff_csv|glob|parquet_scan|sqlite_scan|"
    r"duckdb_databases|duckdb_settings|duckdb_extensions|duckdb_secrets|"
    r"httpfs|install|load|attach|detach|copy|pragma|call|export\s+database"
    r")\b",
    re.IGNORECASE,
)


def duckdb_total_disk_bytes() -> int:
    """统计当前 duckdb_files 目录总磁盘占用字节数"""
    total = 0
    for p in _duckdb_dir().glob("*.duckdb*"):
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return total


def _check_xlsx_zip_bomb(file_bytes: bytes):
    """校验 .xlsx 压缩包合法性与解压总大小，防 Zip Bomb 内存撑爆"""
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            infos = zf.infolist()
            if len(infos) > 500:
                raise ValueError("Excel 内部文件条目过多，疑似异常文件")
            total_uncompressed = sum(info.file_size for info in infos)
            if total_uncompressed > MAX_XLSX_UNZIPPED_BYTES:
                raise ValueError("Excel 解压后超过 50MB 安全限制，已拒绝导入")
    except zipfile.BadZipFile:
        raise ValueError("无效的 .xlsx 文件（压缩结构损坏）")


def _duckdb_dir() -> Path:
    base = Path(os.getenv("DUCKDB_DIR", "") or (Path(os.getenv("HISTORY_DB", "history.db")).resolve().parent / "duckdb_files"))
    base.mkdir(parents=True, exist_ok=True)
    return base


def _sanitize_ident(raw: str, fallback: str = "col") -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "_", str(raw or "").strip()).strip("_")
    if not s:
        s = fallback
    if s[0].isdigit():
        s = f"t_{s}"
    return s[:48]


def _dedup_names(names: List[str]) -> List[str]:
    seen: Dict[str, int] = {}
    out: List[str] = []
    for idx, n in enumerate(names, 1):
        base = _sanitize_ident(n, f"col_{idx}")
        low = base.lower()
        if low in seen:
            seen[low] += 1
            out.append(f"{base}_{seen[low]}")
        else:
            seen[low] = 1
            out.append(base)
    return out


def _infer_col_type(values: List[Any]) -> str:
    non_empty = [v for v in values if v is not None and str(v).strip() != ""]
    if not non_empty:
        return "VARCHAR"
    all_int = True
    all_num = True
    for v in non_empty[:200]:
        if isinstance(v, bool):
            all_int = all_num = False
            break
        if isinstance(v, int):
            continue
        if isinstance(v, float):
            all_int = False
            continue
        s = str(v).strip().replace(",", "")
        try:
            int(s)
        except ValueError:
            all_int = False
            try:
                float(s)
            except ValueError:
                all_num = False
                break
    if all_int:
        return "BIGINT"
    if all_num:
        return "DOUBLE"
    return "VARCHAR"


def _cast_val(val: Any, col_type: str):
    if val is None:
        return None
    if isinstance(val, str):
        s = val.strip()
        if s == "":
            return None
        if col_type == "BIGINT":
            try:
                return int(s.replace(",", ""))
            except ValueError:
                return None
        if col_type == "DOUBLE":
            try:
                return float(s.replace(",", ""))
            except ValueError:
                return None
        return s
    if col_type == "BIGINT":
        try:
            return int(val)
        except Exception:
            return None
    if col_type == "DOUBLE":
        try:
            return float(val)
        except Exception:
            return None
    return str(val)


def import_file_to_duckdb(
    file_bytes: bytes,
    filename: str,
    owner: str = "admin",
) -> Tuple[str, List[Dict[str, Any]], int]:
    """将 .csv 或 .xlsx 字节流导入为独立的嵌入式 .duckdb 文件。
    返回: (db_path_str, [{"name": 表名, "rows": 行数, "cols": 列数}], total_rows)
    """
    import duckdb

    if not file_bytes:
        raise ValueError("上传文件为空")
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("文件超过 10MB 限制，请拆分后上传")

    ext = Path(filename or "").suffix.lower()
    if ext not in (".csv", ".xlsx"):
        raise ValueError("仅支持 .csv 或 .xlsx 格式文件")

    safe_owner = re.sub(r"[^a-zA-Z0-9_-]", "", owner or "user")[:20] or "user"
    db_file = _duckdb_dir() / f"{safe_owner}_{uuid.uuid4().hex[:10]}.duckdb"
    stem = _sanitize_ident(Path(filename).stem, "sheet1")

    tables_meta: List[Dict[str, Any]] = []
    total_rows = 0

    conn = duckdb.connect(str(db_file))
    try:
        if ext == ".csv":
            text = None
            for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
                try:
                    text = file_bytes.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if text is None:
                raise ValueError("CSV 文件编码无法识别，请另存为 UTF-8 或 GBK")
            reader = list(csv.reader(io.StringIO(text)))
            if len(reader) < 2:
                raise ValueError("CSV 至少需要 1 行表头和 1 行数据")
            headers = _dedup_names(reader[0])
            raw_rows = [r for r in reader[1:MAX_ROWS_PER_SHEET + 1] if any(str(c).strip() for c in r)]
            if not raw_rows:
                raise ValueError("CSV 数据行为空")
            n_cols = len(headers)
            norm_rows = [
                (r[:n_cols] + [""] * max(0, n_cols - len(r)))
                for r in raw_rows
            ]
            col_types = [
                _infer_col_type([row[i] for row in norm_rows])
                for i in range(n_cols)
            ]
            col_defs = ", ".join(f'"{h}" {t}' for h, t in zip(headers, col_types))
            conn.execute(f'CREATE TABLE "{stem}" ({col_defs})')
            placeholders = ", ".join(["?"] * n_cols)
            typed_rows = [
                tuple(_cast_val(row[i], col_types[i]) for i in range(n_cols))
                for row in norm_rows
            ]
            conn.executemany(f'INSERT INTO "{stem}" VALUES ({placeholders})', typed_rows)
            tables_meta.append({"name": stem, "rows": len(typed_rows), "cols": n_cols})
            total_rows += len(typed_rows)

        else:  # .xlsx
            _check_xlsx_zip_bomb(file_bytes)
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
            used_names: Dict[str, int] = {}
            try:
                for sheet_name in wb.sheetnames[:10]:
                    ws = wb[sheet_name]
                    rows_iter = ws.iter_rows(values_only=True)
                    header_row = None
                    for r in rows_iter:
                        if r and any(c is not None and str(c).strip() != "" for c in r):
                            header_row = list(r)
                            break
                    if not header_row:
                        continue
                    # 裁掉尾部全空列
                    while header_row and (header_row[-1] is None or str(header_row[-1]).strip() == ""):
                        header_row.pop()
                    if not header_row:
                        continue
                    headers = _dedup_names([str(c or "") for c in header_row])
                    n_cols = len(headers)
                    norm_rows = []
                    for r in rows_iter:
                        if len(norm_rows) >= MAX_ROWS_PER_SHEET:
                            break
                        if not r or not any(c is not None and str(c).strip() != "" for c in r[:n_cols]):
                            continue
                        row_list = list(r[:n_cols])
                        if len(row_list) < n_cols:
                            row_list.extend([None] * (n_cols - len(row_list)))
                        norm_rows.append(row_list)
                    if not norm_rows:
                        continue

                    base_tbl = _sanitize_ident(sheet_name, f"{stem}_sheet")
                    low = base_tbl.lower()
                    if low in used_names:
                        used_names[low] += 1
                        tbl_name = f"{base_tbl}_{used_names[low]}"
                    else:
                        used_names[low] = 1
                        tbl_name = base_tbl

                    col_types = [
                        _infer_col_type([row[i] for row in norm_rows])
                        for i in range(n_cols)
                    ]
                    col_defs = ", ".join(f'"{h}" {t}' for h, t in zip(headers, col_types))
                    conn.execute(f'CREATE TABLE "{tbl_name}" ({col_defs})')
                    placeholders = ", ".join(["?"] * n_cols)
                    typed_rows = [
                        tuple(_cast_val(row[i], col_types[i]) for i in range(n_cols))
                        for row in norm_rows
                    ]
                    conn.executemany(f'INSERT INTO "{tbl_name}" VALUES ({placeholders})', typed_rows)
                    tables_meta.append({"name": tbl_name, "rows": len(typed_rows), "cols": n_cols})
                    total_rows += len(typed_rows)
            finally:
                wb.close()

        if not tables_meta:
            raise ValueError("文件中未检测到有效的表头与数据行")
    except Exception:
        conn.close()
        if db_file.exists():
            try:
                db_file.unlink()
            except OSError:
                pass
        raise
    else:
        conn.close()

    return str(db_file), tables_meta, total_rows


class DuckDBQueryTool:
    """嵌入式 DuckDB 只读查询工具：与 DatabaseQueryTool 保持同名方法签名，实现无缝双引擎切换"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.connection = None
        # 兼容 config 属性访问（如日志/缓存键）
        self.config = type("DuckCfg", (), {
            "host": "duckdb",
            "port": 0,
            "database": Path(db_path).name,
            "username": "local",
            "password": "",
        })()

    def connect(self) -> bool:
        import duckdb

        if not os.path.exists(self.db_path):
            return False
        try:
            self.connection = duckdb.connect(self.db_path, read_only=True)
            # ★ 关键安全防线：彻底关闭外部文件/网络/扩展访问，杜绝 read_csv('/etc/passwd') 等越权读取
            self.connection.execute("SET enable_external_access = false")
            return True
        except Exception as e:
            print(f"DuckDB 连接失败: {e}")
            return False

    def disconnect(self):
        if self.connection is not None:
            try:
                self.connection.close()
            except Exception:
                pass
            self.connection = None

    def _ensure(self) -> bool:
        if self.connection is not None:
            return True
        return self.connect()

    def get_schema_map(self) -> dict:
        if not self._ensure():
            return {}
        try:
            rows = self.connection.execute(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'main' ORDER BY table_name, ordinal_position"
            ).fetchall()
            out: Dict[str, set] = {}
            for tbl, col in rows:
                out.setdefault(str(tbl).lower(), set()).add(str(col).lower())
            return out
        except Exception:
            return {}

    def get_schema_detail(self) -> dict:
        if not self._ensure():
            return {"tables": [], "foreign_keys": [], "engine": "duckdb"}
        try:
            rows = self.connection.execute(
                "SELECT table_name, column_name, data_type, is_nullable "
                "FROM information_schema.columns "
                "WHERE table_schema = 'main' ORDER BY table_name, ordinal_position"
            ).fetchall()
            tmap: Dict[str, dict] = {}
            for tbl, col, dtype, nullable in rows:
                tmap.setdefault(tbl, {
                    "name": tbl,
                    "type": "DUCKDB TABLE",
                    "comment": "DuckDB 嵌入式表（支持标准 SQL 聚合/窗口函数）",
                    "columns": [],
                })["columns"].append({
                    "name": col,
                    "type": dtype,
                    "nullable": nullable == "YES",
                    "primary_key": False,
                    "comment": "",
                })
            return {"tables": list(tmap.values()), "foreign_keys": [], "engine": "duckdb"}
        except Exception as e:
            return {"tables": [], "foreign_keys": [], "error": str(e), "engine": "duckdb"}

    get_schema_structured = get_schema_detail

    def get_table_preview(self, table_name: Optional[str] = None, limit: int = 5) -> Dict[str, Any]:
        """安全返回 DuckDB 表的前 N 行样本（表名强制白名单校验，防止 SQL 注入）"""
        safe_limit = max(1, min(int(limit or 5), 20))
        if not self._ensure():
            return {"tables": [], "error": "无法打开 DuckDB 数据文件"}
        try:
            all_tables = [
                r[0] for r in self.connection.execute(
                    "SELECT DISTINCT table_name FROM information_schema.columns "
                    "WHERE table_schema = 'main' ORDER BY table_name"
                ).fetchall()
            ]
            if table_name:
                if table_name not in all_tables:
                    return {"tables": [], "error": f"表 {table_name} 不存在"}
                targets = [table_name]
            else:
                targets = all_tables[:5]

            previews = []
            for tbl in targets:
                q_tbl = str(tbl).replace('"', '""')
                total = self.connection.execute(f'SELECT COUNT(*) FROM "{q_tbl}"').fetchone()[0]
                cur = self.connection.execute(f'SELECT * FROM "{q_tbl}" LIMIT {safe_limit}')
                cols = [d[0] for d in cur.description] if cur.description else []
                rows = [
                    ["" if v is None else v for v in row]
                    for row in cur.fetchall()
                ]
                previews.append({
                    "name": tbl,
                    "total_rows": int(total),
                    "columns": cols,
                    "rows": rows,
                })
            return {"tables": previews, "engine": "duckdb"}
        except Exception as e:
            return {"tables": [], "error": f"预览表数据失败: {e}"}

    def get_schema_info(self) -> str:
        if not self._ensure():
            return "无法打开 DuckDB 数据文件"
        try:
            rows = self.connection.execute(
                "SELECT table_name, column_name, data_type "
                "FROM information_schema.columns "
                "WHERE table_schema = 'main' ORDER BY table_name, ordinal_position"
            ).fetchall()
            cols_by_table: Dict[str, list] = {}
            for tbl, col, dtype in rows:
                desc = f"{col} ({dtype})"
                if str(dtype).upper() in ("VARCHAR", "TEXT"):
                    try:
                        q_tbl = str(tbl).replace('"', '""')
                        q_col = str(col).replace('"', '""')
                        sample = self.connection.execute(
                            f'SELECT DISTINCT "{q_col}" FROM "{q_tbl}" '
                            f'WHERE "{q_col}" IS NOT NULL AND CAST("{q_col}" AS VARCHAR) <> \'\' LIMIT 16'
                        ).fetchall()
                        vals = [str(r[0]).strip() for r in sample if r and r[0] is not None]
                        if 1 <= len(vals) <= 15 and all(len(v) <= 24 for v in vals):
                            desc += f" [可选值: {', '.join(vals)}]"
                    except Exception:
                        pass
                cols_by_table.setdefault(tbl, []).append(desc)

            lines = ["[当前引擎: DuckDB 嵌入式文件库，请使用标准 SQL，中文表名/列名可用双引号包裹]"]
            for tbl, cols in cols_by_table.items():
                try:
                    q_tbl = str(tbl).replace('"', '""')
                    cnt = self.connection.execute(f'SELECT COUNT(*) FROM "{q_tbl}"').fetchone()[0]
                except Exception:
                    cnt = "?"
                lines.append(f"表 {tbl} (约 {cnt} 行): {', '.join(cols)}")
            return "\n".join(lines)
        except Exception as e:
            return f"获取 DuckDB 表结构失败: {e}"

    def execute_query(self, sql: str) -> Dict[str, Any]:
        is_valid, err = validate_sql(sql)
        if not is_valid:
            return {"success": False, "error": err, "columns": [], "rows": [], "row_count": 0}
        m_forb = _DUCKDB_FORBIDDEN_RE.search(sql or "")
        if m_forb:
            return {
                "success": False,
                "error": f"安全拦截：DuckDB 查询禁止使用外部读取或系统函数 ({m_forb.group(1)})",
                "columns": [],
                "rows": [],
                "row_count": 0,
            }
        if not self._ensure():
            return {"success": False, "error": "无法打开 DuckDB 数据文件", "columns": [], "rows": [], "row_count": 0}

        safe_sql = self._enforce_duckdb_limit(sql)
        try:
            cur = self.connection.execute(safe_sql)
            rows = cur.fetchall()
            cols = [d[0] for d in cur.description] if cur.description else []
            return {
                "success": True,
                "columns": cols,
                "rows": rows,
                "row_count": len(rows),
                "error": None,
            }
        except Exception as e:
            return {
                "success": False,
                "error": f"DuckDB 查询执行失败: {e}",
                "columns": [],
                "rows": [],
                "row_count": 0,
            }

    @staticmethod
    def _enforce_duckdb_limit(sql: str, max_rows: int = 100) -> str:
        """按 DuckDB 方言外层强制封顶行数，同时兼容模型习惯性输出的反引号标识符"""
        import sqlglot
        from sqlglot import exp

        raw = sql.strip().rstrip(";")
        try:
            # 若模型按 MySQL 习惯用了反引号，先按 mysql 读再转 duckdb；否则直接按 duckdb 读
            read_dialect = "mysql" if "`" in raw else "duckdb"
            ast = sqlglot.parse_one(raw, read=read_dialect)
            if isinstance(ast, exp.Select):
                lim = ast.args.get("limit")
                if lim is None:
                    ast = ast.limit(max_rows)
                else:
                    try:
                        n = int(lim.expression.this)
                        if n > max_rows:
                            ast = ast.limit(max_rows)
                    except Exception:
                        pass
            return ast.sql(dialect="duckdb")
        except Exception:
            return enforce_row_limit(raw, max_rows=max_rows)
