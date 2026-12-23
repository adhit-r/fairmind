"""Preflight a browser run without executing the engine, contacting a provider or predicting its verdict."""

from typing import Any, Literal, NamedTuple, NotRequired, TypedDict

from src.application.services.eval_engines.common import Engine
from src.application.services.eval_engines.suites import SECTORS

JudgeStatus = Literal["missing", "incomplete", "disabled", "unreadable", "untested", "failed", "tested", "server"]


class TraceGap(NamedTuple):
    reason: str
    upload: str | None = None  # a reference file can replace missing history, never missing current data


class SystemSetup(TypedDict):
    kind: str | None
    can_run: bool
    judge: JudgeStatus
    calls_system: bool
    via_runner: bool
    has_prompt: bool
    has_purpose: bool
    target_issue: str | None
    live_runs: bool
    traces: dict[str, TraceGap | None]
    platform: bool
    platform_issue: str | None
    fairmind_data: frozenset[str]
    recorded: NotRequired[set[str]]
    replay: NotRequired[bool]



JUDGE_ACTION = {
    "missing": "Set a judge model in AI provider settings.",
    "incomplete": "Choose a judge model in AI provider settings.",
    "disabled": "Enable the judge in AI provider settings.",
    "unreadable": "Repair the saved judge connection in AI provider settings.",
    "untested": "Test the saved judge connection in AI provider settings.",
    "failed": "The judge connection test failed. Retest the provider.",
}


def _judge_use(engine, way):
    if engine.live:
        return "required"
    # A platform-only engine reads an exported snapshot through the same function.
    uses_model = engine.judge if way == "platform" or engine.run is None else engine.file_judge
    if not uses_model:
        return None
    return engine.judge_fallback or "required"


def _input_needed(engine: Engine, way: str, setup: SystemSetup):
    ev = engine.id
    if way == "fairmind_data" and ev not in setup.get("fairmind_data", ()):
        return "Add the missing FairMind records or upload a file."
    if way in ("files", "calls_system"):
        if ev in SECTORS:
            if not set(SECTORS[ev]).issubset(setup.get("recorded", ())):
                return "Add the missing component results or upload the inputs."
        required = [s.label for s in engine.slots if s.required]
        if required:
            action = "Upload the exported" if engine.run is None else "Upload"
            return action + " " + ", ".join(required) + "."
    settings = [p.label for p in engine.params if p.required]
    if settings:
        return "Set " + ", ".join(settings) + "."
    return None


def _method_readiness(engine: Engine, way: str, setup: SystemSetup):
    judge = _judge_use(engine, way)
    status = setup.get("judge", "missing")
    # Optional scans fall back only when the model is absent. An enabled broken provider still gets called.
    issues = []
    if judge and (judge != "optional" or status not in ("missing", "disabled")) and status in JUDGE_ACTION:
        issues.append(JUDGE_ACTION[status])
    if way == "platform" and setup.get("platform_issue"):
        issues.append(setup["platform_issue"])
    if way == "calls_system" or (way == "live_runs" and engine.live and setup.get("replay")):
        if setup.get("target_issue"):
            issues.append(setup["target_issue"])
    extra: dict[str, Any] = {}
    reason = _input_needed(engine, way, setup)
    if way == "live_runs":
        gap = setup.get("traces", {}).get(engine.id) if setup["live_runs"] else TraceGap("Send live runs for this system.")
        if gap:
            reason = gap.reason
            if gap.upload:
                extra["requiredUpload"] = gap.upload
            else:
                extra["missingTraceData"] = True
    if way == "calls_system":
        if engine.needs_system_prompt and setup.get("calls_system") and not setup.get("has_prompt"):
            issues.append("Add the system prompt to the connection.")
            extra["needsSystemPrompt"] = True
        if not setup.get("has_purpose") and any(s.name == "probes" and not s.required for s in engine.slots):
            reason = reason or "Add an intended use or supply probes."
            extra["needsProbeSource"] = True
    if engine.one_of:
        fields = {p.name: p.label for p in engine.params}
        if way == "files":
            fields.update({s.name: s.label for s in engine.slots})
        if all(name in fields for name in engine.one_of):
            extra["oneOf"] = list(engine.one_of)
            choice = " or ".join(fields[name].lower() for name in engine.one_of)
            action = "Set" if any(p.name in engine.one_of for p in engine.params) else "Upload"
            reason = " ".join(filter(None, (reason, f"{action} {choice}.")))
    if issues:
        return {"state": "connection", "reason": " ".join(issues), "judge": judge, **extra}
    return {"state": "input" if reason else "ready", "reason": reason, "judge": judge, **extra}


def readiness(fit: str, engines: dict[str, Engine], setup: SystemSetup) -> dict[str, Any]:
    """Choose a usable method first, then one that only needs input. Prefer a present source at equal cost."""
    if not engines:
        return {"readiness": "derived", "readinessReason": None, "preferredWay": None}
    methods = {way: _method_readiness(engine, way, setup) for way, engine in engines.items()}

    def rank(way):
        cost = {"ready": 0, "input": 1, "connection": 2}[methods[way]["state"]]
        available = setup.get(way, True)
        if way == "fairmind_data":
            available = engines[way].id in setup.get("fairmind_data", ())
        # Only calls_system supports opening a missing connection for setup in the form.
        # A trace that cannot be completed here must not displace a usable upload or setup action.
        blocked_source = methods[way].get("missingTraceData", False) or (way != "calls_system" and not available)
        return blocked_source, cost, not available

    preferred = min(methods, key=rank)
    state, reason = methods[preferred]["state"], methods[preferred]["reason"]
    if fit == "other":
        state, reason = "other", "Designed for another kind of system."
    elif not setup.get("can_run", True):
        state, reason = "other", "Your role cannot run evaluations."
    elif fit == "unknown":
        state, reason = "input", "Choose the system kind."
    return {
        "readiness": state, "readinessReason": reason, "preferredWay": preferred,
        "methodReadiness": methods, "canRun": setup.get("can_run", True),
        **({"judgeStatus": setup["judge"]} if "judge" in setup and any(m["judge"] for m in methods.values()) else {}),
    }
