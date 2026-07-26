# LifeCut 意图识别、长短期记忆与 Agent Eval 增量升级

## 1. 改造目标

本次升级遵守以下约束：

- 不修改 Supervisor、AgentRunner、PlanExecutor、Replanner 的核心职责。
- 不迁移或重命名 `daily_logs`、`last_*`、`intervention_plans` 等旧业务字段。
- 新模块可独立关闭，关闭后继续使用原有执行链。
- 新记忆采用独立命名空间，旧文件与SQLite存储均可直接加载。
- Agent Benchmark 与原有功能型 `Evaluator` 分离。

改造前Git基线：

```text
30a3b57 feat: checkpoint recoverable agent runtime
```

## 2. 意图识别

### 2.1 组件

新增 `app/services/intent_classifier.py`，输出类型化的
`IntentPrediction`：

```text
intents          多标签意图
confidence       规则置信度
ambiguous        是否存在多意图或边界歧义
evidence         命中的规则证据
source           explicit_hint / rules / fallback
suggested_hint   可安全交给Supervisor的单意图hint
scores           各意图得分
```

当前支持：

```text
checkin
nutrition
workout
progress
weekly_review
unknown
```

分类器采用高精度规则级联，不额外产生LLM调用。它不生成Plan，
只为现有Supervisor提供可解释的意图信号。

### 2.2 路由兼容策略

`LifeCutService`支持三种模式：

| 模式 | 行为 |
| --- | --- |
| `off` | 完全不运行分类器 |
| `shadow` | 记录预测，但不修改路由 |
| `assist` | 仅将高置信度、非歧义、单标签预测写入 `intent_hint` |

优先级：

```text
专用API显式intent_hint
    > IntentClassifier高置信度单意图
    > 原Supervisor LLM规划
    > 原关键词回退
```

多意图、低置信度和 `unknown` 不会强制转换为单意图，因此仍由原
Supervisor处理。专用API传入的hint永远不会被覆盖。

预测结果写入：

```text
AgentTask.metadata.intent_prediction
根Agent Trace metadata.intent_prediction
```

这使路由决策具备可审计性。

### 2.3 配置

`build_container()`新增：

```python
build_container(
    intent_mode="assist",
)
```

需要零风险观察时可改为：

```python
build_container(intent_mode="shadow")
```

## 3. 长短期记忆

### 3.1 组件

新增 `app/harness/memory_manager.py`。MemoryManager不替换
`MemoryStore`或`SQLiteMemoryStore`，只在现有memory字典中管理
独立命名空间：

```json
{
  "_memory_v2": {
    "schema_version": 1,
    "short_term": {
      "recent_interactions": []
    },
    "long_term": {
      "facts": []
    },
    "audit": []
  }
}
```

### 3.2 短期记忆

每次请求结束记录：

- `run_id`与`request_id`
- 用户任务摘要
- 意图标签
- 实际选择的Agent
- 成功状态
- 结果摘要
- 创建时间和过期时间

默认最多保留8条，TTL为7天。请求加载后自动清理过期记录。

### 3.3 长期记忆

当前只写入确定性白名单事实：

- 用户目标
- 饮食偏好
- 过敏信息
- 伤病限制
- 可用器械
- 活动水平
- 每周运动天数
- 至少3条打卡后形成的14天行为统计

每条事实包含：

```text
fact_id
category
value
source
confidence
status
created_at
updated_at
```

事实发生变化时，旧事实标记为 `superseded`，新事实标记为
`active`，不会静默覆盖。写入与替换事件保存在audit中。

模型推测、医疗诊断和单次体重波动不会写入长期事实。

### 3.4 ContextBuilder接入

新增两个可选ContextItem：

```text
recent_interactions  kind=short_memory priority=45
long_term_facts      kind=long_memory  priority=65
```

它们受原有900 Token预算、筛选与ContextAudit约束，不属于required
上下文，因此不会挤掉任务、安全约束等关键内容。

### 3.5 故障隔离与关闭

Memory V2更新失败时，原Agent结果仍然返回成功，只在：

```text
AgentResult.data.memory_v2
```

记录更新失败原因。

关闭方式：

```python
build_container(memory_v2_enabled=False)
```

关闭后旧记忆读写逻辑不变。

## 4. Agent Benchmark

### 4.1 与原Evaluator的边界

原 `app/evals/evaluator.py` 保留，用于功能回归检查。

新增：

