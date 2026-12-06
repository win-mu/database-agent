# 数据库Agent助手

基于hello-agents库实现的智能数据库查询助手，支持将自然语言转换为SQL查询并从MySQL数据库获取数据。

## 📝 项目简介

- 输入自然语言，自动生成SQL语句并执行查询
- 支持MySQL数据库，返回格式化的查询结果
- 适用于非技术人员查询数据库或者辅助技术人员快速生成SQL


## ✨ 核心功能

- **自然语言转sql**: 用中文描述查询需求，自动转换为SQL语句
- **MySQL数据库查询**: 查询mysql数据库并返回结果
- **SSE流式输出**: FastAPI流式接口 + Vue3前端，推理过程实时可见
- **安全防护**: 三层SQL校验（基础门禁/AST语法树/关键字）+ 强制LIMIT行数上限
- **动态Few-shot**: Chroma向量检索相似SQL示例注入提示词，失败自动回退静态示例
- **JWT鉴权 + 查询历史**: 三接口保护 + SQLite历史回放 + jsonl轨迹日志
- **多数据源接入**: 连接管理（Fernet加密存储/密码永不回显/先测试后入库），查询时按数据源切换并自动重读Schema
- **人工确认闸门**: SQL生成后AST反推自然语言摘要供用户核对，复杂度分级询问、超时默认取消
- **Docker Compose部署**: 四容器一键起（MySQL/Redis/后端/Nginx前端）


##  🛠️ 技术栈

基于HelloAgentsLearn项目中的ReAct框架实现:

- **ReAct Agent**: 推理-行动循环框架
- **Tool Registry**: 工具注册和管理
- **LLM Integration**: 大语言模型集成
- **MySQL DB**: pymysql数据库连接和查询（sqlglot AST校验）

## 工具实现

1. **GetSchema**: 获取数据库表结构信息
2. **GenerateSQL**: 将自然语言转换为SQL语句
3. **ExecuteQuery**: 执行SQL查询并返回结果

## 🚀 快速开始
### 环境要求

- Python 3.10+
### 安装依赖

```bash
pip install -r requirements.txt
```

### 配置API密钥

1. 复制示例配置文件:
```bash
cp .env.example .env
```

2. 编辑 `.env` 文件，配置以下参数:

### LLM配置（使用ModelScope或其他兼容OpenAI接口的服务）
- `LLM_MODEL_ID`: 模型ID，如 `Qwen/Qwen2.5-7B-Instruct`
- `LLM_API_KEY`: API密钥
- `LLM_BASE_URL`: API服务地址，如 `https://api.modelscope.cn/v1`

### MySQL数据库配置
- `DB_HOST`: 数据库主机地址
- `DB_PORT`: 数据库端口 (默认: 3306)
- `DB_NAME`: 数据库名 (默认: nl2sql)
- `DB_USERNAME`: 用户名
- `DB_PASSWORD`: 密码


### 创建测试数据
使用提供的SQL脚本创建测试表和数据:

```bash
# 执行MySQL脚本（建库 nl2sql + 演示表和数据）
mysql -uroot -p < setup_database.sql
```
### 运行项目

在项目根目录下运行（模块导入依赖 `src` 包结构）：

#### 运行测试程序

```bash
python test.py
```

#### 运行主程序:

```bash
python main.py
```

#### 查询示例

- "查询所有员工信息"
![img.png](img.png)
![img_1.png](img_1.png)
- "查询IT部门的员工平均工资"
![img_2.png](img_2.png)
![img_3.png](img_3.png)


## 🔮 未来计划

- 增加plan_solve智能体实现查询
- 增加更多数据库支持
- 优化提示词设计
- 优化sql工具
- 增加查询结果导出功能

## 🤝 贡献指南

欢迎提出Issue和Pull Request！

## 📄 许可证

MIT License

## 👤 作者

- GitHub: [@939147533](https://github.com/939147533)

## 🙏 致谢

感谢Datawhale社区和Hello-Agents项目！