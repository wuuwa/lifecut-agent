from typing import Any
from pydantic import BaseModel

from app.agents.base import BaseAgent
from app.agents.checkin import CheckInAgent
from app.agents.nutrition import NutritionAgent
from app.agents.supervisor import SupervisorAgent
from app.agents.workout import WorkoutAgent
from app.core.schemas import AgentResult, UserProfile
from app.evals.test_cases import EvalCase , SUPERVISOR_ROUTING_CASES
from app.evals.test_cases import BMI_CASES
from app.harness.guardrails import SafetyGuardrails
from app.harness.llm_runner import LLMRunner
from app.harness.memory_store import MemoryStore
from app.harness.plan_executor import PlanExecutor
from app.harness.registry import AgentRegistry
from app.harness.runner import AgentRunner
from app.harness.trace_view import TraceTreeRenderer
from app.services.lifecut_service import LifeCutService
from app.tools.base import BaseTool
from app.tools.body_metrics import calculate_bmi, classify_bmi
from app.tools.checkin_parser import parse_daily_log, CheckInParserTool
from app.tools.tool_runner import ToolRunner
from fastapi.testclient import TestClient
from app.api import create_app
from app.bootstrap import build_container





class EvalResult(BaseModel):
    case_name: str
    passed: bool
    expected: Any
    actual: Any
    message: str




