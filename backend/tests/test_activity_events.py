"""Unit tests for the Genie-style agent activity feed.

Covers the structured activity emitters in services.generation_service
(thoughts / file events / tool begin-end pairing) and the round-trip of
activity through services.run_store (SQLite persistence).
"""
import importlib
import os
import tempfile

import pytest


# ---------------------------------------------------------------- fixtures

@pytest.fixture()
def gs(tmp_path, monkeypatch):
    """generation_service with a fresh, isolated in-memory run store.

    RUNS_DB points the persistence layer at a throwaway SQLite file so the
    tests never touch the real data/runs.db.
    """
    import services.generation_service as mod
    importlib.reload(mod)
    monkeypatch.setenv("RUNS_DB", str(tmp_path / "runs.db"))
    monkeypatch.setattr(mod, "_runs", {})
    return mod


@pytest.fixture()
def rs(tmp_path, monkeypatch):
    """run_store pointed at a throwaway SQLite file, freshly reloaded."""
    import services.run_store as mod
    monkeypatch.setenv("RUNS_DB", str(tmp_path / "runs.db"))
    return importlib.reload(mod)


# ------------------------------------------------------- activity emitters

class TestActivityEmitters:
    def test_add_activity_appends_ts_and_persists(self, gs, tmp_path):
        import services.run_store as run_store
        importlib.reload(run_store)
        gs._runs["r1"] = {"status": "starting", "logs": [], "files": []}
        gs._add_activity("r1", {"type": "thought", "text": "hello"})
        acts = gs._runs["r1"]["activity"]
        assert len(acts) == 1
        assert acts[0]["type"] == "thought"
        assert acts[0]["text"] == "hello"
        assert isinstance(acts[0]["ts"], float)
        # The event must also survive persistence (round-trip). Hot-path
        # writes are coalesced onto the background writer, so drain first.
        gs._flush_persistence()
        assert run_store.load("r1")["activity"][0]["text"] == "hello"

    def test_add_activity_ignores_unknown_run(self, gs):
        gs._add_activity("ghost", {"type": "thought", "text": "x"})  # no raise

    def test_tool_begin_end_pairing(self, gs):
        gs._runs["r2"] = {"status": "testing", "logs": [], "files": []}
        gs._tool_begin("r2", "Generating test suite")
        evs = gs._runs["r2"]["activity"]
        assert len(evs) == 1 and evs[0]["status"] == "running"
        gs._tool_end("r2", "Generating test suite", "done", "3 test file(s)")
        assert len(evs) == 1
        assert evs[0]["status"] == "done"
        assert evs[0]["detail"] == "3 test file(s)"
        assert "ended_ts" in evs[0]

    def test_tool_end_without_begin_appends_done_event(self, gs):
        gs._runs["r3"] = {"status": "x", "logs": [], "files": []}
        gs._tool_end("r3", "Orphan stage", "done", "ok")
        evs = gs._runs["r3"]["activity"]
        assert len(evs) == 1 and evs[0]["status"] == "done"

    def test_tool_end_matches_only_running_event_with_label(self, gs):
        gs._runs["r4"] = {"status": "x", "logs": [], "files": []}
        gs._tool_begin("r4", "Stage A")
        gs._tool_begin("r4", "Stage B")
        gs._tool_end("r4", "Stage B", "done", "b done")
        evs = gs._runs["r4"]["activity"]
        assert evs[0]["status"] == "running"   # Stage A untouched
        assert evs[1]["status"] == "done"      # Stage B closed

    def test_file_events_created_and_edited(self, gs):
        gs._runs["r5"] = {"status": "generating_code", "logs": [], "files": [], "activity": []}
        raw = [
            {"path": "app.py", "content": "print('hi')"},
            {"path": "app.py", "content": "print('hi')", "action": "modify"},
            # _sanitize_path strips traversal segments (".."), so this is
            # emitted as "escape.py" — consistent with _sanitize_files.
            {"path": "../escape.py", "content": "kept as escape.py"},
            {"path": "", "content": "nope"},              # empty: dropped
            "not-a-dict",
        ]
        n = gs._file_events("r5", raw)
        evs = [e for e in gs._runs["r5"]["activity"] if e["type"] == "file"]
        assert n == 3
        assert (evs[0]["action"], evs[0]["path"]) == ("created", "app.py")
        assert (evs[1]["action"], evs[1]["path"]) == ("edited", "app.py")
        assert (evs[2]["action"], evs[2]["path"]) == ("created", "escape.py")

    def test_file_events_non_list_returns_zero(self, gs):
        gs._runs["r6"] = {"status": "x", "logs": [], "files": [], "activity": []}
        assert gs._file_events("r6", None) == 0
        assert gs._file_events("r6", "garbage") == 0
        assert gs._runs["r6"]["activity"] == []


# ------------------------------------------------- run_store round-trip

