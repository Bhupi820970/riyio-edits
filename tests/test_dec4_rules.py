"""BiBi Dec 4 (after the Arthur Morgan demo, run 47247835741):
1. white top banner sits directly on the picture (no blurred gap);
2. the picture must belong to the spoken line (inserts / earlier lines only from the same scene);
3. one sitting is ONE conversation (day vs sunset labels, angle change, pause) - two scenes need two places;
4. the ending montage only uses shots Gemini confirmed show the named lead, never the conversations' sitting;
5. one genre / mood per video (romance, emotional, action, comedy, dark, epic, hype);
6. every genre keeps working (movies, web series, anime, cartoons, games, sports);
7. songs: per-genre lists from what YT / IG edits use (phonk + instrumental included), Gemini picks the track."""
import json
import sys
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from pipeline_lib import story  # noqa: E402
from pipeline_lib import montage_select as msel  # noqa: E402
from pipeline_lib import song_mood as SM  # noqa: E402
from pipeline_lib import gemini_brain as GB  # noqa: E402
import build_genre_lists as BGL  # noqa: E402
import run_v2 as R  # noqa: E402

TSX = (ROOT / "remotion" / "src" / "JuraijEdit.tsx").read_text()
RUN = (ROOT / "run_v2.py").read_text()
LISTS = json.loads((ROOT / "config" / "genre_song_lists.json").read_text())
CAT = SM.load_catalog(ROOT / "config" / "songs_catalog.json")


def conv(start, end, place, other="Nun", chars=("Arthur Morgan", "Nun"), **kw):
    return {"start": start, "end": end, "place": place, "other_character": other, "characters": list(chars),
            "quote": kw.pop("quote", f"line {start}"), **kw}


# ---- 3. same sitting = one conversation ------------------------------------------------------------------------
RUN4 = {"main_character": "Arthur Morgan", "punch_word": "exists", "punch_time": 328,
        "conversations": [conv(120, 139, "train station bench day", quote="I've lived a bad life, sister"),
                          conv(237, 331, "train station bench sunset", is_last=True, punch_word="exists",
                               punch_time=328, quote="Take a gamble that love exists")]}


def test_run4_same_bench_is_one_conversation_never_two_scenes():
    convs, _ = story.parse_conversations(RUN4, "main")
    assert len(convs) == 1 and convs[0]["is_last"]               # the punch one survives, never split in two
    assert len(story.arrange(convs, [])) == 1                    # -> a 1-scene edit (BiBi 11:33), not 2 fake ones
    assert "if not order:" in RUN and "1-scene edit" in RUN


def test_time_of_day_angle_or_gap_never_makes_a_new_place():
    a = story.parse_conversations({"main_character": "Mike", "conversations": [conv(20, 30, "night cafe", "Girl", ("Mike", "Girl"))]})[0][0]
    for other_label in ("cafe at sunset", "Cafe (later)", "the cafe, morning", "night cafe"):
        b = {**a, "start": 300.0, "end": 320.0, "place": other_label, "src": "x1", "quote": "different words here"}
        assert story.same_conversation(a, b), other_label
    for unknown in ("", "night"):                                   # no real place given -> no proof of a change
        assert story.same_conversation(a, {**a, "start": 300.0, "end": 320.0, "place": unknown})


def test_real_place_changes_stay_separate_in_every_genre():
    pairs = [("yellow cab", "library stacks"),                    # movies (John Wick)
             ("office conference room", "rooftop bar"),           # web series
             ("school rooftop", "training ground"),               # anime
             ("kitchen", "jungle river"),                         # cartoons
             ("saloon", "train station bench"),                   # games
             ("pit wall team radio", "post-race press conference")]   # sports
    for p1, p2 in pairs:
        p = {"main_character": "Lead", "conversations": [conv(20, 30, p1, "A", ("Lead", "A")),
                                                         conv(80, 95, p2, "B", ("Lead", "B"), is_last=True)]}
        assert len(story.parse_conversations(p, "main")[0]) == 2, (p1, p2)


def test_director_and_qc_prompts_lock_the_same_sitting_rule():
    assert "The SAME SITTING is ONE conversation" in GB.PROMPT and "physical PLACE only" in GB.PROMPT
    assert "SAME sitting" in GB.QC_PROMPT and "DIFFERENT PHYSICAL PLACE" in GB.DIALOGUE_PROMPT


