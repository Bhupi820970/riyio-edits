"""When the normal run finds an otherwise-good official YouTube video that is over RapidAPI's
12-min limit and at most 30 min (the box / newgrokbot downloader max): search X for the same
title/scene and queue matches. Do not RapidAPI-download it, do not wait, do not raise the limit.
<=12 min stays on the existing RapidAPI path; over 30 min is not queued for the box."""
import inspect
import os
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from pipeline_lib import sourcing as SRC  # noqa: E402
from pipeline_lib import channel_source  # noqa: E402
from pipeline_lib import channel_blocklist  # noqa: E402
import run_v2 as R  # noqa: E402
from test_source_paths import Harness, YT_SEARCH, NORMAL, _urls  # noqa: E402

RUN = (ROOT / "run_v2.py").read_text()
X_FETCH = (ROOT / "box" / "x_fetch.py").read_text()
X_FETCH_SH = (ROOT / "box" / "x_fetch.sh").read_text()

LONG_YT = {"id": "rdr2cutsc01", "url": "https://www.youtube.com/watch?v=rdr2cutsc01",
           "title": "RDR2 Dutch's Gang cutscene", "channel": "Rockstar Games", "duration": 25 * 60}
SHORT_YT = {"id": "shortclip01", "url": "https://www.youtube.com/watch?v=shortclip01",
            "title": "Arthur talks in camp", "channel": "Rockstar Games", "duration": 8 * 60}
OVER_30 = {"id": "tloufull001", "url": "https://www.youtube.com/watch?v=tloufull001",
           "title": "The Last of Us official cutscene", "channel": "Naughty Dog", "duration": 40 * 60}
OVER_40 = {**OVER_30, "id": "tlouhuge001", "url": "https://www.youtube.com/watch?v=tlouhuge001", "duration": 55 * 60}
JUNK_LONG = {"id": "fancomp0001", "url": "https://www.youtube.com/watch?v=fancomp0001",
             "title": "RDR2 compilation all cutscenes", "channel": "Fan Edits", "duration": 20 * 60}
BLOCKED_LONG = {"id": "blocked0001", "url": "https://www.youtube.com/watch?v=blocked0001",
                "title": "Official cutscene 4K", "channel": "Logo Channel", "duration": 18 * 60}
X_MATCH = {"url": "https://x.com/RockstarGames/status/1888888881",
           "title": "RDR2 Dutch's Gang cutscene"}


def test_x_bridge_candidate_filters():
    assert SRC.MAX_SOURCE_MIN == 12
    assert SRC.X_BRIDGE_MAX_MIN == 30
    assert SRC.is_x_bridge_candidate(LONG_YT)
    assert SRC.is_x_bridge_candidate({**LONG_YT, "duration": 12 * 60 + 1})
    assert SRC.is_x_bridge_candidate({**LONG_YT, "duration": 30 * 60})
    assert not SRC.is_x_bridge_candidate({**LONG_YT, "duration": 12 * 60})   # RapidAPI path
    assert not SRC.is_x_bridge_candidate({**LONG_YT, "duration": 5 * 60})
    assert not SRC.is_x_bridge_candidate(SHORT_YT)
    assert not SRC.is_x_bridge_candidate(OVER_30)                           # over the X downloader's 30 min
    assert not SRC.is_x_bridge_candidate({**OVER_30, "duration": 30 * 60 + 1})
    assert SRC.is_yt_queue_candidate(OVER_30) and SRC.is_yt_queue_candidate({**LONG_YT, "duration": 12 * 60 + 1})
    assert not SRC.is_yt_queue_candidate({**OVER_30, "duration": 40 * 60 + 1}) and not SRC.is_yt_queue_candidate(OVER_40)
    assert not SRC.is_yt_queue_candidate(SHORT_YT) and not SRC.is_yt_queue_candidate({**LONG_YT, "duration": 12 * 60})
    assert not SRC.is_yt_queue_candidate(JUNK_LONG)
    assert not SRC.is_x_bridge_candidate(JUNK_LONG)                         # skip-title junk
    assert not SRC.is_x_bridge_candidate({**LONG_YT, "title": "Netflix RDR2 cutscene"})
    with mock.patch.object(channel_blocklist, "is_blocked", return_value=True):
        assert not SRC.is_x_bridge_candidate(BLOCKED_LONG)
    # still skipped by RapidAPI skip_reason
    assert "too long" in SRC.skip_reason(LONG_YT)
    assert SRC.skip_reason(SHORT_YT) == ""
    assert "too long" in SRC.skip_reason(OVER_30)


