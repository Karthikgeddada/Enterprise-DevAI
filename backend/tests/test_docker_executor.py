"""Docker sandbox executor: env gating, argv hardening, timeout, and the
always-unavailable default. No Docker daemon is needed (subprocess is
faked); nothing here executes anything."""
import subprocess

from execution.docker_executor import DockerExecutor, run_in_sandbox


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("SANDBOX_EXECUTOR", raising=False)
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr("os.path.exists", lambda p: False)
    ex = DockerExecutor()
    assert ex.is_available is False
    res = ex.execute("/tmp/whatever", "python -c 1")
    assert res["success"] is False
    assert res["executor"] == "disabled"


def test_available_only_when_env_and_socket(monkeypatch):
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr("os.path.exists", lambda p: p == "/var/run/docker.sock")
    ex = DockerExecutor()
    # env off -> unavailable even with a socket
    monkeypatch.delenv("SANDBOX_EXECUTOR", raising=False)
    assert ex.is_available is False
    monkeypatch.setenv("SANDBOX_EXECUTOR", "docker")
    assert ex.is_available is True
    # env on but no socket -> unavailable
    monkeypatch.setattr("os.path.exists", lambda p: False)
    assert ex.is_available is False


def test_execute_hardening_flags(monkeypatch, tmp_path):
    """The docker invocation must carry the lockdown flags and never a
    shell string."""
    monkeypatch.setenv("SANDBOX_EXECUTOR", "docker")
    monkeypatch.setenv("DOCKER_HOST", "unix:///nope")
    calls = {}

    class FakeProc:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(argv, **kwargs):
        calls["argv"] = argv
        calls["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = DockerExecutor().execute(str(tmp_path), "python -m compileall -q .")
    assert res == {**res, "success": True, "executor": "docker"}
    argv = calls["argv"]
    assert argv[0] == "docker" and "run" in argv
    for flag in ("--network", "--cap-drop", "--security-opt", "--pids-limit", "--user"):
        assert flag in argv, f"missing {flag}"
    assert argv[argv.index("--network") + 1] == "none"
    assert argv[argv.index("--cap-drop") + 1] == "ALL"
    assert "sh" in argv and "-c" in argv
    # kwargs: no shell, captured output, timeout enforced
    kw = calls["kwargs"]
    assert kw.get("shell") is not True
    assert kw.get("capture_output") is True
    assert kw.get("timeout") == 120


def test_execute_timeout(monkeypatch, tmp_path):
    monkeypatch.setenv("SANDBOX_EXECUTOR", "docker")
    monkeypatch.setenv("DOCKER_HOST", "unix:///nope")

    def boom(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs.get("timeout", 0))

    monkeypatch.setattr(subprocess, "run", boom)
    res = DockerExecutor().execute(str(tmp_path), "sleep 999", timeout=5)
    assert res["success"] is False
    assert res["timed_out"] is True
    assert res["executor"] == "docker"


def test_run_in_sandbox_unavailable_short_circuits(monkeypatch):
    """No sandbox -> unavailable WITHOUT writing any files."""
    monkeypatch.delenv("SANDBOX_EXECUTOR", raising=False)
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr("os.path.exists", lambda p: False)
    res = run_in_sandbox([{"path": "x.py", "content": "y"}], "python -m compileall -q .")
    assert res["executor"] == "disabled"


def test_run_in_sandbox_writes_files_and_runs(monkeypatch, tmp_path):
    monkeypatch.setenv("SANDBOX_EXECUTOR", "docker")
    monkeypatch.setenv("DOCKER_HOST", "unix:///nope")
    seen = {}

    def fake_execute(self, project_dir, command, timeout=120):
        seen["dir"] = project_dir
        seen["cmd"] = command
        seen["content"] = __import__("pathlib").Path(project_dir, "nested", "x.py").read_text(encoding="utf-8")
        return {"success": True, "stdout": "ok", "stderr": "",
                "exit_code": 0, "timed_out": False, "executor": "docker"}

    monkeypatch.setattr(DockerExecutor, "execute", fake_execute)
    res = run_in_sandbox([{"path": "nested/x.py", "content": "print('hi')\n"}], "pytest -q")
    assert res["success"] is True
    assert seen["content"] == "print('hi')\n"
    # the temp dir is cleaned up after the run
    import os
    assert not os.path.exists(seen["dir"])