# ---- 2. picture belongs to the line -----------------------------------------------------------------------------
def test_inserts_only_from_the_same_conversation_or_scene():
    c = {"object": {"name": "car", "mention_t": 105.0, "shot_t": 400.0}, "list_items": [104.0, 106.0, 108.0],
         "reaction_shots": [250.0, 107.5]}
    ins = story.plan_inserts(c, 100.0, 15.0, punch_rel=14.0)
    assert not any(i["kind"] == "object" for i in ins)          # car shot 5 minutes away: another scene
    assert ins and all(i["src_t"] == 107.5 for i in ins)         # only the reaction inside this conversation
    c2 = {**c, "object": {"name": "car", "mention_t": 105.0, "shot_t": 118.0}}
    assert any(i["kind"] == "object" for i in story.plan_inserts(c2, 100.0, 15.0, punch_rel=14.0))


def test_earlier_lines_only_when_the_picture_is_the_same_scene():
    sp = {"path": Path("x.mp4"), "crop": ""}
    r = {"ds": 100.0, "win_end": 8.0}
    same, other = np.full(64, 1 / 64), np.zeros(64)
    other[0] = 1.0
    with mock.patch.object(R.msel, "color_hist", side_effect=[other, same]):
        assert R.other_scene(sp, 95.0, r) is True
    with mock.patch.object(R.msel, "color_hist", side_effect=[same, same]):
        assert R.other_scene(sp, 95.0, r) is False
    assert "not other_scene(srcs[r[\"src\"]], new[\"ds\"], r)" in RUN


# ---- 4. montage = the named lead only ---------------------------------------------------------------------------
def _ch(src, s, shot):
    return msel.Chunk(src, s, s + 2.0, hash=int(s * 1000) * 7919, motion=10.0, shot=shot)


def test_montage_uses_only_confirmed_lead_shots():
    chs = [_ch("m1", 10, 1), _ch("m1", 12, 1), _ch("m1", 30, 2), _ch("m1", 50, 3), _ch("m1", 70, 4)]
    msel.apply_gemini(chs, [{"t": 11, "energy": 8, "lead": True},            # lead -> its whole camera shot
                            {"t": 31, "energy": 9, "lead": False},           # camp group without Arthur
                            {"t": 51, "energy": 7, "lead": True, "fits_mood": False}], "m1")   # off-mood
    got = msel.lead_chunks(chs)
    assert [c.s for c in got] == [10, 12]                       # unrated shot 4 (t=70) is never used either
    chs[1].extra["conversation_look"] = True                    # back at the nun bench
    assert [c.s for c in msel.lead_chunks(chs)] == [10]


def test_conversation_look_is_flagged():
    bench = np.zeros(64)
    bench[5] = 1.0
    horse = np.zeros(64)
    horse[40] = 1.0
    a, b = _ch("main", 200, 9), _ch("m1", 40, 1)
    hists = {id(a): bench, id(b): horse}
    assert msel.mark_conversation_looks([a, b], [bench], lambda c: hists[id(c)]) == 1
    assert a.extra.get("conversation_look") and not b.extra.get("conversation_look")


def test_fewer_lead_shots_means_fewer_longer_beat_cuts_not_fillers():
    lens = [14, 14, 14, 14, 28, 14, 14, 28, 40]
    m = msel.merge_cuts(lens, 6)
    assert len(m) == 6 and sum(m) == sum(lens) and m[0] == lens[0]
    assert "if n_lead < MIN_MONTAGE_CUTS:" in RUN and "msel.select(mchunks" in RUN


# ---- 1. banner attached ---------------------------------------------------------------------------------------
def test_banner_sits_on_the_picture():
    assert "const bannerTop = Math.max(0, Math.round(pic.y) - BANNER_H);" in TSX
    assert "top: bannerTop" in TSX and "height: BANNER_H" in TSX and "const BANNER_H = 135;" in TSX
    pic_y = 371                                                    # run 4 picture rect
    assert max(0, pic_y - 135) + 135 == pic_y                      # banner bottom = picture top: no gap


# ---- 5 / 7. one mood, per-genre song lists, Gemini picks -------------------------------------------------------
def test_one_mood_per_video_all_genres_have_a_list():
    assert set(SM.SCENE_MOODS) == {"romance", "emotional", "action", "comedy", "dark", "epic", "hype"}
    for v, want in (("love", "romance"), ("romantic", "romance"), ("sad", "emotional"), ("fight", "action"),
                    ("funny", "comedy"), ("villain", "dark"), ("emotional_romance", "emotional")):
        assert SM.scene_mood({"scene_mood": v}) == want, v
    files = {s["file"] for s in CAT}
    for m in SM.SCENE_MOODS:
        gl = SM.genre_list(m, LISTS)
        assert gl.get("songs") and set(gl["songs"]) <= files and gl.get("sources") and gl.get("what_edits_use"), m


