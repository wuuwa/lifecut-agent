from app.bootstrap import build_container
from app.core.schemas import UserProfile
from app.harness.trace_view import TraceTreeRenderer
from app.harness.trace_store import TraceStore

if __name__ == "__main__":
    # 一行完成全部组件装配
    container = build_container()

    # 构造用户信息
    user = UserProfile(
        user_id="u_0001",
        age=24,
        gender="male",
        height_cm=170.0,
        weight_kg=74.0,
        goal="fat_loss",
        dietary_preferences=["爱吃牛肉", "不爱甜食"],
        allergies=[],
        activity_level="beginner",
        available_equipment=["none"],
        weekly_workout_days=3,
        injuries=[]
    )
    task_text = "早餐吃了两个包子和一杯豆浆，今天体重73.8kg，晚上散步30分钟，帮我打卡"

    # 直接调用容器内Service执行任务
    res = container.service.handle(task=task_text, user_profile=user)
    print(res)

    # 从容器读取各类追踪日志，不再单独持有Runner变量
    print("\n=== Agent 追踪记录 ===")
    for item in container.agent_runner.traces:
        print(item.model_dump())

    print("\n=== Tool 追踪记录 ===")
    for trace in container.tool_runner.traces:
        print(trace.model_dump())

    # 树形链路打印
    renderer = TraceTreeRenderer()
    print("\n======== Unified Trace Tree ========")
    tree_text = renderer.render(
        agent_traces=container.agent_runner.traces,
        tool_traces=container.tool_runner.traces,
        llm_traces=container.llm_runner.traces
    )
    print(tree_text)

    # 持久化Trace
    trace_store = TraceStore()
    trace_store.pretty_print(container.agent_runner.traces)
    trace_store.save_many(container.agent_runner.traces)

    print("可用智能体：", container.registry.list_agents())

    # 读取最新记忆
    current_mem = container.service.get_memory(user.user_id)
    print("\n====== Context Memory ======")
    for k, v in current_mem.items():
        print(f"{k} => {v}")
    print("历史打卡数量:", len(current_mem.get("daily_logs", [])))



