from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints

Metric = Literal["height", "weight", "body_fat", "waist", "chest", "hips", "arm", "leg"]
Side = Literal["left", "right", "unspecified"]
Meal = Literal["breakfast", "lunch", "dinner", "snack", "unclassified"]
PlanKind = Literal["nutrition", "workout"]
TrainingStatus = Literal["completed", "partial", "skipped"]
Positive = Annotated[FiniteFloat, Field(gt=0)]
NonNegative = Annotated[FiniteFloat, Field(ge=0)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Version = Annotated[int, Field(ge=1)]


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Reference(Schema):
    resource_type: Literal["measurement", "meal_item", "draft", "workout_session", "memory", "review", "profile"]
    resource_id: UUID
    version: Version


class ChatInput(Schema):
    client_message_id: UUID
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
    references: list[Reference] = Field(default_factory=list, max_length=8)
    reply_to_run_id: UUID | None = None


class Command(Schema):
    command_type: str
    target_id: UUID | None = None
    expected_version: Version | None = None
    payload: dict = Field(default_factory=dict)
    source_reference: Reference | None = None


class MeasureItem(Schema):
    metric: Metric
    value: Positive
    unit: Text
    side: Side = "unspecified"
    source: Text = "用户记录"
    original_input: Text | None = None


class MeasureCreate(Schema):
    measured_at: datetime | None = None
    local_date: date | None = None
    precision: Literal["date", "time"] = "date"
    items: list[MeasureItem] = Field(min_length=1, max_length=12)


class MeasurePatch(Schema):
    value: Positive | None = None
    unit: Text | None = None
    measured_at: datetime | None = None
    local_date: date | None = None
    precision: Literal["date", "time"] | None = None
    original_input: Text | None = None


class Nutrients(Schema):
    kcal: NonNegative | None = None
    protein: NonNegative | None = None
    carbs: NonNegative | None = None
    fat: NonNegative | None = None


class Food(Schema):
    local_date: date | None = None
    meal_type: Meal = "unclassified"
    food: Text
    quantity: Positive | None = None
    unit: Text | None = None
    grams: Positive | None = None
    note: Text | None = None
    nutrition: Nutrients | None = None


class FoodChanges(Schema):
    local_date: date | None = None
    meal_type: Meal | None = None
    food: Text | None = None
    quantity: Positive | None = None
    unit: Text | None = None
    grams: Positive | None = None
    note: Text | None = None
    nutrition: Nutrients | None = None


class FoodPatch(Schema):
    changes: FoodChanges


class Estimate(Schema):
    input_content_version: Version
    nutrition: Nutrients
    assumptions: Text
    source: Literal["model_estimate", "confirmed_match"] = "model_estimate"


class EstimateFailure(Schema):
    input_content_version: Version


class MealStatus(Schema):
    local_date: date | None = None
    meal_type: Meal
    status: Literal["skipped", "unmarked"]


class ProfileFields(Schema):
    name: Text | None = None
    age: Annotated[int, Field(ge=1, le=130)] | None = None
    birth_year: Annotated[int, Field(ge=1900)] | None = None
    sex: Text | None = None
    goal: Text | None = None
    preferences: list[Text] | None = None
    allergies: list[Text] | None = None
    activity_level: Text | None = None
    equipment: list[Text] | None = None
    training_days: list[Annotated[int, Field(ge=0, le=6)]] | None = None
    days_per_week: Annotated[int, Field(ge=1, le=7)] | None = None
    duration_minutes: Annotated[int, Field(ge=1, le=180)] | None = None
    experience: Text | None = None
    restrictions: list[Text] | None = None
    life_stage: Literal["adult", "pregnant", "breastfeeding", "minor"] | None = None
    timezone: Text | None = None


class Validity(Schema):
    start: date
    end: date


class ProfilePatch(Schema):
    changes: ProfileFields
    validity: Validity | None = None


class MealItemReference(Schema):
    id: UUID
    version: Version


class MealItems(Schema):
    items: list[MealItemReference] = Field(min_length=1, max_length=100)


class MealMove(MealItems):
    local_date: date


class MealCopy(MealItems):
    local_date: date
    meal_type: Meal


class DeleteResource(Schema):
    resource_type: Literal["measurement", "meal_item", "workout_session"]


class Undo(Schema):
    operation_id: UUID
    expected_resource_version: Version | None = None


class NutritionPlan(Schema):
    kcal: Positive
    protein: NonNegative
    carbs: NonNegative
    fat: NonNegative
    rationale: Text
    assumptions: list[Text] = Field(default_factory=list, max_length=12)


class Exercise(Schema):
    name: Text
    sets: Annotated[int, Field(ge=1, le=30)] | None = None
    reps: Annotated[int, Field(ge=1, le=250)] | None = None
    minutes: Positive | None = None
    rest_seconds: Annotated[int, Field(ge=0, le=600)] = 0
    equipment: list[Text] = Field(default_factory=list)


class TrainingDay(Schema):
    date: date
    goal: Text
    warmup: Text
    duration_minutes: Annotated[int, Field(ge=1, le=180)]
    exercises: list[Exercise] = Field(min_length=1, max_length=15)
    notes: Text | None = None


class WorkoutPlan(Schema):
    start: date
    end: date
    days: list[TrainingDay] = Field(min_length=1, max_length=7)
    assumptions: list[Text] = Field(default_factory=list, max_length=12)
    restrictions: list[Text] = Field(default_factory=list, max_length=12)


class DraftCreate(Schema):
    kind: PlanKind
    content: NutritionPlan | WorkoutPlan
    effective_from: date
    base_schedule_version: Annotated[int, Field(ge=0)]
    accepted_assumptions: bool = False


class DraftPatch(Schema):
    changes: NutritionPlan | WorkoutPlan
    base_schedule_version: Annotated[int, Field(ge=0)]
    exercise_date: date | None = None
    exercise_index: Annotated[int, Field(ge=1, le=15)] | None = None


class DraftRestore(Schema):
    effective_from: date
    base_schedule_version: Annotated[int, Field(ge=0)]


class Confirm(Schema):
    base_schedule_version: Annotated[int, Field(ge=0)]


class WorkoutLog(Schema):
    status: TrainingStatus
    duration_minutes: Annotated[int, Field(ge=0, le=600)] | None = None
    feeling: Text | None = None


class WorkoutCreate(WorkoutLog):
    local_date: date | None = None
    occurred_at: datetime | None = None
    description: Text


class Memory(Schema):
    content: Text
    valid_from: date | None = None
    valid_to: date | None = None


class ReviewPeriod(Schema):
    start: date
    end: date


class ReviewSave(Schema):
    period: ReviewPeriod
    content: Text | None = None
    window_fingerprint: str
    snapshot: dict


class Empty(Schema):
    pass


PAYLOADS = {
    "profile.patch": ProfilePatch,
    "measurement.create": MeasureCreate,
    "measurement.update": MeasurePatch,
    "meal_item.create": Food,
    "meal_item.update": FoodPatch,
    "meal_item.set_estimate": Estimate,
    "meal_item.estimate_failed": EstimateFailure,
    "meal.status.set": MealStatus,
    "meal.delete": MealItems,
    "meal.move": MealMove,
    "meal.copy": MealCopy,
    "record.delete": DeleteResource,
    "operation.undo": Undo,
    "draft.create": DraftCreate,
    "draft.patch": DraftPatch,
    "draft.restore": DraftRestore,
    "draft.refresh": Empty,
    "draft.adopt": Confirm,
    "draft.discard": Empty,
    "workout_session.create": WorkoutCreate,
    "workout_log.upsert": WorkoutLog,
    "memory.propose": Memory,
    "memory.confirm": Empty,
    "memory.patch": Memory,
    "memory.delete": Empty,
    "reminder.dismiss": Empty,
    "review.save": ReviewSave,
    "review.request": ReviewPeriod,
    "meal_item.retry_estimate": Empty,
}
