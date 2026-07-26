# LifeCut Agent
基于 Python 自研 Agent Harness 构建的、可恢复、可审计的多 Agent 减脂决策系统。

项目核心目标并非单纯生成饮食减脂方案，而是聚焦多 Agent 长流程任务下的各类工程问题落地：结构化任务规划、并行调度执行、失败局部重规划、人工介入审批、上下文治理、分层记忆管理、全链路执行追踪。

## 一、项目开发初衷
传统健康减脂助手普遍采用 **用户输入 → 单次LLM调用 → 文本回复** 的极简交互模式，存在诸多固有缺陷：
- 饮食规划、运动安排、日常打卡、周期复盘各任务模块权责割裂，无统一调度分工
- 长流程链路中任意步骤执行失败，只能整体从头重新运行，资源浪费严重
- 全部历史对话信息直接拼接进提示词，上下文持续膨胀，易触发超限、推理效率下滑
- 节食、高强度运动等高风险健康建议缺乏人工确认机制，无执行回滚与断点恢复能力
- Agent、工具调用、大模型推理完整执行链路无日志留存，故障排查与行为审计无从下手

LifeCut 并未直接复用 LangChain、LlamaIndex 等现成 Agent 框架，自主实现一套轻量级 Agent Harness 运行基座，统一管控任务规划、流程执行、故障恢复、安全校验、可观测性全生命周期能力。

## 二、系统整体架构
```mermaid
flowchart TD
    A["FastAPI / 用户请求入口"] --> B["LifeCutService 核心服务"]
    B --> C["IntentClassifier 意图分类器"]
    B --> D["MemoryManager 记忆管理器"]
    B --> E["ContextBuilder 上下文构建器"]
    E --> F["SupervisorAgent 总控调度Agent"]
    F --> G["Structured Plan 结构化DAG任务计划"]
    G --> H["PlanExecutor 计划执行器"]

    H --> I["NutritionAgent 饮食营养Agent"]
    H --> J["WorkoutAgent 运动训练Agent"]
    H --> K["CheckInAgent 打卡记录Agent"]
    H --> L["ProgressAgent 进度指标Agent"]
    H --> M["WeeklyReviewAgent 周期复盘Agent"]

    H --> N["Replanner 重规划模块"]
    N --> O["Checkpoint / HITL 断点快照+人工审批"]
    O --> H

    I --> P["LLMRunner 大模型调用运行器"]
    K --> Q["ToolRunner 外部工具调用器"]
    L --> Q

    H --> R["Trace / Runtime Budget 链路追踪 & 调用预算管控"]
    D --> S["SQLite Memory 持久化记忆存储"]
```

## 三、五大核心设计
### 1. 自研轻量级 Agent Harness 运行基座
内置 `AgentRunner`、`ToolRunner`、`LLMRunner`、`PlanExecutor` 四大执行组件，统一收敛处理以下能力：
- LLM/工具调用超时限制、调用额度预算管控
- 接口异常重试、幂等执行、各类错误归一化封装
- Agent、工具、大模型每一步调用全流程埋点追踪
- 执行状态补丁合并、并发状态冲突检测
- 无依赖任务节点并行调度能力

总控 Supervisor 将用户原始诉求，转换为**携带步骤依赖关系、失败兜底策略、版本Revision** 的结构化DAG计划，最终交由 PlanExecutor 按照依赖拓扑有序执行。

### 2. 动态重规划与局部流程恢复
流程执行中途步骤报错时：
1. 立刻留存当前全量执行快照 Execution Snapshot
2. Replanner 结合失败节点、上下游依赖、剩余调用预算生成新版计划（Plan V2）
3. 新版计划会经过 DAG合法性、Agent调用白名单、单步预算多层校验
4. 完整保留已成功执行完毕的节点，仅重新执行失败步骤及其受影响下游链路，无需整条工作流重启

### 3. HITL 人工介入审批机制
节食方案大幅调整、高强度运动变更等高风险重规划操作，不会自动下发执行，统一进入持久化审批队列，状态流转：
`waiting_approval（待审批） → running（执行中） → completed（完成） / resume_failed（恢复失败）`

系统支持：审批通过、驳回、断点手动恢复；依托版本号+状态CAS机制抢占执行权限，杜绝多人并发审批、重复恢复带来的重复执行问题。

### 4. 分层上下文与记忆治理
`ContextBuilder` 会依据 Agent 职责边界、信息来源可信度、内容优先级、Token总预算动态筛选上下文内容，配套 ContextAudit 模块记录每段信息保留、压缩、丢弃明细。

记忆系统三层拆分，物理隔离存储：
- **短期记忆**：近期交互对话，设有容量上限+过期TTL，临时会话数据
- **长期记忆**：结构化用户个人基础数据，附带信息来源、置信度、更新时间，永久留存
- **业务状态记忆**：打卡记录、体重进度、历史减脂计划、历次执行结果

现阶段记忆主要用于上下文动态裁剪构建；依托长期记忆对各专业Agent做个性化Prompt深度适配，仍在迭代完善中。

### 5. 多层安全防护与全链路可观测
#### 四层安全护栏（Guardrail）
在用户输入、计划生成、工具调用、结果输出四个阶段层层拦截风控：
极端节食方案、非专业医疗诊断建议、伤病状态下不当训练、工具越权调用、非法任务依赖均会被直接阻断。

#### 统一链路追踪体系
Agent调度、工具调用、LLM推理、计划生成/重规划、人工审批所有行为，复用同一套Trace数据模型；
通过 `request_id`、`run_id`、`parent_trace_id` 串联完整执行树，支持完整流程回放、问题溯源审计。

## 四、各Agent分工明细表
| Agent 名称 | 核心职责 |
| ---- | ---- |
| SupervisorAgent | 用户意图识别路由、结构化任务计划生成、全流程总任务协调调度 |
| NutritionAgent | 每日饮食热量分析、个性化减脂三餐方案制定 |
| WorkoutAgent | 适配体能的居家/健身房运动训练计划编排 |
| CheckInAgent | 自然语言打卡内容解析、饮食/运动打卡数据持久化记录 |
| ProgressAgent | 体重曲线趋势计算、减脂阶段各项指标统计核算 |
| WeeklyReviewAgent | 每周减脂周期复盘总结、下一阶段减脂目标与方案迭代建议 |
