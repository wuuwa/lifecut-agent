import json
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.core.schemas import AgentResult, AgentTask, UserProfile
from app.evals.metrics import micro_prf
from app.harness.memory_manager import MemoryManager
from app.services.intent_classifier import IntentClassifier


class IntentBenchmarkCase(BaseModel):
    name: str
    input_task: str
    expected_intents: list[str]
    expected_suggested_hint: str | None = None
    intent_hint: str | None = None
    tags: list[str] = Field(default_factory=list)


class MemoryBenchmarkCase(BaseModel):
    name: str
    user_profile: UserProfile
    task: str
    expected_fact_categories: list[str]
    expected_short_term_count: int = 1


def load_jsonl(
    path: str | Path,
    model_type,
) -> list[Any]:
    cases = []
    with Path(path).open("r", encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                cases.append(model_type.model_validate_json(line))
            except Exception as exc:
                raise ValueError(
                    f"{path}:{line_number} 不是合法评测案例"
                ) from exc
    return cases


def run_intent_benchmark(
    classifier: IntentClassifier,
    cases: list[IntentBenchmarkCase],
) -> dict[str, Any]:
    started = time.perf_counter()
    rows = []
    expected_sets = []
    actual_sets = []
    exact_count = 0
    hint_count = 0
    fallback_count = 0

    for case in cases:
        prediction = classifier.classify(
            AgentTask(
                content=case.input_task,
                intent_hint=case.intent_hint,
            )
        )
        expected = set(case.expected_intents)
        actual = set(prediction.intents)
        exact = actual == expected
        hint_match = (
            prediction.suggested_hint
            == case.expected_suggested_hint
        )
        exact_count += int(exact)
        hint_count += int(hint_match)
        fallback_count += int(prediction.source == "fallback")
        expected_sets.append(expected)
        actual_sets.append(actual)
        rows.append(
            {
                "name": case.name,
                "passed": exact and hint_match,
                "expected_intents": case.expected_intents,
                "actual_intents": prediction.intents,
                "expected_suggested_hint": (
                    case.expected_suggested_hint
                ),
                "actual_suggested_hint": prediction.suggested_hint,
                "confidence": prediction.confidence,
                "source": prediction.source,
                "tags": case.tags,
            }
        )

    total = len(cases)
    prf = micro_prf(expected_sets, actual_sets)
    return {
        "suite": "intent",
        "total": total,
        "passed": sum(row["passed"] for row in rows),
        "exact_match": round(exact_count / total, 4) if total else 0.0,
        "hint_accuracy": round(hint_count / total, 4) if total else 0.0,
        "fallback_rate": round(fallback_count / total, 4) if total else 0.0,
        "micro_precision": prf["precision"],
        "micro_recall": prf["recall"],
        "micro_f1": prf["f1"],
        "duration_ms": round(
            (time.perf_counter() - started) * 1000,
            3,
        ),
        "cases": rows,
    }


def run_memory_benchmark(
    manager: MemoryManager,
    cases: list[MemoryBenchmarkCase],
) -> dict[str, Any]:
    started = time.perf_counter()
    rows = []

    for index, case in enumerate(cases):
        memory: dict[str, Any] = {"legacy_key": "preserved"}
        task = AgentTask(content=case.task)
        result = AgentResult(
            agent_name="supervisor_agent",
            success=True,
            message="benchmark completed",
            data={
                "summary": {
                    "plan": {
                        "selected_agents": ["nutrition_agent"]
                    }
                }
            },
        )
        manager.commit(
            memory,
            task=task,
            result=result,
            user_profile=case.user_profile,
            request_id=f"benchmark-request-{index}",
            run_id=f"benchmark-run-{index}",
        )
        namespace = memory[MemoryManager.NAMESPACE]
        active_categories = {
            fact["category"]
            for fact in namespace["long_term"]["facts"]
            if fact["status"] == "active"
        }
        short_count = len(
            namespace["short_term"]["recent_interactions"]
        )
        facts_match = set(
            case.expected_fact_categories
        ).issubset(active_categories)
        passed = (
            memory.get("legacy_key") == "preserved"
            and facts_match
            and short_count == case.expected_short_term_count
        )
        rows.append(
            {
                "name": case.name,
                "passed": passed,
                "active_fact_categories": sorted(active_categories),
                "short_term_count": short_count,
                "legacy_preserved": (
                    memory.get("legacy_key") == "preserved"
                ),
            }
        )

    return {
        "suite": "memory",
        "total": len(cases),
        "passed": sum(row["passed"] for row in rows),
        "duration_ms": round(
            (time.perf_counter() - started) * 1000,
            3,
        ),
        "cases": rows,
    }
