"""
动态 Few-shot 检索（千问采纳项②）：按用户提问检索最相似的 SQL 示例注入提示词

设计（与 Provider 抽象同一哲学——换内核不换外壳）：
- 存储：Chroma 本地向量库（./chroma_db，幂等种子20条"问题→SQL"对）
- Embedding：自定义字符二元组特征哈希（256维）——零模型下载、离线、确定性；
  生产想换语义模型（sentence-transformers等），只需换 __call__，检索调用方零改动
- 降级：Chroma 任何环节失败 → 返回 None → 调用方回退静态示例，查询永不因此中断
"""
from __future__ import annotations

import hashlib
import logging
import os
from typing import Optional, List, Dict, Any

logger = logging.getLogger("nl2sql.fewshot")

# ── 示例库：同一份数据既是静态兜底，也是向量库的种子 ──
FEW_SHOT_PAIRS: List[tuple] = [
    ("查询所有员工信息", "SELECT * FROM EMPLOYEES"),
    ("查询工资大于5000的员工", "SELECT * FROM EMPLOYEES WHERE SALARY > 5000"),
    ("查询最近入职的5名员工", "SELECT * FROM EMPLOYEES ORDER BY HIRE_DATE DESC LIMIT 5"),
    ("统计各部门的员工数量", "SELECT DEPARTMENT, COUNT(*) AS CNT FROM EMPLOYEES GROUP BY DEPARTMENT"),
    ("查询每个部门的平均工资", "SELECT DEPARTMENT, AVG(SALARY) AS AVG_SAL FROM EMPLOYEES GROUP BY DEPARTMENT"),
    ("查询IT部门的员工", "SELECT * FROM EMPLOYEES WHERE DEPARTMENT = 'IT'"),
    ("查询工资最高的前3名员工", "SELECT NAME, SALARY FROM EMPLOYEES ORDER BY SALARY DESC LIMIT 3"),
    ("查询2020年之后入职的员工", "SELECT * FROM EMPLOYEES WHERE HIRE_DATE > '2020-01-01'"),
    ("查询名字里带王的员工", "SELECT * FROM EMPLOYEES WHERE NAME LIKE '%王%'"),
    ("查询工资在8000到12000之间的员工", "SELECT * FROM EMPLOYEES WHERE SALARY BETWEEN 8000 AND 12000"),
    ("查询员工姓名和邮箱", "SELECT NAME, EMAIL FROM EMPLOYEES"),
    ("查询员工总数", "SELECT COUNT(*) AS TOTAL FROM EMPLOYEES"),
    ("查询进行中的项目", "SELECT * FROM PROJECTS WHERE STATUS = '进行中'"),
    ("查询项目的起止日期", "SELECT NAME, START_DATE, END_DATE FROM PROJECTS"),
    ("查询上海的部门", "SELECT * FROM DEPARTMENTS WHERE LOCATION = '上海'"),
    ("查询有预算的部门信息", "SELECT * FROM DEPARTMENTS WHERE BUDGET IS NOT NULL"),
    ("查询各部门预算和人数",
     "SELECT D.NAME, D.BUDGET, COUNT(E.ID) AS CNT FROM DEPARTMENTS D "
     "LEFT JOIN EMPLOYEES E ON D.NAME = E.DEPARTMENT GROUP BY D.ID, D.NAME, D.BUDGET"),
    ("查询人数最多的部门",
     "SELECT DEPARTMENT, COUNT(*) AS CNT FROM EMPLOYEES GROUP BY DEPARTMENT ORDER BY CNT DESC LIMIT 1"),
    ("查询薪资高于部门平均工资的员工",
     "SELECT NAME, SALARY, DEPARTMENT FROM EMPLOYEES E "
     "WHERE SALARY > (SELECT AVG(SALARY) FROM EMPLOYEES WHERE DEPARTMENT = E.DEPARTMENT)"),
    ("按部门查询平均薪资并从高到低排序",
     "SELECT DEPARTMENT, AVG(SALARY) AS AVG_SAL FROM EMPLOYEES "
     "GROUP BY DEPARTMENT ORDER BY AVG_SAL DESC"),
]

_DIM = 256   # 特征哈希向量维度


class BigramEmbedding:
    """自定义 EmbeddingFunction：字符二元组 → 特征哈希 → 256维归一化向量

    为什么不用 sentence-transformers/默认模型：
    - 默认模型首次使用要从境外 S3 下载 ~80MB，国内网络不可控
    - 20条示例、问题多为短中文，词面相似度已足够区分检索
    - 换语义模型时只需替换 _embed 实现，Chroma 调用侧零改动
    """

    @classmethod
    def name(cls) -> str:
        return "bigram-hash-256"

    def __call__(self, input: List[str]) -> List[List[float]]:
        return [self._embed(t) for t in input]

    # chromadb 1.x 查询路径调用 embed_query(input=[query_text])（单元素列表+关键字）
    def embed_query(self, input) -> List[List[float]]:
        if isinstance(input, str):
            return [self._embed(input)]
        return [self._embed(t) for t in input]

    @staticmethod
    def _embed(text: str) -> List[float]:
        vec = [0.0] * _DIM
        t = (text or "").lower()
        # 单字 + 二元组 双粒度（中文单字即词，二元组捕捉词组）
        grams = list(t) + [t[i:i + 2] for i in range(len(t) - 1)]
        for g in grams:
            h = int(hashlib.md5(g.encode("utf-8")).hexdigest(), 16) % _DIM
            vec[h] += 1.0
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        return [v / norm for v in vec]


