
from app.agents.base import BaseAgent
from app.core.schemas import AgentContext, AgentResult, NutritionAdvice
from app.harness.llm_runner import LLMRunner
from app.tools.body_metrics import calculate_bmi, classify_bmi


class NutritionAgent(BaseAgent):
    # 按要求固定属性
    name = "nutrition_agent"
    description = "负责饮食分析和减脂饮食建议"

    def __init__(
            self,
            llm_client,
            llm_runner: LLMRunner
    ):
        self.llm_client = llm_client
        self.llm_runner = llm_runner

    def run(self, task: str, context: AgentContext) -> AgentResult:


        # 取出用户目标
        profile = context.user_profile
        packet = context.context_packet or {}
        packet_profile = packet.get("profile", {})
        safety_constraints = packet.get("safety_constraints", [])
        recent_logs_summary = packet.get("recent_logs_summary", {})
        progress = packet.get("progress", {})
        previous_plan = packet.get("previous_plan", {})
        user_goal = context.user_profile.goal or "未设置健身目标"

        bmi_val = None
        bmi_type = None
        warning_list = []

        # 身高体重都存在才计算BMI
        if profile.height_cm is not None and profile.weight_kg is not None:
            bmi_val = calculate_bmi(profile.height_cm, profile.weight_kg)
            bmi_type = classify_bmi(bmi_val)

            # 示例：根据BMI增加对应提醒警告
            if bmi_type == "肥胖":
                warning_list.append("您当前BMI偏高，减脂需循序渐进，不要极端节食")
            elif bmi_type == "偏瘦":
                warning_list.append("您体重偏低，减脂需谨慎，优先保证基础营养摄入")
        else:
            warning_list.append("缺少身高或体重数据，无法计算BMI，建议完善个人资料")

        # 拼装system与user提示词（沿用你原有prompt内容拆分两处）
        system_prompt = (
            "你是专业减脂营养师。只能使用提供的 context_packet 信息生成建议，"
            "不得编造未提供的饮食记录，不得建议极端节食。"
        )
        user_prompt = (
            f"用户BMI：{bmi_val}\n"
            f"BMI类型：{bmi_type}\n"
            f"用户目标：{packet_profile.get('goal', user_goal)}\n"
            f"饮食偏好：{packet_profile.get('dietary_preferences', [])}\n"
            f"过敏项：{packet_profile.get('allergies', [])}\n"
            f"安全约束：{safety_constraints}\n"
            f"最近7天日志摘要：{recent_logs_summary}\n"
            f"最新进度摘要：{progress.get('summary') if isinstance(progress, dict) else None}\n"
            f"当前干预计划：{previous_plan}\n"
            "请给出简短、可执行、非极端的饮食候选调整建议。"
        )

        # 通过LLMRunner统一调用
        llm_result = self.llm_runner.generate(
            client=self.llm_client,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            parent_trace_id=context.current_trace_id,
            metadata={
                "called_by": self.name,
                "purpose": "nutrition_summary"
            },
            request_id = context.request_id
        )

        # 优雅降级容错
        warning_list = []
        if llm_result.success and llm_result.text.strip():
            summary = llm_result.text
        else:
            summary = (
                f"当前BMI分类为{bmi_type}。"
                "建议保持适度热量缺口，规律记录饮食，并关注长期趋势。"
            )
            warning_list.append("智能文案生成失败，已返回基础饮食建议")

        # 拼接返回文案
        advice = NutritionAdvice(
            summary=summary,
            bmi=bmi_val,
            bmi_category=bmi_type,
            calorie_advice="建议根据自身BMI与运动情况设定每日热量缺口，缓慢减脂更健康",
            meal_tracking_advice="建议坚持记录一日三餐饮食，便于后续精准调整饮食方案",
            warnings=warning_list
        )

        # 写入本次饮食建议到全局上下文memory，覆盖上一条记录
        try:
            context.memory["last_nutrition_advice"] = advice.model_dump()
        except AttributeError:
            context.memory["last_nutrition_advice"] = advice.dict()

        return AgentResult(
            agent_name=self.name,
            success=True,
            message=advice.summary,
            data={
                "advice": advice.model_dump(),
            },
            request_id = context.request_id,
        )
