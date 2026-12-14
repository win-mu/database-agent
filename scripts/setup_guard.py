"""一次性部署脚本：上传 guard.sh + 配 docker 日志轮转 + 挂 cron"""
import paramiko
import time

HOST, USER, PW = "47.112.142.87", "root", "Li2769531645"

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, USER, PW, timeout=15, allow_agent=False, look_for_keys=False)


def run(cmd, timeout=60):
    print(f">>> {cmd[:110]}")
    stdin, stdout, stderr = c.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    rc = stdout.channel.recv_exit_status()
    if out.strip():
        print(out[-3000:])
    if err.strip():
        print("[stderr]", err[-800:])
    print(f"exit={rc}")
    return rc, out


# 1) 上传 guard.sh
sftp = c.open_sftp()
sftp.put(r"D:\python\BYSJ\DatabaseAgent\scripts\guard.sh", "/tmp/guard.sh")
sftp.close()
run("mkdir -p /opt/nl2sql/scripts && mv /tmp/guard.sh /opt/nl2sql/scripts/guard.sh && chmod +x /opt/nl2sql/scripts/guard.sh")

# 2) Docker 日志轮转（合并原有 registry-mirrors）
run(
    "printf '%s\\n' "
    "'{' "
    "'  \"registry-mirrors\": [\"https://docker.m.daocloud.io\", \"https://dockerproxy.com\"],' "
    "'  \"log-driver\": \"json-file\",' "
    "'  \"log-opts\": { \"max-size\": \"10m\", \"max-file\": \"3\" }' "
    "'}' > /etc/docker/daemon.json"
)
run("cat /etc/docker/daemon.json")

# 3) 重启 docker（restart 策略会自动拉回容器）
run("systemctl restart docker", timeout=90)
time.sleep(10)
run("cd /opt/nl2sql && docker compose ps --format '{{.Name}} {{.Status}}'")

# 4) 挂 cron（每小时第7分；先清掉可能的重复行）
run("crontab -l 2>/dev/null | grep -v guard.sh | crontab - || true")
run("(crontab -l 2>/dev/null; echo '7 * * * * /opt/nl2sql/scripts/guard.sh >/dev/null 2>&1') | crontab -")
run("crontab -l")

# 5) 立即试跑
run("/opt/nl2sql/scripts/guard.sh")
run("tail -5 /var/log/nl2sql-guard.log")

# 6) 终态
run("df -h / | tail -1")
run("free -h | head -3")
run("cd /opt/nl2sql && docker compose ps --format '{{.Name}} {{.Status}}'")

c.close()
print("\n=== GUARD DEPLOYED ===")