# ── 模块级缓存：Chroma client 只初始化一次 ──
_store = None
_store_failed = False


def _get_store():
    """惰性初始化 Chroma 持久化集合；失败置标记（负缓存），后续直接走降级"""
    global _store, _store_failed
    if _store is not None:
        return _store
    if _store_failed:
        return None
    if os.getenv("CHROMA_ENABLED", "1") != "1":
        _store_failed = True
        return None
    try:
        import chromadb                       # 惰性导入：不装 chromadb 也能跑（回退静态）
        client = chromadb.PersistentClient(
            path=os.getenv("CHROMA_DIR", "./chroma_db"))
        collection = client.get_or_create_collection(
            name="sql_examples", embedding_function=BigramEmbedding())
        if collection.count() == 0:           # 幂等种子（标记为 default 数据源）
            collection.add(
                documents=[q for q, _ in FEW_SHOT_PAIRS],
                metadatas=[{"sql": s, "ds": "default"} for _, s in FEW_SHOT_PAIRS],
                ids=[f"ex{i}" for i in range(len(FEW_SHOT_PAIRS))],
            )
        _store = collection
        logger.info("Chroma few-shot 库就绪: %d 条示例", collection.count())
        return _store
    except Exception as e:
        logger.warning("Chroma 不可用，回退静态示例: %s", e)
        _store_failed = True          # 负缓存：本次进程不再反复尝试
        return None


def reset_store_for_test():
    """测试专用：重置模块状态（换环境变量后重新初始化）"""
    global _store, _store_failed
    _store, _store_failed = None, False


def add_verified_example(question: str, sql: str, datasource_key: str = "default") -> bool:
    """人工反馈飞轮：将已验证通过的 (问题, SQL) 写入对应数据源的 Chroma 命名空间"""
    collection = _get_store()
    if collection is None:
        return False
    q = (question or "").strip()
    s = (sql or "").strip()
    if not q or not s:
        return False
    try:
        doc_id = "fb_" + hashlib.md5(f"{datasource_key}:{q}".encode("utf-8")).hexdigest()[:16]
        collection.upsert(
            documents=[q],
            metadatas=[{"sql": s, "ds": datasource_key or "default"}],
            ids=[doc_id],
        )
        logger.info("Few-shot 反馈入库: ds=%s id=%s", datasource_key, doc_id)
        return True
    except Exception as e:
        logger.warning("Few-shot 反馈写入失败: %s", e)
        return False


def retrieve_examples(query: str, k: int = 3,
                      datasource_key: str = "default") -> Optional[List[Dict[str, Any]]]:
    """按数据源隔离检索最相似的 k 条示例；非默认数据源绝不混入演示表示例"""
    collection = _get_store()
    if collection is None:
        return None
    ds_key = datasource_key or "default"
    try:
        res = collection.query(
            query_texts=[query],
            n_results=k,
            where={"ds": ds_key},
        )
        out = []
        for doc, meta in zip(res.get("documents", [[]])[0],
                             res.get("metadatas", [[]])[0]):
            out.append({"question": doc, "sql": meta.get("sql", "")})
        if out:
            return out
        # 兼容存量 Chroma 持久化库（历史种子 ex0..ex19 未写 ds 字段，where 过滤返回空而非抛异常）
        if ds_key == "default":
            res_all = collection.query(query_texts=[query], n_results=k)
            fallback = [
                {"question": doc, "sql": meta.get("sql", "")}
                for doc, meta in zip(res_all.get("documents", [[]])[0],
                                     res_all.get("metadatas", [[]])[0])
                if meta.get("ds", "default") == "default"
            ]
            return fallback or None
        return None
    except Exception as e:
        # 兼容老版本 Chroma 数据（历史种子未写 ds 字段）：仅在 default 时回退无过滤检索
        if ds_key == "default":
            try:
                res = collection.query(query_texts=[query], n_results=k)
                out = [
                    {"question": doc, "sql": meta.get("sql", "")}
                    for doc, meta in zip(res.get("documents", [[]])[0],
                                         res.get("metadatas", [[]])[0])
                    if meta.get("ds", "default") == "default"
                ]
                return out or None
            except Exception:
                pass
        logger.warning("few-shot 检索失败(ds=%s): %s", ds_key, e)
        return None


def render_examples(pairs) -> str:
    """示例列表 → 提示词片段（动态/静态同一渲染格式）"""
    if not pairs:
        return "（当前数据源暂无历史示例，请严格依据上方表结构生成标准 MySQL 查询）"
    blocks = [f"用户输入: {q}\n输出: {s}" for q, s in pairs]
    return "\n\n".join(blocks)
