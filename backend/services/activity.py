"""Agent-internal activity events (Genie-style live feed).

Pipeline STAGE events are emitted by services.generation_service. This
module lets code running DEEPER inside an agent (e.g. the coder's LLM
retry loop) report activity too — which model is being called, how long
it took, how many files were parsed — without threading an emitter
parameter through every signature.

Mechanism: a ContextVar holding the current run's emit function. The
pipeline sets it once (services.activity.set_emitter) before the agents
run; every agent call in that task inherits it, the same way run
provider/tier travel via ContextVar. Outside a pipeline (CLI, tests)
the emitter is None and every helper is a safe no-op.
"""
import contextlib
import contextvars
from collections.abc import Callable
from typing import Any

_emitter: contextvars.ContextVar[Callable[[dict[str, Any]], None] | None] = \
    contextvars.ContextVar("activity_emitter", default=None)


def set_emitter(fn: Callable[[dict[str, Any]], None]):
    """Install the current run's event sink. Returns a token for reset()."""
    return _emitter.set(fn)


def reset_emitter(token) -> None:
    _emitter.reset(token)


def emit(entry: dict[str, Any]) -> None:
    """Send one structured event to the active run, if any. Never raises:
    a broken feed must never take down a generation."""
    fn = _emitter.get()
    if fn is None:
        return
    with contextlib.suppress(Exception):
        fn(entry)


def thought(text: Any) -> None:
    emit({"type": "thought", "text": str(text)})


def tool_begin(label: str) -> None:
    emit({"type": "tool", "label": label, "status": "running"})


def tool_end(label: str, status: str = "done", detail: str = "") -> None:
    emit({"type": "tool", "label": label, "status": status, "detail": detail})