def test_search_candidates_sends_12_to_30_to_long_out_not_usable():
    results = [LONG_YT, SHORT_YT, OVER_30, JUNK_LONG, OVER_40]
    long_out, downloads = [], []

    def no_download(*_a, **_k):
        downloads.append("called")
        raise AssertionError("RapidAPI must not download long official YT")

    with mock.patch.object(SRC, "rapid_search", return_value=results), \
            mock.patch.object(SRC, "rapid_download", side_effect=no_download), \
            mock.patch.object(SRC, "download_url", side_effect=no_download):
        usable = SRC.search_candidates("RDR2 cutscene", long_out=long_out)
    assert [u["url"] for u in usable] == [SHORT_YT["url"]]
    assert sorted(u["url"] for u in long_out) == sorted([LONG_YT["url"], OVER_30["url"]])   # 12-40 min
    assert [u["url"] for u in SRC.pick_x_bridge(long_out)] == [LONG_YT["url"]]              # X bridge: 12-30 min
    assert OVER_40["url"] not in [u["url"] for u in long_out]
    assert JUNK_LONG["url"] not in [u["url"] for u in long_out]
    assert downloads == []
    # without long_out, long videos are only skipped (same RapidAPI cap)
    with mock.patch.object(SRC, "rapid_search", return_value=results):
        assert [u["url"] for u in SRC.search_candidates("RDR2 cutscene")] == [SHORT_YT["url"]]


def test_channel_score_keeps_rapidapi_cap_long_goes_to_long_out():
    v = {"title": "Arthur talks", "duration": 600, "views": 1, "channel": "Rockstar Games",
         "id": "a", "url": "https://www.youtube.com/watch?v=aaaaaaaaaa1"}
    assert channel_source.score(v) > 0
    assert channel_source.score({**v, "duration": 13 * 60}) < 0
    long_v = {**LONG_YT, "views": 100}
    short_v = {**SHORT_YT, "views": 100, "duration": 200}
    trailer = {**LONG_YT, "id": "tr", "url": "https://www.youtube.com/watch?v=trailer0001",
               "title": "RDR2 official trailer cutscene", "duration": 20 * 60, "views": 9}
    long_out = []
    with mock.patch.object(channel_source, "channel_urls", return_value=["https://www.youtube.com/@rockstar"]), \
            mock.patch.object(channel_source, "list_videos",
                              return_value=("Rockstar Games", [long_v, short_v, trailer, OVER_30, OVER_40])):
        short = channel_source.candidates(set(), long_out=long_out)
    assert [s["url"] for s in short] == [short_v["url"]]
    assert sorted(x["url"] for x in long_out) == sorted([LONG_YT["url"], OVER_30["url"]])
    assert [x["url"] for x in SRC.pick_x_bridge(long_out)] == [LONG_YT["url"]]
    assert all(x.get("trusted_channel") for x in long_out)
    assert trailer["url"] not in [x["url"] for x in long_out]
    assert OVER_40["url"] not in [x["url"] for x in long_out]


def _normal_long(**kw):
    """Normal automatic run that has to go past an empty pool to channels/search."""
    return Harness(pool=[], accept={YT_SEARCH}, search=NORMAL, **kw)