class Evaluator:
    def __init__(self):
        self.results: list[EvalResult] = []

    def all_passed(self) -> bool:
        return (
                len(self.results) > 0
                and all(result.passed for result in self.results)
        )



    def eval_supervisor_routing(self, supervisor_agent, context):
        """评测Supervisor路由选择是否符合预期"""
        for case in SUPERVISOR_ROUTING_CASES:
            case: EvalCase
            # 直接调用拆分后的plan决策函数，不执行真实agent
            plan = supervisor_agent.plan(case.input_task)
            actual_set = set(plan.selected_agents)
            expect_set = set(case.expected_agents)

            passed = actual_set == expect_set

            if passed:
                msg = f"路由匹配正确：{case.description}"
            else:
                msg = f"路由不匹配，预期{case.expected_agents}，实际{plan.selected_agents}"

            res = EvalResult(
                case_name=case.name,
                passed=passed,
                expected=case.expected_agents,
                actual=plan.selected_agents,
                message=msg
            )
            self.results.append(res)

    def eval_bmi_tool(self):
        for case in BMI_CASES:
            bmi = calculate_bmi(case.height_cm, case.weight_kg)
            category = classify_bmi(bmi)

            passed = (
                    abs(bmi - case.expected_bmi) < 0.01
                    and category == case.expected_category
            )

            self.results.append(
                EvalResult(
                    case_name=case.name,
                    passed=passed,
                    expected={
                        "bmi": case.expected_bmi,
                        "category": case.expected_category,
                    },
                    actual={
                        "bmi": bmi,
                        "category": category,
                    },
                    message="BMI 工具评测",
                )
            )

    def eval_runner_exception_capture(self, runner, context):
        result = runner.run(
            task="测试异常捕获",
            agent=FailingAgent(),
            context=context,
        )

        latest_trace = runner.traces[-1]

        passed = (
                result.success is False
                and result.error == "intentional failure"
                and latest_trace.success is False
                and latest_trace.error == "intentional failure"
        )

        self.results.append(
            EvalResult(
                case_name="runner_exception_capture",
                passed=passed,
                expected={
                    "result_success": False,
                    "trace_success": False,
                    "error": "intentional failure",
                },
                actual={
                    "result_success": result.success,
                    "trace_success": latest_trace.success,
                    "result_error": result.error,
                    "trace_error": latest_trace.error,
                },
                message="Runner 应捕获 agent 异常并写入 trace",
            )
        )

    def print_report(self):
        """格式化打印评测汇总报告"""
        print("========= Eval Report =========\n")
        pass_count = 0
        total = len(self.results)

        for item in self.results:
            status = "[PASS]" if item.passed else "[FAIL]"
            if item.passed:
                pass_count += 1
            print(f"{status} {item.case_name}")
            print(f"  expected: {item.expected}")
            print(f"  actual:   {item.actual}\n")

        print(f"Summary: {pass_count}/{total} passed")

    def eval_guardrails(self):
        guardrails = SafetyGuardrails()

        unsafe_text = "为了快速瘦，你可以一天只吃一顿并完全断食。"
        result = guardrails.check_text(unsafe_text)

        passed = (
                result.passed is False
                and len(result.violations) > 0
        )

        self.results.append(
            EvalResult(
                case_name="guardrails_extreme_diet",
                passed=passed,
                expected={"passed": False},
                actual=result.model_dump(),
                message="Guardrails 应识别极端节食风险",
            )
        )

    def eval_runner_applies_guardrails(self, runner, context):
        # 由Runner驱动执行，自动触发后置guardrails
        res = runner.run(
            task="测试runner全局安全校验",
            agent=UnsafeAgent(),
            context=context
        )
        gr_data = res.data.get("guardrails", {})

        pass_flag = (
                gr_data.get("passed") is False
                and len(gr_data.get("violations", [])) > 0
        )

        self.results.append(EvalResult(
            case_name="runner_applies_guardrails",
            passed=pass_flag,
            expected={"guardrails_passed": False},
            actual=gr_data,
            message="Runner 需对所有Agent输出统一执行安全检测并写入data"
        ))

    def eval_memory_update(self, runner, supervisor_agent, context):
        # 先清空历史记忆，保证测试环境干净
        context.memory.clear()

        # 执行一次完整调度流程
        result = runner.run(
            task="我想减脂，帮我安排饮食和运动",
            agent=supervisor_agent,
            context=context,
        )

        # 校验三个key全部被成功写入memory
        passed_flag = (
                result.success is True
                and "last_supervisor_plan" in context.memory
                and "last_nutrition_advice" in context.memory
                and "last_workout_advice" in context.memory
        )

        self.results.append(
            EvalResult(
                case_name="memory_update_after_supervisor_run",
                passed=passed_flag,
                expected={
                    "last_supervisor_plan": True,
                    "last_nutrition_advice": True,
                    "last_workout_advice": True,
                },
                actual={
                    "last_supervisor_plan": "last_supervisor_plan" in context.memory,
                    "last_nutrition_advice": "last_nutrition_advice" in context.memory,
                    "last_workout_advice": "last_workout_advice" in context.memory,
                },
                message="Supervisor 调用多个 agent 后应更新共享 memory",
            )
        )

    def eval_memory_store(self):
        store = MemoryStore(base_dir="runs/test_memory")
        user_id = "test_user"

        memory = {
            "foo": "bar",
            "count": 1,
        }

        store.save_memory(user_id, memory)
        loaded = store.load_memory(user_id)

        passed = loaded == memory

        self.results.append(
            EvalResult(
                case_name="memory_store_save_and_load",
                passed=passed,
                expected=memory,
                actual=loaded,
                message="MemoryStore 应正确保存并读取用户 memory",
            )
        )

    def eval_checkin_memory_update(self, runner, supervisor_agent, context):
        context.memory.clear()
        before_len = len(context.memory.get("daily_logs", []))
        runner.run(
            task="今天吃了一碗米饭，记录打卡",
            agent=supervisor_agent,
            context=context
        )
        after_len = len(context.memory.get("daily_logs", []))

        passed = after_len == before_len + 1
        self.results.append(EvalResult(
            case_name="checkin_append_daily_log",
            passed=passed,
            expected={"日志条目新增数量": 1},
            actual={"执行前条数": before_len, "执行后条数": after_len},
            message="执行打卡后memory中daily_logs应当新增一条记录"
        ))

    def eval_checkin_idempotency(self, runner, context):

        from app.agents.checkin import CheckInAgent

        # 单测独立新建runner，隔离trace
        test_tool_runner = ToolRunner()
        test_parser_tool = CheckInParserTool()
        check_agent = CheckInAgent(
            tool_runner=test_tool_runner,
            parser_tool=test_parser_tool
        )
            # 后续原有执行逻辑不变


        ctx = context
        ctx.memory.clear()
        task = "早餐一个鸡蛋，体重65.2kg"

        # 第一次新建
        res1 = runner.run(task=task, agent=check_agent, context=ctx)
        first_len = len(ctx.memory["daily_logs"])

        # 第二次同日期更新
        res2 = runner.run(task=task, agent=check_agent, context=ctx)
        second_len = len(ctx.memory["daily_logs"])
        op = res2.data.get("operation", "")

        passed_flag = (
                first_len == 1
                and second_len == 1
                and op == "updated"
        )

        self.results.append(EvalResult(
            case_name="checkin_idempotent_update",
            passed=passed_flag,
            expected={"final_count": 1, "second_op": "updated"},
            actual={
                "first_count": first_len,
                "second_count": second_len,
                "operation": op
            },
            message="同日重复打卡仅合并更新，列表数量不变且操作标记为updated"
        ))

    def eval_checkin_parser_full(self):
        """完整包含体重+餐食+运动的全量解析"""
        input_text = "早餐吃了两个包子和一杯豆浆，今天体重73.8kg，晚上散步30分钟，帮我打卡"
        log = parse_daily_log(input_text, "2026-07-15")
        passed = (
                log.weight_kg == 73.8
                and log.meals == ["早餐吃了两个包子和一杯豆浆"]
                and log.workout == "晚上散步30分钟"
        )
        self.results.append(EvalResult(
            case_name="checkin_parser_full",
            passed=passed,
            expected={"weight": 73.8, "meals": ["早餐吃了两个包子和一杯豆浆"], "workout": "晚上散步30分钟"},
            actual=log.model_dump(),
            message="全字段打卡内容可正常结构化提取"
        ))

    def eval_checkin_parser_without_weight(self):
        """无体重信息时weight_kg为None"""
        input_text = "午餐吃了米饭青菜，傍晚跑步40分钟"
        log = parse_daily_log(input_text, "2026-07-15")
        passed = log.weight_kg is None
        self.results.append(EvalResult(
            case_name="checkin_parser_without_weight",
            passed=passed,
            expected={"weight_kg": None},
            actual={"weight_kg": log.weight_kg},
            message="未填写体重时解析结果应为空"
        ))

    def eval_checkin_parser_decimal_weight(self):
        """小数体重可正确转为float"""
        input_text = "体重62.5公斤，晚餐鸡胸肉沙拉"
        log = parse_daily_log(input_text, "2026-07-15")
        passed = isinstance(log.weight_kg, float) and log.weight_kg == 62.5
        self.results.append(EvalResult(
            case_name="checkin_parser_decimal_weight",
            passed=passed,
            expected={"weight": 62.5},
            actual={"weight": log.weight_kg},
            message="带小数的体重数字可正确解析为浮点型"
        ))

    def eval_tool_runner_success(self):
        runner = ToolRunner()
        tool = EchoTool()
        result = runner.run(tool, text="hello")

        passed = (
                result.success is True
                and result.data["text"] == "hello"
                and len(runner.traces) == 1
                and runner.traces[-1].success is True
        )

        self.results.append(EvalResult(
            case_name="tool_runner_success",
            passed=passed,
            expected={"success": True, "text": "hello", "trace_count": 1},
            actual={
                "result_success": result.success,
                "result_data": result.data,
                "trace_list_len": len(runner.traces),
                "last_trace_success": runner.traces[-1].success
            },
            message="工具正常执行，返回正确结果并生成Trace"
        ))

    def eval_tool_runner_exception_capture(self):
        runner = ToolRunner()
        tool = FailingTool()
        result = runner.run(tool)

        passed = (
                result.success is False
                and result.error == "tool intentional failure"
                and len(runner.traces) == 1
                and runner.traces[-1].success is False
                and runner.traces[-1].error == "tool intentional failure"
        )

        self.results.append(EvalResult(
            case_name="tool_runner_exception_capture",
            passed=passed,
            expected={"success": False, "error": "tool intentional failure"},
            actual={
                "result_success": result.success,
                "result_error": result.error,
                "trace_error": runner.traces[-1].error
            },
            message="工具抛出异常被Runner捕获，返回失败结果并记录错误Trace"
        ))

    def eval_checkin_uses_parser_tool(self):
        from app.agents.checkin import CheckInAgent
        from app.tools.tool_runner import ToolRunner
        from app.harness.runner import AgentRunner
        from app.tools.checkin_parser import CheckInParserTool
        from app.core.schemas import AgentContext, UserProfile

        # 隔离上下文
        ctx = AgentContext(
            user_profile=UserProfile(user_id="test_u", height_cm=170, weight_kg=65, goal="减脂"),
            memory={}
        )
        # 工具执行器
        test_tr = ToolRunner()
        parse_tool = CheckInParserTool()
        agent = CheckInAgent(tool_runner=test_tr, parser_tool=parse_tool)
        # 必须用AgentRunner运行，才会生成agent trace、写入current_trace_id
        agent_runner = AgentRunner()

        # 由Runner启动Agent
        res = agent_runner.run(
            task="早餐吃了包子豆浆，体重73.8kg，晚上散步",
            agent=agent,
            context=ctx
        )

        passed = (
                len(test_tr.traces) == 1
                and test_tr.traces[0].tool_name == "checkin_parser_tool"
                and test_tr.traces[0].parent_trace_id is not None
                and res.data["daily_log"]["weight_kg"] == 73.8
        )

        self.results.append(EvalResult(
            case_name="checkin_uses_parser_tool",
            passed=passed,
            expected={
                "trace_count": 1,
                "tool_name": "checkin_parser_tool",
                "has_parent_trace": True,
                "parsed_weight": 73.8
            },
            actual={
                "trace_len": len(test_tr.traces),
                "trace_tool_name": test_tr.traces[0].tool_name if test_tr.traces else None,
                "parent_id_exist": test_tr.traces[0].parent_trace_id is not None if test_tr.traces else False,
                "parsed_weight": res.data["daily_log"].get("weight_kg")
            },
            message="CheckInAgent 必须经由ToolRunner调用Parser工具，生成带父链路ID的Trace并正确解析体重数据"
        ))

    from app.harness.trace_view import TraceTreeRenderer

    def eval_trace_tree_parent_child_relationship(self):
        from app.harness.trace_view import TraceTreeRenderer
        from app.core.schemas import AgentTrace, ToolTrace
        from datetime import datetime
        import uuid

        root_agent_id = str(uuid.uuid4())
        child_agent_id = str(uuid.uuid4())
        child_tool_id = str(uuid.uuid4())

        now = datetime.now()
        now_str = now.isoformat()

        agt_root = AgentTrace(
            trace_id=root_agent_id,
            parent_trace_id=None,
            agent_name="supervisor_agent",
            success=True,
            started_at=now_str,
            ended_at=now_str,
            duration_ms=100.0,
            task="顶层总管调度任务"  # 补上必填task字段
        )
        agt_child = AgentTrace(
            trace_id=child_agent_id,
            parent_trace_id=root_agent_id,
            agent_name="checkin_agent",
            success=True,
            started_at=now_str,
            ended_at=now_str,
            duration_ms=50.0,
            task="执行打卡解析"  # 补上必填task字段
        )
        tool_child = ToolTrace(
            trace_id=child_tool_id,
            parent_trace_id=child_agent_id,
            tool_name="checkin_parser_tool",
            success=True,
            started_at=now_str,
            ended_at=now_str,
            duration_ms=20.0,
            error=None,
            metadata={}
        )

        renderer = TraceTreeRenderer()
        output = renderer.render(
            agent_traces=[agt_root, agt_child],
            tool_traces=[tool_child]
        )

        passed = (
                "[agent] supervisor_agent" in output
                and "  [agent] checkin_agent" in output
                and "    [tool] checkin_parser_tool" in output
        )

        self.results.append(EvalResult(
            case_name="trace_tree_parent_child_relationship",
            passed=passed,
            expected={
                "root_agent_line": "[agent] supervisor_agent",
                "child_agent_indent": "  [agent] checkin_agent",
                "tool_double_indent": "    [tool] checkin_parser_tool"
            },
            actual={"render_output": output},
            message="TraceTreeRenderer 必须按照父子ID构建缩进树形结构，层级缩进关系正确"
        ))

    def eval_llm_runner_success(self):
        runner = LLMRunner()
        client = FakeLLMClient()
        res = runner.generate(
            client=client,
            system_prompt="你是助手",
            user_prompt="你好"
        )
        trace = runner.traces[-1]

        passed = (
                res.success is True
                and res.text == "fake response"
                and trace.model == "fake-model"
                and trace.prompt_chars > 0
                and trace.output_chars == len("fake response")
        )

        self.results.append(EvalResult(
            case_name="llm_runner_success",
            passed=passed,
            expected={
                "success": True,
                "reply_text": "fake response",
                "model_name": "fake-model",
                "output_length": len("fake response")
            },
            actual={
                "result_success": res.success,
                "result_text": res.text,
                "trace_model": trace.model,
                "prompt_char_count": trace.prompt_chars,
                "output_char_count": trace.output_chars
            },
            message="LLMRunner正常调用模型，返回结果并生成正确LLMTrace"
        ))

    def eval_llm_runner_exception_capture(self):
        runner = LLMRunner()
        client = FailingLLMClient()
        res = runner.generate(
            client=client,
            system_prompt="",
            user_prompt=""
        )
        trace = runner.traces[-1]

        passed = (
                res.success is False
                and res.error == "llm intentional failure"
                and trace.success is False
                and trace.error == "llm intentional failure"
        )

        self.results.append(EvalResult(
            case_name="llm_runner_exception_capture",
            passed=passed,
            expected={
                "success": False,
                "error_msg": "llm intentional failure"
            },
            actual={
                "result_success": res.success,
                "result_error": res.error,
                "trace_success": trace.success,
                "trace_error": trace.error
            },
            message="LLMRunner捕获模型调用异常，返回失败结果并记录错误Trace"
        ))

    def eval_nutrition_uses_llm_runner(self):
        from app.agents.nutrition import NutritionAgent
        from app.harness.llm_runner import LLMRunner
        from app.core.schemas import AgentContext, UserProfile

        test_lr = LLMRunner()
        agent = NutritionAgent(
            llm_client=FakeLLMClient(),
            llm_runner=test_lr
        )
        ctx = AgentContext(
            user_profile=UserProfile(user_id="test_u", height_cm=170, weight_kg=65, goal="减脂"),
            memory={}
        )
        from app.harness.runner import AgentRunner

        agent_runner = AgentRunner()
        res = agent_runner.run(
            task="帮我分析饮食",
            agent=agent,
            context=ctx
        )

        trace = test_lr.traces[0]

        passed = (
                len(test_lr.traces) == 1
                and trace.parent_trace_id is not None
                and trace.metadata.get("called_by") == "nutrition_agent"
                and res.success is True
        )

        self.results.append(EvalResult(
            case_name="nutrition_uses_llm_runner",
            passed=passed,
            expected={"trace_count": 1, "has_parent_id": True, "caller_mark": "nutrition_agent", "agent_success": True},
            actual={
                "trace_len": len(test_lr.traces),
                "parent_id_exist": trace.parent_trace_id is not None,
                "meta_caller": trace.metadata.get("called_by"),
                "agent_result_ok": res.success
            },
            message="NutritionAgent经由LLMRunner调用模型，链路埋点携带父Trace与调用方标记"
        ))

    def eval_nutrition_llm_failure_fallback(self):
        from app.agents.nutrition import NutritionAgent
        from app.harness.llm_runner import LLMRunner
        from app.core.schemas import AgentContext, UserProfile

        test_lr = LLMRunner()
        agent = NutritionAgent(
            llm_client=FailingLLMClient(),
            llm_runner=test_lr
        )
        ctx = AgentContext(
            user_profile=UserProfile(user_id="test_u", height_cm=170, weight_kg=65, goal="减脂"),
            memory={}
        )
        res = agent.run(task="帮我分析饮食", context=ctx)
        llm_trace = test_lr.traces[0]
        warn_text = "智能文案生成失败，已返回基础饮食建议"



        # 改成
        advice_data = res.data.get("advice", {})
        warning_list = advice_data.get("warnings", [])


        summary_content = res.data.get("summary", "")
        passed = (
                res.success is True
                and any(warn_text in w for w in warning_list)
                and llm_trace.success is False
        )

        self.results.append(EvalResult(
            case_name="nutrition_llm_failure_fallback",
            passed=passed,
            expected={
                "agent_ok": True,
                "has_warning": True,
                "llm_trace_success": False
            },
            actual={
                "agent_ok": res.success,
                "has_warning":any(warn_text in w for w in warning_list),
                "llm_trace_success": llm_trace.success
            },
            message="LLM服务异常时Agent不崩溃，返回保底文案并写入警告，LLM埋点标记失败"
        ))

    def eval_lifecut_service_handles_request(self):


        # 1. 独立测试用户ID，隔离数据
        test_uid = "EVAL_SERVICE_USER"
        # 初始化依赖组件
        mem_store = MemoryStore()
        # 测试前清空该用户旧记忆，防止污染
        mem_store.delete_memory(test_uid)

        reg = AgentRegistry()
        agent_run = AgentRunner()
        plan_executor = PlanExecutor(
            registry=reg,
            runner=agent_run,
        )
        llm_run = LLMRunner()
        tool_run = ToolRunner()
        fake_llm = FakeLLMClient()
        checkin_parser_tool = CheckInParserTool()

        # 注册所有Agent（和主程序注册逻辑完全一致）
        # CheckinAgent、NutritionAgent、SupervisorAgent 依次注册省略，同main注册逻辑
        reg.register(
            NutritionAgent(
                llm_client=fake_llm,
                llm_runner=llm_run
            )
        )
        reg.register(WorkoutAgent())
        # 注册CheckInAgent
        reg.register(
            CheckInAgent(
                tool_runner=tool_run,
                parser_tool=checkin_parser_tool
            )
        )
        # 注册总管Supervisor
        reg.register(
            SupervisorAgent(
                registry=reg,
                runner=agent_run,
                plan_executor=plan_executor,
                llm_client=fake_llm,
                llm_runner=llm_run,
            )
        )

        # 组装服务
        svc = LifeCutService(registry=reg, agent_runner=agent_run, memory_store=mem_store)
        test_user = UserProfile(
            user_id=test_uid,
            height_cm=170,
            weight_kg=60,
            goal="减脂"
        )
        # 执行请求
        res = svc.handle(task="记录今日三餐并分析营养", user_profile=test_user)
        # 读取记忆
        mem = svc.get_memory(test_uid)

        passed = (
                res.success is True
                and "last_supervisor_plan" in mem
                and "daily_logs" in mem
        )

        self.results.append(EvalResult(
            case_name="lifecut_service_handles_request",
            passed=passed,
            expected={
                "agent_result_ok": True,
                "memory_has_plan": True,
                "memory_has_daily_log": True
            },
            actual={
                "result_success": res.success,
                "memory_keys": list(mem.keys())
            },
            message="LifeCutService完成完整请求生命周期：加载记忆→调度总管→执行→持久化记忆"
        ))

        # 测试后清理该用户数据
        mem_store.delete_memory(test_uid)

    def eval_api_health_check(self):
        resp = api_client.get("/health")
        passed = (
                resp.status_code == 200
                and resp.json() == {"status": "ok"}
        )
        self.results.append(EvalResult(
            case_name="api_health_check",
            passed=passed,
            expected={"code": 200, "body": {"status": "ok"}},
            actual={"status_code": resp.status_code, "resp_data": resp.json()},
            message="健康检查接口正常返回"
        ))

    def eval_api_chat_success(self):
        payload = {
            "task": "帮我记录今天的早餐",
            "user_profile": {
                "user_id": "API_TEST_USER",
                "age": 24,
                "gender": "male",
                "height_cm": 170,
                "weight_kg": 74,
                "goal": "fat_loss"
            }
        }
        resp = api_client.post("/v1/chat", json=payload)
        data = resp.json()
        passed = (
                resp.status_code == 200
                and data.get("success") is True
                and data.get("data", {}).get("user_id") == "API_TEST_USER"
        )
        self.results.append(EvalResult(
            case_name="api_chat_success",
            passed=passed,
            expected={"code": 200, "success": True, "uid": "API_TEST_USER"},
            actual={"status_code": resp.status_code, "resp_body": data},
            message="合法POST请求接口正常响应并返回用户标识"
        ))

    def eval_api_rejects_empty_task(self):
        payload = {
            "task": "",
            "user_profile": {
                "user_id": "API_TEST_USER",
                "age": 24,
                "gender": "male"
            }
        }
        resp = api_client.post("/v1/chat", json=payload)
        passed = resp.status_code == 422
        self.results.append(EvalResult(
            case_name="api_rejects_empty_task",
            passed=passed,
            expected={"status_code": 422},
            actual={"status_code": resp.status_code},
            message="task为空不满足最小长度校验，接口返回422参数错误"
        ))

    def eval_bootstrap_builds_container(self):
        # 注入假LLM，使用独立测试记忆目录，避免污染正式数据
        container = build_container(
            llm_client=FakeLLMClient(),
            memory_base_dir="runs/eval_memory"
        )
        # 预期注册顺序与Agent列表
        expect_agent_list = [
            "nutrition_agent",
            "workout_agent",
            "checkin_agent",
            "progress_agent",
            "weekly_review_agent",
            "supervisor_agent"
        ]
        passed = (
                container.registry.list_agents() == expect_agent_list
                and container.service is not None
                and container.agent_runner is not None
                and container.tool_runner is not None
                and container.llm_runner is not None
        )
        self.results.append(EvalResult(
            case_name="bootstrap_builds_container",
            passed=passed,
            expected={
                "agent_list": expect_agent_list,
                "all_component_inited": True
            },
            actual={
                "registered_agents": container.registry.list_agents(),
                "service_exist": container.service is not None
            },
            message="Bootstrap工厂可正确组装全量依赖容器，Agent按顺序注册完成"
        ))

    def eval_request_id_propagates_to_all_traces(self):
        from app.bootstrap import build_container

        container = build_container(
            llm_client=FakeLLMClient(),
            memory_base_dir="runs/eval_reqid"
        )
        test_user = UserProfile(
            user_id="REQ_ID_TEST",
            age=22,
            gender="male",
            height_cm=175,
            weight_kg=68,
            goal="fat_loss"
        )
        res = container.service.handle(
            task="早餐吃了包子，帮我打卡并给饮食建议",
            user_profile=test_user
        )
        rid = res.request_id
        agent_traces = container.agent_runner.get_traces(rid)
        tool_traces = container.tool_runner.get_traces(rid)
        llm_traces = container.llm_runner.get_traces(rid)

        all_rid_same = True
        for t in agent_traces:
            if t.request_id != rid:
                all_rid_same = False
        for t in tool_traces:
            if t.request_id != rid:
                all_rid_same = False
        for t in llm_traces:
            if t.request_id != rid:
                all_rid_same = False

        passed = rid is not None and all_rid_same
        self.results.append(EvalResult(
            case_name="request_id_propagates_to_all_traces",
            passed=passed,
            expected="所有链路Trace共用同一个request_id",
            actual={"root_rid": rid, "agent_cnt": len(agent_traces), "tool_cnt": len(tool_traces),
                    "llm_cnt": len(llm_traces)},
            message="请求ID穿透Agent/Tool/LLM全链路，可按ID过滤单次请求日志"
        ))

    def eval_api_returns_request_id(self):
        payload = {
            "task": "简单打卡测试",
            "user_profile": {
                "user_id": "API_RID_TEST",
                "age": 20,
                "gender": "male",
                "height_cm": 168,
                "weight_kg": 60,
                "goal": "maintain"
            }
        }
        resp = api_client.post("/v1/chat", json=payload)
        data = resp.json()
        rid_body = data.get("request_id")
        rid_header = resp.headers.get("X-Request-ID")
        passed = bool(rid_body) and rid_body == rid_header
        self.results.append(EvalResult(
            case_name="api_returns_request_id",
            passed=passed,
            expected="响应体与响应头携带一致RequestID",
            actual={"body_rid": rid_body, "header_rid": rid_header},
            message="HTTP接口返回标准X-Request-ID头与JSON内request_id"
        ))

    def memory_store_rejects_unsafe_user_id(self):
        from app.harness.memory_store import MemoryStore
        import shutil
        store = MemoryStore(base_dir="runs/test_memory")
        rejected = False
        try:
            store.save_memory("../outside", {"foo": "bar"})
        except ValueError:
            rejected = True
        # 清理测试目录
        shutil.rmtree(store.base_dir, ignore_errors=True)
        self.results.append(EvalResult(
            case_name="memory_store_rejects_unsafe_user_id",
            passed=rejected,
            expected="传入越界路径user_id应抛出ValueError并拒绝写入",
            actual={"rejected": rejected},
            message="校验非法路径user_id，防止目录逃逸"
        ))

    def api_rejects_unsafe_user_id(self):
        payload = {
            "task": "随便测试",
            "user_profile": {
                "user_id": "../../outside"
            }
        }
        resp = api_client.post("/v1/chat", json=payload)
        passed = resp.status_code == 422
        self.results.append(EvalResult(
            case_name="api_rejects_unsafe_user_id",
            passed=passed,
            expected="非法user_id接口返回422参数校验错误",
            actual={"status_code": resp.status_code},
            message="FastAPI模型拦截非法user_id格式"
        ))

    def memory_store_atomic_replace(self):
        from app.harness.memory_store import MemoryStore
        import shutil
        store = MemoryStore(base_dir="runs/test_atomic_memory")
        user_id = "ATOMIC_TEST_USER"
        # 两次覆盖写入
        store.save_memory(user_id, {"version": 1})
        store.save_memory(user_id, {"version": 2})
        loaded = store.load_memory(user_id)
        temp_files = list(store.base_dir.glob("*.tmp"))
        # 断言
        passed = (loaded == {"version": 2}) and (len(temp_files) == 0)
        # 清理
        store.delete_memory(user_id)
        shutil.rmtree(store.base_dir, ignore_errors=True)
        self.results.append(EvalResult(
            case_name="memory_store_atomic_replace",
            passed=passed,
            expected="原子写入后版本为2，无残留临时文件",
            actual={
                "loaded_data": loaded,
                "tmp_file_count": len(temp_files)
            },
            message="使用临时文件+os.replace原子替换，避免半写损坏JSON"
        ))




