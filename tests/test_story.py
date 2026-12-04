"""RIYIO story edit (BiBi's ref1 + corrections, Dec 4 2026):
- 2 or 3 SEPARATE conversations of the film's lead (different place / time), never one long conversation split up,
  never a fixed line ("What motivates you" was only the reference's example), 2 is as good as 3;
- video starts on conversation 1, flash + whoosh into 2, hard cut into 3, drop on the LAST punch word;
- ~6s ending montage of the same lead in different situations; no captions / dialogue after the drop;
- no end card, no MADE BY; an old single-window director answer never becomes the old one-scene edit."""
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from pipeline_lib import story  # noqa: E402
from pipeline_lib import gemini_brain as GB  # noqa: E402
import run_v2 as R  # noqa: E402

TSX = (ROOT / "remotion" / "src" / "JuraijEdit.tsx").read_text()
RUN = (ROOT / "run_v2.py").read_text()
WF = (ROOT / ".github" / "workflows" / "riyio-v2.yml").read_text()


def conv(start, end, place, chars=("Mike",), **kw):
    return {"start": start, "end": end, "place": place, "characters": list(chars), "quote": kw.pop("quote", "a b c"),
            **kw}


PLAN3 = {"main_character": "Mike", "punch_word": "Mike", "punch_time": 150.0,
         "conversations": [conv(20, 27, "night cafe", ("Mike", "Girl")),
                           conv(60, 83, "day street", ("Mike", "Sharon"),
                                object={"name": "car", "mention_t": 66.0, "shot_t": 95.0}),
                           conv(130, 151, "dim lounge", ("Mike", "Woman"), is_last=True, punch_word="Mike",
                                punch_time=150.0, list_items=[140.0, 141.5, 143.0, 144.5],
                                reaction_shots=[132.0, 135.0])]}


# ---------------------------------------------------------------- director answer -> conversations
def test_parse_three_conversations():
    cs, legacy = story.parse_conversations(PLAN3)
    assert not legacy and len(cs) == 3
    assert [c["is_last"] for c in cs] == [False, False, True]
    assert cs[1]["object"]["name"] == "car" and cs[2]["list_items"] == [140.0, 141.5, 143.0, 144.5]


def test_two_conversations_are_enough():
    p = {**PLAN3, "conversations": PLAN3["conversations"][1:]}
    cs, _ = story.parse_conversations(p)
    order = story.arrange(cs, [])
    assert len(order) == 2 and order[-1]["place"] == "dim lounge"


def test_legacy_single_window_is_flagged_not_trusted():
    cs, legacy = story.parse_conversations({"dialogue_start": 30, "dialogue_end": 45, "punch_word": "x",
                                            "punch_time": 44})
    assert legacy and len(cs) == 1 and cs[0]["is_last"]


def test_one_conversation_split_in_two_is_one():
    # same clip, same place, right after each other = ONE conversation cut in pieces (BiBi: never 2 scenes)
    p = {"main_character": "Mike", "conversations": [conv(20, 35, "office"), conv(36, 50, "office", is_last=True)]}
    cs, _ = story.parse_conversations(p)
    assert len(cs) == 1
    # same clip, place unknown -> not proven separate
    p = {"main_character": "Mike", "conversations": [conv(20, 35, ""), conv(80, 95, "", is_last=True)]}
    assert len(story.parse_conversations(p)[0]) == 1
    # Gemini itself says it is a piece of the other one
    p = {"main_character": "Mike", "conversations": [conv(20, 35, "office"),
                                                     conv(80, 95, "street", separate_from_others=False, is_last=True)]}
    assert len(story.parse_conversations(p)[0]) == 1
    # same place again in another clip with the same words = the same exchange
    a = story.parse_conversations({"main_character": "Mike", "conversations": [conv(20, 35, "bar", quote="you into cars")]})[0]
    b = story.parse_conversations({"main_character": "Mike", "conversations": [conv(50, 65, "bar", quote="you into cars")]}, "x1")[0]
    assert len(story.arrange(a, b)) == 1


