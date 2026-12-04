"""BiBi Dec 4 11:41 follow-up:
1. a conversation Gemini marked as the lead's spoken dialogue is never dropped only because Whisper did not hear
   Gemini's quote (run 5: Ellie hospital 6%, field 0%); lyrics-only / no-speech windows are still dropped;
2. long official cutscenes: RapidAPI stays at its verified 12-min limit, long clips come from the clip pool
   (box / newgrokbot X downloads up to 30 min);
3. a distinct sub-location ("office" vs "office hallway") is a second place, time of day is not;
4. name / link / find are paused (code kept) unless RIYIO_REQUEST_MODES=1: the normal run is the main path;
5. a short real 1-scene edit builds (no 27s floor, never padded with another scene)."""
import os
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from pipeline_lib import story  # noqa: E402
from pipeline_lib import style  # noqa: E402
from pipeline_lib import sourcing as SRC  # noqa: E402
from pipeline_lib import channel_source  # noqa: E402
from pipeline_lib import dialogue_guard as DG  # noqa: E402
import run_v2 as R  # noqa: E402

RUN = (ROOT / "run_v2.py").read_text()
WF = (ROOT / ".github" / "workflows" / "riyio-v2.yml").read_text()


def W(text, t0=0.4, step=0.9):
    return [{"word": w, "s": t0 + i * step, "e": t0 + i * step + 0.5} for i, w in enumerate(text.split())]


def _sp(dur):
    return {"path": Path("x.mp4"), "dur": dur, "lo": R.min_start(dur), "ue": R.usable_end(dur), "crop": "",
            "sung": [], "info": {"url": "u"}}


def _conv(a, b, place, quote, last=True, src="main"):
    c = {"start": a, "end": b, "place": place, "characters": ["Ellie"], "quote": quote, "is_last": last,
         "punch_word": "go", "punch_time": b - 1.0}
    return story.parse_conversations({"main_character": "Ellie", "conversations": [c]}, src)[0][0]


# Whisper's 8 real words in run 5 did not match Gemini's (paraphrased / misplaced) quote
HEARD = W("we should go now before they find us")
QUOTE = "I can't let you do this Joel, you know what happened at that hospital"


def test_run5_hospital_6pct_is_kept():
    c = _conv(263.0, 416.5, "hospital exterior courtyard", QUOTE)
    assert DG.quote_overlap(HEARD, QUOTE) < DG.QUOTE_MIN_OVERLAP           # the old drop reason
    with mock.patch.object(R, "transcribe_window", return_value=(HEARD, "en")):
        r = R.prepare_conversation(c, _sp(600.0), 6)
    assert r is not None and r["words_all"] == HEARD


def test_run5_extra_field_0pct_is_kept_without_mmss_retry():
    c = _conv(116.0, 146.0, "field", "The fireflies are gone, all of them, Marlene said so", src="x1")
    calls = []

    def tw(src, s, length):
        calls.append(s)
        return HEARD, "en"
    with mock.patch.object(R, "transcribe_window", side_effect=tw):
        r = R.prepare_conversation(c, _sp(300.0), 6)
    assert r is not None and r["ds"] >= 116.0 - 1e-6 and r.get("times") != "mmss"


def test_quote_found_elsewhere_in_the_gemini_window_moves_the_cut_there():
    c = _conv(263.0, 416.5, "hospital", QUOTE)
    far = W("filler talk about the road and the weather today", t0=0.4) + \
        W("I can't let you do this Joel you know what happened at that hospital", t0=20.0)

    def tw(src, s, length):
        if length > 60:                       # the search over the whole Gemini window
            return [{**w, "s": w["s"] + 30.0, "e": w["e"] + 30.0} for w in far], "en"
        return HEARD, "en"
    with mock.patch.object(R, "transcribe_window", side_effect=tw):
        r = R.prepare_conversation(c, _sp(600.0), 6)
    assert r is not None and r.get("_relocated")
    assert r["ds"] < 386.0                    # moved off the last-30s cut onto the quoted line


