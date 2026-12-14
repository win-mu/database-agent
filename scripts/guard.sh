#!/bin/bash
# nl2sql 服务器看护：磁盘/内存/日志/容器健康 四项巡检
# cron: 每小时第7分跑一次 → /var/log/nl2sql-guard.log
set -u
LOG=/var/log/nl2sql-guard.log
ts() { date "+%F %T"; }

echo "[$(ts)] --- guard start ---" >> "$LOG"

# --- 磁盘：/ 超 85% 报警并清理可弃物 ---
USE=$(df / | awk 'NR==2 {gsub("%","",$5); print $5}')
if [ "$USE" -ge 85 ]; then
  echo "[$(ts)] WARN disk ${USE}% — cleaning" >> "$LOG"
  docker image prune -f >> "$LOG" 2>&1          # 悬空镜像
  docker builder prune -f --keep-storage 2GB >> "$LOG" 2>&1
  # jsonl 超 100MB 截断保留最近 20MB
  docker exec nl2sql-backend sh -c '
    f=/app/logs/queries.jsonl
    if [ -f "$f" ] && [ $(stat -c%s "$f") -gt 104857600 ]; then
      tail -c 20971520 "$f" > "$f.tmp" && mv "$f.tmp" "$f"
    fi
  ' >> "$LOG" 2>&1 || true
fi

# --- 内存：available < 150MB 报警 ---
AVAIL=$(free -m | awk '/^Mem:/ {print $7}')
if [ "$AVAIL" -lt 150 ]; then
  echo "[$(ts)] WARN mem avail ${AVAIL}MB" >> "$LOG"
  docker system df >> "$LOG" 2>&1
fi

# --- 容器健康：backend 非 healthy 就重启 ---
H=$(docker inspect -f '{{.State.Health.Status}}' nl2sql-backend 2>/dev/null || echo missing)
if [ "$H" != "healthy" ]; then
  echo "[$(ts)] WARN backend=$H — restart" >> "$LOG"
  docker compose -f /opt/nl2sql/docker-compose.yml restart backend >> "$LOG" 2>&1
fi

# --- 看护日志自身截断（10MB → 留 512KB） ---
if [ -f "$LOG" ] && [ $(stat -c%s "$LOG") -gt 10485760 ]; then
  tail -c 524288 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
fi

echo "[$(ts)] --- guard ok (disk ${USE}%, mem avail ${AVAIL}MB, backend=$H) ---" >> "$LOG"