class TestRunStoreActivityPersistence:
    def test_save_load_activity_roundtrip(self, rs):
        activity = [
            {"ts": 1.0, "type": "thought", "text": "Thinking..."},
            {"ts": 2.0, "type": "file", "action": "created", "path": "main.py"},
            {"ts": 3.0, "type": "tool", "label": "Testing", "status": "done",
             "detail": "ok"},
        ]
        rs.save("run-a", "completed", ["done"], [{"path": "main.py", "content": "x"}],
                prompt="p", started_at=1.0, completed_at=2.0, activity=activity)
        data = rs.load("run-a")
        assert data["activity"] == activity

    def test_save_without_activity_keeps_existing(self, rs):
        rs.save("run-b", "running", ["l"], [], activity=[{"type": "thought", "text": "t"}])
        # A later save that omits activity must not wipe the stored feed.
        rs.save("run-b", "completed", ["done"], [], activity=None)
        assert rs.load("run-b")["activity"] == [{"type": "thought", "text": "t"}]

    def test_load_activity_defaults_to_empty_list(self, rs):
        rs.save("run-c", "completed", ["l"], [], activity=[])
        assert rs.load("run-c")["activity"] == []

    def test_activity_column_migration_on_old_db(self, rs, tmp_path):
        """A pre-activity database (no activity column) must migrate cleanly."""
        import sqlite3
        db_path = str(tmp_path / "legacy.db")
        conn = sqlite3.connect(db_path)
        conn.execute(
            """CREATE TABLE runs (run_id TEXT PRIMARY KEY, status TEXT NOT NULL,
               logs TEXT NOT NULL, files TEXT NOT NULL,
               prompt TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL)"""
        )
        conn.execute(
            "INSERT INTO runs VALUES ('legacy', 'completed', '[]', '[]', '', 1.0)")
        conn.commit()
        conn.close()

        import services.run_store as mod
        mod.__dict__.clear() if False else None  # keep module object intact
        import importlib
        os.environ["RUNS_DB"] = db_path
        importlib.reload(mod)
        data = mod.load("legacy")
        assert data is not None
        assert data["activity"] == []
        # And saving still works after the migration.
        mod.save("legacy", "completed", ["x"], [], activity=[{"type": "thought", "text": "t"}])
        assert mod.load("legacy")["activity"][0]["text"] == "t"


# ------------------------------------------------- pipeline integration

class TestPipelineEmitsActivity:
    @staticmethod
    def _patch_agents(gs, monkeypatch, coder_failure=False):
        import asyncio

        async def fake_requirement(prompt):
            return {"summary": "s"}

        async def fake_architect(prompt, req):
            if coder_failure:
                raise RuntimeError("llm down")
            return "arch text"

        def fake_arch_files(text):
            return []

        async def fake_coder(**kwargs):
            return [
                {"path": "app.py", "content": "print('hi')"},
                {"path": "app.py", "content": "print('hi!')", "action": "modify"},
            ]

        async def fake_reviewer(files):
            return "ok"

        async def fake_debugger(files, review):
            return []

        async def fake_tester(files):
            return [{"path": "tests/test_app.py",
                     "content": "def test_x():\n    assert True"}]

        async def fake_docs(files, req):
            return [{"path": "README.md", "content": "# demo"}]

        async def fake_packager(payload):
            return None

        monkeypatch.setattr(gs, "requirement_agent", fake_requirement)
        monkeypatch.setattr(gs, "architect_agent", fake_architect)
        monkeypatch.setattr(gs, "architecture_files", fake_arch_files)
        monkeypatch.setattr(gs, "coder_agent", fake_coder)
        monkeypatch.setattr(gs, "reviewer_agent", fake_reviewer)
        monkeypatch.setattr(gs, "debugger_agent", fake_debugger)
        monkeypatch.setattr(gs, "tester_agent", fake_tester)
        monkeypatch.setattr(gs, "documentation_agent", fake_docs)
        monkeypatch.setattr(gs, "packager_agent", fake_packager)

    def test_custom_pipeline_emits_full_feed(self, gs, monkeypatch):
        import asyncio
        self._patch_agents(gs, monkeypatch)
        gs._runs["run-e2e"] = {"status": "starting", "logs": [], "files": [],
                               "activity": [], "prompt": "build demo",
                               "started_at": 1.0}
        asyncio.run(gs._run_custom_pipeline("run-e2e", "build demo"))

        run = gs._runs["run-e2e"]
        assert run["status"] == "completed"
        acts = run["activity"]

        # Every log line is mirrored as a thought.
        thoughts = [e for e in acts if e["type"] == "thought"]
        assert len(thoughts) == len(run["logs"])
        assert len(thoughts) > 0

        # All stage tool rows opened and closed as done.
        tools = {e["label"]: e for e in acts if e["type"] == "tool"}
        for label in ("Analyzing requirements", "Designing architecture",
                      "Writing project files", "Reviewing code",
                      "Applying self-heal fixes", "Generating test suite",
                      "Writing documentation", "Packaging project"):
            assert label in tools, f"missing tool row: {label}"
            assert tools[label]["status"] == "done", label

        # File badges: coder output + tests + docs.
        file_pairs = [(e["action"], e["path"]) for e in acts if e["type"] == "file"]
        assert ("created", "app.py") in file_pairs
        assert ("created", "tests/test_app.py") in file_pairs
        assert ("created", "README.md") in file_pairs

    def test_failed_pipeline_marks_running_tool_failed(self, gs, monkeypatch):
        import asyncio
        self._patch_agents(gs, monkeypatch, coder_failure=True)
        gs._runs["run-err"] = {"status": "starting", "logs": [], "files": [],
                               "activity": [], "prompt": "p", "started_at": 1.0}
        asyncio.run(gs._run_custom_pipeline("run-err", "p"))

        run = gs._runs["run-err"]
        assert run["status"] == "failed"
        running = [e for e in run["activity"] if e["type"] == "tool"]
        assert running and all(e["status"] != "running" for e in running)
        assert any(e["status"] == "failed" and "llm down" in e.get("detail", "")
                   for e in running)


