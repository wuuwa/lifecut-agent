from app.agents.checkin import CheckInAgent
from app.core.schemas import UserProfile, AgentContext
from app.harness.llm_runner import LLMRunner
from app.harness.plan_executor import PlanExecutor
from app.harness.registry import AgentRegistry
from app.harness.runner import AgentRunner
from app.core.runtime import ErrorModel, EventEmitter, ExecutionPolicy, RuntimeBudget, TraceSink, OperationTracker
from app.agents.nutrition import NutritionAgent
from app.agents.workout import WorkoutAgent
from app.agents.supervisor import SupervisorAgent
from app.evals.evaluator import Evaluator
from app.tools.checkin_parser import CheckInParserTool
from app.tools.tool_runner import ToolRunner
from app.tools.tool_policy import ToolPolicy
from app.agents.progress import ProgressAgent
from app.tools.progress_metrics import ProgressMetricsTool
from app.agents.weekly_review import WeeklyReviewAgent




def main():
    policy = ExecutionPolicy()
    trace_sink = TraceSink()
    error_model = ErrorModel()
    event_emitter = EventEmitter()
    budget = RuntimeBudget()
    operation_tracker = OperationTracker()

    # 全局工具执行调度器
    tool_policy = ToolPolicy()
    tool_runner = ToolRunner(
        policy=policy,
        trace_sink=trace_sink,
        error_model=error_model,
        event_emitter=event_emitter,
        budget=budget,
        tool_policy=tool_policy,
        operation_tracker=operation_tracker,
    )
    # 实例化打卡解析工具
    checkin_parser_tool = CheckInParserTool()
    progress_metrics_tool = ProgressMetricsTool()
    tool_policy.register(checkin_parser_tool)
    tool_policy.register(progress_metrics_tool)

    # 1. 创建注册中心
    registry = AgentRegistry()

    # 2. 创建运行调度器
    runner = AgentRunner(
        policy=policy,
        trace_sink=trace_sink,
        error_model=error_model,
        event_emitter=event_emitter,
        budget=budget,
        operation_tracker=operation_tracker,
    )
    plan_executor = PlanExecutor(
        registry=registry,
        runner=runner,
        policy=policy,
        event_emitter=event_emitter,
    )

    # 3. 实例化并注册饮食智能体
    # 先创建执行器与模拟客户端
    from app.harness.llm_runner import LLMRunner
    from app.evals.evaluator import FakeLLMClient

    llm_runner = LLMRunner(
        policy=policy,
        trace_sink=trace_sink,
        error_model=error_model,
        event_emitter=event_emitter,
        budget=budget,
        operation_tracker=operation_tracker,
    )
    fake_llm = FakeLLMClient()

    # 注册时完整传参
    registry.register(
        NutritionAgent(
            llm_client=fake_llm,
            llm_runner=llm_runner
        )
    )

    # 4. 实例化并注册运动智能体
    workout_agent = WorkoutAgent()
    registry.register(workout_agent)
    registry.register(
        CheckInAgent(
            tool_runner=tool_runner,
            parser_tool=checkin_parser_tool
        )
    )
    registry.register(
        ProgressAgent(
            tool_runner=tool_runner,
            metrics_tool=progress_metrics_tool,
        )
    )
    registry.register(
        WeeklyReviewAgent(
            llm_client=fake_llm,
            llm_runner=llm_runner,
        )
    )

    # 5. 实例化总管调度智能体，注入注册表与运行器，再注册
    supervisor_agent = SupervisorAgent(
        registry=registry,
        runner=runner,
        plan_executor=plan_executor,
        llm_client=fake_llm,
        llm_runner=llm_runner,
    )
    registry.register(supervisor_agent)

    # 6. 创建用户画像
    user_profile = UserProfile(user_id="eval_user_001")

    # 7. 创建上下文
    ctx = AgentContext(user_profile=user_profile)

    # 8. 初始化评测器
    evaluator = Evaluator()

    # 9. 执行路由评测


    evaluator.eval_bmi_tool()

    evaluator.eval_supervisor_routing(
        supervisor_agent=registry.get("supervisor_agent"),
        context=ctx
    )

    evaluator.eval_runner_exception_capture(
        runner=runner,
        context=ctx
    )

    evaluator.eval_guardrails()

    evaluator.eval_runner_applies_guardrails(runner=runner, context=ctx)

    evaluator.eval_memory_update(
        runner=runner,
        supervisor_agent=registry.get("supervisor_agent"),
        context=ctx,
    )

    evaluator.eval_memory_store()

    evaluator.eval_checkin_memory_update(runner=runner, supervisor_agent=supervisor_agent ,context=ctx)

    evaluator.eval_checkin_idempotency(runner=runner, context=ctx)

    evaluator.eval_checkin_parser_full()
    evaluator.eval_checkin_parser_without_weight()
    evaluator.eval_checkin_parser_decimal_weight()

    evaluator.eval_tool_runner_success()
    evaluator.eval_tool_runner_exception_capture()

    evaluator.eval_checkin_uses_parser_tool()

    evaluator.eval_trace_tree_parent_child_relationship()

    evaluator.eval_llm_runner_success()
    evaluator.eval_llm_runner_exception_capture()

    evaluator.eval_nutrition_uses_llm_runner()
    evaluator.eval_nutrition_llm_failure_fallback()

    evaluator.eval_lifecut_service_handles_request()

    evaluator.eval_api_health_check()
    evaluator.eval_api_chat_success()
    evaluator.eval_api_rejects_empty_task()
    evaluator.eval_bootstrap_builds_container()

    evaluator.eval_request_id_propagates_to_all_traces()
    evaluator.eval_api_returns_request_id()

    evaluator.memory_store_rejects_unsafe_user_id()
    evaluator.api_rejects_unsafe_user_id()
    evaluator.memory_store_atomic_replace()


    # 10. 打印评测汇总报告
    evaluator.print_report()

    if not evaluator.all_passed():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
