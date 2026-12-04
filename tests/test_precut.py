from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pipeline_lib import precut as P


def test_filter_sort_skips_silent_and_orders_by_speech():
    scans = {"a.mp4": 5.0, "b.mp4": 40.0, "c.mp4": 90.0}
    es = [{"file": "a.mp4"}, {"file": "b.mp4"}, {"file": "u.mp4", "w": 1920, "h": 1080}, {"file": "c.mp4"}]
    out = [e["file"] for e in P.filter_sort(es, scans)]
    assert out == ["c.mp4", "b.mp4", "u.mp4"]


def test_run_v2_uses_precut():
    assert "PRECUT.filter_sort(out)" in (ROOT / "run_v2.py").read_text()


if __name__ == "__main__":
    test_filter_sort_skips_silent_and_orders_by_speech(); test_run_v2_uses_precut(); print("ok")
