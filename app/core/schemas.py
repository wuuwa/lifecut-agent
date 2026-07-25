from pydantic import BaseModel, Field
from typing import Any, Literal
from datetime import datetime
from uuid import uuid4


class UserProfile(BaseModel):
    user_id: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="仅允许字母、数字、下划线、连字符，长度1~64"
    )
    age: int | None = None
    gender: str | None = None
    height_cm: float | None = None
    weight_kg: float | None = None
    goal: str | None = None
    dietary_preferences: list[str] = Field(default_factory=list)
    allergies: list[str] = Field(default_factory=list)
    activity_level: str | None = None
    available_equipment: list[str] = Field(default_factory=list)
    weekly_workout_days: int | None = None
    injuries: list[str] = Field(default_factory=list)


class AgentContext(BaseModel):
    user_profile: UserProfile
    memory: dict[str, Any] = Field(default_factory=dict)
    context_packet: dict[str, Any] = Field(default_factory=dict)
    current_trace_id: str | None = None
    request_id: str = Field(
        default_factory=lambda: str(uuid4())
    )
    run_id: str = Field(
        default_factory=lambda: str(uuid4())
    )


class AgentResult(BaseModel):
    agent_name: str
    success: bool
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    trace_id: str | None = None
    request_id: str | None = None


class AgentTask(BaseModel):
    task_id: str = Field(
        default_factory=lambda: str(uuid4())
    )
    run_id: str | None = None
    operation_id: str = Field(
        default_factory=lambda: str(uuid4())
    )
    content: str = Field(
        min_length=1,
        max_length=2000,
    )
    intent_hint: str | None = None
    source: str = "chat"
    constraints: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


IntentName = Literal[
    "checkin",
    "nutrition",
    "workout",
    "progress",
    "weekly_review",
    "unknown",
]


class IntentPrediction(BaseModel):
    intents: list[IntentName] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    ambiguous: bool = False
    evidence: list[str] = Field(default_factory=list)
    source: Literal["explicit_hint", "rules", "fallback"]
    suggested_hint: IntentName | None = None
    scores: dict[str, float] = Field(default_factory=dict)


class RecentInteraction(BaseModel):
    run_id: str
    request_id: str
    task_summary: str
    intents: list[str] = Field(default_factory=list)
    selected_agents: list[str] = Field(default_factory=list)
    success: bool
    result_summary: str
    created_at: str
    expires_at: str


class MemoryFact(BaseModel):
    fact_id: str
    category: str
    value: Any
    source: str
    confidence: float = Field(ge=0.0, le=1.0)
    status: Literal["active", "superseded"] = "active"
    created_at: str
    updated_at: str


class ContextItem(BaseModel):
    item_id: str
    kind: str
    source: str
    content: Any
    priority: int = 50
    required: bool = False
    estimated_tokens: int = 0
    reason: str
    sensitive: bool = False


class DroppedContextItem(BaseModel):
    item_id: str
    reason: str


class ContextAudit(BaseModel):
    context_id: str = Field(
        default_factory=lambda: str(uuid4())
    )
    agent_name: str
    policy_name: str
    token_budget: int
    estimated_tokens: int
    selected_item_ids: list[str] = Field(default_factory=list)
    dropped_items: list[DroppedContextItem] = Field(default_factory=list)
    compacted_item_ids: list[str] = Field(default_factory=list)


class ContextBundle(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)
    items: list[ContextItem] = Field(default_factory=list)
    audit: ContextAudit


class NutritionAdvice(BaseModel):
    summary: str
    bmi: float | None = None
    bmi_category: str | None = None
    calorie_advice: str
    meal_tracking_advice: str
    warnings: list[str] = Field(default_factory=list)


class AgentTrace(BaseModel):
    trace_id: str
    agent_name: str
    task: str
    success: bool
    started_at: str
    ended_at: str
    duration_ms: float
    error: str | None = None
    parent_trace_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = None


class WorkoutAdvice(BaseModel):
    summary: str
    recommended_days_per_week: int
    workout_types: list[str] = Field(default_factory=list)
    intensity: str
    weekly_plan: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PlanStep(BaseModel):
    step_id: str
    agent_name: str
    input_source: str = "task.content"
    depends_on: list[str] = Field(default_factory=list)
    on_failure: Literal[
        "continue",
        "abort",
        "skip_dependents",
        "replan",
    ] = "continue"


class ReplanTrigger(BaseModel):
    trigger_type: Literal[
        "step_failed",
        "dependency_deadlock",
    ]
    failed_step_id: str | None = None
    reason: str
    retryable: bool