def test_long_official_yt_is_x_queued_not_rapidapi_downloaded_and_run_does_not_wait():
    h = _normal_long(long_search=[LONG_YT], xsearch=[X_MATCH])
    ctx = h.run({"RIYIO_REQUEST_MODES": ""})
    assert ctx["url"] == YT_SEARCH
    assert LONG_YT["url"] not in _urls(h)
    assert X_MATCH["url"] not in _urls(h)
    assert h.xsearches == [LONG_YT["title"]]
    assert h.x_added == [(X_MATCH["url"], "riyio-v2-long-yt")]
    assert [u for u, _, _ in h.yt_added] == [LONG_YT["url"]]                  # plus the YouTube request (never RapidAPI)
    assert h.pushes == 2                                                      # one push per queue, nothing waited for
    assert h.waits == []


def test_channel_long_official_is_x_queued_the_same_way():
    h = _normal_long(long_channel=[LONG_YT], xsearch=[X_MATCH])
    ctx = h.run({"RIYIO_REQUEST_MODES": ""})
    assert ctx["url"] == YT_SEARCH
    assert LONG_YT["url"] not in _urls(h)
    assert h.xsearches == [LONG_YT["title"]]
    assert h.x_added == [(X_MATCH["url"], "riyio-v2-long-yt")]
    assert h.waits == []


def test_short_candidate_is_unchanged():
    h = _normal_long()
    ctx = h.run({"RIYIO_REQUEST_MODES": ""})
    assert ctx["url"] == YT_SEARCH
    assert _urls(h) == [YT_SEARCH]
    assert (h.xsearches, h.x_added, h.pushes, h.waits) == ([], [], 0, [])


def test_over_30_min_is_not_x_queued_and_over_40_is_not_requested_at_all():
    h = _normal_long(long_search=[OVER_30, JUNK_LONG, OVER_40], xsearch=[X_MATCH])
    ctx = h.run({"RIYIO_REQUEST_MODES": ""})
    assert ctx["url"] == YT_SEARCH
    assert OVER_30["url"] not in _urls(h) and OVER_40["url"] not in _urls(h)
    assert (h.xsearches, h.x_added, h.waits) == ([], [], [])                 # X downloader max is 30 min
    assert [u for u, _, _ in h.yt_added] == [OVER_30["url"]]                  # 40 min: YouTube request only


def test_cap_queues_only_a_few_best_titles():
    titles = []
    for i in range(5):
        titles.append({**LONG_YT, "id": f"long{i:09d}", "url": f"https://www.youtube.com/watch?v=long{i:09d}",
                       "title": f"RDR2 official cutscene part {i}", "duration": (13 + i) * 60})
    h = _normal_long(long_search=titles, xsearch=[X_MATCH])
    h.run({"RIYIO_REQUEST_MODES": ""})
    assert len(h.xsearches) == R.LONG_YT_X_TITLES_MAX == 3
    assert h.waits == []
    assert all(via == "riyio-v2-long-yt" for _, via in h.x_added)


def test_limits_and_pool_main_source_unchanged():
    assert SRC.MAX_SOURCE_MIN == 12
    assert "MIN_DUR, MAX_DUR = 30.0, 1800.0" in X_FETCH
    assert "every 3 min" in X_FETCH_SH
    assert "*/3 * * * * /workspace/riyio-edits/box/x_fetch.sh" in X_FETCH_SH
    # main source: a ready 12-30 min box-x pool clip is usable (only reject is too-short)
    src = inspect.getsource(R.fetch_and_screen)
    assert "if dur < 30" in src
    assert "MAX_SOURCE_MIN" not in src
    assert "too long" not in src
    # extra YouTube channel clips still stay within the RapidAPI cap; pool extras are not in this filter
    assert '30 <= (v["duration"] or 0) <= SRC.MAX_SOURCE_MIN * 60' in RUN
    fn = inspect.getsource(R.pool_matches)
    assert "MAX_SOURCE_MIN" not in fn and "duration" not in fn and "dur" not in fn


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