```text
app/evals/benchmark.py
app/evals/metrics.py
app/evals/datasets/intent_cases.jsonl
app/evals/datasets/memory_cases.jsonl
run_benchmark.py
```

固定数据集包含：

- 24条意图案例：单意图、多意图、未知、显式hint和边界表达。
- 5条记忆案例：目标、偏好、过敏、伤病、器械与计划。

### 4.2 指标

意图指标：

```text
Exact Match
Hint Accuracy
Fallback Rate
Micro Precision / Recall / F1
单案例置信度和命中来源
```

记忆指标：

```text
旧字段兼容
短期交互写入
长期事实类别
案例通过率
```

`collect_runtime_metrics()`可从现有TraceSink统计：

```text
Agent / Tool / LLM调用次数
根执行延迟
Agent成功率
输入输出字符数
估算Token
```

当前LLMClient不返回供应商usage，因此Token指标明确命名为
`estimated_tokens`，不能作为真实计费Token使用。

### 4.3 运行

```powershell
python run_benchmark.py
```

报告写入：

```text
runs/benchmarks/lifecut_benchmark.json
```

`runs/`已被Git忽略，不会污染代码提交。

## 5. 测试

新增测试：

```text
tests/test_intent_classifier.py
tests/test_memory_manager.py
tests/test_agent_benchmark.py
```

覆盖：

- 单意图、多意图、unknown和显式hint。
- `shadow`与`assist`模式。
- 专用API hint不被覆盖。
- 旧memory字段保持不变。
- 短期记忆条数和TTL。
- 长期事实冲突与版本替换。
- ContextBuilder选择新记忆。
- 固定Benchmark可重复运行。

本次验证结果：

```text
pytest                  35 passed
旧版 run_evals.py       35/35 passed
意图Benchmark           24/24 passed
记忆Benchmark            5/5 passed
```

环境中仍存在FastAPI TestClient关于 `httpx2` 的上游弃用警告，
与本次改动无关，不影响测试通过。

## 6. 变更文件

新增：

```text
app/services/intent_classifier.py
app/harness/memory_manager.py
app/evals/benchmark.py
app/evals/metrics.py
app/evals/datasets/intent_cases.jsonl
app/evals/datasets/memory_cases.jsonl
tests/test_intent_classifier.py
tests/test_memory_manager.py
tests/test_agent_benchmark.py
run_benchmark.py
docs/intent-memory-eval-upgrade.md
```

小范围修改：

```text
app/core/schemas.py
app/services/lifecut_service.py
app/harness/context_builder.py
app/bootstrap.py
```

未修改核心执行架构：

```text
app/agents/supervisor.py
app/harness/runner.py
app/harness/plan_executor.py
app/harness/replanner.py
```

## 7. 当前限制与后续方向

- 意图数据集是人工固定集，24/24只表示当前回归集全部通过，不代表
  真实线上准确率100%。
- 分类器当前是可解释规则级联，后续可在低置信度样本上增加小模型
  兜底，但不应替换现有Supervisor规划。
- 长期记忆当前以结构化事实为主，没有语义向量检索；LifeCut数据量
  较小时这是有意的工程取舍。
- 行为事实目前只包含14天打卡统计，后续可增加用户确认后的偏好提取。
- Benchmark下一阶段可加入真实Trace回放、Replan成功率、
  HITL触发准确率以及版本A/B比较。