def test_only_the_lead_scenes():
    p = {"main_character": "Tony Stark", "conversations": [
        conv(20, 30, "lab", ("Pepper", "Happy")),                        # lead not in it -> dropped
        conv(60, 80, "cave", ("Tony Stark", "Yinsen")),
        conv(100, 120, "press room", ("Tony",), lead_present=True, is_last=True)]}
    cs, _ = story.parse_conversations(p)
    assert [c["place"] for c in cs] == ["cave", "press room"]
    p2 = {"main_character": "Tony Stark", "conversations": [conv(60, 80, "cave", ("Tony Stark",), lead_present=False)]}
    assert story.parse_conversations(p2)[0] == []


def test_arrange_punch_last_max_three_extras_fill():
    main, _ = story.parse_conversations({**PLAN3, "conversations": [PLAN3["conversations"][2]]})
    extra, _ = story.parse_conversations({"main_character": "Mike", "conversations": [
        conv(10, 20, "night cafe"), conv(40, 60, "day street"), conv(90, 100, "garage")]}, "x1")
    for c in extra:
        c["is_last"] = False
    order = story.arrange(main, extra)
    assert len(order) == 3 and order[-1]["src"] == "main" and order[-1]["is_last"]
    assert sum(c["is_last"] for c in order) == 1


def test_no_fixed_line_or_count_in_prompts():
    for txt in (GB.PROMPT, GB.DIALOGUE_PROMPT, GB.QC_PROMPT):
        assert "motivates" not in txt.lower()
    assert "2 is fine" in GB.PROMPT and "NEVER split one long continuous conversation" in GB.PROMPT
    assert "main_character" in GB.PROMPT and '"conversations"' in GB.PROMPT
    assert "~9s" not in GB.PROMPT and "intro montage" not in GB.PROMPT.split("Rules:")[1].replace(
        "NO action intro\n  montage", "")


def test_qc_prompt_matches_story_structure():
    q = GB.QC_PROMPT
    assert "1 or 2 conversations are fully OK" in q and "one conversation split into parts" in q
    assert "an action / montage intro" in q
    assert "caption after the drop" in q and "MADE BY" in q
    assert "more than ~20 seconds of talking" not in q


GENRES = ("movies", "web_series", "anime", "cartoons", "games", "sports")


def test_every_genre_same_structure():
    # the structure is genre-generic: the director / QC / extra pass name every genre, extra searches exist per genre
    for g in ("web series", "anime", "cartoon", "game", "sports"):
        assert g in GB.PROMPT.lower(), g
    assert "This is the SAME for every genre" in GB.PROMPT
    for g in GENRES:
        qs = story.dialogue_queries("Naruto", "Naruto Uzumaki", g)
        assert len(qs) == 4 and all(q.startswith("Naruto Naruto Uzumaki") for q in qs)
        assert not any("trailer" in q for q in qs)
    assert "english dub" in story.dialogue_queries("x", "y", "anime")[0]
    assert "cutscene" in story.dialogue_queries("x", "y", "games")[0]
    assert "team radio" in story.dialogue_queries("x", "y", "sports")[0]
    assert story.dialogue_queries("x", "y", "unknown") == story.dialogue_queries("x", "y", "movies")
    assert '"genre": genre' in RUN                      # the extra-dialogue pass knows the genre


def test_lead_match_any_genre():
    for lead, chars in (("Lewis Hamilton", ["Hamilton", "Bono"]), ("Kratos", ["Kratos", "Atreus"]),
                        ("Monkey D. Luffy", ["Luffy", "Zoro"]), ("SpongeBob", ["SpongeBob", "Patrick"]),
                        ("Wednesday Addams", ["Wednesday"])):
        assert story.lead_ok({"characters": chars}, lead), lead
    assert not story.lead_ok({"characters": ["The Joker"]}, "The Batman")


# ---------------------------------------------------------------- inserts (object cutaway, list ping-pong)
def test_object_insert_and_list_ping_pong():
    cs, _ = story.parse_conversations(PLAN3)
    ins = story.plan_inserts(cs[1], 60.0, 23.0)
    assert [i["kind"] for i in ins] == ["object"] and ins[0]["src_t"] == 95.0 and abs(ins[0]["at"] - 6.3) < 1e-6
    last = cs[2]
    ins = story.plan_inserts(last, 130.0, 20.5, punch_rel=20.0)
    assert [i["kind"] for i in ins] == ["reaction"] * 4
    assert [i["src_t"] for i in ins] == [132.0, 135.0, 132.0, 135.0]       # speaker <-> listener on each item
    assert all(i["at"] + i["dur"] <= 20.0 - 0.15 for i in ins)             # never over the punch word


