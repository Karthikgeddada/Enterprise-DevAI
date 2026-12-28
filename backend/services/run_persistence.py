"""Single-writer persistence for run state.

Extracted from services.generation_service (Phase 2 structure work): the
pipeline mutates the in-memory run dict on every step and every change is
mirrored to services.run_store so runs survive worker restarts. All store
writes flow through ONE background writer thread:

- persist(run_id):  durable synchronous write; used at run start and at
  terminal states (once or twice per run, worth the short wait, and it
  makes persistence deterministic for callers that read straight from
  the store - tests, /export flows).
- persist_async(run_id):  coalesced hot-path write; never blocks the event
  loop. While a write for a run is queued or in flight, further changes
  just flag it dirty; the worker re-snapshots when it finishes, so
  intermediate states collapse into the next write. A restart mid-run
  fails the run on rehydration anyway, so at-most-one-write of lag is an
  acceptable checkpoint granularity.
- flush():  block until every queued write has landed (test/teardown).

The live run dict is attached once by generation_service at import time
(attach_runs); it is never rebound in production, so a shared reference
is safe.
"""
import contextlib
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from services import run_store

# The live run store, bound by attach_runs() at generation_service import.
# A plain dict is fine in production (generation_service never rebinds it);
# a callable is accepted so tests that swap the module-level dict (e.g.
# monkeypatch.setattr(gs, "_runs", {})) keep persistence working - the
# CURRENT binding is read at write time, not at attach time.
_runs_source: dict[str, dict[str, Any]] | Any = None


def attach_runs(source: "dict[str, dict[str, Any]] | Any") -> None:
    """Bind the live run dict, or a zero-arg callable returning it."""
    global _runs_source
    _runs_source = source


def _live_runs() -> dict[str, dict[str, Any]]:
    src = _runs_source
    if callable(src):
        return src()
    return src


def persist(run_id: str) -> None:
    """Mirror the live run dict to the store NOW, and return only when the
    write has landed.

    Routed through the same single writer thread as the coalesced writes
    (below), so an older queued snapshot can never overwrite this one.
    Used at run start and at terminal states - once or twice per run, worth
    the (short) wait, and it makes persistence deterministic for callers
    that need it (tests, /export flows reading straight from the store).
    """
    if _live_runs().get(run_id) is None:
        return
    _persist_exec.submit(_pwriter, run_id, True).result()


def persist_async(run_id: str) -> None:
    """Queue a coalesced store write; never blocks the event loop.

    The pipeline used to run a blocking DB write per log line / activity
    event - with Postgres that is a network round-trip per line on the
    event loop. While a write for this run is queued or in flight, further
    changes just flag it dirty; the worker re-snapshots when it finishes,
    so intermediate states collapse into the next write. A restart mid-run
    fails the run on rehydration anyway, so at-most-one-write of lag is
    an acceptable checkpoint granularity.
    """
    with _persist_lock:
        if run_id in _persist_pending:
            _persist_dirty.add(run_id)
            return
        _persist_pending.add(run_id)
    _persist_exec.submit(_pwriter, run_id)


def flush() -> None:
    """Block until every queued write has landed (test/teardown helper)."""
    _persist_exec.submit(lambda: None).result()


def _write_snapshot(run_id: str, run: dict[str, Any]) -> None:
    """Copy-then-write so concurrent list appends can never race the dump."""
    activity = run.get("activity")
    run_store.save(
        run_id, run["status"], list(run["logs"]),
        [dict(f) for f in run.get("files", [])],
        run.get("prompt", ""),
        started_at=run.get("started_at"),
        completed_at=run.get("completed_at"),
        activity=list(activity) if activity is not None else None,
        failure_cause=run.get("failure_cause"),
        failure_message=run.get("failure_message"),
        user_id=run.get("user_id"),
        base_run_id=run.get("base_run_id"),
        verification=run.get("verification"),
    )


def _pwriter(run_id: str, once: bool = False) -> None:
    """Writer body - runs only on the single writer thread.

    Snapshots are taken at write time (not queue time), so a queued write
    always persists state at least as fresh as anything queued before it.
    """
    while True:
        run = _live_runs().get(run_id)
        if run is not None:
            # run_store.save already never raises; this is belt and braces.
            with contextlib.suppress(Exception):
                _write_snapshot(run_id, run)
        with _persist_lock:
            if (not once and run_id in _persist_dirty and run_id in _live_runs()):
                _persist_dirty.discard(run_id)
                continue
            _persist_pending.discard(run_id)
            _persist_dirty.discard(run_id)
            return


# Single FIFO writer: serializes store writes (per-run ordering without
# per-run locks) and moves them off the event loop.
_persist_lock = threading.Lock()
_persist_pending: set = set()   # run_ids with a write queued or in flight
_persist_dirty: set = set()     # run_ids changed again while a write was in flight
_persist_exec = ThreadPoolExecutor(max_workers=1, thread_name_prefix="runstore")
