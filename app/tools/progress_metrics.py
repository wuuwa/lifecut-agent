from datetime import date

from pydantic import BaseModel

from app.core.schemas import ProgressMetrics
from app.tools.base import BaseTool


class ProgressMetricsInput(BaseModel):
    daily_logs: list[dict]


class ProgressMetricsOutput(ProgressMetrics):
    pass

def calculate_progress_metrics(
    daily_logs: list[dict],
) -> ProgressMetrics:
    log_days = len(daily_logs)

    weight_logs = [
        item
        for item in daily_logs
        if item.get("weight_kg") is not None and item.get("date")
    ]
    weight_logs = sorted(weight_logs, key=lambda item: item["date"])

    weight_entries = len(weight_logs)

    if weight_entries < 2:
        return ProgressMetrics(
            log_days=log_days,
            weight_entries=weight_entries,
            trend="insufficient_data",
            data_quality="insufficient",
        )

    start_item = weight_logs[0]
    latest_item = weight_logs[-1]

    start_date = date.fromisoformat(start_item["date"])
    latest_date = date.fromisoformat(latest_item["date"])
    period_days = (latest_date - start_date).days

    start_weight = float(start_item["weight_kg"])
    latest_weight = float(latest_item["weight_kg"])
    weight_change = latest_weight - start_weight

    if period_days == 0:
        return ProgressMetrics(
            log_days=log_days,
            weight_entries=weight_entries,
            start_weight_kg=start_weight,
            latest_weight_kg=latest_weight,
            weight_change_kg=weight_change,
            period_days=period_days,
            weekly_rate_kg=None,
            trend="insufficient_data",
            data_quality="preliminary",
        )

    if weight_entries < 3 or period_days < 7:
        return ProgressMetrics(
            log_days=log_days,
            weight_entries=weight_entries,
            start_weight_kg=start_weight,
            latest_weight_kg=latest_weight,
            weight_change_kg=weight_change,
            period_days=period_days,
            weekly_rate_kg=None,
            trend="insufficient_data",
            data_quality="preliminary",
        )

    weekly_rate = weight_change / period_days * 7

    if weekly_rate < -0.1:
        trend = "decreasing"
    elif weekly_rate <= 0.1:
        trend = "stable"
    else:
        trend = "increasing"

    return ProgressMetrics(
        log_days=log_days,
        weight_entries=weight_entries,
        start_weight_kg=start_weight,
        latest_weight_kg=latest_weight,
        weight_change_kg=weight_change,
        period_days=period_days,
        weekly_rate_kg=weekly_rate,
        trend=trend,
        data_quality="reliable",
    )

class ProgressMetricsTool(BaseTool):
    name = "progress_metrics_tool"
    description = "根据历史打卡计算体重变化、周期和趋势指标"
    input_model = ProgressMetricsInput
    output_model = ProgressMetricsOutput
    risk_level = "medium"
    allowed_agents = {"progress_agent"}
    idempotent = True

    def execute(self, **kwargs) -> dict:
        metrics = calculate_progress_metrics(
            daily_logs=kwargs["daily_logs"]
        )
        return metrics.model_dump()