def test_insert_never_covers_punch():
    c = {"list_items": [100.0, 101.0, 109.8], "reaction_shots": [95.0], "object": None}
    ins = story.plan_inserts(c, 90.0, 20.2, punch_rel=19.9)
    assert len(ins) == 2 and all(i["at"] + i["dur"] <= 19.75 for i in ins)


def test_trim_to_budget_keeps_last():
    out = story.trim_to_budget([25.0, 20.0, 28.0], 52.0)
    assert out[-1] == 28.0 and abs(sum(out) - 52.0) < 1e-6


def test_lead_shots_win_the_ending():
    sh = story.weight_lead_shots([{"t": 1, "energy": 6, "lead": True}, {"t": 2, "energy": 6, "lead": False},
                                  {"t": 3, "energy": 6}])
    assert [s["energy"] for s in sh] == [8.0, 3.0, 6.0]


# ---------------------------------------------------------------- render + run wiring
def test_remotion_scenes_flash_and_no_made_by():
    assert "sceneFlashFrames" in TSX and "SCENE_FLASH_FRAMES" in TSX and "scenes.map(" in TSX
    assert "MADE BY" not in TSX.upper() and "endCard" not in TSX   # nothing renders an end card
    # inserts are muted (conversation audio continues)
    blk = TSX[TSX.index("(s.inserts || [])"):]
    assert "muted" in blk[:400]


def test_run_wires_story_props():
    for k in ('"scenes": scenes', '"sceneFlashFrames": flash_frames', '"introClips": []',
              "plan_story_timeline(", 'mode="dialogue"', "story.arrange(", "whoosh_frames"):
        assert k in RUN, k
    assert "sfx_frames(drop_frame, flash_frames" in RUN    # a whoosh leads into the scene change flash only
    assert "plan_timeline(" not in RUN.replace("plan_story_timeline(", "")


def test_story_checks():
    good = {"conversations": 2, "intro_s": 0.0, "caption_last_end_s": 40.0, "montage_start_s": 40.0, "outro_s": 6.0,
            "end_card": "none", "made_by": "none"}
    assert R.story_checks(good) == []
    assert not R.story_checks({**good, "conversations": 1}) and R.story_checks({**good, "conversations": 0})
    assert R.story_checks({**good, "intro_s": 9.0})
    assert R.story_checks({**good, "caption_last_end_s": 42.0})
    assert R.story_checks({**good, "outro_s": 11.0})


def test_branch_runs_never_push():
    assert "github.ref == 'refs/heads/main'" in WF and "RIYIO_NO_PUSH" in WF
    save = WF[WF.index("Save learned blocklist"):]
    assert "if: always() && github.ref == 'refs/heads/main'" in save[:200]
    with mock.patch.dict(os.environ, {"RIYIO_NO_PUSH": "1", "GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "a/b",
                                      "GH_TOKEN": "t"}):
        from pipeline_lib import on_demand as OD, clip_reserve as CR
        assert OD.no_push() and OD.push_queue() is False
        assert isinstance(CR.default_backend(), CR.ReadOnlyGitHubBackend)
        assert R._queue_x([{"url": "https://x.com/a/status/1"}], "t") == []


# ---------------------------------------------------------------- build_draft: never the old one-scene edit
def _prep(c, sp, mw):
    ws = [{"word": w, "s": 0.4 + k * 0.5, "e": 0.8 + k * 0.5} for k, w in enumerate("we talk about the deal Mike".split())]
    return {**c, "ds": c["start"], "words_all": ws, "win_end": c["end"] - c["start"], "natural_len": c["end"] - c["start"]}


