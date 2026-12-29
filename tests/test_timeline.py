"""Unit tests for the RIYIO story timeline (BiBi's ref1, Dec 4 2026):
conversation 1 at 0s -> flash + whoosh -> conversation 2 -> hard cut -> (conversation 3) -> drop on the LAST
punch word -> ~6s beat-cut montage. No intro montage, no end card.
Run: python -m pytest tests  (or python tests/test_timeline.py)."""
import importlib.util
import itertools
from pathlib import Path

_spec = importlib.util.spec_from_file_location("style", Path(__file__).resolve().parents[1] / "pipeline_lib" / "style.py")
style = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(style)


def _song(bpm, length=200.0, offset=0.21, jitter=0.0):
    ibi = 60.0 / bpm
    return [offset + i * ibi + (jitter * ((-1) ** i)) for i in range(int((length - offset) / ibi))]


def _on_grid(t, grid, tol=0.02):
    return min(abs(t - g) for g in grid) <= tol


def check(bpm, lens, punch_back, jitter=0.0):
    beats = _song(bpm, jitter=jitter)
    punch_rel = max(0.3, lens[-1] - punch_back)
    r = style.plan_story_timeline(beats, song_drop=45.0, song_len=200.0, conv_lens=lens, punch_rel=punch_rel)
    total = r["total_s"]
    assert style.TIMELINE_MIN_S <= total <= style.TIMELINE_MAX_S, (bpm, lens, total)
    # starts on the first conversation: no intro montage
    assert r["intro_s"] == 0.0 and r["intro_cuts"] == [] and r["dialogue_start_s"] == 0.0
    assert r["conversation_starts_s"][0] == 0.0
    starts = r["conversation_starts_s"]
    for i in range(1, len(lens)):
        assert abs(starts[i] - sum(lens[:i])) < 1e-2
    # flash + whoosh on the FIRST scene change, hard cut on the second (if any)
    assert r["flash_s"] == [starts[1]]
    assert r["hard_cut_s"] == starts[2:]
    assert abs(r["dialogue_end_s"] - sum(lens)) < 1e-2
    # drop on the punch word of the LAST conversation
    assert abs(r["drop_s"] - (starts[-1] + punch_rel)) < 1e-2
    # short ending montage (~6s, 5-8s), no end card
    outro = total - r["dialogue_end_s"]
    assert style.OUTRO_MIN_S - 1e-6 <= outro <= style.OUTRO_MAX_S + 1e-6, (bpm, lens, outro)
    assert abs(r["outro_s"] - outro) < 1e-2 and r["end_card"] is False
    oc = r["outro_cuts"]
    assert abs(sum(c for c, _ in oc) - outro) < 0.02, (bpm, lens)
    assert len(oc) >= 5, (bpm, lens, len(oc))
    for c, _ in oc:
        assert style.MIN_CUT_S - 1e-6 <= c <= 4.0, (bpm, lens, c)
    S = r["song_start"]
    assert S >= -1e-6 and S + total <= 200.0
    assert abs(r["song_drop_beat"] - S - r["drop_s"]) < 3e-3
    assert r["song_drop_beat"] >= 45.0 - 1e-3
    grid = [b - S for b in style.subdivide_slow(beats)]
    if not jitter:
        assert _on_grid(r["drop_s"], grid)                     # drop on a beat
        t = r["dialogue_end_s"] + oc[0][0]
        for c, _ in oc[1:-1]:                                  # montage cuts on the beat after the first
            t += c
            assert _on_grid(t, grid), (bpm, lens, t)
    return r


def test_two_conversations():
    for bpm, lens, back in itertools.product([70, 95, 128, 150, 175],
                                             [[7.0, 24.0], [12.0, 20.0], [20.0, 28.0], [10.0, 30.0]], [0.4, 0.9]):
        r = check(bpm, lens, back)
        assert r["hard_cut_s"] == [] and len(r["flash_s"]) == 1


def test_three_conversations_like_ref1():
    # ref1: ~7s night cafe, ~23s day street, ~22s dim lounge, drop at ~54s, ~6s montage
    for bpm in (85, 110, 128, 160):
        r = check(bpm, [7.2, 23.5, 22.0], 0.6)
        assert len(r["hard_cut_s"]) == 1 and r["hard_cut_s"][0] > r["flash_s"][0]
        assert 50.0 <= r["drop_s"] <= 54.0 and r["total_s"] <= 59.0


