import json
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from app.core.schemas import (
    AgentResult,
    AgentTask,
    MemoryFact,
    RecentInteraction,
    UserProfile,
)


class MemoryManager:
    """Adds lifecycle-managed memory without changing legacy business keys."""

    NAMESPACE = "_memory_v2"

    def __init__(
        self,
        short_term_limit: int = 8,
        short_term_ttl_days: int = 7,
        audit_limit: int = 50,
        fact_limit: int = 100,
    ):
        self.short_term_limit = short_term_limit
        self.short_term_ttl_days = short_term_ttl_days
        self.audit_limit = audit_limit
        self.fact_limit = fact_limit

    def prepare(
        self,
        memory: dict[str, Any],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        current = self._utc(now)
        namespace = self._ensure_namespace(memory)
        interactions = namespace["short_term"]["recent_interactions"]
        retained = [
            item
            for item in interactions
            if self._not_expired(item.get("expires_at"), current)
        ]
        namespace["short_term"]["recent_interactions"] = retained[
            -self.short_term_limit:
        ]
        return memory

    def commit(
        self,
        memory: dict[str, Any],
        *,
        task: AgentTask,
        result: AgentResult,
        user_profile: UserProfile,
        request_id: str,
        run_id: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        current = self._utc(now)
        self.prepare(memory, current)
        namespace = self._ensure_namespace(memory)

        prediction = task.metadata.get("intent_prediction", {})
        intents = prediction.get("intents", [])
        selected_agents = self._selected_agents(result)
        interaction = RecentInteraction(
            run_id=run_id,
            request_id=request_id,
            task_summary=self._truncate(task.content, 240),
            intents=[str(item) for item in intents],
            selected_agents=selected_agents,
            success=result.success,
            result_summary=self._truncate(result.message, 320),
            created_at=current.isoformat(),
            expires_at=(
                current + timedelta(days=self.short_term_ttl_days)
            ).isoformat(),
        )
        namespace["short_term"]["recent_interactions"].append(
            interaction.model_dump()
        )
        namespace["short_term"]["recent_interactions"] = namespace[
            "short_term"
        ]["recent_interactions"][-self.short_term_limit:]

        for category, value in self._profile_fact_values(user_profile):
            self._upsert_fact(
                namespace,
                category=category,
                value=value,
                source="user_profile",
                confidence=1.0,
                now=current,
            )

        for category, value in self._behavior_fact_values(
            memory.get("daily_logs", []),
            current.date(),
        ):
            self._upsert_fact(
                namespace,
                category=category,
                value=value,
                source="memory.daily_logs",
                confidence=0.9,
                now=current,
            )

        namespace["long_term"]["facts"] = namespace["long_term"]["facts"][
            -self.fact_limit:
        ]
        namespace["audit"] = namespace["audit"][-self.audit_limit:]
        return memory

    def _ensure_namespace(
        self,
        memory: dict[str, Any],
    ) -> dict[str, Any]:
        namespace = memory.get(self.NAMESPACE)
        if not isinstance(namespace, dict):
            namespace = {}
            memory[self.NAMESPACE] = namespace

        namespace.setdefault("schema_version", 1)
        short_term = namespace.setdefault("short_term", {})
        if not isinstance(short_term, dict):
            short_term = {}
            namespace["short_term"] = short_term
        interactions = short_term.setdefault("recent_interactions", [])
        if not isinstance(interactions, list):
            short_term["recent_interactions"] = []

        long_term = namespace.setdefault("long_term", {})
        if not isinstance(long_term, dict):
            long_term = {}
            namespace["long_term"] = long_term
        facts = long_term.setdefault("facts", [])
        if not isinstance(facts, list):
            long_term["facts"] = []

        audit = namespace.setdefault("audit", [])
        if not isinstance(audit, list):
            namespace["audit"] = []
        return namespace

    def _upsert_fact(
        self,
        namespace: dict[str, Any],
        *,
        category: str,
        value: Any,
        source: str,
        confidence: float,
        now: datetime,
    ) -> None:
        normalized_value = self._normalize_value(value)
        facts = namespace["long_term"]["facts"]
        active = next(
            (
                fact
                for fact in reversed(facts)
                if fact.get("category") == category
                and fact.get("status") == "active"
            ),
            None,
        )

        if active is not None and self._same_value(
            active.get("value"),
            normalized_value,
        ):
            active["updated_at"] = now.isoformat()
            active["confidence"] = max(
                float(active.get("confidence", 0.0)),
                confidence,
            )
            return

        operation = "created"
        if active is not None:
            active["status"] = "superseded"
            active["updated_at"] = now.isoformat()
            operation = "superseded"

        fact = MemoryFact(
            fact_id=f"{category}:{uuid4().hex}",
            category=category,
            value=normalized_value,
            source=source,
            confidence=confidence,
            created_at=now.isoformat(),
            updated_at=now.isoformat(),
        )
        facts.append(fact.model_dump())
        namespace["audit"].append(
            {
                "event": f"fact_{operation}",
                "fact_id": fact.fact_id,
                "category": category,
                "source": source,
                "created_at": now.isoformat(),
            }
        )

    @staticmethod
    def _profile_fact_values(
        profile: UserProfile,
    ) -> list[tuple[str, Any]]:
        values = [
            ("goal", profile.goal),
            ("dietary_preferences", profile.dietary_preferences),
            ("allergies", profile.allergies),
            ("injuries", profile.injuries),
            ("available_equipment", profile.available_equipment),
            ("activity_level", profile.activity_level),
            ("weekly_workout_days", profile.weekly_workout_days),
        ]
        return [
            (category, value)
            for category, value in values
            if value not in (None, "", [])
        ]

    @staticmethod
    def _behavior_fact_values(
        daily_logs: list[dict[str, Any]],
        today: date,
    ) -> list[tuple[str, Any]]:
        if not isinstance(daily_logs, list):
            return []

        start = today - timedelta(days=13)
        recent = []
        for item in daily_logs:
            try:
                item_date = date.fromisoformat(str(item.get("date", "")))
            except ValueError:
                continue
            if start <= item_date <= today:
                recent.append(item)

        if len(recent) < 3:
            return []

        return [
            (
                "logging_pattern_14d",
                {
                    "log_days": len(recent),
                    "weight_entries": sum(
                        item.get("weight_kg") is not None for item in recent
                    ),
                    "meal_log_days": sum(
                        bool(item.get("meals")) for item in recent
                    ),
                    "workout_days": sum(
                        bool(item.get("workout")) for item in recent
                    ),
                    "window_end": today.isoformat(),
                },
            )
        ]

    @staticmethod
    def _selected_agents(result: AgentResult) -> list[str]:
        summary = result.data.get("summary", {})
        plan = summary.get("plan", {}) if isinstance(summary, dict) else {}
        selected = plan.get("selected_agents", [])
        if isinstance(selected, list):
            return [str(item) for item in selected]
        return []

    @staticmethod
    def _normalize_value(value: Any) -> Any:
        if isinstance(value, list):
            return sorted(value, key=lambda item: str(item))
        return value

    @staticmethod
    def _same_value(left: Any, right: Any) -> bool:
        return json.dumps(
            left,
            ensure_ascii=False,
            sort_keys=True,
        ) == json.dumps(
            right,
            ensure_ascii=False,
            sort_keys=True,
        )

    @staticmethod
    def _not_expired(
        expires_at: str | None,
        now: datetime,
    ) -> bool:
        if not expires_at:
            return False
        try:
            expiry = datetime.fromisoformat(expires_at)
        except (TypeError, ValueError):
            return False
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        return expiry > now

    @staticmethod
    def _utc(value: datetime | None) -> datetime:
        current = value or datetime.now(timezone.utc)
        if current.tzinfo is None:
            return current.replace(tzinfo=timezone.utc)
        return current.astimezone(timezone.utc)

    @staticmethod
    def _truncate(text: str, limit: int) -> str:
        normalized = " ".join(text.split())
        if len(normalized) <= limit:
            return normalized
        return normalized[: limit - 1] + "…"
