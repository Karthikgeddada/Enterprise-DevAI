"""Diff service: per-file unified diffs with correct change kinds and
line counts, plus the payload caps."""
from services.diff_service import MAX_DIFF_FILES, project_diff

BASE = [
    {"path": "same.py", "content": "a = 1\n"},
    {"path": "mod.py", "content": "b = 1\n"},
    {"path": "gone.py", "content": "c = 1\n"},
]
CUR = [
    {"path": "same.py", "content": "a = 1\n"},
    {"path": "mod.py", "content": "b = 2\nb2 = 3\n"},
    {"path": "new.py", "content": "d = 1\n"},
]


def test_change_kinds_and_counts():
    diffs = project_diff(BASE, CUR)
    by_path = {d["path"]: d for d in diffs}
    assert set(by_path) == {"mod.py", "gone.py", "new.py"}  # same.py omitted
    assert by_path["new.py"]["change"] == "added"
    assert by_path["new.py"]["additions"] == 1
    assert by_path["gone.py"]["change"] == "removed"
    assert by_path["gone.py"]["deletions"] == 1
    assert by_path["mod.py"]["change"] == "modified"
    assert by_path["mod.py"]["additions"] == 2
    assert by_path["mod.py"]["deletions"] == 1
    assert "b2 = 3" in by_path["mod.py"]["diff"]


def test_empty_and_identical():
    assert project_diff(None, None) == []
    assert project_diff(BASE, [dict(f) for f in BASE]) == []


def test_caps_at_max_files():
    many = [{"path": f"f{i}.py", "content": str(i)} for i in range(MAX_DIFF_FILES + 50)]
    diffs = project_diff([], many)
    assert len(diffs) == MAX_DIFF_FILES


def test_diff_endpoint_flow():
    """API-level: /diff on a continue-run returns the base id + summary."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import routes.api as api
    from services import generation_service as gs

    gs._runs.clear()
    gs._runs.update({
        "base": {"status": "completed", "logs": [], "files": BASE,
                 "prompt": "build a base project", "user_id": None},
        "cont": {"status": "completed", "logs": [], "files": CUR,
                 "prompt": "modify the project", "user_id": None,
                 "base_run_id": "base"},
    })
    try:
        app = FastAPI()
        app.include_router(api.router)
        c = TestClient(app)
        r = c.get("/diff/cont")
        assert r.status_code == 200
        body = r.json()
        assert body["base_run_id"] == "base"
        assert body["summary"]["files_changed"] == 3
        assert body["summary"]["additions"] >= 3
        # a run without a base is a 404, not an error
        assert c.get("/diff/base").status_code == 404
    finally:
        gs._runs.clear()
