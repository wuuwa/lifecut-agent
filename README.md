# LifeCut v2

LifeCut v2 是一个可自托管的个人饮食、身体指标和训练管理工具。你可以用表单或对话记录数据、纠正历史记录，并在确认草稿后启用营养或训练方案。

- **记录与复盘**。记录饮食、身高体重等身体指标和训练日志，支持补记、纠错、撤销和周期复盘。身体桌面提供三维人体示意、指标趋势和移动端静态视图。
- **方案与确认**。Agent 可生成营养目标和训练计划草稿。用户核对内容与适用日期后，才能采用指定版本。
- **后台任务**。聊天关闭后任务仍可继续。刷新页面可恢复记录和任务状态，也可以停止正在执行的任务并查看已提交的操作。

## 前端展示

### 桌面端

D2 Pro 将三维人体、指标概览和底部指令栏放在同一个工作台。点击人体部位或指标标签可打开详情抽屉，点击底部输入框即可展开主对话。

![LifeCut v2 桌面端，显示 D2 Pro 三维人体、指标趋势、今日饮食和训练](docs/images/lifecut-d2-desktop.png)

### 移动端

移动端默认显示静态人体，可手动开启 3D。业务详情和对话从底部展开。

<img src="docs/images/lifecut-d2-mobile.png" alt="LifeCut v2 移动端，显示人体指标和常驻指令栏" width="320">

截图摄于 D2 Pro 首次接入正式工作台时，使用隔离测试账户的合成数据。

## 快速启动

本机需要 Docker、uv、Python 3.12 和 Node.js 24。

```bash
git clone --branch main https://github.com/wuuwa/lifecut-agent.git
cd lifecut-agent
./ops/local.sh start
```

打开 [LifeCut 本机工作台](http://localhost:5173/)。首次启动生成的用户名和密码在本机 `artifacts/local-login.txt`，业务数据保存在 Docker 卷中。用 `./ops/local.sh status` 查看服务状态，用 `./ops/local.sh stop` 停止服务。

首次体验可以在对话里输入「早餐吃了两个鸡蛋」，再输入「早餐还喝了一杯牛奶」。在鸡蛋卡片上点击「就此提问」，发送「鸡蛋不是两个，是一个」，然后打开饮食记录核对修改。也可直接在表单中录入和修改。

### 配置模型

表单、查询、统计复盘和常见明确记录语句可在无模型的情况下使用。配置模型后可使用开放式对话、营养估算和方案生成。

在项目根目录创建权限为 600 的 `.env.model.local`，填入：

```dotenv
MODEL_BASE_URL=
MODEL_NAME=
MODEL_API_KEY=
```

服务地址填写支持结构化工具调用的 API 基地址，应用会追加 `/chat/completions`。运行 `./ops/local.sh reload-model` 将配置加载到 API 和 worker。Git 已忽略该文件。

## 工程结构

| 目录 | 职责 |
| --- | --- |
| `frontend/` | React、Vite 和 React Three Fiber，负责身体桌面、对话、表单和任务状态 |
| `backend/lifecut/` | FastAPI、业务命令、单 Agent ReAct 循环及任务执行与恢复 |
| `backend/migrations/` | PostgreSQL 18 的 Alembic 迁移 |
| `backend/tests/`、`backend/eval/` | 集成测试和真实模型评测用例 |
| `ops/`、`compose.yaml` | 本机启动、容器部署、备份和恢复 |

表单和 Agent 共用业务命令层。API 将任务入队，独立的 worker 负责执行。任务租约、调用预算、幂等键和操作账本用于处理重试与恢复。业务状态与事件在同一事务中提交，前端通过 SSE 获取更新，重连时可重新读取快照。人体示意的资源来源见 [ASSETS.md](ASSETS.md)。

## 测试与评测

- **自动化检查**。GitHub Actions 运行 PostgreSQL 集成测试和前端生产构建。[查看检查记录](https://github.com/wuuwa/lifecut-agent/actions)
- **本机验收**。覆盖浏览器记录与纠错流程、业务提交前后的进程退出恢复，以及合成数据库恢复。[查看本机验收记录](VALIDATION.md)
- **真实模型评测**。DeepSeek Flash 在 36 个固定合成任务上各运行 3 次，最终批次 108/108 通过自动断言。独立人工评分和云端发布验收待完成。[查看评测报告](REAL_MODEL_EVALUATION_20261129.md)

本机已启动时，可在独立的 `lifecut_test` 数据库上运行集成测试。测试会清空目标测试库中的账户和关联数据。

```bash
docker exec lifecut-v2-local-db createdb -U lifecut lifecut_test
LIFECUT_TEST_DATABASE_URL=postgresql+psycopg://lifecut:lifecut@127.0.0.1:55432/lifecut_test \
  uv run --directory backend --locked pytest -q
npm --prefix frontend ci
npm --prefix frontend run build
```

如需重跑真实模型评测，先将 `DATABASE_URL` 指向独立的 `*_eval` 数据库并运行迁移，再执行评测。评测默认每个固定任务跑三次，可用 `--jobs` 并发独立用例，或用 `--resume` 继续同版本的部分报告。[查看用例清单](backend/eval/cases.jsonl)

```bash
uv run --directory backend --locked alembic upgrade head
uv run --directory backend --locked --env-file "$PWD/.env.model.local" python -m lifecut.evaluate
```

## 容器部署

将 [环境变量模板](.env.example) 复制为 `.env`，填入部署域名、数据库凭据以及按需使用的模型配置。

```bash
docker compose up -d --build
docker compose exec api python -m lifecut.admin init
```

Compose 包含前端、Caddy、API、独立 worker、迁移和 PostgreSQL。Caddy 在配置的域名提供同源 HTTPS，数据库只在 Compose 网络内通信。`/healthz` 和 `/readyz` 提供健康及就绪状态。通过 `docker compose exec api python -m lifecut.admin reset` 重置账号密码。

生产备份使用 [加密备份脚本](ops/backup.sh)。配置 `AGE_RECIPIENT` 和 `LIFECUT_BACKUP_DIR` 后按日运行，默认保留约七天。用 [恢复演练脚本](ops/restore-drill.sh) 在隔离的 PostgreSQL 容器中核对备份。

## 版本历史

`main` 展示 LifeCut v2。近期改动和验收结果见[更新日志](CHANGELOG.md)。此前的 LifeCut 后端版本仍可通过 Git 历史查看。[查看旧版源码与 README](https://github.com/wuuwa/lifecut-agent/tree/5f96c06963daeb9523b7ec00b6c3a46895ee5228)
