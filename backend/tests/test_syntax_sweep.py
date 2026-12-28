"""Guard: every .py file under backend/ must parse - including scripts
that sit outside the import graph (migrations/apply.py shipped with a
broken string literal once because nothing imported it.
"""
import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def test_all_backend_python_files_parse():
    bad = []
    for path in BACKEND.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        try:
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as e:
            bad.append(f"{path}: {e}")
    assert not bad, "files with syntax errors:\n" + "\n".join(bad)
