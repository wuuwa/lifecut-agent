from datetime import datetime, timedelta, timezone

from app.core.schemas import AgentResult, AgentTask, UserProfile
from app.harness.context_builder import ContextBuilder
from app.harness.memory_manager import MemoryManager


def make_result() -> AgentResult:
    return AgentResult(
        agent_name="supervisor_agent",
        success=True,
        message="执行完成",
        data={
            "summary": {
                "plan": {
                    "selected_agents": [
                        "nutrition_agent",
                        "workout_agent",
                    ]
                }
            }
        },
    )


def commit(
    manager,
    memory,
    profile,
    index,
    now,
):
    manager.commit(
        memory,
        task=AgentTask(
            content=f"第{index}次任务",
            metadata={
                "intent_prediction": {
                    "intents": ["nutrition"]
                }
            },
        ),
        result=make_result(),
        user_profile=profile,
        request_id=f"request-{index}",
        run_id=f"run-{index}",
        now=now,
    )


def test_memory_v2_preserves_legacy_keys_and_limits_short_term():
    manager = MemoryManager(
        short_term_limit=2,
        short_term_ttl_days=7,
    )
    memory = {
        "daily_logs": [{"date": "2026-07-20"}],
        "last_progress_report": {"summary": "legacy"},
    }
    profile = UserProfile(
        user_id="memory_user",
        goal="fat_loss",
    )
    now = datetime(2026, 7, 25, tzinfo=timezone.utc)

    for index in range(3):
        commit(manager, memory, profile, index, now)

    interactions = memory["_memory_v2"][
        "short_term"
    ]["recent_interactions"]
    assert len(interactions) == 2
    assert [item["run_id"] for item in interactions] == [
        "run-1",
        "run-2",
    ]
    assert memory["last_progress_report"] == {"summary": "legacy"}
    assert memory["daily_logs"] == [{"date": "2026-07-20"}]


def test_prepare_removes_expired_short_term_memory():
    manager = MemoryManager()
    now = datetime(2026, 7, 25, tzinfo=timezone.utc)
    memory = {
        "_memory_v2": {
            "schema_version": 1,
            "short_term": {
                "recent_interactions": [
                    {
                        "expires_at": (
                            now - timedelta(seconds=1)
                        ).isoformat()
                    },
                    {
                        "expires_at": (
                            now + timedelta(days=1)
                        ).isoformat()
                    },
                ]
            },
            "long_term": {"facts": []},
            "audit": [],
        }
    }

    manager.prepare(memory, now=now)

    assert len(
        memory["_memory_v2"]["short_term"]["recent_interactions"]
    ) == 1


def test_changed_long_term_fact_supersedes_old_value():
    manager = MemoryManager()
    memory = {}
    now = datetime(2026, 7, 25, tzinfo=timezone.utc)
    first_profile = UserProfile(
        user_id="fact_user",
        goal="fat_loss",
    )
    second_profile = UserProfile(
        user_id="fact_user",
        goal="maintain_weight",
    )

    commit(manager, memory, first_profile, 1, now)
    commit(
        manager,
        memory,
        second_profile,
        2,
        now + timedelta(days=1),
    )

    goal_facts = [
        fact
        for fact in memory["_memory_v2"]["long_term"]["facts"]
        if fact["category"] == "goal"
    ]
    assert len(goal_facts) == 2
    assert goal_facts[0]["status"] == "superseded"
    assert goal_facts[1]["status"] == "active"
    assert goal_facts[1]["value"] == "maintain_weight"


def test_context_builder_selects_new_memory_as_optional_context():
    manager = MemoryManager()
    memory = {}
    profile = UserProfile(
        user_id="context_memory_user",
        goal="fat_loss",
        allergies=["花生"],
    )
    commit(
        manager,
        memory,
        profile,
        1,
        datetime(2026, 7, 25, tzinfo=timezone.utc),
    )

    bundle = ContextBuilder().build(
        agent_name="nutrition_agent",
        task=AgentTask(content="分析饮食"),
        full_memory=memory,
        completed_results={},
        user_profile=profile,
    )

    assert "recent_interactions" in bundle.audit.selected_item_ids
    assert "long_term_facts" in bundle.audit.selected_item_ids
    assert bundle.payload["recent_interactions"]
    assert any(
        fact["category"] == "allergies"
        for fact in bundle.payload["long_term_facts"]
    )