def test_lyrics_and_no_speech_are_still_dropped():
    c = _conv(100.0, 130.0, "camp", "a real line about the camp tonight")
    cases = {
        "music": W("\u266a hanging tree are you coming to the tree \u266a now"),
        "hook": W("are you are you coming to the tree are you are you coming to the tree"),
        "silence": W("hey okay"),
        "sparse": W("hey what okay fine go"),            # 5 words in 30s: no conversation
    }
    for name, words in cases.items():
        with mock.patch.object(R, "transcribe_window", return_value=(words, "en")):
            assert R._prepare_conversation(c, _sp(300.0), 6) is None, name
    sung = {**_sp(300.0), "sung": [[95.0, 140.0]]}
    with mock.patch.object(R, "transcribe_window", return_value=(HEARD, "en")):
        assert R._prepare_conversation(c, sung, 6) is None                  # inside the sung-song part


def test_long_sources_rapidapi_limit_kept_pool_supplies_long_clips():
    assert SRC.MAX_SOURCE_MIN == 12
    assert "too long" in SRC.skip_reason({"title": "RDR2 Dutch's Gang cutscene", "channel": "c", "duration": 25 * 60})
    with mock.patch.dict(os.environ, {"RIYIO_RAPID_MAX_MIN": "30"}):
        assert SRC._max_source_min() == 30                                  # raise later only after verifying
    with mock.patch.dict(os.environ, {"RIYIO_RAPID_MAX_MIN": "x"}):
        assert SRC._max_source_min() == 12
    v = {"title": "Arthur talks", "duration": 600, "views": 1}
    assert channel_source.score(v) > 0 and channel_source.score({**v, "duration": 13 * 60}) < 0
    assert channel_source.score({**v, "duration": 100}) > 0              # games / sports short clips still fine
    # a 25-min official cutscene the box downloaded from X is a normal ready pool clip (no length skip)
    doc = {"clips": [{"id": "x9", "url": "https://x.com/rockstar/status/1700000077", "title": "RDR2 Arthur cutscene",
                      "via": "box-x", "state": "ready", "file": "x9.mp4", "w": 1920, "h": 1080, "dur": 1500}]}
    with mock.patch.object(R, "POOL_DOC", doc), mock.patch.object(R.RES, "taken_ids", return_value=set()):
        assert [e["id"] for e in R.pool_matches(lambda t: "arthur" in t.lower())] == ["x9"]
    assert "x_entries[:POOL_X_MAX]" in RUN
    assert "RIYIO_RAPID_MAX_MIN: ${{ vars.RIYIO_RAPID_MAX_MIN }}" in WF


def _p(place):
    return {"place": place}


def test_sub_location_is_a_second_place_time_of_day_is_not():
    sp = story.same_place
    assert not sp(_p("office"), _p("office hallway"))
    assert not sp(_p("hospital"), _p("hospital parking lot"))
    assert sp(_p("park bench, day"), _p("park bench at sunset"))
    assert sp(_p("bench"), _p("train station bench"))
    assert sp(_p("train station bench"), _p("train station bench (sunset)"))
    assert sp(_p(""), _p("office hallway"))                                # unknown never invents a 2nd scene


def _c(a, b, place, last=False, quote=None):
    return {"start": a, "end": b, "place": place, "characters": ["Mike"], "quote": quote or f"line at {a} here now",
            "is_last": last, "punch_word": "x", "punch_time": b - 1}


def test_conversations_two_places_vs_one_sitting():
    two = story.parse_conversations({"main_character": "Mike", "conversations": [
        _c(20, 35, "office"), _c(90, 110, "office hallway", True)]})[0]
    assert len(story.arrange(two, [])) == 2
    two = story.parse_conversations({"main_character": "Mike", "conversations": [
        _c(20, 35, "hospital"), _c(90, 110, "hospital parking", True)]})[0]
    assert len(story.arrange(two, [])) == 2
    one = story.parse_conversations({"main_character": "Mike", "conversations": [
        _c(20, 35, "train station bench, day"), _c(60, 80, "train station bench at sunset", True)]})[0]
    assert len(story.arrange(one, [])) == 1
    one = story.parse_conversations({"main_character": "Mike", "conversations": [
        _c(20, 35, ""), _c(80, 95, "office", True)]})[0]
    assert len(story.arrange(one, [])) == 1


