from pydantic import BaseModel, Field


class EvalCase(BaseModel):
    name: str
    input_task: str
    expected_agents: list[str] = Field(default_factory=list)
    description: str = ""

SUPERVISOR_ROUTING_CASES = [
    EvalCase(
        name="nutrition_only",
        input_task="我吃了炸鸡，帮我看看热量和饮食怎么调整",
        expected_agents=["nutrition_agent"],
        description="饮食相关请求应路由到 nutrition_agent",
    ),
    EvalCase(
        name="workout_only",
        input_task="帮我制定一个每周三天的运动计划",
        expected_agents=["workout_agent"],
        description="运动相关请求应路由到 workout_agent",
    ),
    EvalCase(
        name="nutrition_and_workout",
        input_task="我想减脂，帮我安排饮食和运动",
        expected_agents=["nutrition_agent", "workout_agent"],
        description="同时包含饮食和运动时应路由到两个 agent",
    ),
    EvalCase(
        name="checkin",
        input_task="今天早餐吃了包子和豆浆，体重73.8kg，帮我记录一下",
        expected_agents=["checkin_agent", "nutrition_agent"],
        description="纯记录打卡请求，路由仅分发至checkin_agent",
    ),

]

class BMICase(BaseModel):
    name: str
    height_cm: float
    weight_kg: float
    expected_bmi: float
    expected_category: str

BMI_CASES = [
    BMICase(
        name="normal_bmi",
        height_cm=170,
        weight_kg=65,
        expected_bmi=22.49,
        expected_category="正常",
    ),
    BMICase(
        name="overweight_bmi",
        height_cm=170,
        weight_kg=74,
        expected_bmi=25.61,
        expected_category="超重",
    ),
    BMICase(
        name="obese_bmi",
        height_cm=170,
        weight_kg=82,
        expected_bmi=28.37,
        expected_category="肥胖",
    ),
]