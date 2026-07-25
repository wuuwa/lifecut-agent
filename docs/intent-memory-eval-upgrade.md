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
