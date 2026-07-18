from datetime import datetime
from app.agents.base import BaseAgent
from app.core.schemas import AgentContext, AgentResult, DailyLog, CheckInSummary
from app.tools.base import BaseTool
from app.tools.checkin_parser import parse_daily_log
from app.tools.tool_runner import ToolRunner


class CheckInAgent(BaseAgent):
    name = "checkin_agent"
    description = "负责每日打卡复盘、日志记录与阶段性轻量建议"

    def __init__(
            self,
            tool_runner: ToolRunner,
            parser_tool: BaseTool
    ):
        self.tool_runner = tool_runner
        self.parser_tool = parser_tool

    def run(self, task: str, context: AgentContext) -> AgentResult:
        daily_logs = context.memory.get("daily_logs", [])
        today = datetime.now().date().isoformat()

        # ===== 核心改动：通过ToolRunner调用解析工具 =====
        tool_result = self.tool_runner.run(
            tool=self.parser_tool,
            parent_trace_id=context.current_trace_id,
            metadata={"called_by": self.name},
            text=task,
            date=today,
            request_id=context.request_id
        )

        # 捕获工具执行失败，直接返回Agent失败结果
        if not tool_result.success:
            return AgentResult(
                agent_name=self.name,
                success=False,
                message="打卡内容解析失败",
                error=tool_result.error,
                data={},
                request_id=context.request_id
            )

        # 字典还原为Pydantic模型对象
        new_log_obj = DailyLog.model_validate(tool_result.data)
        incoming_dict = new_log_obj.model_dump()

        # ========== 下方原有幂等合并、写memory、返回Result逻辑完全保留无需修改 ==========
        existing_index = next(
            (idx for idx, item in enumerate(daily_logs) if item.get("date") == today),
            None
        )

        operation: str
        saved_log: dict

        if existing_index is None:
            daily_logs.append(incoming_dict)
            operation = "created"
            saved_log = incoming_dict
        else:
            old_item = daily_logs[existing_index]
            for k, v in incoming_dict.items():
                if v not in (None, "", []):
                    old_item[k] = v
            daily_logs[existing_index] = old_item
            operation = "updated"
            saved_log = old_item

        context.memory["daily_logs"] = daily_logs

        log_count = len(daily_logs)
        if log_count == 1:
            summary_text = "已记录你的第一次打卡，后续会持续追踪你的减脂作息与饮食情况。"
        else:
            summary_text = f"已记录你的第 {log_count} 次打卡，持续记录便于观察长期体重与习惯变化。"

        checkin_summary = CheckInSummary(
            summary=summary_text,
            weight_change_note=None,
            meal_feedback="已记录今日饮食描述，后续可以接入食物热量工具做精细化热量统计。",
            workout_feedback="已记录今日运动相关内容，建议保持训练频率，不必因单日饮食波动过度焦虑。",
            next_step="明天继续记录饮食、运动与体重数据，优先关注一周整体趋势，不要纠结单日数据起伏。",
            warnings=["若身体出现明显不适或体重短期内快速下降，请及时咨询专业医护人员。"]
        )

        return AgentResult(
            agent_name=self.name,
            success=True,
            message=checkin_summary.summary,
            data={
                "checkin": checkin_summary.model_dump(),
                "daily_log": saved_log,
                "operation": operation
            },
            request_id=context.request_id,
        )