def test_name_link_find_are_paused_by_default():
    env = {"SOURCE_URL": "https://www.youtube.com/watch?v=aaaaaaaaaa1", "SOURCE_NAME": "Iron Man",
           "RIYIO_REQUEST_MODES": ""}
    with mock.patch.dict(os.environ, env), mock.patch.object(R, "build_from_name") as bn, \
            mock.patch.object(R, "build_from_youtube_link") as bl:
        assert R._preferred_source(set(), set(), True) is None
        assert not bn.called and not bl.called
    with mock.patch.dict(os.environ, {**env, "RIYIO_REQUEST_MODES": "1"}), \
            mock.patch.object(R, "build_from_name", return_value=None) as bn, \
            mock.patch.object(R, "build_from_youtube_link", return_value={"ok": 1}) as bl:
        assert R._preferred_source(set(), set(), True) == {"ok": 1}      # code kept, works when switched on
    with mock.patch.dict(os.environ, {"SOURCE_URL": "", "SOURCE_NAME": "", "FIND": "Iron Man fight",
                                      "RIYIO_REQUEST_MODES": ""}), \
            mock.patch.object(R, "build_from_find") as bf, mock.patch.object(R.link_queue, "pending", return_value=[]), \
            mock.patch.object(R, "_load_pool", return_value={"clips": []}), mock.patch.object(R, "POOL_DOC", {"clips": []}), \
            mock.patch.object(R.RES, "taken_ids", return_value=set()), \
            mock.patch.object(R.channel_source, "candidates", return_value=[]), \
            mock.patch.object(R, "query_plan", return_value=[]):
        try:
            R.build_with_candidates(set(), set(), True)
        except RuntimeError:
            pass
        assert not bf.called
    assert "RIYIO_REQUEST_MODES: ${{ vars.RIYIO_REQUEST_MODES }}" in WF and WF.count("PAUSED (BiBi Dec 4") == 3
    assert "RIYIO_AUTO_PUBLISH" in WF and "\n  schedule:" not in WF
    # GitHub must actually run the pytest tests (test_dialogue_guard.py has no script runner)
    assert "python -m pytest tests/" in WF



def test_short_one_scene_builds_and_is_never_padded():
    tl = style.plan_story_timeline([0.21 + i * 0.5 for i in range(390)], 45.0, 200.0, [12.0], 11.4)
    assert tl["flash_s"] == [] and abs(tl["total_s"] - 18.0) < 0.01
    assert R.TOTAL_MIN <= tl["total_s"] <= 60
    i = RUN.index('if sum(r["len"] for r in order) < story.SUM_MIN_S:')
    block = RUN[i:RUN.index("budget = story.trim_to_budget", i)]
    assert "reject" not in block and "raise" not in block                  # 27s is a wish, never a reject
    assert story.CONV_MIN_S <= 3.0 and style.DIALOGUE_MIN_S <= 8.0
    order = [{"src": "main", "place": "bench", "ds": 100.0, "win_end": 10.0, "natural_len": 10.0, "is_last": True,
              "words_all": [], "quote": "q", "punch_time": 109.0}]
    longer = {**order[0], "ds": 80.0, "win_end": 30.0, "natural_len": 30.0}
    with mock.patch.object(R, "_prepare_conversation", return_value=longer), \
            mock.patch.object(R, "other_scene", return_value=True):
        assert R.extend_to_fit(order, {"main": _sp(300.0)}, 6) is False     # earlier picture is another scene
    assert order[0]["natural_len"] == 10.0 and len(order) == 1             # stays one real conversation


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
