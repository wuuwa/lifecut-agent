from dataclasses import dataclass

from app.services.lifecut_service import LifeCutService
from app.harness.registry import AgentRegistry
from app.harness.runner import AgentRunner
from app.harness.plan_executor import PlanExecutor
from app.harness.replanner import Replanner
from app.tools.tool_runner import ToolRunner
from app.tools.tool_policy import ToolPolicy
from app.harness.llm_runner import LLMRunner
from app.core.runtime import ErrorModel, EventEmitter, ExecutionPolicy, RuntimeBudget, TraceSink, OperationTracker
from app.core.llm import LLMClient
from app.harness.memory_store import MemoryStore
from app.harness.context_builder import ContextBuilder
from app.harness.sqlite_checkpoint_store import SQLiteCheckpointStore
from app.harness.guardrails import PlanGuardrail
from app.harness.memory_manager import MemoryManager
from app.services.intent_classifier import IntentClassifier

from app.agents.nutrition import NutritionAgent
from app.agents.workout import WorkoutAgent
from app.agents.checkin import CheckInAgent
from app.tools.checkin_parser import CheckInParserTool
from app.agents.supervisor import SupervisorAgent
from app.agents.progress import ProgressAgent
from app.tools.progress_metrics import ProgressMetricsTool
from app.agents.weekly_review import WeeklyReviewAgent


@dataclass
class AppContainer:
    """全局组件容器，统一持有所有运行实例，解耦依赖"""
    service: LifeCutService
    registry: AgentRegistry
    agent_runner: AgentRunner
    tool_runner: ToolRunner
    llm_runner: LLMRunner
    policy: ExecutionPolicy
    trace_sink: TraceSink
    event_emitter: EventEmitter
    checkpoint_store: SQLiteCheckpointStore
    intent_classifier: IntentClassifier
    memory_manager: MemoryManager | None


def build_container(
    llm_client=None,
    memory_base_dir: str = "runs/memory",
    memory_store=None,
    intent_mode: str = "assist",
    memory_v2_enabled: bool = True,
) -> AppContainer:

    # 1. 初始化共享Runtime组件
    policy = ExecutionPolicy()
    trace_sink = TraceSink()
    error_model = ErrorModel()
    event_emitter = EventEmitter()
    budget = RuntimeBudget()
    operation_tracker = OperationTracker()
    checkpoint_store = SQLiteCheckpointStore()
    context_builder = ContextBuilder()
    intent_classifier = IntentClassifier()
    memory_manager = (
        MemoryManager()
        if memory_v2_enabled
        else None
    )

    # 2. 初始化LLM客户端，支持外部注入FakeLLM用于测试
    actual_llm_client = llm_client or LLMClient()
    llm_runner = LLMRunner(
        policy=policy,
        trace_sink=trace_sink,
        error_model=error_model,
        event_emitter=event_emitter,
        budget=budget,
        operation_tracker=operation_tracker,
    )

    # 3. 工具执行器 + 打卡解析工具
    checkin_parser_tool = CheckInParserTool()
    progress_metrics_tool = ProgressMetricsTool()
    tool_policy = ToolPolicy()
    tool_policy.register(checkin_parser_tool)
    tool_policy.register(progress_metrics_tool)
    tool_runner = ToolRunner(
        policy=policy,
        trace_sink=trace_sink,
        error_model=error_model,
        event_emitter=event_emitter,
        budget=budget,
        tool_policy=tool_policy,
        operation_tracker=operation_tracker,
    )

    # 4. Agent运行调度器 + 记忆存储
    agent_runner = AgentRunner(
        policy=policy,
        trace_sink=trace_sink,
        error_model=error_model,
        event_emitter=event_emitter,
        budget=budget,
        operation_tracker=operation_tracker,
    )
    actual_memory_store = (
        memory_store
        if memory_store is not None
        else MemoryStore(base_dir=memory_base_dir)
    )

    # 5. Agent注册表与计划执行器
    registry = AgentRegistry()
    replanner = Replanner(
        llm_client=actual_llm_client,
        llm_runner=llm_runner,
        context_builder=context_builder,
        plan_guardrail=PlanGuardrail(),
        registry=registry,
        event_emitter=event_emitter,
    )
    plan_executor = PlanExecutor(
        registry=registry,
        runner=agent_runner,
        policy=policy,
        checkpoint_store=checkpoint_store,
        event_emitter=event_emitter,
        context_builder=context_builder,
        replanner=replanner,
        require_replan_approval=True,
    )

    # 6. 实例化业务子Agent
    nutrition_agent = NutritionAgent(
        llm_client=actual_llm_client,
        llm_runner=llm_runner
    )
    workout_agent = WorkoutAgent()
    checkin_agent = CheckInAgent(
        tool_runner=tool_runner,
        parser_tool=checkin_parser_tool
    )
    progress_agent = ProgressAgent(
        tool_runner=tool_runner,
        metrics_tool=progress_metrics_tool,
    )
    weekly_review_agent = WeeklyReviewAgent(
        llm_client=actual_llm_client,
        llm_runner=llm_runner,
    )

    # 先注册子Agent，再创建Supervisor总管
    registry.register(nutrition_agent)
    registry.register(workout_agent)
    registry.register(checkin_agent)
    registry.register(progress_agent)
    registry.register(weekly_review_agent)

    # 7. 创建并注册顶层调度总管Agent
    supervisor_agent = SupervisorAgent(
        registry=registry,
        runner=agent_runner,
        plan_executor=plan_executor,
        llm_client=actual_llm_client,
        llm_runner=llm_runner,
    )
    registry.register(supervisor_agent)

    # 8. 组装顶层业务Service
    life_cut_service = LifeCutService(
        registry=registry,
        agent_runner=agent_runner,
        memory_store=actual_memory_store,
        context_builder=context_builder,
        plan_executor=plan_executor,
        intent_classifier=intent_classifier,
        intent_mode=intent_mode,
        memory_manager=memory_manager,
    )

    # 打包所有组件进入容器返回
    return AppContainer(
        service=life_cut_service,
        registry=registry,
        agent_runner=agent_runner,
        tool_runner=tool_runner,
        llm_runner=llm_runner,
        policy=policy,
        trace_sink=trace_sink,
        event_emitter=event_emitter,
        checkpoint_store=checkpoint_store,
        intent_classifier=intent_classifier,
        memory_manager=memory_manager,
    )
