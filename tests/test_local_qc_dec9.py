import ast
import os
from pathlib import Path

SRC = (Path(__file__).resolve().parents[1] / "run_v2.py").read_text()


def _fn(name):
    node = next(n for n in ast.parse(SRC).body if isinstance(n, ast.FunctionDef) and n.name == name)
    ns = {"os": os}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "run_v2.py", "exec"), ns)
    return ns[name]


def test_strict_local_verdict_passes_only_when_clean():
    f = _fn("strict_local_verdict")
    v = f({"qc_error": "429 quota", "pass": False}, [])
    assert v["pass"] is True and "qc_error" not in v and v["qc_via"].startswith("local")
    v = f({"qc_error": "429 quota"}, ["black frames: x"])
    assert v["pass"] is False and v["retry_new_clip"] and v["issues"] == ["black frames: x"]


def test_wiring():
    assert 'if verdict.get("qc_error") and LOCAL_QC:' in SRC
    assert "last-frame freeze" in SRC
    i, j = SRC.index("verdict = strict_local_verdict"), SRC.index('raise RuntimeError("Gemini Pass 2 unavailable')
    assert i < j
