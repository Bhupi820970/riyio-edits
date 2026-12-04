"""BiBi Dec 4 14:08 (run 47290970787, How to Train Your Dragon, "Meeting Toothless"): one word, then random
sounds, then one word; a ringtone at the end; a weak meme song; captions never rotate. These tests lock the fix:
  * a conversation is one continuous run of real spoken lines - one-word fragments with noise between them are
    never a scene (trimmed to the real run, or dropped);
  * SFX: exactly one hit (on the drop) and one whoosh per scene change, after conversation 1's last word, never
    over a spoken word, nothing on the montage cuts;
  * a ringtone-like / meme song never ships (detected by ear: a repeating high pure beep), files never deleted;
  * QC fails a video with any of the above, or a caption on a face;
  * captions rotate through the 15 real styles P01-P15 with no repeat until every style was used; R00 never;
  * captions never sit on a face."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
import caption_patterns as CP  # noqa: E402
from pipeline_lib import captions as C  # noqa: E402
from pipeline_lib import dialogue_guard as DG  # noqa: E402
from pipeline_lib import song_quality as SQ  # noqa: E402
from pipeline_lib import song_mood as SM  # noqa: E402
from pipeline_lib import story  # noqa: E402
import run_v2 as R  # noqa: E402

WF = (ROOT / ".github" / "workflows" / "riyio-v2.yml").read_text()
RUN = (ROOT / "run_v2.py").read_text()


def w(word, s, e=None):
    return {"word": word, "s": s, "e": s + 0.3 if e is None else e}


# the real words of run 47290970787's conversation (window 17.8-48.8s of 9gEZ6gDIGT4), relative to the window
HTTYD = [w("Chief", 0.0, 0.8), w("I", 5.26, 5.4), w("don't", 5.4, 6.4), w("have", 6.44, 6.68), w("any", 6.68, 6.84),
         w("more.", 6.84, 7.7), w("Thanks.", 29.38, 29.66)]


def lines(start, n, step=0.45):
    return [w(f"line{k}", start + k * step, start + k * step + 0.35) for k in range(n)]


def _sp(dur):
    return {"path": Path("x.mp4"), "dur": dur, "lo": R.min_start(dur), "ue": R.usable_end(dur), "crop": "",
            "sung": [], "info": {"url": "u"}}


# ------------------------------------------------------------------ 1. real spoken lines, never fragments
def test_one_word_fragments_with_noise_between_are_not_a_conversation():
    runs = DG.speech_runs(HTTYD)
    assert [len(r) for r in runs] == [1, 5, 1]                    # "Chief" | "I don't have any more." | "Thanks."
    got, why = DG.pick_speech_run(HTTYD, 6, punch_rel=29.4)
    assert got is None and "fragments" in why
    assert DG.max_inner_gap(HTTYD) > 20                           # 21.7s of dragon noises inside the old cut


def test_the_httyd_conversation_is_dropped_by_prepare():
    c = {"start": 17.8, "end": 47.5, "place": "cove", "characters": ["Hiccup"], "quote": "", "is_last": True,
         "punch_word": "Thanks", "punch_time": 46.8, "src": "main"}
    with mock.patch.object(R, "transcribe_window", return_value=(list(HTTYD), "en")):
        assert R._prepare_conversation(c, _sp(56.0), 6) is None


def test_a_conversation_is_trimmed_to_its_continuous_spoken_run():
    ws = [w("Hey", 0.2)] + lines(9.0, 14) + [w("Bye", 26.0)]     # stray word, real exchange, stray word
    c = {"start": 100.0, "end": 128.0, "place": "bar", "characters": ["Mike"], "quote": "", "is_last": False,
         "src": "main"}
    with mock.patch.object(R, "transcribe_window", return_value=(ws, "en")):
        r = R._prepare_conversation(c, _sp(300.0), 6)
    assert r is not None and len(r["words_all"]) == 14
    assert DG.max_inner_gap(r["words_all"]) <= DG.MAX_SPEECH_GAP_S
    assert 108.0 <= r["ds"] <= 109.5 and r["win_end"] < 9.0


def test_continuous_real_dialogue_is_kept_whole():
    ws = lines(0.3, 30, 0.6)
    got, why = DG.pick_speech_run(ws, 6)
    assert got == ws and why == ""
    ext, _ = DG.pick_speech_run(lines(0.3, 3) + lines(10.0, 8), 5, keep_end=True)   # extension keeps its end
    assert len(ext) == 8


# ------------------------------------------------------------------ 2. no stupid SFX
def test_only_one_hit_on_the_drop_and_one_whoosh_after_the_first_conversation():
    order = [{"words": lines(0.4, 10)}, {"words": lines(0.5, 12)}]
    conv_from, drop = [0, 300], 700
    hits, whoosh = R.sfx_frames(drop, [300], conv_from, order)
    assert hits == [drop] and len(whoosh) == 1
    last_word_end_f = order[0]["words"][-1]["e"] * R.FPS
    assert last_word_end_f <= whoosh[0] <= 300
    assert R.sfx_inside_speech(whoosh, R.WHOOSH_FRAMES, conv_from, order) == []
    assert R.sfx_frames(drop, [], [0], order[:1]) == ([drop], [])            # 1 conversation: no whoosh at all
    assert "hitFrames\": hit_frames" in RUN and 'pk.get("hit") and i > 0' not in RUN   # nothing on montage cuts


def test_a_whoosh_over_a_spoken_word_is_detected():
    order = [{"words": [w("go", 1.0, 1.6)]}]
    assert R.sfx_inside_speech([int(1.1 * R.FPS)], R.WHOOSH_FRAMES, [0], order)


# ------------------------------------------------------------------ 3. ringtone / meme songs never ship
def _write_wav(path, x, sr=22050):
    pcm = (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", str(sr), "-ac", "1", "-i", "-", str(path)],
                   input=pcm, check=True)


def _ringtone(sr=22050, dur=12.0):
    t = np.arange(int(sr * dur)) / sr
    bass = 0.25 * np.sin(2 * np.pi * 80 * t) * (0.5 + 0.5 * np.sign(np.sin(2 * np.pi * 2 * t)))
    beep = 0.30 * np.sin(2 * np.pi * 5280 * t) * ((t * 4) % 1 < 0.5)            # 5.28 kHz beep, 4x per second
    return bass + beep


def _music(sr=22050, dur=12.0):
    rng = np.random.default_rng(1)
    t = np.arange(int(sr * dur)) / sr
    chord = sum(0.12 * np.sin(2 * np.pi * f * t) for f in (220, 277, 330, 440, 660, 880, 1320))
    hats = 0.05 * rng.standard_normal(len(t)) * ((t * 8) % 1 < 0.1)
    return chord + hats


def test_ringtone_like_song_is_detected_by_ear_and_real_music_is_not():
    with tempfile.TemporaryDirectory() as d:
        a, b = Path(d) / "ring.wav", Path(d) / "music.wav"
        _write_wav(a, _ringtone())
        _write_wav(b, _music())
        bad, sc = SQ.ringtone_like(a)
        ok, sc2 = SQ.ringtone_like(b)
    assert bad and sc > SQ.RINGTONE_MAX
    assert not ok and sc2 <= SQ.RINGTONE_MAX


def test_meme_titles_and_tagged_ringtones_are_skipped_but_never_deleted():
    assert SQ.meme_title({"title": "GOOFY AHH BEAT", "artist": "Shmovin"})
    assert not SQ.meme_title({"title": "Strength of a Thousand Men", "artist": "Two Steps From Hell"})
    cat = [{"file": "hype_83.mp3", "title": "GOOFY AHH BEAT", "artist": "Shmovin", "mood": "hype"},
           {"file": "hype_99.mp3", "title": "Song", "artist": "X", "mood": "hype"},
           {"file": "hype_56.mp3", "title": "Turn Down for What", "artist": "DJ Snake", "mood": "hype"}]
    got = R.song_candidates(cat, {"hype_99.mp3": {"ringtone": True}})
    assert [x["file"] for x in got] == ["hype_56.mp3"]
    tags = SM.load_tags()
    assert tags["hype_83.mp3"]["ringtone"] is True                           # measured: 0.45 (real songs <= 0.05)
    assert any(x.get("file") == "hype_83.mp3" for x in SM.load_catalog())     # file + list untouched
    lists = json.loads((ROOT / "config" / "genre_song_lists.json").read_text())
    assert "hype_83.mp3" in lists["lists"]["comedy"]["songs"]


def test_song_taggers_never_wipe_the_ringtone_verdict():
    for f in ("scripts/tag_songs.py", "scripts/sync_songs_bank.py"):
        src = (ROOT / f).read_text()
        assert "{**(tags.get(" in src, f                                    # tag entries are merged, not replaced


def test_song_check_runs_once_and_is_cached():
    tags = {}
    with mock.patch.object(R.SQ, "ringtone_like", return_value=(True, 0.4)) as m, \
            mock.patch.object(R.SM, "save_tags"):
        assert R.song_sounds_ok("s.mp3", Path("s.mp3"), tags) is False
        assert R.song_sounds_ok("s.mp3", Path("s.mp3"), tags) is False
    assert m.call_count == 1 and tags["s.mp3"]["ringtone"] is True
    assert "if not song_sounds_ok(f, got, tags):" in RUN


# ------------------------------------------------------------------ 4. QC fails such a video
def test_qc_fails_the_httyd_kind_of_video():
    good = {"conversation_speech": [{"words": 14, "max_gap_s": 1.2}], "hit_cuts": 1, "whoosh_s": [],
            "scene_change_flash_s": [], "sfx_in_speech": [], "caption_face_overlap": 0, "song": "epic_23.mp3"}
    assert R.quality_checks(good) == []
    bad_cases = [
        {"conversation_speech": [{"words": 7, "max_gap_s": 21.7}]},               # the dragon video
        {"conversation_speech": [{"words": 1, "max_gap_s": 0}]},                  # a one-word scene
        {"hit_cuts": 3},                                                          # hits on montage cuts
        {"whoosh_s": [31.8, 32.9]},                                               # whoosh without a scene change
        {"sfx_in_speech": [(120, "never")]},
        {"caption_face_overlap": 700},
        {"song_meme": True}, {"song_ringtone": True},
    ]
    for b in bad_cases:
        assert R.quality_checks({**good, **b}), b
    assert "local += quality_checks(pl)" in RUN and "SQ.ringtone_like(draft" in RUN


# ------------------------------------------------------------------ 5. caption styles rotate through P01-P15 (never R00)
def test_caption_styles_never_repeat_until_all_15_were_used_and_r00_never_appears():
    assert len(CP.PATTERNS) == 15 and len(C.ROTATION) == 15 and "R00" not in C.ROTATION
    assert set(C.ROTATION) == {p["id"] for p in CP.PATTERNS}
    with mock.patch.dict(os.environ, {"CAPTION_STYLE": ""}), tempfile.TemporaryDirectory() as d:
        p = Path(d) / "used.json"
        got = []
        for i in range(45):
            mood = ["dark_hype", "hype", "epic_cinematic", "emotional_romance", "cold_sigma"][i % 5]
            st = C.pick_style(mood, f"seed{i}", state=C.load_style_state(p))
            C.mark_style_used(st["id"], p)
            got.append(st["id"])
        saved = json.loads(p.read_text())
    for k in (0, 15, 30):
        assert len(set(got[k:k + 15])) == 15, got[k:k + 15]                  # every style once per cycle
    assert all(a != b for a, b in zip(got, got[1:]))
    assert "R00" not in got and saved["history"][-1] == got[-1]


def test_r00_is_never_picked_even_with_old_history_or_a_force():
    assert all("R00" not in v for v in C.BY_MOOD.values())
    with mock.patch.dict(os.environ, {"CAPTION_STYLE": ""}), tempfile.TemporaryDirectory() as d:
        p = Path(d) / "used.json"
        # an old used_caption_styles.json written while R00 was still in the rotation
        p.write_text(json.dumps({"cycle": ["R00", "P10", "P08"], "history": ["P01", "R00", "P10", "P08", "R00"]}))
        st = C.load_style_state(p)
        assert "R00" not in st["cycle"] and "R00" not in st["history"]
        got = []
        for i in range(40):
            for mood in ("dark_hype", "cold_sigma", "epic_cinematic", "emotional_romance", "hype", "", "unknown"):
                assert C.pick_style(mood, f"s{i}", state=C.load_style_state(p))["id"] != "R00"
            sid = C.pick_style("dark_hype", f"s{i}", state=C.load_style_state(p))["id"]
            C.mark_style_used(sid, p)
            got.append(sid)
        assert "R00" not in got
        C.mark_style_used("R00", p)                                          # even recording it is ignored
        assert "R00" not in json.loads(p.read_text())["history"]
        assert C.next_style_id("dark_hype", {"cycle": [], "history": []}, "x", rotation=["R00"] + C.ROTATION) != "R00"
    with mock.patch.dict(os.environ, {"CAPTION_STYLE": "R00"}):
        assert C.pick_style("dark_hype", "x", state={"cycle": [], "history": []})["id"] != "R00"


def test_mood_never_forces_a_repeat_and_debug_force_still_works():
    st = {"cycle": list(C.BY_MOOD["hype"]), "history": list(C.BY_MOOD["hype"])}
    assert C.next_style_id("hype", st, "x") not in C.BY_MOOD["hype"]
    with mock.patch.dict(os.environ, {"CAPTION_STYLE": "P10"}):
        assert C.pick_style("hype")["id"] == "P10"
    assert "captions_mod.mark_style_used(" in RUN and "config/used_caption_styles.json" in WF


def test_save_step_can_rebase_so_rotations_persist():
    assert "git config user.name bibi-bot && git config user.email" in WF
    assert "git rebase --abort" in WF


# ------------------------------------------------------------------ 6. captions never on a face
def test_caption_is_never_placed_on_a_face():
    band = (455, 895)
    face = (0.33, 0.35, 0.51, 0.55)                                        # Joker, left of centre
    for sid in C.ROTATION:
        pat = C.STYLES[sid]
        if pat.get("place") == "center":
            x, y, align, ov, zone = C.place_center(300, 200, pat, [face], face, 1080, 1350, band)
        else:
            x, y, align, ov, zone = C.place_beside(250, 290, pat, 0, [face], face, 1080, 1350, band, 0)
        if ov:
            x, y, align, ov, zone = C.face_free_spot(250, 290, [face], 1080, 1350, band)
        assert ov == 0, sid
    big = (0.05, 0.36, 0.95, 0.64)                                         # a face filling the picture
    spot = C.face_free_spot(300, 160, [big], 1080, 1350, band)
    assert spot and spot[3] == 0 and spot[4] == "under-picture"
    src = (ROOT / "pipeline_lib" / "captions.py").read_text()
    assert "while ov > 0:" in src


def test_old_center_chin_spot_clears_the_face():
    face = (0.40, 0.30, 0.60, 0.45)
    x, y, align, ov, zone = C.place_center(300, 120, C.STYLES["R00"], [face], face, 1080, 1350, (140, 1290))
    assert ov == 0 and y >= 0.45 * 1350 + 0.25 * 0.15 * 1350


# ------------------------------------------------------------------ 7. 15 REAL typography styles (not colour swaps)
def test_every_rotating_style_is_its_own_font_and_letter_treatment():
    rot = [C.STYLES[s] for s in C.ROTATION]
    assert len(rot) == 15
    fonts, looks = [s["font"] for s in rot], [s["look"] for s in rot]
    assert len(set(fonts)) == 15 and len(set(looks)) == 15                   # no two styles share font or look
    assert "playfair" not in fonts and "glow" not in looks and "anton" not in fonts and "shadow" not in looks
    tsx = (ROOT / "remotion" / "src" / "JuraijEdit.tsx").read_text()
    for s in rot:
        assert C.FONTS[s["font"]].exists(), s["font"]                       # bundled font file
        assert f"{s['font']}: '\"Riyio" in tsx, s["font"]                    # Remotion knows the font
        assert f"case '{s['look']}':" in tsx, s["look"]                      # Remotion draws the treatment
        fam = C.FONTS[s["font"]].name
        assert f"fonts/{fam}'" in tsx, fam                                   # and loads the file
    lic = {p.name.lower() for p in (ROOT / "remotion" / "public" / "fonts").glob("OFL-*.txt")}
    assert len(lic) >= 16                                                    # OFL licence kept for every font


def test_text_is_written_the_style_s_own_way():
    assert C.apply_case("WHATEVER", "lower") == "whatever" and C.apply_case("KILL", "title") == "Kill"
    assert C.apply_case("YOU", "sentence", first=True) == "You" and C.apply_case("YOU", "sentence") == "you"
    ws = [{"word": w, "s": i * .3, "e": i * .3 + .25, "i": i} for i, w in enumerate(["whatever", "doesn't", "kill", "you"])]
    items, _ = C.style_items(ws, C.STYLES["P10"], 600, 0, None)
    assert sum(1 for it in items if not it["small"]) == 1                    # stacked punch: exactly ONE giant word
    lines, bw, bh, pad = C.layout_block(*[C.style_items(ws, C.STYLES["P15"], 600, 0, None)[0]], "inter", "bar")
    assert len(lines) <= 2 and bw <= C.FLOW_MAX_W + 2 * pad + 40              # subtitle bar flows words, stays narrow


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
