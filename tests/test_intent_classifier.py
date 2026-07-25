from app.core.schemas import AgentResult, AgentTask, UserProfile
from app.harness.context_builder import ContextBuilder
from app.services.intent_classifier import IntentClassifier
from app.services.lifecut_service import LifeCutService


class InMemoryStore:
    def __init__(self):
        self.memory = {}

    def load_memory(self, user_id):
        return self.memory

    def save_memory(self, user_id, memory):
        self.memory = memory

    def delete_memory(self, user_id):
        self.memory = {}


class StubRegistry:
    def get(self, name):
        return type("StubSupervisor", (), {"name": name})()


class CapturingRunner:
    def __init__(self):
        self.captured_task = None
        self.captured_metadata = None

    def run(self, agent, task, context, metadata=None):
        self.captured_task = AgentTask.model_validate(
            context.memory["_current_agent_task"]
        )
        self.captured_metadata = metadata
        return AgentResult(
            agent_name=agent.name,
            success=True,
            message="ok",
            data={
                "summary": {
                    "plan": {
                        "selected_agents": ["nutrition_agent"]
                    }
                }
            },
            request_id=context.request_id,
        )


def test_classifier_supports_single_multi_unknown_and_explicit_hint():
    classifier = IntentClassifier()

    nutrition = classifier.classify(
        AgentTask(content="分析晚餐热量")
    )
    multi = classifier.classify(
        AgentTask(content="打卡：早餐吃燕麦，晚上跑步")
    )
    unknown = classifier.classify(
        AgentTask(content="最近状态一般，帮帮我")
    )
    explicit = classifier.classify(
        AgentTask(
            content="任意内容",
            intent_hint="weekly_review",
        )
    )

    assert nutrition.intents == ["nutrition"]
    assert nutrition.suggested_hint == "nutrition"
    assert set(multi.intents) == {
        "checkin",
        "nutrition",
        "workout",
    }
    assert multi.suggested_hint is None
    assert unknown.intents == ["unknown"]
    assert unknown.source == "fallback"
    assert explicit.intents == ["weekly_review"]
    assert explicit.source == "explicit_hint"


def test_assist_mode_only_sets_high_confidence_single_hint():
    runner = CapturingRunner()
    service = LifeCutService(
        registry=StubRegistry(),
        agent_runner=runner,
        memory_store=InMemoryStore(),
        context_builder=ContextBuilder(),
        intent_classifier=IntentClassifier(),
        intent_mode="assist",
    )

    service.handle_task(
        task=AgentTask(content="晚餐热量怎么控制"),
        user_profile=UserProfile(user_id="intent_user"),
    )

    assert runner.captured_task.intent_hint == "nutrition"
    assert runner.captured_task.metadata[
        "intent_prediction"
    ]["intents"] == ["nutrition"]
    assert runner.captured_metadata[
        "intent_prediction"
    ]["suggested_hint"] == "nutrition"


def test_shadow_mode_records_prediction_without_changing_route_hint():
    runner = CapturingRunner()
    service = LifeCutService(
        registry=StubRegistry(),
        agent_runner=runner,
        memory_store=InMemoryStore(),
        context_builder=ContextBuilder(),
        intent_classifier=IntentClassifier(),
        intent_mode="shadow",
    )

    service.handle_task(
        task=AgentTask(content="制定力量训练计划"),
        user_profile=UserProfile(user_id="shadow_user"),
    )

    assert runner.captured_task.intent_hint is None
    assert runner.captured_task.metadata[
        "intent_prediction"
    ]["intents"] == ["workout"]


def test_explicit_api_hint_is_never_overwritten():
    runner = CapturingRunner()
    service = LifeCutService(
        registry=StubRegistry(),
        agent_runner=runner,
        memory_store=InMemoryStore(),
        context_builder=ContextBuilder(),
        intent_classifier=IntentClassifier(),
        intent_mode="assist",
    )

    service.handle_task(
        task=AgentTask(
            content="早餐吃了鸡蛋",
            intent_hint="checkin",
            source="api.checkins",
        ),
        user_profile=UserProfile(user_id="api_hint_user"),
    )

    assert runner.captured_task.intent_hint == "checkin"
    assert runner.captured_task.metadata[
        "intent_prediction"
    ]["source"] == "explicit_hint"
