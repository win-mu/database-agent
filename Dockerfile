# 后端镜像：FastAPI + Uvicorn（含 SSE 流式接口）
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
# 国内镜像加速（服务器上可换回官方源）
RUN pip install -i https://mirrors.aliyun.com/pypi/simple/ --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY test.py ./test.py
COPY server.py main.py demo.html ./

# 历史库/日志目录（数据卷挂载点）
RUN mkdir -p /data /app/logs

EXPOSE 8000

# 不用 --reload（生产）；单 worker 足够演示量级
# 注意：agent_lock 串行化查询，多 worker 也不冲突，但历史库建议单实例
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
