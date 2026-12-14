# 前端镜像：直接吃构建好的 dist —— 2G 服务器跑不动 npm，不再容器内构建
# 流程：本地 npm run build → dist 随 git 推送 → 服务器只 COPY（秒级、近零内存）
FROM nginx:alpine
COPY dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
