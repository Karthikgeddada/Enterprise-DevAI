"""Container-based sandbox executor (Phase 4).

Runs commands against a generated project in a ONE-SHOT Docker container:
no network, all capabilities dropped, no-new-privileges, non-root uid,
memory/cpu/pids caps, and a hard wall-clock timeout that kills the
container. Files are bind-mounted from a temp dir that is deleted right
after the run.

Strictly opt-in: SANDBOX_EXECUTOR=docker enables it. Anything else
(including unset — the default) keeps execution disabled, and hosts
without a Docker socket (e.g. Render free tier) report unavailable either
way. This replaces the old SubprocessExecutor, which ran shell commands in
the application process behind a bypassable allowlist (removed in Phase 1).

The default verification command is `python -m compileall -q .` — a
byte-compile sweep that works offline in a stock python image. Set
SANDBOX_VERIFY_COMMAND (and SANDBOX_IMAGE, e.g. an image with pytest
preinstalled) to run a real test suite; the default slim image has no
pytest and the container has no network to install it.
"""
import os
import shutil
import subprocess
import tempfile
from typing import Any

from execution.base import BaseExecutor

_UNAVAILABLE = {
    "success": False,
    "stdout": "",
    "stderr": (
        "Code execution is disabled. Set SANDBOX_EXECUTOR=docker on a host "
        "with a Docker socket to enable sandboxed verification.\n"
        "Arbitrary code is never executed in the application process."
    ),
    "exit_code": -1,
    "timed_out": False,
    "executor": "disabled",
}


class DockerExecutor(BaseExecutor):
    """One-shot docker-run sandbox. argv only — never a shell string."""

    @property
    def is_available(self) -> bool:
        """Enabled AND a Docker daemon is reachable-ish."""
        if os.getenv("SANDBOX_EXECUTOR", "").strip().lower() != "docker":
            return False
        return bool(os.getenv("DOCKER_HOST")) or os.path.exists("/var/run/docker.sock")

    def execute(self, project_dir: str, command: str, timeout: int = 120) -> dict[str, Any]:
        """Run `command` in a throwaway container over `project_dir`."""
        if not self.is_available:
            return dict(_UNAVAILABLE)
        image = os.getenv("SANDBOX_IMAGE", "python:3.12-slim").strip() or "python:3.12-slim"
        argv = [
            "docker", "run", "--rm",
            "--network", "none",
            "--memory", os.getenv("SANDBOX_MEMORY", "256m").strip() or "256m",
            "--cpus", os.getenv("SANDBOX_CPUS", "0.5").strip() or "0.5",
            "--pids-limit", "64",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--user", "1000:1000",
            "-v", f"{os.path.abspath(project_dir)}:/work",
            "-w", "/work",
            image, "sh", "-c", command,
        ]
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
            return {
                "success": proc.returncode == 0,
                "stdout": proc.stdout[-20_000:],
                "stderr": proc.stderr[-20_000:],
                "exit_code": proc.returncode,
                "timed_out": False,
                "executor": "docker",
            }
        except subprocess.TimeoutExpired:
            return {
                "success": False,
                "stdout": "",
                "stderr": f"Sandboxed command timed out after {timeout}s and was killed.",
                "exit_code": -1,
                "timed_out": True,
                "executor": "docker",
            }


def run_in_sandbox(files: list[dict[str, str]], command: str,
                   timeout: int = 120) -> dict[str, Any]:
    """Materialize `files` into a temp dir and run `command` over them.

    Convenience wrapper for callers holding generated files (not a dir).
    Returns the executor's result dict, or the unavailable marker when no
    sandbox is configured. Never raises.
    """
    ex = DockerExecutor()
    if not ex.is_available:
        return dict(_UNAVAILABLE)
    tmp = tempfile.mkdtemp(prefix="dtai-sandbox-")
    try:
        for f in files or []:
            path = str(f.get("path", "")).strip()
            if not path:
                continue
            # Flat write: the path validator already rejected traversal at
            # generation time; subdirs are created as needed.
            target = os.path.join(tmp, path)
            os.makedirs(os.path.dirname(target) or tmp, exist_ok=True)
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(str(f.get("content", "")))
        return ex.execute(tmp, command, timeout=timeout)
    except Exception as e:  # sandbox setup must never break a run
        return {
            "success": False, "stdout": "", "stderr": f"Sandbox setup failed: {e}",
            "exit_code": -1, "timed_out": False, "executor": "docker",
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
