# 阿里云轻量服务器部署手册

> 目标：在阿里云轻量应用服务器上一条命令跑起整个平台（四容器）
> 前提：服务器 2核2G 起步，系统镜像 Ubuntu/Debian/Alibaba Cloud Linux

## 0. 本地准备（已就绪）

- [x] 代码已推 Gitee：`https://gitee.com/win_mu/database-agent.git`
- [x] `docker-compose.yml` 四容器编排（含 2G 内存优化）
- [ ] **`.env` 里配好真实 `LLM_API_KEY`**（见第 1 节）——本地和服务器共用

### 1. 获取 LLM API Key（阿里云百炼）

1. 打开 [bailian.console.aliyun.com](https://bailian.console.aliyun.com) 用阿里云账号登录
2. 开通百炼（新用户通常有免费额度）
3. 控制台 → **API-KEY 管理** → 创建 API Key → 复制（`sk-` 开头）
4. 填进 `.env`：
   ```
   LLM_API_KEY=sk-你的key
   LLM_MODEL_ID=qwen-turbo        # 便宜够用；要更强换 qwen-plus
   LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
   ```
5. **本地先验证**（服务器部署前）：
   ```bash
   python test.py     # SQL生成 / Agent查询 两个用例变绿 = key有效
   ```
   > 为什么不用 ModelScope：`api.modelscope.cn` 域名已失效（公共DNS均NXDOMAIN），
   > 已统一切换到 DashScope 兼容端点（实测可达）。

## 1. 服务器安装 Docker

```bash
# Ubuntu/Debian（阿里云镜像源加速）
curl -fsSL https://get.docker.com | bash -s docker --mirror Aliyun
systemctl enable --now docker
docker --version    # 看到版本号即成功
```

## 2. 拉代码 + 配置

```bash
git clone https://gitee.com/win_mu/database-agent.git /opt/nl2sql
cd /opt/nl2sql

# 上传本地 .env（含真实 LLM key），或直接在服务器上编辑：
vim .env
#   LLM_API_KEY=sk-xxx        ← 必填
#   NL2SQL_SECRET=<随机32位串>  ← 必改（JWT+数据源加密共用）
#   DB_* 会被 compose 自动覆盖为容器地址，不用改
```

## 3. 启动

```bash
docker compose up -d --build
# 首次构建约3-5分钟（npm + pip 装依赖）
# MySQL 首启自动执行 setup_database.sql（约1分钟）

# 查看状态（等 backend 变 healthy）
docker compose ps
docker compose logs -f backend    # 看到 "Application startup complete" 即就绪
```

## 4. 安全组 / 防火墙

阿里云轻量服务器控制台 → 防火墙/安全组，放行：

| 端口 | 用途 | 建议 |
|---|---|---|
| 8080 | 前端主入口 | ✅ 开（对外） |
| 8000 | API 文档 /docs | ⚠️ 可开（演示用），正式用可关 |
| 22 | SSH | ✅ 已开 |
| 3306/6379 | MySQL/Redis | ❌ **不要开公网**（容器间内网访问即可） |

访问：`http://服务器公网IP:8080` → 登录 `admin / admin123`（**登录后先改密码**：改 `.env` 的 NL2SQL_PASSWORD 并重启容器）

## 5. 日常更新（改完代码推上去后）

```bash
cd /opt/nl2sql
git pull
docker compose up -d --build backend frontend   # 只重建变动的服务
```

## 6. 常见问题

| 现象 | 排查 |
|---|---|
| backend 起不来 | `docker compose logs backend` 看报错；多半是 .env 缺 LLM_API_KEY |
| 页面能开但查询报"Agent未初始化" | 同上，health 接口会带 error 原因：`curl localhost:8000/health` |
| 慢/内存吃紧 | `docker stats`；MySQL 已限 128M buffer-pool，2G 机器够用 |
| 数据源解密失败 | NL2SQL_SECRET 变了——旧密码密文解不开，重新录入该数据源 |
| 外部访问超时 | 查安全组是否放行 8080 |

## 7. 验收清单

- [ ] `http://IP:8080` 打开登录页
- [ ] 登录 → 查询页 → 默认数据源提问 → **真实 LLM 返回结果**（全链路通）
- [ ] 数据源页添加本地 nl2sql → 切换查询 → 结果正确
- [ ] `docker compose ps` 四容器 healthy
- [ ] 断开容器重启数据不丢：`docker compose restart` 后历史/数据源还在（volume）

---

## 8. 资源与带宽注意事项（2核2G / 30Mbps 轻量服务器）

### 内存
- 运行时占用约 1.4G（含基线），2G 够用；**构建瞬间（npm install/vite build）可能冲高**
- **部署前先加 2G swap（必做）**：
```bash
fallocate -l 2G /swapfile && chmod 600 /swapfile
mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
free -h    # 看到 Swap: 2Gi 即成功
```
- 容器已限额：MySQL buffer-pool 128M、Redis maxmemory 64M

### 带宽（峰值 30 Mbps ≈ 3.75 MB/s）
- 本应用单次访问仅出 ~0.5MB（gzip后JS+API），**设计上不含视频/大文件**，带宽绰绰有余
- Docker 拉镜像约 1GB 属**入方向**流量，通常不计入轻量套餐的流出流量包，且仅首次发生
- **加速 + 省流量**：配置镜像加速器（/etc/docker/daemon.json）：
```json
{ "registry-mirrors": ["https://docker.m.daocloud.io", "https://dockerproxy.com"] }
```
- 日常更新（git pull + 只重建变动容器）每次仅几十 MB，不会消耗大量流量
