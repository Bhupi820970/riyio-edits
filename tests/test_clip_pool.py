import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pipeline_lib import clip_pool as P  # noqa: E402


def _doc(ready, used=0, refilling=False):
    clips = [{"id": f"r{i:010d}", "url": f"https://www.youtube.com/watch?v=r{i:010d}", "state": "ready"} for i in range(ready)]
    clips += [{"id": f"u{i:010d}", "url": "x", "state": "used"} for i in range(used)]
    return {"refilling": refilling, "clips": clips}


def test_refill_starts_at_28_or_below_and_stops_at_100():
    assert P.refill_plan(_doc(28)) == (True, 72)
    assert P.refill_plan(_doc(29)) == (False, 0)
    assert P.refill_plan(_doc(50)) == (False, 0)
    assert P.refill_plan(_doc(70, refilling=True)) == (True, 30)       # keeps going until ~100
    assert P.refill_plan(_doc(100, refilling=True)) == (False, 0)
    assert P.refill_plan(_doc(10, used=200))[1] == 90                  # used clips never count


def test_pool_clip_is_used_once():
    d = _doc(2)
    url = d["clips"][0]["url"]
    assert P.by_url(d, url)["state"] == "ready"
    assert P.set_state(d, url, "used")
    assert len(P.usable(d)) == 1 and url not in [c["url"] for c in P.usable(d)]
    assert not P.set_state(d, "https://www.youtube.com/watch?v=zzzzzzzzzzz", "used")


def test_balanced_order_round_robins_genres():
    es = [{"genre": "movies", "i": i} for i in range(3)] + [{"genre": "anime", "i": i} for i in range(2)]
    order = [e["genre"] for e in P.balanced_order(es, ["movies", "anime"])]
    assert order[:4] == ["movies", "anime", "movies", "anime"]


def test_genres_are_parsed_not_imported():
    sys.path.insert(0, str(ROOT / "scripts"))
    import clip_pool as CP
    g = CP.genres()
    assert {"movies", "anime", "games", "web_series", "cartoons"} <= set(g)


if __name__ == "__main__":      # CI runs `python tests/test_*.py`
    for _n, _f in list(globals().items()):
        if _n.startswith("test_") and callable(_f):
            _f()
            print("ok", _n)


def test_used_clip_asset_deleted_entry_kept_and_genre_cap(monkeypatch):
    import importlib.util, types
    spec = importlib.util.spec_from_file_location("cp_script", Path(__file__).resolve().parent.parent / "scripts" / "clip_pool.py")
    S = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(S)
    calls = []
    monkeypatch.setattr(S.P, "gh", lambda *a, **k: calls.append(a) or types.SimpleNamespace(returncode=0, stderr=""))
    doc = {"clips": [{"id": "aaaaaaaaaaa", "url": "u", "file": "aaaaaaaaaaa.mp4", "state": "used"},
                     {"id": "bbbbbbbbbbb", "url": "https://www.youtube.com/watch?v=bbbbbbbbbbb", "file": "bbbbbbbbbbb.mp4",
                      "state": "ready", "genre": "anime"}]}
    assert S.delete_used_assets(doc) == 1
    assert doc["clips"][0]["state"] == "used" and doc["clips"][0]["file"] == ""   # never reused
    assert doc["clips"][1]["file"] == "bbbbbbbbbbb.mp4"                           # ready clip untouched
    assert len(calls) == 1 and "delete-asset" in calls[0]
    assert S.GENRE_CAP == 10
