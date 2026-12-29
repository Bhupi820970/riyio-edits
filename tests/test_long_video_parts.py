"""BiBi Dec 4 12:47:
1. the two old demo links are gone from links/queue.txt (queue reading, used.txt, name/link/find unchanged);
2. a long video that arrives in the clip-pool as 3-4 PARTS is ONE video: parts are joined into one continuous
   file, a part boundary is never a scene / sitting split, incomplete part sets are never used, a whole ready
   file (up to 30 min) still works as the main source, and the downloader / 3-min poll / RapidAPI 12-min limit
   are untouched."""
import inspect
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pipeline_lib import clip_pool as P  # noqa: E402
from pipeline_lib import link_queue  # noqa: E402
from pipeline_lib import on_demand as OD  # noqa: E402
from pipeline_lib import sourcing as SRC  # noqa: E402
from pipeline_lib import story  # noqa: E402
import run_v2 as R  # noqa: E402

X_URL = "https://x.com/GameStudio/status/1999999999"
BASE = "x1999999999"


def part(i, n=4, **kw):
    e = {"id": f"{BASE}.p{i}", "part": i, "parts": n, "url": X_URL, "file": f"{BASE}.p{i}.mp4",
         "state": "ready", "title": "Arthur and Dutch cutscene", "channel": "GameStudio", "genre": "games",
         "via": "box-x", "w": 1920, "h": 1080, "dur": 540.0, "start": (i - 1) * 540.0}
    e.update(kw)
    return e


def doc_of(*clips):
    return {"clips": [dict(c) for c in clips]}


# ------------------------------------------------------------------ 1. queue
def test_queue_has_no_links_and_pending_is_empty_but_the_mechanism_stays():
    q = (ROOT / "links" / "queue.txt").read_text()
    assert "5bl0mb8U68w" not in q and "56Db_eJDYMk" not in q
    assert [ln for ln in q.splitlines() if ln.strip() and not ln.startswith("#")] == []
    assert q.startswith("# RIYIO links queue") and "# Example:" in q          # header kept
    assert link_queue.pending() == []
    used = (ROOT / "links" / "used.txt").read_text()                         # log kept
    assert "5bl0mb8U68w" in used and "56Db_eJDYMk" in used
    src = (ROOT / "run_v2.py").read_text()
    assert "for url in link_queue.pending():" in src                          # queue is still read
    with tempfile.TemporaryDirectory() as d:                                  # and a new link still works
        qf, uf = Path(d) / "queue.txt", Path(d) / "used.txt"
        qf.write_text(q + "https://www.youtube.com/watch?v=abcdefghijk\n")
        uf.write_text("")
        with mock.patch.object(link_queue, "QUEUE", qf), mock.patch.object(link_queue, "USED", uf):
            assert link_queue.pending() == ["https://www.youtube.com/watch?v=abcdefghijk"]
    with mock.patch.dict(os.environ, {"RIYIO_REQUEST_MODES": ""}):
        assert R.request_modes_on() is False                                  # name / link / find still paused


