from app.agents.base import BaseAgent
from app.core.schemas import AgentContext, AgentResult, SupervisorSummary, SupervisorPlan


class SupervisorAgent(BaseAgent):
    name = "supervisor_agent"
    description = "负责分析用户请求并调度多个专业智能体"

    def __init__(self, registry, runner):
        self.registry = registry
        self.runner = runner

    def plan(self, task: str) -> SupervisorPlan:
        task_lower = task.lower()
        selected_agents = []
        reason = ""

        has_food_keyword = any(word in task_lower for word in ["饮食", "吃", "热量", "餐", "早餐", "午餐", "晚餐"])
        has_exercise_keyword = any(word in task_lower for word in ["运动", "训练", "跑步", "健身"])
        has_progress_keyword = any(
            word in task_lower
            for word in ["趋势", "进度", "变化", "复盘", "最近效果", "平台期"]
        )
        has_checkin_keyword = any(word in task_lower for word in ["打卡", "今天", "记录", "体重"])
        has_weekly_review_keyword = any(
            word in task_lower
            for word in ["周报", "周复盘", "本周总结", "下周计划"]
        )

        # 先基础路由
        if has_weekly_review_keyword:
            selected_agents = [
                "progress_agent",
                "weekly_review_agent",
            ]
            reason = "用户请求每周复盘，先计算进度，再生成下周调整方案"
        elif has_progress_keyword:
            selected_agents = ["progress_agent"]
            reason = "用户提问包含进度、趋势或复盘相关关键词，仅调用进度分析智能体"
        elif has_food_keyword and not has_exercise_keyword and not has_checkin_keyword:
            selected_agents = ["nutrition_agent"]
            reason = "用户提问包含饮食相关关键词，仅调用饮食分析智能体"
        elif has_exercise_keyword and not has_food_keyword and not has_checkin_keyword:
            selected_agents = ["workout_agent"]
            reason = "用户提问包含运动训练相关关键词，仅调用运动规划智能体"
        elif has_checkin_keyword:
            # 命中打卡，必选打卡agent，同时附带命中的饮食/运动agent
            selected_agents = ["checkin_agent"]
            if has_food_keyword:
                selected_agents.append("nutrition_agent")
            if has_exercise_keyword:
                selected_agents.append("workout_agent")
            reason = "检测到打卡记录类需求，自动调用打卡模块并附带相关饮食/运动分析"
        else:
            selected_agents = ["nutrition_agent", "workout_agent"]
            reason = "未明确单一主题或同时包含饮食+运动内容，自动同时调用两个智能体"

        return SupervisorPlan(selected_agents=selected_agents, reason=reason)

    def run(self, task: str, context: AgentContext) -> AgentResult:



        # 生成调度方案
        plan = self.plan(task)

        # 存入memory供runner写入trace metadata
        try:
            context.memory["last_supervisor_plan"] = plan.model_dump()
        except AttributeError:
            context.memory["last_supervisor_plan"] = plan.dict()

        # 逐个执行选中的智能体，收集结果
        results = {}
        result_messages = []
        for agent_name in plan.selected_agents:
            # 从注册中心取出智能体
            sub_agent = self.registry.get(agent_name)
            # 用runner运行子智能体
            sub_result = self.runner.run(task=task,
                                         agent=sub_agent,
                                         context=context,
                                         parent_trace_id=context.current_trace_id,
                                         metadata={"called_by": self.name,
                                                   "route_reason": plan.reason}
                                         )
            # 转字典存入汇总容器
            results[agent_name] = sub_result.model_dump()

            if sub_result.success:
                result_messages.append(sub_result.message)
            else:
                result_messages.append(
                    f"{agent_name} 执行失败：{sub_result.error}"
                )

        # 拼接汇总结束语
        final_message = "\n\n".join(result_messages)

        # 组装汇总对象
        summary = SupervisorSummary(
            plan=plan,
            results=results,
            final_message=final_message,
        )

        # 封装顶层返回
        return AgentResult(
            agent_name=self.name,
            success=all(
                item.get("success", False)
                for item in results.values()
            ),
            message=final_message,
            data={"summary": summary.model_dump()},
            request_id=context.request_id,
        )