def test_legacy_answer_without_more_conversations_is_rejected():
    with tempfile.TemporaryDirectory() as td:
        cwd = os.getcwd()
        os.chdir(td)
        try:
            with mock.patch.object(R, "run"), mock.patch.object(R, "detect_letterbox", return_value=""), \
                    mock.patch.object(R, "gemini_ok", return_value=True), \
                    mock.patch.object(R, "analyze", return_value={"dialogue_start": 30, "dialogue_end": 45,
                                                                  "punch_word": "Mike", "punch_time": 44,
                                                                  "language": "en"}), \
                    mock.patch.object(R, "prepare_conversation", side_effect=_prep), \
                    mock.patch.object(R, "fetch_extra_sources", return_value=iter([])) as fx:
                try:      # BiBi Dec 4 11:33: 1 conversation is OK -> it is NOT rejected for being alone
                    R.build_draft(Path("s.mp4"), {"title": "t", "url": ""}, 120.0, 1920, 1080, "name:x", True, 1, set())
                except R.CandidateRejected as e:
                    assert "no usable conversation" not in str(e), e
                except Exception:
                    pass          # the mocked source has no song / files: it got past the conversation step
                assert fx.call_args.kwargs.get("mode") == "dialogue"     # it still looked for a 2nd separate one
        finally:
            os.chdir(cwd)


def test_conversation_bank_carries_the_lead_across_candidates():
    """A scene clip usually holds ONE conversation of the lead: a rejected candidate's conversations are kept and
    the next clip of the same title / lead adds to them (never thrown away, never one-scene)."""
    with tempfile.TemporaryDirectory() as td:
        cwd = os.getcwd()
        os.chdir(td)
        try:
            Path("clips").mkdir()
            Path("clips/source.mp4").write_bytes(b"x" * 100)
            R.CONV_BANK.clear()
            sp = {"path": Path("clips/source.mp4"), "dur": 120.0, "lo": 15.0, "ue": 108.0, "crop": "", "sung": [],
                  "info": {"url": "https://www.youtube.com/watch?v=aaaaaaaaaaa", "title": "Iron Man workshop"}}
            r = {"src": "main", "place": "workshop", "ds": 20.0, "quote": "q", "src_url": sp["info"]["url"],
                 "words_all": [], "win_end": 12.0, "natural_len": 12.0, "is_last": True, "order": 0}
            keys = R._bank_keys({"title": "Iron Man workshop"}, {"title": "Iron Man"}, "Tony Stark")
            assert "tony stark" in {k.replace("_", " ").replace("-", " ") for k in keys} or keys
            R.bank_save(keys, {"main": sp}, [r])
            Path("clips/source.mp4").write_bytes(b"y")                   # the next candidate overwrites source.mp4
            got = R.bank_take(R._bank_keys({}, {"title": "Iron Man"}, "Tony Stark"), {"https://other"})
            assert len(got) == 1 and got[0]["sp"]["path"] != Path("clips/source.mp4")
            assert got[0]["sp"]["path"].read_bytes() == b"x" * 100        # private copy survives
            assert R.bank_take(keys, {sp["info"]["url"]}) == []           # never reused against its own clip
            assert R.bank_take(R._bank_keys({}, {"title": "Kung Fu Panda"}, "Po"), set()) == []
            R.bank_save(keys, {"main": sp}, [r])                         # no duplicates
            assert len(R.CONV_BANK) == 1
        finally:
            R.CONV_BANK.clear()
            os.chdir(cwd)


def test_build_draft_uses_banked_conversations():
    assert "bank_take(bkeys" in RUN and "bank_and_reject(" in RUN
    assert RUN.count("bank_and_reject(") >= 3                          # def + both reject points


