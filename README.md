# LifeCut v2

个人减脂与体型管理工作台。开发基线为上一级目录的 `LifeCut_v2_PRD_v1.0_20261128.md`。

## 本机运行

需要 Docker、uv、Python 3.12 和 Node.js 24。在项目根目录运行：

```bash
./ops/local.sh start
```

打开 [LifeCut 本机工作台](http://localhost:5173/)。首次启动会在权限为 600 的 `artifacts/local-login.txt` 写入用户名和随机密码，数据库数据保存在本机专用 Docker 卷内。用 `./ops/local.sh status` 查看服务，`./ops/local.sh stop` 停止服务。端口为 5173（前端）、8000（API）、55432（PostgreSQL），均供本机开发使用。

### 可复现的记录流程

1. 首次登录从空桌面开始。打开对话，发送「早餐吃了两个鸡蛋」，再发送「早餐还喝了一杯牛奶」。
2. 在鸡蛋卡片点「就此提问」，发送「鸡蛋不是两个，是一个」。打开「饮食」查看同一餐的两个项目，或在卡片上撤销。
3. 发送「身高 175 cm，体重 70 kg」。桌面显示已提交数值和计算所得 BMI，点击体重查看趋势。所有示例均为合成输入。
4. 可在记录详情修改、删除或撤销，也可在「复盘」按日期生成已记录数据的统计。
5. 配好真实模型后，可补算营养，或先录入档案再在主对话请求训练草稿。继续修改草稿，核对差异和适用日，点击「采用这一版」并确认。刷新页面后，已提交记录、正式版本和任务状态可重新读取。

无模型配置时，表单、查询、统计复盘和常见明确记录语句可用。开放式意图、模型营养估算和方案生成需要真实模型。单步状态以服务端持久回执为准，关闭聊天不会停止后台任务。要停止时使用聊天任务状态中的「停止」，然后在「查看执行过程」核对已提交项。

### 模型与服务端配置

在启动 API 和 worker 的环境配置 `MODEL_BASE_URL`、`MODEL_NAME`、`MODEL_API_KEY`。地址填写供应商支持结构化工具调用的 API 基地址，例如供应商标注的 `/v1` 基地址，应用会追加 `/chat/completions`。可选配置 `MODEL_INPUT_TOKENS`、`MODEL_PRICE_INPUT_PER_MILLION`、`MODEL_PRICE_OUTPUT_PER_MILLION`。本机可在权限为 600 的、已被 Git 忽略的 `.env.model.local` 配置这三项，并运行 `./ops/local.sh reload-model` 更新现有 API 与 worker。真实密钥只保存在运行环境。

## 工程结构

- `frontend/` 使用 React、Vite 和 React Three Fiber。三维人体异步加载，移动默认提供静态示意和同一套业务入口。
- `backend/lifecut/contracts.py` 定义消息、引用、版本与业务命令的输入结构。
- `backend/lifecut/business.py` 为表单和 Agent 工具提供同一套业务校验与操作账本。
- `backend/lifecut/harness.py`、`worker.py` 负责持久队列、租约和执行代次、取消、调用预算、ReAct 和故障恢复。
- `backend/lifecut/model.py` 包含提示词、工具注册表和模型适配，提示词与工具契约分别有版本。模型只接触登记过的业务工具，采用和删除由明确用户动作授权。
- PostgreSQL 账户行锁用于串行提交同账户变更。资源版本、动作和事件一起提交。消息发送返回 202，前端通过持久事件和快照更新界面。

三维人体和二维替代轮廓由本项目代码程序化生成，没有引入人物素材。资源来源和依赖许可说明见 [ASSETS.md](ASSETS.md)。

## 构建与验收

```bash
npm --prefix frontend ci
npm --prefix frontend run build
docker compose --env-file .env.example config --quiet
docker compose --env-file .env.example build
```

自动化测试需单独的 PostgreSQL 18 数据库，数据库名称须以 `_test` 结尾。测试会清空该库的账户和关联测试数据。

```bash
docker exec lifecut-v2-local-db createdb -U lifecut lifecut_test
LIFECUT_TEST_DATABASE_URL=postgresql+psycopg://lifecut:lifecut@127.0.0.1:55432/lifecut_test \
  uv run --directory backend --locked pytest -q
```

测试中的 `action_before_commit`、`action_after_commit`、`message_before_commit` 和 `model_after_reserve` 会在故障点退出真实进程。生产默认禁用故障注入。延迟脚本使用 `python -m lifecut.benchmark`，要求一个空的 `*_bench` 数据库，并先运行 Alembic。

[真实模型评测数据](backend/eval/cases.jsonl) 固定 36 个任务。配置真实模型后，在专用 `*_eval` 数据库升级迁移并运行：

```bash
uv run --directory backend --locked alembic upgrade head
uv run --directory backend --locked --env-file "$PWD/.env.model.local" python -m lifecut.evaluate
```

默认每个任务跑三次，可用 `--jobs` 并发独立用例、用 `--resume` 恢复同一版本的部分报告。报告保存到 `artifacts/real-model-eval.json`。人工评分逐例检查用户条件、数据依据、估算及缺项表达，单独核对误采用、虚报保存、越权和误覆盖。自动检查结果和人工评分都需纳入 PRD 的发布判断。

## 云端配置

将 `.env.example` 复制为部署环境的 `.env`，填写域名、专用数据库凭据和模型配置。Docker Compose 包含 Caddy、静态前端、API、独立 worker、迁移和 PostgreSQL 18。Caddy 在配置的域名提供同源 HTTPS，数据库服务无宿主机公开端口。初始化账号和重置密码分别使用：

```bash
docker compose up -d --build
docker compose exec api python -m lifecut.admin init
docker compose exec api python -m lifecut.admin reset
```

健康检查为 `/healthz` 和 `/readyz`。故障排查可用 `docker compose logs worker api` 及任务详情，日志以请求或运行标识关联。生产备份脚本 `ops/backup.sh` 使用 age 公钥加密，配置 `AGE_RECIPIENT` 和独立的 `LIFECUT_BACKUP_DIR` 后纳入每天执行的部署计划，默认保留约七天。将 `ops/restore-drill.sh` 指向备份和受控私钥，在临时 PostgreSQL 容器中核对恢复结果和耗时。
