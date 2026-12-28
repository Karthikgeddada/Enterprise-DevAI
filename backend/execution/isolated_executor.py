from typing import Dict, Any

from execution.base import BaseExecutor


class IsolatedExecutor(BaseExecutor):
    """
    Level B isolated execution interface.

    This is a stub implementation. Arbitrary code execution is DISABLED
    unless a verified isolated sandbox is configured.

    On Streamlit Community Cloud, no secure sandbox is available.
    This executor will always report as unavailable.

    NOTE: the former SubprocessExecutor (subprocess.run with shell=True
    behind a first-token allowlist) was removed entirely - a shell allowlist
    is trivially bypassable ("python -c ...", command substitution) and the
    class was unreachable from the served app. When sandboxed execution
    returns (Phase 4), it goes through a container-based runner, not a shell.
    """

    @property
    def is_available(self) -> bool:
        """Execution is disabled by default for security."""
        return False

    def execute(self, project_dir: str, command: str, timeout: int = 30) -> Dict[str, Any]:
        """
        Execute is not available. Returns an error result.
        Do not execute arbitrary code in the application process.
        """
        return {
            'success': False,
            'stdout': '',
            'stderr': 'Code execution is disabled. No verified isolated executor is configured.\n'
                     'This is a security measure - arbitrary code is not executed in the application process.\n'
                     'To enable execution, configure an external sandbox provider (e.g. Docker, E2B).',
            'exit_code': -1,
            'timed_out': False,
            'executor': 'disabled',
        }
