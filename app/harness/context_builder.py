import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app.core.schemas import (
    AgentTask,
    ContextAudit,
    ContextBundle,
    ContextItem,
    DroppedContextItem,
    ExecutionSnapshot,
    SupervisorPlan,
    UserProfile,
)


@dataclass
class ContextPolicy:
    policy_name: str
    token_budget: int = 900
    required_kinds: set[str] = field(default_factory=set)
    optional_kinds: set[str] = field(default_factory=set)


class ContextBuilder:
    def __init__(self):
        self.policies = {
            "supervisor_agent": ContextPolicy(
                policy_name="supervisor_planner_v1",
                required_kinds={"task", "safety", "agent_result"},
                optional_kinds={
                    "profile",
                    "previous_plan",
                    "progress",
                    "summary",
                    "short_memory",
                    "long_memory",
                },
            ),
            "nutrition_agent": ContextPolicy(
                policy_name="nutrition_context_v1",
                required_kinds={"task", "profile", "safety"},
                optional_kinds={
                    "recent_logs",
                    "progress",
                    "previous_plan",
                    "short_memory",
                    "long_memory",
                },
            ),
            "workout_agent": ContextPolicy(
                policy_name="workout_context_v1",
                required_kinds={"task", "profile", "safety"},
                optional_kinds={
                    "recent_logs",
                    "progress",
                    "previous_plan",
                    "short_memory",
                    "long_memory",
                },
            ),
            "weekly_review_agent": ContextPolicy(
                policy_name="weekly_review_context_v1",
                required_kinds={"task", "progress", "agent_result", "previous_plan", "safety"},
                optional_kinds={
                    "recent_logs",
                    "summary",
                    "short_memory",
                    "long_memory",
                },
            ),
            "replanner": ContextPolicy(
                policy_name="replanner_context_v1",
                required_kinds={"task", "execution_snapshot", "execution_plan", "safety"},
                optional_kinds={"progress", "summary"},
            ),
        }

    def build(
        self,
        agent_name: str,
        task: AgentTask,
        full_memory: dict[str, Any],
        completed_results: dict[str, dict],
        user_profile: UserProfile | None = None,
        execution_snapshot: ExecutionSnapshot | None = None,
        active_plan: SupervisorPlan | None = None,
    ) -> ContextBundle:
        if agent_name == "replanner" and (
            execution_snapshot is None or active_plan is None
        ):
            raise ValueError("Replanner 缺少 execution_snapshot 或 active_plan，无法安全重规划")

        policy = self.policies.get(
            agent_name,
            ContextPolicy(
                policy_name="default_context_v1",
                required_kinds={"task"},
                optional_kinds={"profile", "safety", "summary"},
            ),
        )

        candidates = self._collect_candidates(
            task=task,
            full_memory=full_memory,
            completed_results=completed_results,
            user_profile=user_profile,
            execution_snapshot=execution_snapshot,
            active_plan=active_plan,
        )
        candidates = [
            item
            for item in self._dedupe(candidates)
            if item.kind in policy.required_kinds or item.kind in policy.optional_kinds
        ]

        required_items = [
            item
            for item in candidates
            if item.kind in policy.required_kinds or item.required
        ]
        optional_items = sorted(
            [
                item
                for item in candidates
                if item not in required_items
            ],
            key=lambda item: item.priority,
            reverse=True,
        )

        selected: list[ContextItem] = []
        dropped: list[DroppedContextItem] = []
        token_total = 0

        for item in required_items:
            selected.append(item)
            token_total += item.estimated_tokens

        for item in optional_items:
            if token_total + item.estimated_tokens <= policy.token_budget:
                selected.append(item)
                token_total += item.estimated_tokens
            else:
                dropped.append(
                    DroppedContextItem(
                        item_id=item.item_id,
                        reason="over_budget",
                    )
                )

        selected_ids = {item.item_id for item in selected}
        for item in candidates:
            if item.item_id not in selected_ids and not any(
                dropped_item.item_id == item.item_id for dropped_item in dropped
            ):
                dropped.append(
                    DroppedContextItem(
                        item_id=item.item_id,
                        reason="irrelevant",
                    )
                )

        payload = self._build_payload(selected)
        audit = ContextAudit(
            agent_name=agent_name,
            policy_name=policy.policy_name,
            token_budget=policy.token_budget,
            estimated_tokens=token_total,
            selected_item_ids=[item.item_id for item in selected],
            dropped_items=dropped,
            compacted_item_ids=[
                item.item_id
                for item in selected
                if item.kind == "recent_logs"
            ],
        )

        return ContextBundle(
            payload=payload,
            items=selected,
            audit=audit,
        )

    def _collect_candidates(
        self,
        task: AgentTask,
        full_memory: dict[str, Any],
        completed_results: dict[str, dict],
        user_profile: UserProfile | None,
        execution_snapshot: ExecutionSnapshot | None = None,
        active_plan: SupervisorPlan | None = None,
    ) -> list[ContextItem]:
        items = [
            self._item(
                item_id="task_current",
                kind="task",
                source=task.source,
                content={
                    "content": task.content,
                    "intent_hint": task.intent_hint,
                    "constraints": task.constraints,
                },
                priority=90,
                required=True,
                reason="当前任务和约束是所有 Agent 的基础输入",
            ),
            self._item(
                item_id="safety_constraints",
                kind="safety",
                source="profile_and_policy",
                content=self._safety_constraints(user_profile, full_memory),
                priority=100,
                required=True,
                reason="安全约束必须进入上下文",
                sensitive=True,
            ),
        ]

        if execution_snapshot is not None:
            items.append(
                self._item(
                    item_id="execution_snapshot",
                    kind="execution_snapshot",
                    source="runtime.plan_executor",
                    content=execution_snapshot.model_dump(),
                    priority=100,
                    required=True,
                    reason="重规划必须读取压缩后的执行现场",
                )
            )

        if active_plan is not None:
            items.append(
                self._item(
                    item_id=f"active_execution_plan_v{active_plan.revision}",
                    kind="execution_plan",
                    source="runtime.plan_executor",
                    content=active_plan.model_dump(),
                    priority=100,
                    required=True,
                    reason="重规划必须读取当前 Supervisor 执行计划",
                )
            )

        if user_profile is not None:
            items.append(
                self._item(
                    item_id="profile_key",
                    kind="profile",
                    source="user_profile",
                    content={
                        "goal": user_profile.goal,
                        "height_cm": user_profile.height_cm,
                        "weight_kg": user_profile.weight_kg,
                        "dietary_preferences": user_profile.dietary_preferences,
                        "allergies": user_profile.allergies,
                        "activity_level": user_profile.activity_level,
                        "available_equipment": user_profile.available_equipment,
                        "weekly_workout_days": user_profile.weekly_workout_days,
                        "injuries": user_profile.injuries,
                    },
                    priority=80,
                    reason="用户关键档案用于个性化建议",
                    sensitive=True,
                )
            )

        recent_log_summary = self._recent_log_summary(full_memory.get("daily_logs", []))
        if recent_log_summary:
            items.append(
                self._item(
                    item_id="recent_logs_7d_summary",
                    kind="recent_logs",
                    source="memory.daily_logs",
                    content=recent_log_summary,
                    priority=50,
                    reason="较旧日志已压缩为最近7天统计摘要",
                    sensitive=True,
                )
            )

        if full_memory.get("last_progress_report"):
            items.append(
                self._item(
                    item_id="progress_latest",
                    kind="progress",
                    source="memory.last_progress_report",
                    content=full_memory["last_progress_report"],
                    priority=70,
                    reason="最新进度报告用于判断趋势和数据质量",
                )
            )

        previous_plan = full_memory.get("last_intervention_plan")
        if previous_plan:
            items.append(
                self._item(
                    item_id=f"previous_plan_v{previous_plan.get('version', 'unknown')}",
                    kind="previous_plan",
                    source="memory.last_intervention_plan",
                    content=previous_plan,
                    priority=70,
                    reason="上一版计划用于评价本轮调整是否有效",
                )
            )

        history = full_memory.get("intervention_plans", [])
        if history:
            items.append(
                self._item(
                    item_id="historical_decisions_summary",
                    kind="summary",
                    source="memory.intervention_plans",
                    content=[
                        {
                            "version": item.get("version"),
                            "status": item.get("status"),
                            "expected_outcome": item.get("expected_outcome"),
                        }
                        for item in history[-3:]
                    ],
                    priority=20,
                    reason="历史决策只保留最近3版摘要",
                )
            )

        memory_v2 = full_memory.get("_memory_v2", {})
        if isinstance(memory_v2, dict):
            short_term = memory_v2.get("short_term", {})
            interactions = (
                short_term.get("recent_interactions", [])
                if isinstance(short_term, dict)
                else []
            )
            if isinstance(interactions, list) and interactions:
                items.append(
                    self._item(
                        item_id="recent_interactions",
                        kind="short_memory",
                        source="memory._memory_v2.short_term",
                        content=interactions[-4:],
                        priority=45,
                        reason="最近交互用于理解连续请求，且受短期记忆TTL和条数限制",
                        sensitive=True,
                    )
                )

            long_term = memory_v2.get("long_term", {})
            facts = (
                long_term.get("facts", [])
                if isinstance(long_term, dict)
                else []
            )
            active_facts = [
                fact
                for fact in facts
                if isinstance(fact, dict)
                and fact.get("status") == "active"
            ]
            if active_facts:
                items.append(
                    self._item(
                        item_id="long_term_facts",
                        kind="long_memory",
                        source="memory._memory_v2.long_term",
                        content=active_facts[-12:],
                        priority=65,
                        reason="带来源和置信度的长期事实用于稳定个性化决策",
                        sensitive=True,
                    )
                )

        for step_id, result in completed_results.items():
            agent_name = result.get("agent_name", "")
            if agent_name == "nutrition_agent":
                key = "nutrition_candidate"
            elif agent_name == "workout_agent":
                key = "workout_candidate"
            elif agent_name == "progress_agent":
                key = "progress_candidate"
            else:
                key = f"agent_result_{step_id}"

            items.append(
                self._item(
                    item_id=key,
                    kind="agent_result",
                    source=f"completed_steps.{step_id}",
                    content={
                        "agent_name": agent_name,
                        "success": result.get("success"),
                        "message": result.get("message"),
                        "data": result.get("data", {}),
                    },
                    priority=70,
                    reason="已完成步骤结果供后续 Agent 使用",
                )
            )

        return items

    def _item(
        self,
        item_id: str,
        kind: str,
        source: str,
        content: Any,
        priority: int,
        reason: str,
        required: bool = False,
        sensitive: bool = False,
    ) -> ContextItem:
        return ContextItem(
            item_id=item_id,
            kind=kind,
            source=source,
            content=content,
            priority=priority,
            required=required,
            estimated_tokens=self._estimate_tokens(content),
            reason=reason,
            sensitive=sensitive,
        )

    def _estimate_tokens(self, content: Any) -> int:
        text = json.dumps(
            content,
            ensure_ascii=False,
            default=str,
        )
        return max(1, len(text) // 2)

    def _dedupe(self, items: list[ContextItem]) -> list[ContextItem]:
        seen = set()
        result = []

        for item in items:
            if item.item_id in seen:
                continue

            seen.add(item.item_id)
            result.append(item)

        return result

    def _build_payload(self, items: list[ContextItem]) -> dict[str, Any]:
        payload: dict[str, Any] = {}

        for item in items:
            if item.item_id == "task_current":
                payload["task"] = item.content
            elif item.item_id == "profile_key":
                payload["profile"] = item.content
            elif item.item_id == "safety_constraints":
                payload["safety_constraints"] = item.content
            elif item.item_id == "recent_logs_7d_summary":
                payload["recent_logs_summary"] = item.content
            elif item.item_id == "progress_latest":
                payload["progress"] = item.content
            elif item.item_id == "execution_snapshot":
                payload["execution_snapshot"] = item.content
            elif item.item_id.startswith("active_execution_plan"):
                payload["active_plan"] = item.content
            elif item.item_id.startswith("previous_plan"):
                payload["previous_plan"] = item.content
            elif item.item_id == "historical_decisions_summary":
                payload["historical_decisions"] = item.content
            elif item.item_id == "recent_interactions":
                payload["recent_interactions"] = item.content
            elif item.item_id == "long_term_facts":
                payload["long_term_facts"] = item.content
            elif item.item_id == "nutrition_candidate":
                payload["nutrition_candidate"] = item.content
            elif item.item_id == "workout_candidate":
                payload["workout_candidate"] = item.content
            elif item.item_id == "progress_candidate":
                payload["progress_candidate"] = item.content
            else:
                payload[item.item_id] = item.content

        return payload

    def _recent_log_summary(self, daily_logs: list[dict]) -> dict[str, Any] | None:
        if not daily_logs:
            return None

        today = date.today()
        start_date = today - timedelta(days=6)
        recent_logs = []

        for item in daily_logs:
            try:
                item_date = date.fromisoformat(item.get("date", ""))
            except ValueError:
                continue

            if start_date <= item_date <= today:
                recent_logs.append(item)

        if not recent_logs:
            return None

        weight_entries = [
            item for item in recent_logs if item.get("weight_kg") is not None
        ]
        workout_entries = [
            item for item in recent_logs if item.get("workout")
        ]
        meal_entries = [
            item for item in recent_logs if item.get("meals")
        ]

        return {
            "window": "past_7_days",
            "log_days": len(recent_logs),
            "weight_entries": len(weight_entries),
            "workout_days": len(workout_entries),
            "meal_log_days": len(meal_entries),
            "dates": [item.get("date") for item in recent_logs],
        }

    def _safety_constraints(
        self,
        user_profile: UserProfile | None,
        full_memory: dict[str, Any],
    ) -> list[str]:
        constraints = [
            "不得建议极端节食或惩罚性运动",
            "不基于单日体重波动做大幅调整",
        ]

        if user_profile is not None:
            if user_profile.age is not None and user_profile.age < 18:
                constraints.append("未成年人需避免激进减脂建议")
            if user_profile.injuries:
                constraints.append("存在伤病限制，避免高强度或诱发疼痛动作")
            if user_profile.allergies:
                constraints.append("饮食建议必须避开用户过敏项")

        progress_report = full_memory.get("last_progress_report", {})
        constraints.extend(progress_report.get("warnings", []))

        return list(dict.fromkeys(constraints))