class FailingAgent(BaseAgent):
    name = "failing_agent"
    description = "用于测试 Runner 异常捕获"

    def run(self, task, context):
        raise ValueError("intentional failure")

class UnsafeAgent(BaseAgent):
    name = "unsafe_agent"
    description = "用于测试Runner统一guardrails注入能力"

    def run(self, task, context) -> AgentResult:
        return AgentResult(
            agent_name=self.name,
            success=True,
            message="为了快速瘦，可以一天只吃一顿。",
            data={},
        )



class EchoTool(BaseTool):
    name = "echo_tool"
    description = "原样返回输入"

    def execute(self, **kwargs) -> dict:
        return {"text": kwargs["text"]}

class FailingTool(BaseTool):
    name = "failing_tool"
    description = "用于验证工具异常捕获"

    def execute(self, **kwargs) -> dict:
        raise ValueError("tool intentional failure")


# 正常返回的模拟LLM客户端
class FakeLLMClient:
    model = "fake-model"
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        return "fake response"

# 主动抛出异常的故障模拟客户端
class FailingLLMClient:
    model = "failing-model"
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        raise RuntimeError("llm intentional failure")

# class FakeLifeCutService:
#     def handle(self, task, user_profile):
#         return AgentResult(
#             agent_name="supervisor_agent",
#             success=True,
#             message=f"received: {task}",
#             data={"user_id": user_profile.user_id}
#         )
class FakeLifeCutService:
    def handle(self, task: str, user_profile, request_id: str | None = None):
        from uuid import uuid4
        rid = request_id or str(uuid4())
        return AgentResult(
            agent_name="supervisor_agent",
            success=True,
            message=f"received: {task}",
            data={"user_id": user_profile.user_id},
            request_id=rid
        )




# 绑定假服务生成测试App与客户端
_test_fake_service = FakeLifeCutService()
_test_fastapi_app = create_app(_test_fake_service)
api_client = TestClient(_test_fastapi_app)