def test_lists_match_what_edits_use_and_offer_phonk_and_instrumental():
    st = LISTS["styles"]
    L = {k: v["songs"] for k, v in LISTS["lists"].items()}
    old = {k: v.get("old_songs", v["songs"]) for k, v in LISTS["lists"].items()}
    assert "emotional_31.mp3" in old["sad_emotional"]              # the Arthur goodbye song stays in the backup list
    assert any(st[f] == "phonk" for f in L["action"]) and any(st[f] == "phonk" for f in L["hype"])
    assert any(st[f] == "instrumental" for f in L["sad_emotional"]) and any(st[f] == "instrumental" for f in L["epic"])
    assert not any(f.startswith(("aggressive_", "hype_")) for f in L["sad_emotional"] + L["love_romance"])
    assert not any(f.startswith(("emotional_", "romance_")) for f in L["comedy"] + L["action"] + L["hype"])
    built = json.loads(json.dumps(BGL.build([c for c in CAT if not c.get("bibi")])))["lists"]          # the script still rebuilds the old lists
    assert {k: v["songs"] for k, v in built.items()} == old


def test_bibi_song_list_replaces_old_lists_dec9():
    """BiBi Dec 9: his own songs are the genre lists; the old list of each genre is kept as old_songs (backup)."""
    bibi = set(LISTS.get("bibi_files") or [])
    assert bibi and bibi <= {s["file"] for s in CAT}
    for name, v in LISTS["lists"].items():
        assert set(v["songs"]) <= bibi, name
        assert v.get("old_songs"), name
    # a slowed BiBi phonk (low BPM) is never dropped by the tempo filter
    f = next(iter(sorted(bibi)))
    pool = SM.rank_songs("hype", [{"file": f, "mood": "hype"}], {f: {"bpm": 60}},
                         lists={"lists": {"hype": {"songs": [f]}}, "scene_to_list": {"hype": "hype"}, "bibi_files": [f]})
    assert pool == [f]


def test_lists_never_delete_songs_and_fallback_when_missing():
    assert len(CAT) >= 360                                         # songs are only ever added
    files = {s["file"] for s in CAT}
    assert {f"{m}_{i}.mp3" for m in ("romance", "hype", "aggressive", "emotional", "epic", "dark")
            for i in range(1, 61)} <= files                         # the original 360 are all still there
    assert len(files) == len(CAT)                                  # no duplicate file names
    pool = SM.rank_songs("romance", [s for s in CAT if s["mood"] == "dark"], {}, lists=LISTS)
    assert pool                                                    # list songs missing -> allowed moods still work


def test_gemini_picks_the_track_from_the_genre_list():
    order = [{"place": "bench", "words": [{"word": "love", "s": 0, "e": 0.3}], "punch_word": "exists"}]
    seen = {}

    def fake(video, mood, what, cands):
        seen.update(video=video, mood=mood, files=[c["file"] for c in cands], styles={c["style"] for c in cands})
        return {"order": [cands[3]["file"], "not_in_list.mp3"], "why": "aching goodbye", "model": "m"}
    with mock.patch.object(R, "gemini_pick_song", side_effect=fake), mock.patch.object(SM, "load_used", return_value=[]):
        pool, pick = R.choose_song_pool("emotional", CAT, {}, {"title": "RDR2"}, {}, "Arthur Morgan", "games", order)
    assert pool[0] == seen["files"][3] and "not_in_list.mp3" not in pool
    assert set(seen["files"]) <= set(LISTS["lists"]["sad_emotional"]["songs"]) and "instrumental" in seen["styles"]
    assert pick["list"] == "sad_emotional" and pick["why"] == "aching goodbye" and seen["mood"] == "emotional"
    with mock.patch.object(R, "gemini_pick_song", return_value={}), mock.patch.object(SM, "load_used", return_value=[]):
        pool2, _ = R.choose_song_pool("action", CAT, {}, {}, {}, "John Wick", "movies", order)
    assert pool2 and set(pool2) <= set(LISTS["lists"]["action"]["songs"])    # no Gemini -> list order


def test_song_prompt_is_guidance_not_a_lock():
    assert "Pick the song that fits THIS video best" in GB.SONG_PROMPT and "nothing is forced" in GB.SONG_PROMPT


