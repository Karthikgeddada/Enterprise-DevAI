"""Phase 4 run lifecycle: interrupted-run resume and retention pruning.

No network, no real DB dials (SQLite in a tmp dir), LLM calls faked.
"""
import time

import pytest

from services import generation_service as gs
from services import run_store
from services.failure_cause import CAUSE_INTERRUPTED, USER_MESSAGES


@pytest.fixture()
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("RUNS_DB", str(tmp_path / "runs.db"))
    run_store.reset_broken()
    gs._runs.clear()
    yield run_store
    gs._runs.clear()


def test_rehydrate_interrupted_run(store):
    """A non-terminal run on disk becomes failed/interrupted and the
    terminal state is persisted back so history never shows a phantom."""
    store.save("intr", "generating_code", ["halfway"],
               [{"path": "main.py", "content": "print('wip')\n"}],
               "build a resume feature now", started_at=time.time())
    run = gs._load("intr")
    assert run["status"] == "failed"
    assert run["failure_cause"] == CAUSE_INTERRUPTED
    assert run["failure_message"] == USER_MESSAGES[CAUSE_INTERRUPTED]
    assert run["files"]  # kept - resume works from them
    # persisted: a fresh load straight from the store sees the terminal state
    gs._runs.clear()
    again = run_store.load("intr")
    assert again["status"] == "failed"
    assert again["failure_cause"] == CAUSE_INTERRUPTED


def test_terminal_runs_are_not_marked_interrupted(store):
    store.save("done", "completed", ["ok"], [{"path": "a.py", "content": "x = 1\n"}],
               "build a thing now please")
    run = gs._load("done")
    assert run["status"] == "completed"
    assert run["failure_cause"] is None


def test_continue_from_failed_interrupted_run(store, monkeypatch):
    """The resume path: start_generation accepts a failed base that has
    files (interrupted runs), same as a completed one."""
    import asyncio

    store.save("intr2", "generating_code", ["half"],
               [{"path": "main.py", "content": "print('wip')\n"}],
               "build a resume feature now", started_at=time.time())
    gs._load("intr2")  # marks interrupted

    async def fake_pipeline(run_id, prompt, base_files):
        assert base_files, "interrupted base files must seed the run"
        gs._runs[run_id]["status"] = "completed"
        gs._runs[run_id]["files"] = base_files

    monkeypatch.setattr(gs, "_run_pipeline", fake_pipeline)

    run_id = asyncio.run(
        gs.start_generation("continue the interrupted build now", base_run_id="intr2"))
    assert run_id in gs._runs
    assert gs._runs[run_id]["base_run_id"] == "intr2"  # recorded for /diff
    assert gs._runs[run_id]["files"]


def test_prune_expired_deletes_only_old_runs(store):
    now = time.time()
    store.save("old", "completed", ["x"], [], "build an old thing now")
    store.save("new", "completed", ["x"], [], "build a new thing now")
    # Backdate 'old' by 40 days via the store itself (updated_at is set on
    # save; nudge it directly in SQLite to simulate the passage of time).
    conn = store._connect()
    conn.execute("UPDATE runs SET updated_at = ? WHERE run_id = 'old'", (now - 40 * 86400,))
    conn.commit()
    conn.close()

    deleted = store.prune_expired(30)
    assert deleted == 1
    assert store.load("old") is None
    assert store.load("new") is not None
    # disabled retention is a no-op
    assert store.prune_expired(0) == 0