# ------------------------------------------------------------------ 2. parts -> one video
def test_complete_parts_are_one_ready_video_in_time_order_and_no_part_is_a_clip():
    doc = doc_of(*[part(i) for i in (3, 1, 4, 2)])                           # manifest order does not matter
    g = P.group_entries(doc)[BASE]
    assert g["state"] == "ready" and g["n_parts"] == 4 and g["url"] == X_URL
    assert g["part_files"] == [f"{BASE}.p{i}.mp4" for i in (1, 2, 3, 4)]
    assert g["dur"] == 2160.0 and g["file"] == f"{BASE}.p1.mp4"
    assert [c["id"] for c in P.usable(doc)] == [BASE]                        # one video, never p1..p4
    assert [c["id"] for c in P.youtube_usable(doc)] == []                    # X post: only the box-x path
    assert P.is_x_clip(g) and P.by_url(doc, X_URL)["id"] == BASE and P.by_url(doc, X_URL)["is_group"]
    assert BASE in P.known_ids(doc) and f"{BASE}.p2" in P.known_ids(doc)     # the box must not fetch it again
    yt = doc_of(*[part(i, 3, id=f"dQw4w9WgXcQ.p{i}", url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                       file=f"dQw4w9WgXcQ.p{i}.mp4", via="box-yt") for i in (1, 2, 3)])
    assert [c["id"] for c in P.usable(yt)] == ["dQw4w9WgXcQ"] and P.youtube_usable(yt) == []   # via box-yt: a box clip
    assert P.is_x_clip(P.usable(yt)[0])
    nov = doc_of(*[part(i, 3, id=f"dQw4w9WgXcQ.p{i}", via=None,
                        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", file=f"dQw4w9WgXcQ.p{i}.mp4") for i in (1, 2, 3)])
    assert P.usable(nov) == []                                                  # locked: via must be box-yt / box-x
    assert P.by_url(yt, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")["part_files"][2] == "dQw4w9WgXcQ.p3.mp4"
    plain = {"id": "x1", "url": "https://x.com/a/status/12345678", "file": "x1.mp4", "state": "ready"}
    assert len(P.usable(doc_of(plain, *[part(i) for i in (1, 2, 3, 4)]))) == 2


def test_incomplete_or_inconsistent_part_sets_are_never_used():
    full = [part(i) for i in (1, 2, 3, 4)]
    bad = {
        "missing part 3": [full[0], full[1], full[3]],
        "only 1 of 4": [full[0]],
        "duplicate part": full + [part(2, start=1.0)],
        "total disagrees": full[:3] + [part(4, parts=3)],
        "other url": full[:3] + [part(4, url="https://x.com/Other/status/1888888888")],
        "total 1": [part(1, 1)],
        "total 9": [part(i, 9) for i in range(1, 10)],
        "total 2": [part(i, 2) for i in (1, 2)],
        "total 5": [part(i, 5) for i in range(1, 6)],
        "rejected part": full[:3] + [part(4, state="rejected")],
        "part field != id": full[:3] + [part(4, part=3)],
        "wrong id naming": full[:3] + [part(4, id=f"{BASE}-part4", file=f"{BASE}-part4.mp4")],
        "file != id.mp4": full[:3] + [part(4, file=f"{BASE}.p4.mov.mp4")],
        "via not box": full[:3] + [part(4, via="rapid")],
        "a part of 12 min": full[:3] + [part(4, dur=720.0)],
        "bad base id": [part(i, 3, id=f"short.p{i}", file=f"short.p{i}.mp4") for i in (1, 2, 3)],
        "unsafe file": full[:3] + [part(4, file="../evil.mp4")],
        "no file": full[:3] + [part(4, file="")],
        "starts out of order": full[:3] + [part(4, start=5.0)],
        "joined over 45 min": [part(i, dur=700.0) for i in (1, 2, 3, 4)],
        "part not ready": full[:3] + [part(4, state="downloading")],
    }
    for name, clips in bad.items():
        doc = doc_of(*clips)
        assert P.usable(doc) == [], name
        assert P.youtube_usable(doc) == [], name
        g = P.by_url(doc, X_URL)
        assert g is None or g["state"] != "ready", name
        if g:
            assert g["part_files"] == [] or g["state"] != "ready", name
    inc = doc_of(full[0], full[1], full[3])
    assert P.set_state(inc, X_URL, "rejected", "x") is False                  # never marked: it can still be completed
    assert all(c["state"] == "ready" for c in inc["clips"])
    assert P.drop_used({"clips": [dict(c) for c in full]}, {BASE}) == 4


def test_locked_part_naming_exactly():
    yt_id = "AbC123xyz77"
    yt_url = f"https://www.youtube.com/watch?v={yt_id}"
    for n in (3, 4):                                                          # 3 or 4 parts, YouTube and X
        ypd = doc_of(*[part(i, n, id=f"{yt_id}.p{i}", file=f"{yt_id}.p{i}.mp4", url=yt_url, via="box-yt",
                            dur=600.0) for i in range(1, n + 1)])
        g = P.group_entries(ypd)[yt_id]
        assert g["state"] == "ready" and g["part_files"] == [f"{yt_id}.p{i}.mp4" for i in range(1, n + 1)]
        assert P.by_url(ypd, yt_url)["id"] == yt_id and [c["id"] for c in P.usable(ypd)] == [yt_id]
        xd = doc_of(*[part(i, n) for i in range(1, n + 1)])
        assert P.group_entries(xd)[BASE]["state"] == "ready" and P.usable(xd)[0]["id"] == BASE
    # a whole file is still `<id>.mp4` / `x<statusId>.mp4`, one entry, and is never read as a part
    whole = {"id": yt_id, "url": yt_url, "file": f"{yt_id}.mp4", "via": "box-yt", "state": "ready", "w": 1920,
             "h": 1080, "dur": 1700.0}
    assert P.part_of(whole) is None and [c["id"] for c in P.usable(doc_of(whole))] == [yt_id]
    assert P.part_of(part(1)) == (BASE, 1, 4)
    assert P.part_of(part(1, id="x1999999999.p0")) is None or P.part_of(part(1, id="x1999999999.p0"))[0] == ""
    # an entry that claims a part but is misnamed is never a whole clip either
    assert P.usable(doc_of(part(1, id="weird", file="weird.mp4"))) == []


def test_used_and_rejected_follow_all_parts_and_a_ready_whole_file_wins():
    doc = doc_of(*[part(i) for i in (1, 2, 3, 4)])
    assert P.set_state(doc, X_URL, "used", "in a video") is True
    assert {c["state"] for c in doc["clips"]} == {"used"} and P.usable(doc) == []
    assert P.group_entries(doc)[BASE]["state"] == "used"
    whole = {"id": BASE, "url": X_URL, "file": f"{BASE}.mp4", "state": "ready", "dur": 1500.0}
    both = doc_of(whole, *[part(i) for i in (1, 2, 3, 4)])
    assert P.by_url(both, X_URL)["file"] == f"{BASE}.mp4" and not P.by_url(both, X_URL).get("is_group")
    assert P.set_state(doc_of(*[part(i) for i in (1, 2, 3, 4)]), X_URL, "rejected", "logo")


def test_wait_for_x_sees_a_complete_group_not_an_incomplete_one():
    doc = doc_of(*[part(i) for i in (1, 2, 3, 4)])
    with mock.patch.object(OD.time, "sleep"):
        got = list(OD.wait_for_x([X_URL], lambda: doc, max_wait=1, every=1))
    assert [c["id"] for c in got] == [BASE]
    inc = doc_of(*[part(i) for i in (1, 2, 3)])
    with mock.patch.object(OD.time, "sleep"), mock.patch.object(OD.time, "time", side_effect=[0, 0, 5, 5, 9]):
        assert list(OD.wait_for_x([X_URL], lambda: inc, max_wait=3, every=1)) == []


# ------------------------------------------------------------------ real ffmpeg: parts -> one continuous file
def _ff(*a):
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", *a], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-400:]


def _dur(p):
    return P._probe_duration(Path(p))


def _video_pts(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                        "-of", "csv=p=0", str(p)], capture_output=True, text=True)
    return sorted(float(x) for x in r.stdout.split() if x.strip())


def _psnr(a, b):
    r = subprocess.run(["ffmpeg", "-v", "info", "-i", str(a), "-i", str(b), "-lavfi", "[0:v][1:v]psnr", "-f", "null", "-"],
                       capture_output=True, text=True)
    return float(r.stderr.split("average:")[-1].split()[0])


def _make_release(tmp, n=3, seg=6):
    full = tmp / "full.mp4"
    _ff("-f", "lavfi", "-i", f"testsrc=size=320x180:rate=25:duration={n * seg}", "-f", "lavfi",
        "-i", f"sine=frequency=440:duration={n * seg}", "-c:v", "libx264", "-g", "25",
        "-force_key_frames", f"expr:gte(t,n_forced*{seg})", "-c:a", "aac", "-shortest", str(full))
    rel = tmp / "release"
    rel.mkdir()
    _ff("-i", str(full), "-c", "copy", "-f", "segment", "-segment_time", str(seg), "-segment_start_number", "1",
        "-reset_timestamps", "1", str(rel / f"{BASE}.p%d.mp4"))
    return full, rel


def _fake_gh(rel, missing=()):
    def gh(*args, timeout=0):
        name = args[args.index("-p") + 1]
        dest = Path(args[args.index("-D") + 1])
        src = rel / name
        if name in missing or not src.exists():
            return subprocess.CompletedProcess(args, 1, "", "not found")
        shutil.copy(src, dest / name)
        return subprocess.CompletedProcess(args, 0, "", "")
    return gh


def test_parts_are_joined_into_one_continuous_timeline_with_no_seam():
    with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "MIN_BYTES", 1000):
        tmp = Path(d)
        full, rel = _make_release(tmp)
        assert len(list(rel.glob("*.mp4"))) == 3
        doc = doc_of(*[part(i, 3, dur=_dur(rel / f"{BASE}.p{i}.mp4")) for i in (1, 2, 3)])
        entry = P.by_url(doc, X_URL)
        out = tmp / "clips" / "source.mp4"
        with mock.patch.object(P, "gh", _fake_gh(rel)):
            assert P.download(entry, out) is True
        assert abs(_dur(out) - _dur(full)) < 0.5                              # one 18 s video, not 3 x 6 s
        assert not (tmp / "clips" / "_pool_dl_parts").exists()
        pts = _video_pts(out)                                                 # no frame lost / repeated, no gap at a boundary
        assert len(pts) == sum(len(_video_pts(rel / f"{BASE}.p{i}.mp4")) for i in (1, 2, 3)) == len(_video_pts(full))
        assert pts == sorted(set(pts)) and max(b - a for a, b in zip(pts, pts[1:])) < 0.1
        assert _psnr(full, out) > 35                                          # same picture as the original, frame by frame
        # a missing part: nothing is built, no half video is left behind
        out2 = tmp / "clips2" / "source.mp4"
        with mock.patch.object(P, "gh", _fake_gh(rel, missing={f"{BASE}.p2.mp4"})):
            assert P.download(entry, out2) is False
        assert not out2.exists()


def test_part_boundary_is_not_a_scene_or_a_sitting_split():
    # the edit only ever sees the joined file: no part number reaches the conversation / scene code
    for fn in (R.build_draft, R.prepare_conversation, R.extend_to_fit, R.other_scene):
        s = inspect.getsource(fn)
        assert "part_files" not in s and "n_parts" not in s and "group_ids" not in s, fn.__name__
    st = inspect.getsource(story)
    assert "part_files" not in st and "is_group" not in st
    # a conversation across the 10:00 part boundary is ONE conversation; two lines of one sitting on both
    # sides of it stay ONE sitting (same place), never two scenes
    def c(a, b, place, last=False):
        return {"start": a, "end": b, "place": place, "characters": ["Arthur"], "quote": f"line at {a} here now",
                "is_last": last, "punch_word": "x", "punch_time": b - 1}
    across = story.parse_conversations({"main_character": "Arthur", "conversations": [c(585, 640, "camp tent", True)]})[0]
    assert len(across) == 1 and len(story.arrange(across, [])) == 1
    sitting = story.parse_conversations({"main_character": "Arthur", "conversations": [
        c(560, 598, "camp tent"), c(602, 650, "camp tent at night", True)]})[0]
    assert len(story.arrange(sitting, [])) == 1
    two = story.parse_conversations({"main_character": "Arthur", "conversations": [
        c(100, 130, "camp tent"), c(1300, 1340, "saloon", True)]})[0]
    assert len(story.arrange(two, [])) == 2                                   # real different places stay separate


# ------------------------------------------------------------------ main source paths
def _screen(entry, dur, w=1920, h=1080, gh_ok=True):
    """fetch_and_screen on a pool entry with every heavy step stubbed. Returns (result, POOL.download calls)."""
    calls = []

    def dl(e, out):
        calls.append(e)
        out.write_bytes(b"x")
        return gh_ok
    with tempfile.TemporaryDirectory() as d:
        cwd = os.getcwd()
        os.chdir(d)
        try:
            with mock.patch.object(R, "POOL_DOC", {"clips": entry}), mock.patch.object(R.POOL, "download", dl), \
                    mock.patch.object(R, "probe_duration", return_value=dur), \
                    mock.patch.object(R, "probe_video", return_value=(w, h)), \
                    mock.patch.object(R, "gemini_ok", return_value=False), mock.patch.object(R, "run"), \
                    mock.patch.object(R, "download_url", side_effect=AssertionError("RapidAPI must not be used")), \
                    mock.patch.object(R.XQ, "add", side_effect=AssertionError("must not re-queue")):
                return R.fetch_and_screen(X_URL, {"title": "t"}, set()), calls
        finally:
            os.chdir(cwd)


def test_whole_30_min_pool_file_is_still_a_usable_main_source():
    whole = [{"id": BASE, "url": X_URL, "file": f"{BASE}.mp4", "state": "ready", "via": "box-x", "title": "Cutscene",
              "w": 1920, "h": 1080, "dur": 1800.0}]
    (src, info, dur, w, h), calls = _screen(whole, 1800.0)
    assert dur == 1800.0 and len(calls) == 1 and not calls[0].get("is_group")
    src_code = inspect.getsource(R.fetch_and_screen)
    assert "MAX_SOURCE_MIN" not in src_code and "too long" not in src_code and "dur < 30" in src_code


def test_joined_long_video_is_one_main_source_via_the_pool_and_never_rapidapi():
    clips = [part(i) for i in (1, 2, 3, 4)]
    (src, info, dur, w, h), calls = _screen(clips, 2160.0)
    assert dur == 2160.0 and len(calls) == 1 and calls[0]["is_group"] and len(calls[0]["part_files"]) == 4
    assert info["title"] == "Arthur and Dutch cutscene" or info.get("title") == "t"


def test_incomplete_parts_are_rejected_without_requeue_or_marking():
    inc = [part(i) for i in (1, 2, 4)]
    try:
        _screen(inc, 1000.0)
        raise AssertionError("should have been rejected")
    except R.CandidateRejected as e:
        assert "not usable yet" in str(e)
    with mock.patch.object(R, "POOL_DOC", {"clips": [dict(c) for c in inc]}), \
            mock.patch.object(R.OD, "no_push", return_value=False), mock.patch.object(R.POOL, "save") as sv:
        R._pool_mark(X_URL, "rejected", "x")
        assert not sv.called                                                  # nothing marked: can still be completed


def test_pool_picks_a_joined_video_as_main_candidate_and_for_extras():
    doc = doc_of(*[part(i) for i in (1, 2, 3, 4)])
    with mock.patch.object(R, "POOL_DOC", doc), mock.patch.object(R.RES, "taken_ids", return_value=set()):
        assert [e["id"] for e in R.pool_matches(lambda t: "arthur" in t.lower())] == [BASE]
    rn = (ROOT / "run_v2.py").read_text()
    assert "x_entries = [e for e in POOL.usable(POOL_DOC or {}) if POOL.is_x_clip(e)" in rn    # main-source list (box-x + box-yt)


def test_downloader_poll_and_rapidapi_limit_unchanged():
    assert SRC.MAX_SOURCE_MIN == 12
    xf = (ROOT / "box" / "x_fetch.py").read_text()
    assert "MIN_DUR, MAX_DUR = 30.0, 2400.0" in xf and "yt-dlp" in xf
    for f in ("box/x_fetch.sh",):     # x_fetch.py now splits 30-40 min videos into parts (1cc24dd); the .sh stays as in 1900f3e
        r = subprocess.run(["git", "show", f"1900f3e:{f}"], cwd=ROOT, capture_output=True)
        if r.returncode == 0:
            assert (ROOT / f).read_bytes() == r.stdout, f
    sh = (ROOT / "box" / "x_fetch.sh").read_text()
    assert "*/3 * * * * /workspace/riyio-edits/box/x_fetch.sh" in sh and "every 3 min" in sh
    assert hasattr(R, "_queue_long_official_on_x") and R.LONG_YT_X_TITLES_MAX == 3   # fb4158f X bridge kept
    assert (ROOT / "box" / "POOL_PARTS.md").exists() and "<id>.p1.mp4" in (ROOT / "box" / "POOL_PARTS.md").read_text()
    assert "<id>.p<i>.mp4" in P.__doc__ or "`<id>.p<i>.mp4`" in P.__doc__


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
