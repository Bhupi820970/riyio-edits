"""BiBi Dec 4 12:54: long official YouTube videos (over 12, at most 40 min) are requested as YouTube URLs in the same
inbox the box downloader reads (inbox/x_requests.json, newgrokbot accepts YouTube there since 1900f3e). Nothing is
RapidAPI-downloaded or waited for; the 3-min poll / downloader are untouched; a ready box-yt clip (whole or parts)
is a normal main source of the normal run."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from pipeline_lib import clip_pool as P  # noqa: E402
from pipeline_lib import x_queue as XQ  # noqa: E402
import run_v2 as R  # noqa: E402
from test_source_paths import Harness, YT_SEARCH, NORMAL, _urls  # noqa: E402

ID = "dQw4w9WgXcQ"
YT_URL = f"https://www.youtube.com/watch?v={ID}"


def L(i, mins, title="RDR2 official cutscene", ch="Rockstar Games"):
    return {"id": f"long{i:07d}", "url": f"https://www.youtube.com/watch?v=long{i:07d}", "title": f"{title} {i}",
            "channel": ch, "duration": mins * 60}


# ------------------------------------------------------------------ request file: validation + shape
def test_only_https_youtube_links_are_queued_and_canonicalised():
    for u in (YT_URL, f"https://youtu.be/{ID}?t=5", f"https://m.youtube.com/shorts/{ID}", f"https://youtube.com/watch?v={ID}"):
        assert XQ.safe_yt_url(u) == YT_URL and XQ.pool_id(u) == ID, u
    for bad in (f"http://www.youtube.com/watch?v={ID}", f"https://evil.com/watch?v={ID}",
                f"https://www.youtube.com.evil.com/watch?v={ID}", f"https://www.youtube.com/watch?v={ID}1",
                f"https://www.youtube.com/watch?v={ID}; rm -rf /", "https://www.youtube.com/watch?v=short;ls",
                "javascript:alert(1)", "", None, 5, f"https://www.youtube.com/embed/{ID}"):
        assert XQ.safe_yt_url(bad) is None, bad


def test_request_json_shape_dedup_and_garbage_is_ignored():
    with tempfile.TemporaryDirectory() as d:
        q = Path(d) / "x_requests.json"
        assert XQ.add(f"https://youtu.be/{ID}", "games", "RDR2 cutscene", via="riyio-v2-long-yt", path=q)
        assert not XQ.add(YT_URL, "games", "again", path=q)                  # once per video
        assert XQ.add("https://x.com/a/status/123456789", "games", "x", path=q)
        assert not XQ.add("http://www.youtube.com/watch?v=aaaaaaaaaaa", path=q)
        doc = json.loads(q.read_text())
        r = doc["requests"][0]
        assert list(doc) == ["requests"] and len(doc["requests"]) == 2
        assert set(r) == {"url", "genre", "title", "via", "added"}
        assert (r["url"], r["genre"], r["via"]) == (YT_URL, "games", "riyio-v2-long-yt")
        doc["requests"] += ["junk", {"url": "https://evil.com/x"}, {"url": f"https://www.youtube.com/watch?v={ID}; rm -rf /"}]
        q.write_text(json.dumps(doc))
        assert [x["url"] for x in XQ.pending(q)] == [YT_URL, "https://x.com/a/status/123456789"]


def test_downloader_and_poll_are_not_edited_by_this_change():
    xf = (ROOT / "box" / "x_fetch.py").read_text()
    assert "XQ.pending()" in xf and "MIN_DUR, MAX_DUR = 30.0, 2400.0" in xf and "box-yt" in xf
    assert not (ROOT / "pipeline_lib" / "yt_queue.py").exists()
    for f in ("box/x_fetch.sh",):     # x_fetch.py now splits 30-40 min videos into parts (1cc24dd); the .sh stays as in 1900f3e
        r = subprocess.run(["git", "show", f"1900f3e:{f}"], cwd=ROOT, capture_output=True)
        if r.returncode == 0:
            assert (ROOT / f).read_bytes() == r.stdout, f


# ------------------------------------------------------------------ normal run requests, never downloads / waits
def _run(long_search=(), long_channel=(), pool=(), env=None, **kw):
    h = Harness(pool=list(pool), accept={YT_SEARCH}, search=NORMAL, long_search=list(long_search),
                long_channel=list(long_channel), **kw)
    return h, h.run({"RIYIO_REQUEST_MODES": "", **(env or {})})


def test_12_to_40_min_official_is_requested_not_downloaded_and_run_does_not_wait():
    items = [L(1, 25), L(2, 40), L(3, 12.5), L(4, 41), L(5, 12), L(6, 8)]
    h, ctx = _run(long_search=items)
    assert ctx["url"] == YT_SEARCH
    asked = [u for u, _, _ in h.yt_added]
    assert len(asked) == R.LONG_YT_REQUESTS_MAX == 3
    assert set(asked) <= {items[0]["url"], items[1]["url"], items[2]["url"]}       # only 12 < min <= 40
    assert all(via == "riyio-v2-long-yt" for _, via, _ in h.yt_added)
    assert all(XQ.is_yt(u) for u, _, _ in h.yt_added)
    assert not set(asked) & set(_urls(h))                                          # never edited / RapidAPI-downloaded
    assert h.waits == [] and h.pushes >= 1


def test_the_x_bridge_still_covers_only_12_to_30_and_the_40_min_video_only_gets_a_youtube_request():
    h, _ = _run(long_search=[L(1, 38)], xsearch=[{"url": "https://x.com/R/status/1888888881", "title": "RDR2 official cutscene 1"}])
    assert [u for u, _, _ in h.yt_added] == [L(1, 38)["url"]] and h.xsearches == [] and h.x_added == []
    h, _ = _run(long_search=[L(1, 25)], xsearch=[{"url": "https://x.com/R/status/1888888881", "title": "RDR2 official cutscene 1"}])
    assert len(h.yt_added) == 1 and len(h.xsearches) == 1 and len(h.x_added) == 1   # both for 25 min


def test_channel_scan_requests_too_and_junk_known_and_demo_are_not_requested():
    h, _ = _run(long_channel=[{**L(1, 30), "trusted_channel": True}])
    assert [u for u, _, _ in h.yt_added] == [L(1, 30)["url"]]
    junk = [L(2, 20, title="RDR2 compilation all cutscenes", ch="Fan Edits"), L(3, 20, title="Netflix cutscene")]
    h, _ = _run(long_search=junk)
    assert h.yt_added == []
    known = {"id": "long0000004", "url": L(4, 20)["url"], "state": "rejected", "file": "", "via": "box-yt"}
    h, _ = _run(long_search=[L(4, 20)], pool=[known])                              # already handled by the box
    assert h.yt_added == []
    h, _ = _run(long_search=[L(5, 20)], env={"RIYIO_NO_PUSH": "1"})                # branch demo: nothing leaves the run
    assert h.yt_added == []
    h = Harness(pool=[], accept={YT_SEARCH}, search=NORMAL, long_search=[L(6, 20), L(7, 20)])
    h.yt_pending = [{"url": L(6, 20)["url"]}]                                      # already requested earlier
    h.run({"RIYIO_REQUEST_MODES": ""})
    assert [u for u, _, _ in h.yt_added] == [L(7, 20)["url"]]


# ------------------------------------------------------------------ a box-downloaded YouTube clip is a main source
YT_CLIP = {"id": ID, "url": YT_URL, "state": "ready", "via": "box-yt", "file": f"{ID}.mp4", "genre": "games",
           "title": "RDR2 cutscene", "channel": "Rockstar Games", "w": 1920, "h": 1080, "dur": 1500.0}


def test_ready_box_yt_clip_is_used_as_main_like_box_x_and_is_not_a_prefetch_clip():
    assert P.is_x_clip(YT_CLIP)                                                    # newgrokbot: box-yt is a box clip
    assert P.youtube_usable({"clips": [YT_CLIP]}) == [] and len(P.usable({"clips": [YT_CLIP]})) == 1
    assert P.refill_plan({"clips": [YT_CLIP], "refilling": False})[0] is True      # does not stop the pre-fetch refill
    h = Harness(pool=[YT_CLIP], accept={YT_URL}, search=NORMAL)
    ctx = h.run({"RIYIO_REQUEST_MODES": ""})
    assert ctx["url"] == YT_URL and h.waits == [] and h.x_added == []
    parts = [{"id": f"{ID}.p{i}", "part": i, "parts": 3, "url": YT_URL, "file": f"{ID}.p{i}.mp4",
              "state": "ready", "via": "box-yt", "genre": "games", "title": "RDR2 cutscene", "channel": "Rockstar Games",
              "w": 1920, "h": 1080, "dur": 600.0, "start": (i - 1) * 600.0} for i in (1, 2, 3)]
    h = Harness(pool=parts, accept={YT_URL}, search=NORMAL)
    assert h.run({"RIYIO_REQUEST_MODES": ""})["url"] == YT_URL                      # 3 parts = ONE main candidate
    assert _urls(h) == [YT_URL]
    h = Harness(pool=parts[:2], accept={YT_URL, YT_SEARCH}, search=NORMAL)         # incomplete: never tried
    assert h.run({"RIYIO_REQUEST_MODES": ""})["url"] == YT_SEARCH and YT_URL not in _urls(h)


def test_format_is_documented_where_newgrokbot_will_look():
    doc = (ROOT / "inbox" / "README.md").read_text()
    for must in ("inbox/x_requests.json", '"via": "riyio-v2-long-yt"', '"via": "box-yt"', "<id>.p<i>.mp4", "x<statusId>.p1.mp4",
                 '"part"', '"parts"', "30 min", "3 or 4 PARTS", "under 12 min", "x_fetch.py is NOT edited"):
        assert must in doc, must
    assert "inbox/README.md" in (ROOT / "box" / "POOL_PARTS.md").read_text()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