def test_short_conversations_are_extended_inside_their_own_scene():
    """Real scene clips give tight 3-6s conversations: they grow earlier in the SAME scene (never a new one)."""
    sp = {"lo": 15.0, "path": Path("x.mp4"), "dur": 200.0, "ue": 180.0, "crop": "", "sung": [], "info": {}}
    order = [{"src": "main", "place": "a", "ds": 50.0, "win_end": 5.0, "natural_len": 5.0, "is_last": False,
              "words_all": [], "quote": "q"},
             {"src": "main", "place": "b", "ds": 100.0, "win_end": 4.0, "natural_len": 4.0, "is_last": True,
              "words_all": [], "quote": "q", "punch_time": 103.5}]
    seen = []

    def fake(c, spx, mw):
        seen.append((c["start"], c["end"], c["quote"]))
        L = c["end"] - c["start"]
        return {**c, "ds": c["start"], "words_all": [{"word": "w", "s": 0.5, "e": 0.9}], "win_end": L, "natural_len": L}
    with mock.patch.object(R, "_prepare_conversation", side_effect=fake):
        assert R.extend_to_fit(order, {"main": sp}, 6) is True
    assert order[1]["natural_len"] > order[0]["natural_len"]                    # the punch conversation gets more
    assert sum(r["natural_len"] for r in order) >= story.SUM_MIN_S
    assert all(q == "" for _, _, q in seen)                                    # window grows, quote check off
    assert seen[0][1] == 104.0 and all(e in (55.0, 104.0) for _, e, _ in seen)  # ends stay: same scene, earlier lines
    assert order[1]["ds"] < 100.0
    big = [{**order[0], "natural_len": 20.0}, {**order[1], "natural_len": 20.0}]
    with mock.patch.object(R, "_prepare_conversation", side_effect=fake):
        assert R.extend_to_fit(big, {"main": sp}, 6) is False                  # long enough: untouched


def test_small_leftover_need_still_grows_own_scene():
    """Run 3: need was only ~1.9s and the old weighted split made every add < 1.5s, so nothing grew. Now the
    punch conversation tries first with a few seconds of its own scene."""
    sp = {"lo": 15.0, "path": Path("x.mp4"), "dur": 300.0, "ue": 280.0, "crop": "", "sung": [], "info": {}}
    order = [{"src": "main", "place": "cab", "ds": 82.5, "win_end": 8.57, "natural_len": 8.57, "is_last": False,
              "words_all": [], "quote": "q"},
             {"src": "main", "place": "library", "ds": 219.0, "win_end": 17.56, "natural_len": 17.56,
              "is_last": True, "words_all": [], "quote": "q", "punch_time": 236.0}]
    seen = []

    def fake(c, spx, mw):
        seen.append((c["start"], c["end"]))
        L = c["end"] - c["start"]
        return {**c, "ds": c["start"], "words_all": [{"word": "w", "s": 0.5, "e": 0.9}], "win_end": L, "natural_len": L}
    with mock.patch.object(R, "_prepare_conversation", side_effect=fake):
        assert R.extend_to_fit(order, {"main": sp}, 6) is True
    assert seen[0] == (219.0 - 3.0, 219.0 + 17.56) or seen[0][0] < 219.0      # the library scene, earlier lines
    assert seen[0][1] == 219.0 + 17.56                                          # its end (the punch) stays
    assert sum(r["natural_len"] for r in order) >= story.SUM_MIN_S


def test_extend_never_grows_into_another_conversation_of_the_same_clip():
    sp = {"lo": 15.0, "path": Path("x.mp4"), "dur": 300.0, "ue": 280.0, "crop": "", "sung": [], "info": {}}
    a = {"src": "main", "place": "bar", "ds": 40.0, "win_end": 20.0, "natural_len": 20.0, "is_last": False,
         "words_all": [], "quote": "q"}
    b = {"src": "main", "place": "street", "ds": 61.0, "win_end": 4.0, "natural_len": 4.0, "is_last": True,
         "words_all": [], "quote": "q", "punch_time": 64.0}
    assert abs(R.own_scene_floor(b, [a, b], sp) - 60.3) < 1e-6
    seen = []

    def fake(c, spx, mw):
        seen.append((c["start"], c["end"]))
        L = c["end"] - c["start"]
        return {**c, "ds": c["start"], "words_all": [], "win_end": L, "natural_len": L}
    with mock.patch.object(R, "_prepare_conversation", side_effect=fake):
        R.extend_to_fit([a, b], {"main": sp}, 6)
    assert seen and all(st >= 15.0 for st, _ in seen)                           # never into the intro skip
    assert all(st >= 60.3 - 1e-6 for st, e in seen if e == 65.0)                # b never reaches back into a
    assert b["ds"] == 61.0 and a["ds"] < 40.0                                  # a grows in its own scene instead