# ------------------------------------- agent-internal events + checking

class TestAgentInternalEvents:
    """Events emitted from INSIDE an agent (via services.activity) must land
    in the run's activity feed when the pipeline set the emitter."""

    def test_emitter_delivers_agent_internal_events(self, gs, monkeypatch):
        import asyncio
        from services import activity
        from tests.test_activity_events import TestPipelineEmitsActivity
        self._patch = TestPipelineEmitsActivity._patch_agents

        calls = []

        async def fake_requirement(prompt):
            # Simulate what the real coder now does: report from inside.
            activity.thought("agent-internal thought")
            activity.tool_begin("Thinking · fake/model")
            activity.tool_end("Thinking · fake/model", "done", "12ms · fake/model")
            return {"summary": "s"}

        self._patch(gs, monkeypatch)
        monkeypatch.setattr(gs, "requirement_agent", fake_requirement)
        gs._runs["run-ai"] = {"status": "starting", "logs": [], "files": [],
                              "activity": [], "prompt": "p", "started_at": 1.0}
        asyncio.run(gs._run_pipeline("run-ai", "p"))  # full dispatch: sets emitter

        acts = gs._runs["run-ai"]["activity"]
        assert any(e.get("type") == "thought" and e.get("text") == "agent-internal thought"
                   for e in acts)
        tools = {(e["label"], e["status"]): e for e in acts if e["type"] == "tool"}
        assert tools[("Thinking · fake/model", "done")]["detail"] == "12ms · fake/model"

    def test_helpers_are_noops_without_emitter(self):
        from services import activity
        activity.thought("x")          # must not raise
        activity.tool_begin("y")
        activity.tool_end("y", "done", "z")


class TestCheckingCodeStep:
    @staticmethod
    def _run(gs, monkeypatch, passed=True, errors=None, warnings=None, boom=False):
        import asyncio
        import services.validation_service as vs
        from tests.test_activity_events import TestPipelineEmitsActivity
        TestPipelineEmitsActivity._patch_agents(gs, monkeypatch)

        class FakeResult:
            def __init__(self):
                self.passed = passed and not boom
                self.errors = [] if (passed or boom) else (errors or ["e1"])
                self.warnings = [] if (passed or boom) else (warnings or ["w1"])

        class FakeValidator:
            def __init__(self):
                if boom:
                    raise RuntimeError("validator down")

            def run_static_validation(self, project_id, files):
                return FakeResult()

        monkeypatch.setattr(vs, "ValidationService", FakeValidator)
        gs._runs["run-ck"] = {"status": "starting", "logs": [], "files": [],
                              "activity": [], "prompt": "p", "started_at": 1.0}
        asyncio.run(gs._run_custom_pipeline("run-ck", "p"))
        return gs._runs["run-ck"]

    def test_passing_checks_shown_as_done(self, gs, monkeypatch):
        run = self._run(gs, monkeypatch, passed=True)
        assert run["status"] == "completed"
        row = [e for e in run["activity"]
               if e["type"] == "tool" and e["label"] == "Checking code"]
        assert row and row[0]["status"] == "done"
        assert row[0]["detail"] == "All static checks passed"

    def test_failing_checks_shown_as_failed(self, gs, monkeypatch):
        run = self._run(gs, monkeypatch, passed=False)
        assert run["status"] == "completed"  # advisory: run still completes
        row = [e for e in run["activity"]
               if e["type"] == "tool" and e["label"] == "Checking code"]
        assert row and row[0]["status"] == "failed"
        assert "1 error(s)" in row[0]["detail"] and "1 warning(s)" in row[0]["detail"]

    def test_validator_crash_never_fails_run(self, gs, monkeypatch):
        run = self._run(gs, monkeypatch, boom=True)
        assert run["status"] == "completed"
        row = [e for e in run["activity"]
               if e["type"] == "tool" and e["label"] == "Checking code"]
        assert row and row[0]["status"] == "done"
        assert "Checks skipped" in row[0]["detail"]
