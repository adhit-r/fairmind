"""Timed sweeps run once across workers (audit C2): a second holder skips."""

import asyncio

import pytest

from api.main import _exclusively


@pytest.mark.asyncio
async def test_a_sweep_already_running_elsewhere_is_skipped():
    started, release = asyncio.Event(), asyncio.Event()
    runs = []

    async def slow():
        runs.append("first")
        started.set()
        await release.wait()

    async def quick():
        runs.append("second")

    first = asyncio.create_task(_exclusively(4242, slow))
    await started.wait()
    assert await _exclusively(4242, quick) is False  # lock held by the first
    release.set()
    assert await first is True
    assert await _exclusively(4242, quick) is True  # released after the sweep
    assert runs == ["first", "second"]


@pytest.mark.asyncio
async def test_restart_and_failed_attempt_respect_the_last_success():
    from sqlalchemy import text
    from database.connection import db_manager

    key = 724201
    calls = []

    async def run():
        calls.append(key)

    async def failed():
        raise RuntimeError("retry me")

    with pytest.raises(RuntimeError, match="retry me"):
        await _exclusively(key, failed, interval=3600)
    assert await _exclusively(key, run, interval=3600)
    assert not await _exclusively(key, run, interval=3600)
    with db_manager.engine.begin() as conn:
        conn.execute(text("UPDATE periodic_sweeps SET last_success_at = now() - interval '2 hours' WHERE lock_key = :key"), {"key": key})
    assert await _exclusively(key, run, interval=3600)
    assert calls == [key, key]


@pytest.mark.asyncio
@pytest.mark.parametrize("loop", ["_policy_alert_loop", "_autopilot_loop", "_task_reminder_loop", "_discovery_loop"])
async def test_periodic_work_checks_for_overdue_runs_before_sleeping(monkeypatch, loop):
    from api import main
    events = []
    stop = asyncio.Event()

    async def check(key, work, *, interval):
        events.append(interval)
        stop.set()

    monkeypatch.setattr(main, "_exclusively", check)
    await asyncio.wait_for(getattr(main, loop)(3600, stop), timeout=1)
    assert events == [3600]


@pytest.mark.asyncio
async def test_cancellation_during_lock_claim_waits_for_the_connection(monkeypatch):
    """Cancelling to_thread cannot stop a DB driver call already in flight."""
    import threading
    from database.connection import db_manager

    engine = db_manager.engine
    connect = engine.connect
    loop = asyncio.get_running_loop()
    claiming = asyncio.Event()
    resume = threading.Event()
    closed = threading.Event()
    key = 724202

    class PausedConnection:
        def __init__(self):
            self.conn = connect()

        def __getattr__(self, name):
            return getattr(self.conn, name)

        def execute(self, statement, *args, **kwargs):
            result = self.conn.execute(statement, *args, **kwargs)
            if "pg_try_advisory_lock" in str(statement):
                loop.call_soon_threadsafe(claiming.set)
                assert resume.wait(5)
            return result

        def close(self):
            closed.set()
            self.conn.close()

    async def unexpected_work():
        pytest.fail("A cancelled claim must never execute its work")

    with monkeypatch.context() as patch:
        patch.setattr(engine, "connect", PausedConnection)
        task = asyncio.create_task(_exclusively(key, unexpected_work))
        try:
            await asyncio.wait_for(claiming.wait(), timeout=3)
            task.cancel()
            await asyncio.wait({task}, timeout=0.1)
            assert not closed.is_set()
        finally:
            resume.set()
            with pytest.raises(asyncio.CancelledError):
                await task
    assert closed.is_set()
    from sqlalchemy import text

    with connect() as conn:
        assert not conn.execute(text(
            "SELECT 1 FROM pg_locks WHERE locktype='advisory' AND objid=:key "
            "AND database=(SELECT oid FROM pg_database WHERE datname=current_database())"
        ), {"key": key}).first()


@pytest.mark.asyncio
async def test_lifespan_drains_active_work_before_closing_services(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from api import main
    from api.routes import evaluation_runs
    from src.domain.compliance.services.compliance_automation_service import compliance_automation_service

    events = []
    begin = asyncio.Event()
    finish = asyncio.Event()

    async def noop(*args):
        pass

    async def check(key, work, *, interval):
        begin.set()
        await finish.wait()
        events.append("sweep")

    async def stop_scheduler():
        events.append("scheduler")

    async def close_db():
        events.append("db")

    monkeypatch.setattr(main.settings, "environment", "staging")
    for name in ("upload_dir", "database_dir", "model_cache_dir"):
        monkeypatch.setattr(main.settings, name, str(tmp_path / name))
    for name in ("autopilot", "discovery_check", "task_reminder", "system_assurance_schedule", "lifecycle_stage"):
        monkeypatch.setattr(main.settings, name + "_interval_seconds", 0)
    monkeypatch.setattr(main.settings, "policy_alert_interval_seconds", 3600)
    monkeypatch.setattr(main, "_exclusively", check)
    monkeypatch.setattr(evaluation_runs, "recover_abandoned_jobs", lambda engine: 0)
    monkeypatch.setattr(compliance_automation_service, "start_scheduler", noop)
    monkeypatch.setattr(compliance_automation_service, "stop_scheduler", stop_scheduler)
    monkeypatch.setattr(main, "init_cache", noop)
    monkeypatch.setattr(main, "close_cache", noop)
    monkeypatch.setattr(main, "init_database", noop)
    monkeypatch.setattr(main, "close_database", close_db)

    async def cycle(fail):
        async with main.lifespan(FastAPI()):
            await begin.wait()
            asyncio.get_running_loop().call_later(0.02, finish.set)
            if fail:
                raise ValueError("aborted lifespan")

    for fail in (False, True):
        events.clear()
        begin.clear()
        finish.clear()
        if fail:
            with pytest.raises(ValueError, match="aborted lifespan"):
                await asyncio.wait_for(cycle(fail), timeout=1)
        else:
            await asyncio.wait_for(cycle(fail), timeout=1)
        assert sorted(events[:2]) == ["scheduler", "sweep"]
        assert events[2:] == ["db"]
