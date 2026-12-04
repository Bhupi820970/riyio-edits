from pathlib import Path
import sys, os
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from unittest import mock


def test_generate_falls_back_to_backup_when_gemini_fails():
    from pipeline_lib import gemini_brain as G
    from pipeline_lib import llm_backup as LB
    with mock.patch.object(G, "_generate_gemini", side_effect=RuntimeError("429")), \
         mock.patch.object(LB, "available", return_value=True), \
         mock.patch.object(LB, "generate_json", return_value={"ok": 1}) as gj:
        data, model = G._generate(lambda c: ([], lambda: None), "P", ["m"], "T", backup_ctx=lambda: ([], " X"))
    assert data == {"ok": 1} and model == "backup"
    assert gj.call_args[0][0] == "P X"


def test_generate_reraises_without_backup():
    from pipeline_lib import gemini_brain as G
    from pipeline_lib import llm_backup as LB
    with mock.patch.object(G, "_generate_gemini", side_effect=RuntimeError("429")), \
         mock.patch.object(LB, "available", return_value=False):
        try:
            G._generate(lambda c: ([], lambda: None), "P", ["m"], "T")
        except RuntimeError:
            return
    raise AssertionError("should raise")


def test_workflows_pass_backup_keys():
    for wf in ("riyio-v2.yml", "clip-pool.yml"):
        t = (ROOT / ".github/workflows" / wf).read_text()
        for k in ("GEMINI_API_KEY_3", "GROQ_API_KEY_2", "OPENROUTER_API_KEY_2"):
            assert f"secrets.{k}" in t, (wf, k)


if __name__ == "__main__":
    test_generate_falls_back_to_backup_when_gemini_fails(); test_generate_reraises_without_backup()
    test_workflows_pass_backup_keys(); print("ok")