# ---- BiBi Dec 4 11:33: 1 scene is OK; newgrokbot / clip-pool clips are used ----
from pipeline_lib import style  # noqa: E402


def _song(bpm=120):
    return [0.21 + i * 60.0 / bpm for i in range(390)]


def test_one_two_three_conversations_all_plan_and_pass_checks():
    for lens, flash, cut in (([22.0], [], []), ([10.0, 12.0], [10.0], []), ([8.0, 8.0, 9.0], [8.0], [16.0])):
        tl = style.plan_story_timeline(_song(), 45.0, 200.0, lens, lens[-1] - 0.6)
        assert tl["flash_s"] == flash and tl["hard_cut_s"] == cut, (lens, tl)
        pl = {"conversations": len(lens), "intro_s": 0.0, "outro_s": tl["outro_s"], "caption_last_end_s": 1.0,
              "montage_start_s": tl["drop_s"], "end_card": "none", "made_by": "none"}
        assert R.story_checks(pl) == [], (lens, R.story_checks(pl))
    assert R.story_checks({"conversations": 0, "outro_s": 6.0})                       # 0 is still rejected
    assert R.story_checks({"conversations": 4, "outro_s": 6.0})                       # 4 too


def test_one_sitting_is_still_one_conversation_not_two():
    def c(a, b, place, last=False):
        return {"start": a, "end": b, "place": place, "speaker": "Mike", "quote": f"line {a}",
                "punch_word": "x", "punch_time": b - 1, "is_last": last, "separate_from_others": True}
    cs, _ = story.parse_conversations({"main_character": "Mike",
                                       "conversations": [c(20, 35, "office"), c(36, 50, "the office", True)]})
    assert len(cs) == 1 and len(story.arrange(cs, [])) == 1      # one sitting -> a 1-scene edit, never 2


def _pool(*entries):
    return {"clips": [dict(e) for e in entries]}


def test_pool_matches_uses_ready_youtube_and_box_x_clips_best_first():
    doc = _pool({"id": "a1", "url": "https://www.youtube.com/watch?v=aaaaaaaaaa1", "title": "RDR2 Arthur talk",
                 "state": "ready", "file": "a1.mp4", "w": 1920, "h": 1080, "channel": "C"},
                {"id": "x1", "url": "https://x.com/u/status/1700000009", "title": "RDR2 Arthur 4k", "via": "box-x",
                 "state": "ready", "file": "x1.mp4", "w": 3840, "h": 2160, "channel": "u"},
                {"id": "r1", "url": "https://www.youtube.com/watch?v=rrrrrrrrrr1", "title": "RDR2 Arthur",
                 "state": "rejected", "file": "r1.mp4", "w": 1920, "h": 1080},
                {"id": "o1", "url": "https://www.youtube.com/watch?v=oooooooooo1", "title": "Other film",
                 "state": "ready", "file": "o1.mp4", "w": 1920, "h": 1080})
    with mock.patch.object(R, "POOL_DOC", doc), mock.patch.object(R.RES, "taken_ids", return_value=set()):
        got = [e["id"] for e in R.pool_matches(lambda t: "arthur" in t.lower())]
    assert got == ["x1", "a1"]


def test_download_any_prefers_the_pool_and_never_downloads_x_on_ci():
    doc = _pool({"id": "x1", "url": "https://x.com/u/status/1700000009", "title": "t", "state": "ready",
                 "file": "x1.mp4", "w": 1920, "h": 1080})
    with mock.patch.object(R, "POOL_DOC", doc), mock.patch.object(R.POOL, "download", return_value=True) as pd, \
            mock.patch.object(R, "download_url") as du:
        assert R.download_any("https://x.com/u/status/1700000009", Path("o.mp4"))["url"].startswith("https://x.com")
        assert pd.called and not du.called
        assert R.download_any("https://x.com/u/status/1700000001", Path("o.mp4")) is None      # not in pool
        assert not du.called
        R.download_any("https://www.youtube.com/watch?v=bbbbbbbbbb1", Path("o.mp4"))
        assert du.called                                                                     # RapidAPI path kept


def test_name_path_tries_pool_before_youtube_and_keeps_the_guards():
    i_pool = RUN.index("pool_matches(lambda t: name_matches(name, t), POOL_NAME_MAX)")
    i_x = RUN.index("def build_from_name")
    assert i_x < i_pool
    assert "x_entries[:POOL_X_MAX]" in RUN
    assert "X_WAIT_S" in RUN                       # the real X wait on main is kept (bounded)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
