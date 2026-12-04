#!/usr/bin/env python3
"""Box-side X + YouTube video downloader for the riyio clip pool (plain script, no AI).

YouTube links come from riyio-v2 `find` (Gemini named them); they get the exact same download + checks as X.

CI writes X post links to inbox/x_requests.json: an X source_url given to riyio-v2 (Gemini discovery in
clip-pool.yml is PAUSED unless repo variable RIYIO_X_DISCOVER=1). X pool clips are only used for that exact link;
GitHub Actions cannot download from X, the box can. For each pending link this script:
  yt-dlp (public post, no login, URL passed after "--") -> ffprobe: >=1080p, 30 s..30 min ->
  overlay check (no captions / subtitles / logos / watermarks / facecams, pipeline_lib/overlay_check.py) ->
  upload to the draft release clip-pool -> add {"state": "ready", "via": "box-x"} to pool.json.
Under 30 min: one file, <id>.mp4 (YouTube id, or x<post id>). 30-40 min: split (stream copy, contiguous, no gap,
no overlap, in order) into 3 or 4 parts each under 12 min, <id>.p1.mp4 .. .p4.mp4; every part is its own pool
entry (id "<id>.pN", part, parts, url = the whole video's link) and they are marked ready only when ALL parts
uploaded. Over 40 min: rejected.
Rejected / failed links are recorded in pool.json too, so each link is tried once.
Queue entries are data only: every URL must match x_queue.X_URL_RX or YT_RX; nothing from the queue is executed.

  python3 box/x_fetch.py [--max 10]
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pipeline_lib import clip_pool as P   # noqa: E402
from pipeline_lib import x_queue as XQ    # noqa: E402

WORK = Path("/tmp/riyio_x_fetch")
DONE = Path("/workspace/riyio_box/x_done.txt")
MIN_DUR, MAX_DUR = 30.0, 2400.0
SPLIT_FROM = 1800.0          # 30 min and longer -> parts
PART_MAX = 720.0             # every part strictly under 12 min


def n_parts(dur: float) -> int:
    """1 under 30 min; 3 or 4 for 30-40 min (3 only while a part stays <= 11.5 min, keyframe margin)."""
    if dur < SPLIT_FROM:
        return 1
    return 3 if dur / 3 <= 690.0 else 4


def split(src: Path, vid: str, parts: int, dur: float) -> list[Path] | None:
    """Stream-copy split at keyframes with ffmpeg's segment muxer: contiguous, nothing dropped, no overlap,
    original order. None if the parts are not exactly `parts` or any is >= 12 min / unreadable."""
    for old in src.parent.glob(f"{vid}.p*.mp4"):
        old.unlink()
    cuts = ",".join(f"{dur * k / parts:.3f}" for k in range(1, parts))
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
                        "-f", "segment", "-segment_times", cuts, "-segment_start_number", "1",
                        "-reset_timestamps", "1", "-avoid_negative_ts", "make_zero",
                        str(src.parent / f"{vid}.p%d.mp4")], capture_output=True, text=True, timeout=1800)
    out = [src.parent / f"{vid}.p{k}.mp4" for k in range(1, parts + 1)]
    extra = src.parent / f"{vid}.p{parts + 1}.mp4"
    if r.returncode != 0 or extra.exists() or not all(f.exists() for f in out):
        print("split failed", vid, (r.stderr or "")[-160:], flush=True)
        return None
    total = 0.0
    for f in out:
        _, _, d = probe(f)
        if not 0 < d < PART_MAX:
            print(f"split failed {vid}: {f.name} is {d:.0f}s", flush=True)
            return None
        total += d
    if abs(total - dur) > 5:
        print(f"split failed {vid}: parts {total:.0f}s vs video {dur:.0f}s", flush=True)
        return None
    return out


def probe(p: Path) -> tuple[int, int, float]:
    import json
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height:format=duration", "-of", "json", str(p)],
                       capture_output=True, text=True, timeout=60)
    try:
        d = json.loads(r.stdout or "{}")
        s = (d.get("streams") or [{}])[0]
        return int(s.get("width") or 0), int(s.get("height") or 0), float((d.get("format") or {}).get("duration") or 0)
    except ValueError:
        return 0, 0, 0.0


def download(url: str, out: Path) -> tuple[bool, str]:
    out.unlink(missing_ok=True)
    r = subprocess.run(["yt-dlp", "--no-warnings", "--no-playlist", "--retries", "3", "--socket-timeout", "30",
                        "-f", "bv*[height>=1080]+ba/bv*+ba/b", "--merge-output-format", "mp4",
                        "--max-filesize", "2500M", "-o", str(out), "--", url],
                       capture_output=True, text=True, timeout=900)
    if r.returncode != 0 or not out.exists():
        return False, ((r.stderr or "").strip().splitlines() or ["yt-dlp failed"])[-1][:160]
    return True, ""


def clean_check(p: Path) -> str | None:
    """Plain-script (no AI) download-time check: burned-in captions / subtitles / on-screen text, channel
    logos, watermarks, corner bugs and streamer facecams -> reason to reject, or None when clean.
    A clip that cannot be checked is rejected too (fail closed)."""
    from pipeline_lib.overlay_check import check_clip
    try:
        clean, why, _ = check_clip(p)
    except Exception as e:
        return f"overlay check error: {str(e)[:100]}"
    return None if clean else why


def record(*entries: dict) -> None:
    """Re-load the manifest right before saving, so a CI run's changes in between are kept.
    Several entries (the parts of one video) are saved together in one write."""
    doc = P.load(WORK / "m")
    for entry in entries:
        if entry["id"] not in P.known_ids(doc):
            doc["clips"].append(entry)
    doc["refilling"], _ = P.refill_plan(doc)
    if not P.save(doc, WORK / "m"):
        print("pool.json save failed", entry["id"], flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=10)
    a = ap.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    reqs = XQ.pending()
    # local list of ids already finished: with nothing new the 5-min cron exits without any GitHub call
    seen = set(DONE.read_text().split()) if DONE.exists() else set()
    if not [r for r in reqs if XQ.pool_id(r["url"]) not in seen]:
        return 0
    known = {i.split(".p")[0] for i in P.known_ids(P.load(WORK / "m"))}   # "<id>.p2" -> "<id>"
    DONE.parent.mkdir(parents=True, exist_ok=True)
    DONE.write_text("\n".join(sorted(known | seen)) + "\n")
    todo = [r for r in reqs if XQ.pool_id(r["url"]) not in known]
    print(time.strftime("%F %T"), f"x requests: {len(reqs)}, new: {len(todo)}", flush=True)
    added = 0
    for r in todo[:max(0, a.max)]:
        url, vid = r["url"], XQ.pool_id(r["url"])
        yt = XQ.is_yt(url)
        base = {"id": vid, "url": url, "title": r["title"], "channel": "" if yt else url.split("/")[3],
                "genre": r["genre"], "via": "box-yt" if yt else "box-x", "added": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        f = WORK / f"{vid}.mp4"
        ok, err = download(url, f)
        why = None if ok else f"download failed: {err}"
        w = h = 0
        dur = 0.0
        if ok:
            w, h, dur = probe(f)
            if max(w, h) < P.MIN_LONG_SIDE:
                why = f"below 1080p ({w}x{h})"
            elif not MIN_DUR <= dur <= MAX_DUR:
                why = f"length {dur:.0f}s outside {MIN_DUR:.0f}-{MAX_DUR:.0f}s"
            else:
                why = clean_check(f)
        if why:
            print("reject", vid, why, flush=True)
            record({**base, "file": "", "state": "rejected", "note": why[:160]})
            f.unlink(missing_ok=True)
            with DONE.open("a") as fh:
                fh.write(vid + "\n")
            continue
        parts = n_parts(dur)
        files = [f] if parts == 1 else split(f, vid, parts, dur)
        if not files:
            f.unlink(missing_ok=True)
            continue          # not recorded: retried next run
        P.ensure_release()
        ok_all = True
        for pf in files:
            up = None
            for i in range(3):
                up = P.gh("release", "upload", P.RELEASE, str(pf), "--repo", P.repo(), "--clobber", timeout=900)
                if up.returncode == 0:
                    break
                time.sleep(15 * (i + 1))
            if up is None or up.returncode != 0:
                print("upload failed", pf.name, (up.stderr if up else "")[-160:], flush=True)
                ok_all = False
                break
        meta = [(pf, probe(pf)[2]) for pf in files] if ok_all and parts > 1 else []
        for pf in {f, *files}:
            pf.unlink(missing_ok=True)
        if not ok_all:
            continue          # no part marked ready; whole video retried next run
        if parts == 1:
            record({**base, "file": f"{vid}.mp4", "w": w, "h": h, "dur": round(dur, 1), "state": "ready"})
        else:
            record(*[{**base, "id": f"{vid}.p{k}", "file": f"{vid}.p{k}.mp4", "part": k, "parts": parts,
                      "w": w, "h": h, "dur": round(d, 1), "state": "ready"} for k, (_, d) in enumerate(meta, 1)])
        added += 1
        print(f"added {vid} [{r['genre']}] {w}x{h} {dur:.0f}s" + (f" in {parts} parts" if parts > 1 else ""), flush=True)
        with DONE.open("a") as fh:
            fh.write(vid + "\n")
    print(time.strftime("%F %T"), f"done: +{added} X/YouTube clips in pool", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
