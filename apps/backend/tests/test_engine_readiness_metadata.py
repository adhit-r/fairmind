"""Readiness declarations must refer to inputs and methods the engine actually exposes."""

from src.application.services.eval_engines import ALTERNATES, REGISTRY


def test_readiness_metadata_matches_engine_methods():
    for engine in (*REGISTRY.values(), *ALTERNATES.values()):
        if engine.judge_fallback:
            assert engine.file_judge or engine.judge, engine.id
        if engine.needs_system_prompt:
            assert engine.live == "target", engine.id
        if engine.one_of:
            choices = set(engine.one_of)
            assert len(choices) >= 2, engine.id
            # Slots can be skipped on a platform connection. Settings apply to both methods.
            assert any(choices <= {item.name for item in inputs if not item.required}
                       for inputs in (engine.slots, engine.params)), engine.id
