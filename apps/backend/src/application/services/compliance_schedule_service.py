"""Shared validation and UTC calendar for persisted compliance schedules."""

from datetime import datetime, timedelta

# Both the scheduler and the creation form must use the same clause maps.
FRAMEWORK_KEYS = {
    "EU_AI_ACT": "EUAIA",
    "ISO_IEC_42001": "ISO42001",
    "NIST_AI_RMF": "NISTRMF",
    "IEEE_7000": "IEEEAI",
}


def next_occurrence(frequency: str, now: datetime) -> datetime:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if frequency == "daily":
        return midnight + timedelta(days=1)
    if frequency == "weekly":
        return midnight + timedelta(days=7 - midnight.weekday())
    if frequency == "monthly":
        return (midnight.replace(day=1) + timedelta(days=32)).replace(day=1)
    raise ValueError("Unknown compliance schedule frequency")


def schedule_filters(value: dict | None) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict) or value.keys() - {"model_id", "bias_severity"}:
        raise ValueError("Only model_id and bias_severity filters are supported")
    if "model_id" in value and (not isinstance(value["model_id"], str) or not value["model_id"].strip()):
        raise ValueError("model_id must identify a registered system")
    if "bias_severity" in value and value["bias_severity"] not in ("low", "medium", "high", "critical"):
        raise ValueError("Invalid bias_severity")
    return value