def test_short_conversations_keep_the_6s_montage_and_no_intro():
    r = check(128, [8.0, 19.5], 0.5)            # BiBi: never stretch the montage (or add an intro) to reach 35s
    assert r["intro_s"] == 0.0 and abs(r["outro_s"] - style.OUTRO_TARGET_S) < 1e-6


def test_jittery_beats():
    for bpm in (90, 128, 170):
        check(bpm, [9.0, 22.0], 0.6, jitter=0.03)


def test_one_conversation_builds_a_one_scene_edit():
    """BiBi Dec 4 11:33: 1 good conversation is OK: dialogue from 0, drop on its punch, ~6s montage, no flash."""
    for bpm in (90, 128):
        tl = style.plan_story_timeline(_song(bpm), 45.0, 200.0, [24.0], 23.4)
        assert tl["intro_s"] == 0.0 and tl["conversation_starts_s"] == [0.0]
        assert tl["flash_s"] == [] and tl["hard_cut_s"] == [] and not tl["end_card"]
        assert abs(tl["drop_s"] - 23.4) < 1e-6 and abs(tl["outro_s"] - style.OUTRO_TARGET_S) < 1e-6
        assert abs(tl["dialogue_end_s"] - 24.0) < 1e-6 and abs(tl["total_s"] - 30.0) < 0.01
    try:
        style.plan_story_timeline(_song(120), 45.0, 200.0, [], 0.0)
    except ValueError:
        pass
    else:
        raise AssertionError("no conversation must never become a timeline")


def test_four_conversations_rejected():
    try:
        style.plan_story_timeline(_song(120), 45.0, 200.0, [8.0, 8.0, 8.0, 8.0], 7.0)
    except ValueError:
        pass
    else:
        raise AssertionError("max 3 conversations")


def test_too_short_or_too_long_raises():
    for lens in ([2.0, 4.0], [30.0, 30.0]):
        try:
            style.plan_story_timeline(_song(120), 45.0, 200.0, lens, lens[-1] - 0.5)
        except ValueError:
            continue
        raise AssertionError(f"{lens} must raise")


def test_two_short_real_conversations_build_with_a_6s_montage():
    """Run 3 near-miss (John Wick cab 8.57s + library 17.56s = 26.1s) was rejected as 'too short for a 35s video'.
    Two separate conversations are enough: video = conversations + ~6s montage, montage NOT stretched."""
    for bpm in (90, 120, 150):
        tl = style.plan_story_timeline(_song(bpm), 45.0, 200.0, [8.57, 17.56], 17.0)
        assert tl["intro_s"] == 0.0 and tl["flash_s"] == [8.57] and tl["hard_cut_s"] == []
        assert abs(tl["outro_s"] - style.OUTRO_TARGET_S) < 1e-6
        assert abs(tl["total_s"] - (26.13 + 6.0)) < 0.01 and not tl["end_card"]
        assert abs(sum(d for d, _ in tl["outro_cuts"]) - tl["outro_s"]) < 0.01
    one = style.plan_story_timeline(_song(120), 45.0, 200.0, [26.0], 25.0)    # 1 conversation: also builds
    assert one["flash_s"] == [] and abs(one["outro_s"] - style.OUTRO_TARGET_S) < 1e-6


def test_song_shorter_than_video_raises():
    beats = _song(120, length=40.0)
    try:
        style.plan_story_timeline(beats, song_drop=30.0, song_len=40.0, conv_lens=[10.0, 25.0], punch_rel=24.5)
    except ValueError:
        pass
    else:
        raise AssertionError("song too short must raise ValueError")


def test_late_detected_drop_falls_back_to_earlier_beat():
    beats = _song(128, length=90.0)
    r = style.plan_story_timeline(beats, song_drop=85.0, song_len=90.0, conv_lens=[12.0, 20.0], punch_rel=19.4)
    assert r["song_start"] >= 0 and r["song_start"] + r["total_s"] <= 90.0


def test_fast_song_uses_two_beat_units():
    r = check(175, [10.0, 22.0], 0.5)
    assert r["unit"] == 2


def test_old_intro_structure_is_gone():
    assert not hasattr(style, "plan_timeline") and not hasattr(style, "INTRO_TARGET_S")
    assert style.OUTRO_TARGET_S == 6.0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