def test_two_conversations_are_enough_and_one_also_builds():
    assert "return len(story.arrange(main_ready, extra_ready)) >= 2" in RUN    # a 2nd separate one is searched
    assert "if not order:" in RUN and "1-scene edit" in RUN and "if len(order) < 2:" not in RUN
    assert "too short for a 35s video" not in RUN and "too short for a" not in Path(
        R.__file__).with_name("pipeline_lib").joinpath("style.py").read_text()


def test_one_continuous_conversation_is_never_two_scenes():
    p = {"main_character": "John Wick", "conversations": [
        conv(80.0, 92.0, "yellow cab", ("John Wick",), quote="you have to get me out"),
        conv(92.1, 104.0, "yellow cab", ("John Wick",), quote="the high table", is_last=True)]}
    convs, _ = story.parse_conversations(p, "main")
    assert len(convs) == 1                                        # one continuous cab talk stays ONE conversation
    raw = [story.parse_conversations({**p, "conversations": [c]}, "main")[0][0] for c in p["conversations"]]
    assert story.same_conversation(raw[0], raw[1])
    assert len(story.arrange(raw[:1], raw[1:])) == 1              # -> fewer than 2 -> rejected, never split


def test_name_path_stays_on_the_title_longer():
    assert R.YT_MATCH_MAX >= 8 and len(R.NAME_QUERIES) >= 4


def _words_for(n=20):
    return [{"word": f"line{k}", "s": 0.3 + k * 0.5, "e": 0.7 + k * 0.5} for k in range(n)]


def _sp(dur):
    return {"path": Path("x.mp4"), "dur": dur, "lo": R.min_start(dur), "ue": R.usable_end(dur), "crop": "",
            "sung": [], "info": {"url": "u"}}


def test_late_conversation_in_a_long_clip_is_kept():
    """Run 2 dropped real conversations at 599-622s / 243-257s: a conversation in the last 10% of a long clip (or
    with Gemini times a bit past the end) is kept; only the file end clamps it."""
    seen = []

    def tw(src, s, length):
        seen.append((s, length))
        return _words_for(int(max(4, length * 1.5))), "en"
    with mock.patch.object(R, "transcribe_window", side_effect=tw):
        sp = _sp(640.0)                                   # ue = 620: the old clamp left 599.5-620 or less
        c = story.parse_conversations({"main_character": "Ellie", "conversations": [
            conv(612.0, 636.0, "camp", ("Ellie",), quote="", is_last=True)]})[0][0]
        r = R.prepare_conversation(c, sp, 6)
        assert r is not None and r["ds"] >= 612.0 - 1e-6 and r["ds"] + r["win_end"] <= 640.0
        c2 = {**c, "start": 625.0, "end": 650.0}             # Gemini times past the end of the file
        r2 = R.prepare_conversation(c2, sp, 6)
        assert r2 is not None and r2["ds"] + r2["win_end"] <= 639.8
        c3 = {**c, "start": 5.0, "end": 14.0}                # early exchange in a long clip (intro skip would zero it)
        r3 = R.prepare_conversation(c3, sp, 6)
        assert r3 is not None and r3["ds"] >= 1.0


def test_mmss_times_are_read_as_minutes_seconds_when_they_do_not_fit():
    c = story.parse_conversations({"main_character": "Arya", "conversations": [
        conv(412.0, 444.0, "great hall", ("Arya",), quote="", is_last=True, punch_time=443.0,
             reaction_shots=[420.0])]})[0][0]
    alt = story.mmss_variant(c, 300.0)                     # 4:12-4:44 in a 5-minute clip
    assert alt and alt["start"] == 252.0 and alt["end"] == 284.0 and alt["punch_time"] == 283.0
    assert alt["reaction_shots"] == [260.0]
    assert story.mmss_variant({**c, "start": 170.0, "end": 190.0}, 300.0) is None   # 1:70 is not MM:SS
    calls = []

    def tw(src, s, length):
        calls.append(s)
        return (_words_for(30), "en") if s < 300 else ([], "en")
    with mock.patch.object(R, "transcribe_window", side_effect=tw):
        r = R.prepare_conversation(c, _sp(300.0), 6)
    assert r is not None and 252.0 <= r["ds"] <= 255.0 and r["times"] == "mmss"   # (30s cap for the last one)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