class SupervisorPlan(BaseModel):
    selected_agents: list[str] = Field(default_factory=list)
    steps: list[PlanStep] = Field(default_factory=list)
    dependencies: dict[str, list[str]] = Field(default_factory=dict)
    reason: str
    max_steps: int = 5
    revision: int = 1
    parent_revision: int | None = None


class ExecutionSnapshot(BaseModel):
    run_id: str
    plan_revision: int
    original_task: str
    completed_steps: dict[str, dict] = Field(default_factory=dict)
    failed_steps: dict[str, dict] = Field(default_factory=dict)
    skipped_steps: list[str] = Field(default_factory=list)
    pending_step_ids: list[str] = Field(default_factory=list)
    trigger: ReplanTrigger
    total_executed_steps: int
    remaining_step_budget: int


class ReplanDecision(BaseModel):
    should_replan: bool
    reason: str
    revised_plan: SupervisorPlan | None = None
    preserved_step_ids: list[str] = Field(default_factory=list)
    replaced_step_ids: list[str] = Field(default_factory=list)


class SupervisorSummary(BaseModel):
    plan: SupervisorPlan
    results: dict[str, Any] = Field(default_factory=dict)
    final_message: str


class GuardrailResult(BaseModel):
    passed: bool
    violations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

class DailyLog(BaseModel):
    date: str
    weight_kg: float | None = None
    meals: list[str] = Field(default_factory=list)
    workout: str | None = None
    mood: str | None = None
    note: str | None = None

class CheckInSummary(BaseModel):
    summary: str
    weight_change_note: str | None = None
    meal_feedback: str
    workout_feedback: str
    next_step: str
    warnings: list[str] = Field(default_factory=list)

class ToolResult(BaseModel):
    tool_name: str
    success: bool
    data: dict = Field(default_factory=dict)
    error: str | None = None

class ToolTrace(BaseModel):
    trace_id: str
    tool_name: str
    success: bool
    started_at: datetime
    ended_at: datetime
    duration_ms: float
    error: str | None = None
    parent_trace_id: str | None = None
    metadata: dict = Field(default_factory=dict)
    request_id: str | None = None

class LLMResult(BaseModel):
    success: bool
    text: str = ""
    model: str
    error: str | None = None

class LLMTrace(BaseModel):
    trace_id: str
    model: str
    success: bool
    started_at: datetime
    ended_at: datetime
    duration_ms: float
    prompt_chars: int
    output_chars: int
    error: str | None = None
    parent_trace_id: str | None = None
    metadata: dict = Field(default_factory=dict)
    request_id: str | None = None

class ChatRequest(BaseModel):
    task: str = Field(min_length=1, max_length=2000)
    user_profile: UserProfile
    run_id: str | None = None

class UserTaskRequest(BaseModel):
    task: str = Field(
        min_length=1,
        max_length=2000,
    )
    run_id: str | None = None


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject"]
    user_profile: UserProfile | None = None

class CheckInRequest(BaseModel):
    text: str = Field(
        min_length=1,
        max_length=2000,
    )
    run_id: str | None = None


class StatePatch(BaseModel):
    set: dict[str, Any] = Field(default_factory=dict)
    append: dict[str, list[Any]] = Field(default_factory=dict)
    delete: list[str] = Field(default_factory=list)
    expected_version: int = 0

class ProgressMetrics(BaseModel):
    log_days: int
    weight_entries: int
    start_weight_kg: float | None = None
    latest_weight_kg: float | None = None
    weight_change_kg: float | None = None
    period_days: int | None = None
    weekly_rate_kg: float | None = None
    trend: str
    data_quality: str = "insufficient"


class ProgressReport(BaseModel):
    summary: str
    metrics: ProgressMetrics
    observations: list[str] = Field(default_factory=list)
    next_actions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class InterventionPlan(BaseModel):
    plan_id: str = Field(
        default_factory=lambda: str(uuid4())
    )
    version: int
    baseline_window: str
    evidence_ids: list[str] = Field(default_factory=list)
    nutrition_actions: list[str] = Field(default_factory=list)
    workout_actions: list[str] = Field(default_factory=list)
    safety_constraints: list[str] = Field(default_factory=list)
    expected_outcome: str
    status: str = "active"


class DecisionEvidence(BaseModel):
    decision: str
    evidence: list[str] = Field(default_factory=list)
    reason: str


class WeeklyReviewReport(BaseModel):
    summary: str
    data_quality: str
    reviewed_log_days: int
    progress_summary: str
    nutrition_adjustment: str
    workout_adjustment: str
    next_week_focus: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    adherence_score: float | None = None
    outcome_score: float | None = None
    decision: str = "keep"
    evidence: list[DecisionEvidence] = Field(default_factory=list)
    next_plan: InterventionPlan | None = None



