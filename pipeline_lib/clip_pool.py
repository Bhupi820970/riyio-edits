"""Pre-fetched source clip pool (draft-style release `clip-pool`, plain JSON manifest `pool.json`).

Why: riyio-v2 used to search + download every source during the run; when RapidAPI or a search had a bad
moment the run had nothing. scripts/clip_pool.py (workflow clip-pool.yml) keeps ~TARGET clean, official,
>=1080p source videos ready; refill starts when usable clips drop to REFILL_AT (28) or below and runs back to
~TARGET (100). run_v2.py tries pool clips first (download from the release, no RapidAPI call) and marks each
one used (or rejected) so a pool clip is never used twice.

Manifest (data only): {"refilling": bool, "updated": iso, "clips": [{"id", "url", "title", "channel", "genre",
"file", "w", "h", "dur", "added", "state": "ready"|"used"|"rejected", "note"}]}

LONG VIDEO AS PARTS (LOCKED convention, sent to newgrokbot; riyio side only joins them)
Whole file under 30 min: unchanged, `<id>.mp4` (YouTube 11-char id) or `x<statusId>.mp4`, one entry.
A 30-40 min video is uploaded as 3 or 4 PARTS of ONE video, each part under 12 min, no gap, no overlap, in the
original order. riyio joins them into one continuous file (clips/source.mp4) and edits it as ONE video: a part
boundary is never a cut, a scene or a place change.
  * files       `<id>.p1.mp4` `<id>.p2.mp4` `<id>.p3.mp4` (+ `<id>.p4.mp4`);  X: `x<statusId>.p1.mp4` ...
  * every part is its own pool.json entry with
      "id": "<id>.p<i>" (the file stem, e.g. "AbC123xyz77.p1" or "x123456789.p1"), "part": i (1..4),
      "parts": N (3 or 4), "file": "<id>.p<i>.mp4", "url": <the SAME full-video url on every part>,
      "via": "box-yt" | "box-x", "state": "ready", plus title / channel / genre / w / h / dur (of the part)
      (an optional "start" = seconds into the full video must grow with i). No `group` field is needed.
  * used ONLY when ALL N parts are present and ready (same url, same `parts`, part == the id's .p<i>, via box-*,
    file == id + ".mp4", each part < 12 min, joined <= 45 min). A missing / duplicate / rejected / not-ready /
    differently named part makes the whole set INCOMPLETE: never used, never MAIN, never marked used/rejected.
  * a ready whole file for the same url is always preferred over parts.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

RELEASE = "clip-pool"
MANIFEST = "pool.json"
REFILL_AT = int(os.environ.get("POOL_REFILL_AT", "28"))   # BiBi Dec 4 (t113u)
TARGET = int(os.environ.get("POOL_TARGET", "100"))
MIN_LONG_SIDE = 1920          # >= 1080p (1920x1080 or 1080x1920)
VID_RE = re.compile(r"(?:v=|youtu\.be/|/shorts/)([A-Za-z0-9_-]{11})")
PART_ID_RE = re.compile(r"^(?P<group>x\d{6,20}|[A-Za-z0-9_-]{11})\.p(?P<idx>[1-9]\d?)$")
SAFE_FILE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}\.mp4$")
MIN_PARTS, MAX_PARTS = 3, 4       # LOCKED: a 30-40 min video is 3 or 4 parts
MAX_PART_S = 12 * 60              # every part is under 12 min
MAX_GROUP_S = 45 * 60             # whole joined video; Gemini watches it as one video (context safety)
MIN_BYTES = 500_000


def repo() -> str:
    return os.environ.get("REPO") or os.environ.get("GITHUB_REPOSITORY") or "Bhupi820970/riyio-edits"


def vid_of(url: str) -> str:
    m = VID_RE.search(url or "")
    return m.group(1) if m else ""


def gh(*args, timeout=300) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout)


def empty() -> dict:
    return {"refilling": True, "updated": "", "clips": []}


# ---------------------------------------------------------------- pure logic (tested)
def _int(v, default: int = 0) -> int:
    try:
        return default if isinstance(v, bool) or v is None else int(v)
    except (TypeError, ValueError):
        return default


def part_of(c: dict) -> tuple[str, int, int] | None:
    """(base id, part index, declared total) when this entry is ONE PART of a long video, else None.
    LOCKED naming: id `<base>.p<i>` (i = 1..4); `part` and `parts` fields. The base comes from the id only.
    An entry that claims a part (has `part`/`parts`) but whose id is not `<base>.p<i>` gets base "" : it is
    never a whole clip and never part of a set. A part is not a clip: it only counts through its complete set."""
    m = PART_ID_RE.match(str(c.get("id") or ""))
    if not m:
        return ("", 0, 0) if (c.get("part") is not None or c.get("parts") is not None) else None
    return m.group("group"), int(m.group("idx")), _int(c.get("parts"), 0)


def _part_note(items: list) -> str:
    """'' when the parts form one complete, consistent video; else why they do not."""
    totals = {p[2] for p, _ in items}
    if len(totals) != 1:
        return f"parts disagree on the total ({sorted(totals)})"
    total = totals.pop()
    if not MIN_PARTS <= total <= MAX_PARTS:
        return f"declared {total} part(s), want {MIN_PARTS}-{MAX_PARTS}"
    idxs = sorted(p[1] for p, _ in items)
    if idxs != list(range(1, total + 1)):
        return f"have parts {idxs} of {total}"
    cs = [c for _, c in sorted(items, key=lambda it: it[0][1])]
    if any(_int(c.get("part"), -1) != p[1] for p, c in items):
        return "a part's `part` field does not match its id"
    if any(c.get("via") not in ("box-x", "box-yt") for c in cs):
        return 'a part is not via "box-x" / "box-yt"'
    if any(str(c.get("file") or "") != f"{c.get('id')}.mp4" for c in cs):
        return "a part's file is not <id>.mp4"
    if any(isinstance(c.get("dur"), (int, float)) and not isinstance(c.get("dur"), bool) and c["dur"] >= MAX_PART_S
           for c in cs):
        return "a part is 12 min or longer"
    if len({str(c.get("url") or "").strip() for c in cs}) != 1 or not str(cs[0].get("url") or "").strip():
        return "parts have different (or no) source urls"
    if any(not SAFE_FILE_RE.match(str(c.get("file") or "")) for c in cs):
        return "a part has no (or an unsafe) file name"
    starts = [c.get("start") for c in cs]
    if all(isinstance(s, (int, float)) and not isinstance(s, bool) for s in starts) and starts != sorted(starts):
        return "part start times are not in order"
    durs = [c.get("dur") for c in cs]
    if all(isinstance(d, (int, float)) and not isinstance(d, bool) and d > 0 for d in durs) and sum(durs) > MAX_GROUP_S:
        return f"joined video {sum(durs) / 60:.0f} min > {MAX_GROUP_S // 60} min"
    return ""


def group_entries(doc: dict) -> dict[str, dict]:
    """Parts of ONE long video -> one virtual clip entry per group id (never stored in pool.json).
    state "ready" only when every part 1..N is there and ready; "used" / "rejected" when the set was; else
    "incomplete" (not usable, nothing marks it). "part_files" = the files in time order; POOL.download joins them."""
    by: dict[str, list] = {}
    for c in doc.get("clips") or []:
        p = part_of(c)
        if p and p[0]:
            by.setdefault(p[0], []).append((p, c))
    out = {}
    for g, items in by.items():
        cs = [c for _, c in sorted(items, key=lambda it: (it[0][1], str(it[1].get("id"))))]
        first = cs[0]
        note = _part_note(items)
        states = {c.get("state") for c in cs}
        if note:
            state = "incomplete"
        elif "rejected" in states:
            state = "rejected"
        elif "used" in states:
            state = "used"
        elif states == {"ready"}:
            state = "ready"
        else:
            state, note = "incomplete", "not every part is ready"
        e = {k: first[k] for k in ("url", "title", "channel", "genre", "via", "added") if first.get(k) is not None}
        durs = [c.get("dur") for c in cs]
        e.update({"id": g, "group": g, "is_group": True, "state": state, "note": note,
                  "file": str(first.get("file") or "") if not note else "",
                  "part_files": [str(c.get("file") or "") for c in cs] if not note else [],
                  "n_parts": len(cs), "group_ids": [c.get("id") for c in cs]})
        ws = [_int(c.get("w")) for c in cs if _int(c.get("w")) > 0]
        hs = [_int(c.get("h")) for c in cs if _int(c.get("h")) > 0]
        e["w"], e["h"] = (min(ws) if ws else 0), (min(hs) if hs else 0)
        if all(isinstance(d, (int, float)) and d > 0 for d in durs):
            e["dur"] = round(sum(durs), 1)
        out[g] = e
    return out


def entries(doc: dict) -> list[dict]:
    """Every pool clip as one entry: whole files as stored + one virtual entry per multi-part video (any state)."""
    return [c for c in doc.get("clips") or [] if not part_of(c)] + list(group_entries(doc).values())


def usable(doc: dict) -> list[dict]:
    return [c for c in entries(doc) if c.get("state") == "ready"]


def drop_used(doc: dict, used_ids: set[str]) -> int:
    """Ready clips whose YouTube id is already in a video (clip ledger / links used) become 'used', so
    the usable count and the refill only see clips that can still go into a new video."""
    n = 0
    for c in doc.get("clips") or []:
        p = part_of(c)
        cid = (p[0] if p else "") or c.get("id")
        if c.get("state") == "ready" and cid and cid in used_ids:
            c["state"], c["note"] = "used", "already in a video (clip ledger)"
            n += 1
    return n


X_ID_RE = re.compile(r"^x\d{6,20}$")
X_URL_RE = re.compile(r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/", re.I)


def is_x_clip(c: dict) -> bool:
    """Clip downloaded on request by the box (box/x_fetch.py: X, or a YouTube link, via box-x / box-yt). These stay in the pool but are only used when the
    run is given that exact X link; the default run and the YouTube refill count never see them."""
    return (c.get("via") in ("box-x", "box-yt") or bool(X_ID_RE.match(str(c.get("id") or "")))
            or bool(X_URL_RE.match(str(c.get("url") or ""))))


def youtube_usable(doc: dict) -> list[dict]:
    return [c for c in usable(doc) if not is_x_clip(c)]


def refill_plan(doc: dict) -> tuple[bool, int]:
    """(refilling, how many to add). Start at <= REFILL_AT usable, stop at >= TARGET.
    Counts YouTube clips only, so X clips never make the YouTube refill stop early."""
    n = len(youtube_usable(doc))
    refilling = bool(doc.get("refilling"))
    if n <= REFILL_AT:
        refilling = True
    elif n >= TARGET:
        refilling = False
    return refilling, (max(0, TARGET - n) if refilling else 0)


def by_url(doc: dict, url: str) -> dict | None:
    """The pool entry of this source: a ready whole file first, then a ready multi-part video, else whichever
    exists (never a single part: a part is not a clip)."""
    v = vid_of(url)
    hit = lambda c: c.get("url") == url or (v and c.get("id") == v)
    whole = next((c for c in doc.get("clips") or [] if not part_of(c) and hit(c)), None)
    if whole and whole.get("state") == "ready":
        return whole
    grp = next((g for g in group_entries(doc).values() if hit(g)), None)
    if grp and grp.get("state") == "ready":
        return grp
    return whole or grp


def known_ids(doc: dict) -> set[str]:
    """Ids the box must not download again (whole clips and multi-part videos, ready or not)."""
    out = set()
    for c in doc.get("clips") or []:
        p = part_of(c)
        for i in ((c.get("id"),) + ((p[0],) if p else ())):
            if i:
                out.add(i)
    return out


def set_state(doc: dict, url: str, state: str, note: str = "") -> bool:
    c = by_url(doc, url)
    if not c:
        return False
    if c.get("is_group"):
        if c.get("state") not in ("ready", "used", "rejected"):
            return False                      # an incomplete set is never marked: it may still be completed
        for p in doc.get("clips") or []:
            pt = part_of(p)
            if pt and pt[0] == c["group"]:
                p["state"], p["note"] = state, note[:160]
        return True
    c["state"], c["note"] = state, note[:160]
    return True


def balanced_order(entries: list[dict], genres: list[str]) -> list[dict]:
    """Round-robin across genres so one genre does not eat the whole pool."""
    buckets = {g: [e for e in entries if e.get("genre") == g] for g in genres}
    out = []
    while any(buckets.values()):
        for g in genres:
            if buckets[g]:
                out.append(buckets[g].pop(0))
    return out + [e for e in entries if e.get("genre") not in genres]


# ---------------------------------------------------------------- release I/O
def load(work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    p = work / MANIFEST
    p.unlink(missing_ok=True)
    r = gh("release", "download", RELEASE, "--repo", repo(), "-p", MANIFEST, "-D", str(work), "--clobber", timeout=120)
    if r.returncode != 0:
        return empty()
    try:
        d = json.loads(p.read_text())
        return d if isinstance(d, dict) and isinstance(d.get("clips"), list) else empty()
    except (OSError, ValueError):
        return empty()


def save(doc: dict, work: Path) -> bool:
    doc["updated"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    p = work / MANIFEST
    p.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    ensure_release()
    for _ in range(3):
        if gh("release", "upload", RELEASE, str(p), "--repo", repo(), "--clobber", timeout=120).returncode == 0:
            return True
    return False


def ensure_release() -> None:
    if gh("release", "view", RELEASE, "--repo", repo(), timeout=60).returncode != 0:
        gh("release", "create", RELEASE, "--repo", repo(), "--title", "RIYIO clip pool",
           "--notes", "Pre-fetched official source clips (data for riyio-v2). Never published.", "--draft", timeout=60)


def _probe_duration(p: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1",
                        str(p)], capture_output=True, text=True, timeout=120)
    try:
        return float((r.stdout or "").strip() or 0)
    except ValueError:
        return 0.0


def concat_parts(paths: list[Path], out: Path) -> bool:
    """Join the parts (time order, one video) into `out`: stream copy first, re-encode only if the copy does
    not come out as long as the parts together. The result is ONE continuous timeline with no seam."""
    total = sum(_probe_duration(p) for p in paths)
    if total <= 0:
        return False
    lst = out.parent / "_parts.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in paths))
    tmp = out.with_name(out.stem + ".joined.mp4")
    ok = False
    for copy in (True, False):
        tmp.unlink(missing_ok=True)
        enc = ["-c", "copy"] if copy else ["-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p",
                                           "-c:a", "aac", "-b:a", "192k"]
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), *enc, str(tmp)],
                           capture_output=True, text=True, timeout=3600)
        d = _probe_duration(tmp) if r.returncode == 0 and tmp.exists() else 0.0
        if d > 0 and abs(d - total) <= max(2.0, total * 0.005):
            tmp.replace(out)
            ok = True
            break
        print(f"pool parts: {'copy' if copy else 're-encode'} join gave {d:.1f}s, parts total {total:.1f}s", flush=True)
    tmp.unlink(missing_ok=True)
    lst.unlink(missing_ok=True)
    return ok


def download_parts(entry: dict, out: Path) -> bool:
    """All parts of one long video from the release, joined into `out`. Any missing part -> False (nothing used)."""
    files = [str(f) for f in entry.get("part_files") or []]
    if not MIN_PARTS <= len(files) <= MAX_PARTS or not all(SAFE_FILE_RE.match(f) for f in files):
        return False
    tmpdir = out.parent / "_pool_dl_parts"
    shutil.rmtree(tmpdir, ignore_errors=True)
    tmpdir.mkdir(parents=True, exist_ok=True)
    try:
        got = []
        for f in files:
            r = gh("release", "download", RELEASE, "--repo", repo(), "-p", f, "-D", str(tmpdir), "--clobber",
                   timeout=900)
            p = tmpdir / f
            if r.returncode != 0 or not p.exists() or p.stat().st_size < MIN_BYTES:
                print(f"pool parts: {f} could not be downloaded -> the whole video is skipped", flush=True)
                return False
            got.append(p)
        print(f"pool parts: joining {len(got)} parts of {entry.get('id')} into one video", flush=True)
        return concat_parts(got, out)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def download(entry: dict, out: Path) -> bool:
    out.parent.mkdir(parents=True, exist_ok=True)
    if entry.get("is_group"):
        return download_parts(entry, out)
    tmpdir = out.parent / "_pool_dl"
    tmpdir.mkdir(exist_ok=True)
    r = gh("release", "download", RELEASE, "--repo", repo(), "-p", entry["file"], "-D", str(tmpdir), "--clobber",
           timeout=900)
    got = tmpdir / entry["file"]
    if r.returncode != 0 or not got.exists() or got.stat().st_size < MIN_BYTES:
        return False
    got.replace(out)
    return True
