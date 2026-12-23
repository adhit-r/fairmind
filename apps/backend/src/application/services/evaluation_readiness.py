"""Preflight a browser run without executing the engine, contacting a provider or predicting its verdict."""

from typing import Any

from src.application.services.eval_engines.suites import SECTORS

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
    if engine.id == "EV-SEC-21":
        return "optional"  # pattern scanning still gives a verdict
    if engine.id == "EV-DEV-01":
        return "limited"  # keywords can find omissions, but cannot prove a pass
    return "required"


def _input_needed(engine, way, setup):
    ev = engine.id
    if way == "live_runs":
        reason = setup.get("traces", {}).get(ev)
        if reason or not setup["live_runs"]:
            return reason or "Send live runs for this system."
    if way == "fairmind_data" and ev not in setup.get("fairmind_data", ()):
        return "Add the missing FairMind records or upload a file."
    if way in ("files", "calls_system"):
        if ev in SECTORS:
            if not set(SECTORS[ev]).issubset(setup.get("recorded", ())):
                return "Add the missing component results or upload the inputs."
        required = [s.label for s in engine.slots if s.required]
        if required:
            return "Upload " + ", ".join(required) + "."
    settings = [p.label for p in engine.params if p.required]
    if settings:
        return "Set " + ", ".join(settings) + "."
    return None


def _method(engine, way, setup):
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
    extra = {}
    reason = _input_needed(engine, way, setup)
    if way == "calls_system":
        if engine.id == "EV-SEC-04" and setup.get("calls_system") and not setup.get("has_prompt"):
            issues.append("Add the system prompt to the connection.")
            extra["needsSystemPrompt"] = True
        if not setup.get("has_purpose") and any(s.name == "probes" and not s.required for s in engine.slots):
            reason = reason or "Add an intended use or supply probes."
            extra["needsProbeSource"] = True
    if engine.id == "EV-SEC-14" and way == "files":
        reason = "Upload a model or a manifest."
        extra["oneOf"] = ["model", "manifest"]
    if engine.id == "EV-SEC-18":
        reason = "Set approved agents or approved MCP hosts."
        extra["oneOf"] = ["approved_agents", "approved_mcp_hosts"]
    if issues:
        return {"state": "connection", "reason": " ".join(issues), "judge": judge, **extra}
    return {"state": "input" if reason else "ready", "reason": reason, "judge": judge, **extra}


def readiness(fit: str, engines: dict[str, Any], setup: dict[str, Any]) -> dict[str, Any]:
    """Choose a usable method first, then one that only needs input. Prefer a present source at equal cost."""
    if not engines:
        return {"readiness": "derived", "readinessReason": None, "preferredWay": None}
    methods = {way: _method(engine, way, setup) for way, engine in engines.items()}

    def rank(way):
        cost = {"ready": 0, "input": 1, "connection": 2}[methods[way]["state"]]
        available = setup.get(way, True)
        if way == "fairmind_data":
            available = engines[way].id in setup.get("fairmind_data", ())
        return cost, not available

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
