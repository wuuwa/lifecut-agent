# LifeCut Agent

一个基于 Python 自研 Agent Harness 构建的、可恢复、可审计的多 Agent 减脂决策系统。

项目重点不是生成饮食建议，而是探索多 Agent 在长流程任务中的工程问题：结构化规划、并行执行、失败重规划、人工审批、上下文治理、记忆管理与全链路追踪。

## 为什么做这个项目

传统健康助手通常采用“用户输入 -> 单次 LLM 调用 -> 文本回复”的方式，存在以下问题：

- 饮食、运动、打卡和复盘任务之间缺少明确分工。
- 长流程中某一步失败后，只能整体重新执行。
- 历史信息直接拼接到 Prompt，容易造成上下文膨胀。
- 高风险建议缺少人工确认和恢复机制。
- Agent、Tool 和 LLM 的执行过程难以定位与审计。

LifeCut 因此没有直接套用现成 Agent 框架，而是实现了一套轻量级 Agent Harness，用于统一管理规划、执行、恢复、安全与可观测性。

## 系统架构

```mermaid
flowchart TD
    A["FastAPI / 用户请求"] --> B["LifeCutService"]
    B --> C["IntentClassifier"]
    B --> D["MemoryManager"]
    B --> E["ContextBuilder"]
    E --> F["SupervisorAgent"]
    F --> G["Structured Plan"]
    G --> H["PlanExecutor"]

    H --> I["NutritionAgent"]
    H --> J["WorkoutAgent"]
    H --> K["CheckInAgent"]
    H --> L["ProgressAgent"]
    H --> M["WeeklyReviewAgent"]

    H --> N["Replanner"]
    N --> O["Checkpoint / HITL"]
    O --> H

    I --> P["LLMRunner"]
    K --> Q["ToolRunner"]
    L --> Q

    H --> R["Trace / Runtime Budget"]
    D --> S["SQLite Memory"]

核心设计
1. 自研 Agent Harness
实现 AgentRunner、ToolRunner、LLMRunner 和 PlanExecutor，统一处理：
调用预算与超时控制
重试、幂等和错误归一化
Agent、Tool、LLM 执行追踪
状态补丁合并与冲突检测
无依赖步骤的并行调度
Supervisor 将用户请求转换为带有步骤依赖、失败策略和 revision 的结构化 Plan，再由 PlanExecutor 按 DAG 执行。
2. 动态 Replan 与局部恢复
执行失败时保存 Execution Snapshot，由 Replanner 根据失败步骤、依赖关系和剩余预算生成 Plan V2。
新计划会经过版本、DAG、Agent 白名单和步骤预算校验，保留已经完成的步骤，只替换失败步骤及受影响链路，避免完整工作流重复执行。
3. HITL 人工审批
高风险 Replan 不会直接执行，而是进入持久化审批状态：
waiting_approval -> running -> completed / resume_failed
系统支持批准、拒绝和断点恢复，并使用 version + status CAS 抢占执行权，避免重复审批和并发恢复导致的重复执行。
4. 上下文与记忆治理
ContextBuilder 按 Agent 职责、信息来源、优先级和 token 预算筛选上下文，并通过 ContextAudit 记录保留、压缩和丢弃项。
记忆系统区分：
短期记忆：最近交互，具有容量限制和 TTL。
长期记忆：结构化用户事实，包含来源、置信度、状态和更新时间。
业务状态：打卡、进度、计划和执行结果。
当前记忆主要用于结构化上下文构建，长期记忆对各专业 Agent Prompt 的深度个性化仍在持续完善。
5. 安全与可观测性
在输入、计划、工具和输出阶段设置四层 Guardrail，对极端节食、医疗诊断、伤病训练、工具越权和非法依赖进行拦截。
Agent、Tool、LLM、Plan、Replan 和 HITL 使用统一 Trace 模型，通过 request_id、run_id 和 parent_trace_id 形成可回放执行树。
Agent 分工
Agent	职责
SupervisorAgent	意图路由、计划生成和任务协调
NutritionAgent	饮食分析与减脂建议
WorkoutAgent	运动计划生成
CheckInAgent	自然语言打卡解析与记录
ProgressAgent	体重趋势和阶段指标计算
WeeklyReviewAgent	周期复盘与下一阶段建议

快速开始
git clone https://github.com/wuuwa/lifecut-agent.git
cd lifecut-agent

python -m venv .venv
.venv\Scripts\activate

pip install -r requirements.txt
在项目根目录创建 .env：
OPENAI_API_KEY=your_api_key
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4o-mini
启动服务：
uvicorn server:app --reload
访问：
API 文档：http://127.0.0.1:8000/docs
健康检查：http://127.0.0.1:8000/health
API 示例
curl -X POST "http://127.0.0.1:8000/v1/chat" ^
  -H "Content-Type: application/json" ^
  -d "{\"task\":\"记录早餐并分析今天的饮食安排\",\"user_profile\":{\"user_id\":\"demo_user\",\"age\":24,\"height_cm\":170,\"weight_kg\":74,\"goal\":\"fat_loss\"}}"
系统还提供用户档案、打卡记录、进度分析、每周复盘和 HITL 审批接口，完整参数可在 Swagger 文档中查看。
测试与评测
python -m pytest
python run_evals.py
python run_benchmark.py
当前仓库包含：
35 项 pytest 自动化测试，覆盖 API、记忆持久化、Replan 和运行时行为。
35 项 Harness 回归案例，覆盖路由、Guardrail、异常捕获、Trace 和状态恢复。
24 条固定意图识别案例与 5 条记忆管理案例。
这些结果用于固定数据集的回归验证，不代表真实生产流量上的准确率。
技术栈
Python 3.10+
FastAPI / Pydantic
OpenAI-Compatible API
SQLite
Pytest
自研 Agent Harness
更多文档
[意图识别、记忆与评测升级说明](docs/intent-memory-eval-upgrade.md)
当前边界
项目属于 Agent Runtime 与工作流治理原型，不提供医疗诊断。
当前评测集规模较小，主要用于功能回归。
token 消耗采用字符数估算，尚未接入模型供应商的真实 usage 数据。
长期记忆已进入上下文数据包，但各专业 Agent 的深度个性化消费仍可继续增强。