1. HTTP 输入
FastAPI 使用 ChatRequest 接收请求：
{
  "task": "今天体重73.8kg，早餐吃了两个包子，帮我记录并给出饮食建议",
  "user_profile": {
    "user_id": "u_0001",
    "age": 24,
    "height_cm": 170,
    "weight_kg": 74,
    "goal": "fat_loss",
    "dietary_preferences": ["牛肉"],
    "allergies": []
  },
  "run_id": null
}
入口：[api.py (line 48)](../app/api.py#L48)
这里包装成：
ChatRequest(
    task=str,
    user_profile=UserProfile,
    run_id=None
)
然后调用：
LifeCutService.handle(task, user_profile, run_id)

2. 包装成 AgentTask
handle() 不直接执行字符串，而是先转成内部任务协议：
{
  "task_id": "自动生成UUID",
  "run_id": null,
  "operation_id": "自动生成UUID",
  "content": "今天体重73.8kg，早餐吃了两个包子，帮我记录并给出饮食建议",
  "intent_hint": null,
  "source": "chat",
  "constraints": {},
  "metadata": {}
}
定义：[schemas.py (line 50)](../app/core/schemas.py#L50)
包装入口：[lifecut_service.py (line 195)](../app/services/lifecut_service.py#L195)
几个 ID 的职责：
ID
作用
task_id
任务对象身份
operation_id
防止同一业务操作重复执行
run_id
整个可恢复工作流身份
request_id
一次 HTTP 请求和全链路观测身份
trace_id
单个 Agent、Tool、LLM 调用身份
进入 handle_task() 后生成 actual_run_id，并回填：
task.run_id = actual_run_id

3. 加载用户记忆
通过：
memory = memory_store.load_memory(user_id)
获得完整用户状态：
{
  "daily_logs": [],
  "last_nutrition_advice": {},
  "last_workout_advice": {},
  "_memory_v2": {
    "schema_version": 1,
    "short_term": {
      "recent_interactions": []
    },
    "long_term": {
      "facts": []
    },
    "audit": []
  }
}
默认来自：
runs/memory/u_0001.json
随后：
memory_manager.prepare(memory)
负责：
• 初始化 _memory_v2
• 删除过期短期记忆
• 只保留最近8条短期交互

4. 意图识别
IntentClassifier 接收完整 AgentTask，返回：
{
  "intents": ["checkin", "nutrition"],
  "confidence": 0.92,
  "ambiguous": true,
  "evidence": ["今天", "体重", "早餐", "记录", "饮食建议"],
  "source": "rules",
  "suggested_hint": null,
  "scores": {
    "checkin": 0.95,
    "nutrition": 0.86
  }
}
结果写入：
task.metadata["intent_prediction"] = prediction
因为这是多意图，suggested_hint=null，不会强制覆盖 intent_hint，仍交给 Supervisor 规划。
如果是单一高置信意图，例如“给我饮食建议”，Assist 模式会变成：
task.intent_hint = "nutrition"
实现：[intent_classifier.py](../app/services/intent_classifier.py)

5. 构造共享 AgentContext
数据被包装为：
{
  "user_profile": {"user_id": "u_0001", "goal": "fat_loss"},
  "memory": {"daily_logs": [], "_memory_v2": {}},
  "context_packet": {},
  "current_trace_id": null,
  "request_id": "本次请求UUID",
  "run_id": "本次工作流UUID"
}
同时把当前任务临时放进 Memory：
context.memory["_current_agent_task"] = task.model_dump()
这不是长期记忆，只是为了让 Supervisor 从共享上下文恢复完整 AgentTask。

6. Supervisor 上下文构建
ContextBuilder.build(agent_name="supervisor_agent") 先生成多个候选 ContextItem：
{
  "item_id": "recent_interactions",
  "kind": "short_memory",
  "source": "memory._memory_v2.short_term",
  "content": [],
  "priority": 45,
  "estimated_tokens": 0
}
还可能包含：
• 当前任务 task
• 用户档案 profile
• 安全约束 safety
• 最近进度 progress
• 上一版计划 previous_plan
• 长期事实 long_memory
然后依据 Supervisor Policy、优先级和900 token预算筛选，输出：
{
  "payload": {
    "task": {...},
    "profile": {...},
    "safety_constraints": [...],
    "recent_interactions": [...],
    "long_term_facts": [...]
  },
  "items": [...],
  "audit": {
    "context_id": "...",
    "agent_name": "supervisor_agent",
    "token_budget": 900,
    "estimated_tokens": 360,
    "selected_item_ids": ["task_current", "profile_key"],
    "dropped_items": []
  }
}
payload 写入：
context.context_packet = supervisor_context.payload
实现：[context_builder.py (line 80)](../app/harness/context_builder.py#L80)

7. Supervisor 进入 AgentRunner
AgentRunner 不只是调用 supervisor.run()，还会依次执行：
生成 trace_id
→ 输入 Guardrail
→ Agent 调用预算检查
→ operation_id 幂等检查
→ 超时控制
→ 重试策略
→ 调用 SupervisorAgent.run()
→ 输出 Guardrail
→ 生成 AgentTrace
Root Trace 类似：
{
  "trace_id": "root-trace-id",
  "agent_name": "supervisor_agent",
  "task": "今天体重73.8kg……",
  "parent_trace_id": null,
  "request_id": "同一个request-id",
  "metadata": {
    "agent_task": {...},
    "intent_prediction": {...},
    "context_audit": {...}
  }
}
实现：[runner.py (line 77)](../app/harness/runner.py#L77)

8. Supervisor 生成结构化 Plan
规划优先级是：
明确 intent_hint
→ Supervisor LLM 规划
→ LLM失败或JSON非法时关键词降级
该任务可能生成：
{
  "selected_agents": ["checkin_agent", "nutrition_agent"],
  "steps": [
    {
      "step_id": "step_0_checkin_agent",
      "agent_name": "checkin_agent",
      "input_source": "task.content",
      "depends_on": [],
      "on_failure": "abort"
    },
    {
      "step_id": "step_1_nutrition_agent",
      "agent_name": "nutrition_agent",
      "input_source": "task.content",
      "depends_on": [],
      "on_failure": "continue"
    }
  ],
  "dependencies": {
    "step_0_checkin_agent": [],
    "step_1_nutrition_agent": []
  },
  "max_steps": 2,
  "revision": 1,
  "parent_revision": null,
  "reason": "检测到打卡及饮食分析需求"
}
定义：[schemas.py (line 179)](../app/core/schemas.py#L179)
规划：[supervisor.py (line 35)](../app/agents/supervisor.py#L35)
随后 PlanGuardrail 校验：
• Agent 是否在白名单
• 步骤数量是否超限
• 依赖是否合法
• 是否存在非法计划结构
通过后写入：
context.memory["last_supervisor_plan"] = plan

9. PlanExecutor 创建运行状态
PlanExecutor.execute() 先计算：
task.metadata["user_id"]
task.metadata["task_fingerprint"]
然后通过 run_id 查 SQLite Checkpoint：
没有 checkpoint → 新建执行状态
waiting_approval → 直接返回等待审批
rejected → 返回已拒绝
running/failed → 尝试恢复工作流
内部状态主要包括：
{
  "active_plan": {...},
  "completed_steps": {},
  "failed_attempts": {},
  "skipped_steps": [],
  "messages": [],
  "replan_count": 0,
  "plan_history": [],
  "replan_history": [],
  "total_executed_steps": 0
}
实现：[plan_executor.py (line 77)](../app/harness/plan_executor.py#L77)

10. 计算 Ready Steps 并行执行
当前两个步骤都没有依赖：
checkin_agent    depends_on=[]
nutrition_agent  depends_on=[]
所以它们同时属于 ready_steps。
PlanExecutor 使用 ThreadPoolExecutor 真正并行执行，并为每个步骤复制一份独立上下文：
step_context = AgentContext(
    user_profile=context.user_profile,
    memory=deepcopy(base_memory),
    context_packet=deepcopy(context.context_packet),
    request_id=context.request_id,
    run_id=context.run_id
)
因此并行 Agent 不会直接同时修改同一个字典。
实现：[plan_executor.py (line 771)](../app/harness/plan_executor.py#L771)

11. 每个子 Agent 再构建专属上下文
每个步骤执行前再次调用 ContextBuilder：
build(
    agent_name=step.agent_name,
    task=task,
    full_memory=context.memory,
    completed_results=completed_results
)
输出子 Agent 专属 ContextBundle，然后写入：
step_context.context_packet = bundle.payload
再通过 AgentRunner 调用子 Agent，并建立父子 Trace：
supervisor trace
└── plan revision trace
    ├── checkin_agent trace
    │   └── checkin_parser_tool trace
    └── nutrition_agent trace
        └── LLM trace

12. CheckInAgent 的数据变化
CheckInAgent 调用 ToolRunner：
checkin_parser_tool(
    text=task,
    date=today
)
工具返回 ToolResult：
{
  "tool_name": "checkin_parser_tool",
  "success": true,
  "data": {
    "date": "2026-07-26",
    "weight_kg": 73.8,
    "meals": ["早餐吃了两个包子"],
    "workout": null,
    "mood": null,
    "note": "原始任务文本"
  },
  "error": null
}
随后验证为 DailyLog，写入步骤私有 Memory：
step_context.memory["daily_logs"] = [...]
最终返回：
{
  "agent_name": "checkin_agent",
  "success": true,
  "message": "已记录本次打卡",
  "data": {
    "checkin": {...},
    "daily_log": {...},
    "operation": "created",
    "guardrails": {...}
  },
  "trace_id": "...",
  "request_id": "..."
}
实现：[checkin.py (line 21)](../app/agents/checkin.py#L21)

13. NutritionAgent 的数据变化
NutritionAgent 从 context_packet 读取档案、安全约束、日志摘要和进度，计算 BMI，再调用 LLMRunner：
{
  "system_prompt": "你是专业减脂营养师……",
  "user_prompt": "用户BMI：25.54\n目标：fat_loss\n……",
  "metadata": {
    "called_by": "nutrition_agent",
    "purpose": "nutrition_summary"
  }
}
LLM 返回：
{
  "success": true,
  "text": "建议保持温和热量缺口……",
  "model": "deepseek-v4-flash",
  "error": null
}
组装为 NutritionAdvice，写入：
step_context.memory["last_nutrition_advice"] = advice
再返回子 AgentResult。实现：[nutrition.py (line 21)](../app/agents/nutrition.py#L21)

14. 并行 Memory 合并
两个步骤执行结束后，不直接覆盖主 Memory，而是分别计算补丁：
checkin patch:
  daily_logs → 新增记录

nutrition patch:
  last_nutrition_advice → 新建议
检查补丁冲突后，再按顺序合并到：
context.memory
如果两个并行 Agent 修改同一个不允许并发修改的字段，会触发冲突，而不是静默覆盖。

15. 失败、Replan 与 HITL 分支
如果步骤失败：
continue         → 保留失败，继续其他步骤
abort            → 终止整个计划
skip_dependents  → 跳过依赖该步骤的后续步骤
replan           → 生成 ExecutionSnapshot
ExecutionSnapshot 例如：
{
  "run_id": "...",
  "plan_revision": 1,
  "original_task": "...",
  "completed_steps": {...},
  "failed_steps": {...},
  "pending_step_ids": [...],
  "trigger": {
    "trigger_type": "step_failed",
    "failed_step_id": "step_0_progress_agent",
    "reason": "数据不足",
    "retryable": true
  },
  "total_executed_steps": 1,
  "remaining_step_budget": 7
}
Replanner 生成 Plan V2。当前配置要求审批，所以保存 SQLite checkpoint，返回：
{
  "status": "waiting_approval",
  "run_id": "...",
  "approval_id": "...",
  "pending_plan": {...}
}
用户批准后通过原 run_id 恢复剩余步骤，而不是从头重跑。

16. Supervisor 汇总结果
PlanExecutor 返回：
{
  "step_results": {
    "step_0_checkin_agent": {...},
    "step_1_nutrition_agent": {...}
  },
  "messages": ["已记录本次打卡", "建议保持温和热量缺口……"],
  "success": true,
  "status": "completed",
  "run_id": "...",
  "final_plan": {...},
  "plan_revision": 1,
  "replan_count": 0,
  "failed_attempts": {},
  "replan_history": []
}
Supervisor 再包装成顶层 AgentResult：
{
  "agent_name": "supervisor_agent",
  "success": true,
  "message": "已记录本次打卡\n\n建议保持温和热量缺口……",
  "data": {
    "summary": {
      "plan": {...},
      "results": {...},
      "final_message": "..."
    },
    "execution": {...}
  },
  "error": null,
  "trace_id": "root-trace-id",
  "request_id": "request-id"
}

17. 更新 _memory_v2 并持久化
Supervisor 执行结束后删除临时字段：
context.memory.pop("_current_agent_task", None)
MemoryManager.commit() 写入：
{
  "_memory_v2": {
    "short_term": {
      "recent_interactions": [{
        "task_summary": "今天体重73.8kg……",
        "intents": ["checkin", "nutrition"],
        "selected_agents": ["checkin_agent", "nutrition_agent"],
        "success": true,
        "result_summary": "已记录本次打卡……",
        "expires_at": "7天后"
      }]
    },
    "long_term": {
      "facts": [{
        "category": "goal",
        "value": "fat_loss",
        "source": "user_profile",
        "confidence": 1.0,
        "status": "active"
      }]
    },
    "audit": [...]
  }
}
最后 MemoryStore.save_memory() 原子写入用户 JSON，随后 HTTP 返回，并在响应头加入：
X-Request-ID: 当前request_id

一个需要你明确知道的现状
当前 _memory_v2 的短期和长期记忆已经被 ContextBuilder 选入 context_packet，但现有 Supervisor、Nutrition、Workout、WeeklyReview 的业务代码还没有显式读取：
packet["recent_interactions"]
packet["long_term_facts"]
所以目前真实状态是：
记忆已生成
→ 已持久化
→ 已进入上下文筛选
→ 已进入 context_packet
→ 但 Agent Prompt 尚未真正消费这两个字段
旧记忆如 recent_logs_summary、previous_plan、progress 已经被 Agent 实际使用；新记忆目前完成了基础设施链路，但最后一公里还没接入 Prompt。这个区别很关键，也是接下来最值得做的最小补丁。
