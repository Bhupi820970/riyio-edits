"""On-demand search (only when the user dispatches riyio-v2 with `find`): Gemini + Google Search looks for
real scene videos on YouTube AND X for that topic, right now. Nothing runs on a schedule.

YouTube AND X links are written to inbox/x_requests.json and pushed at once; the box (box/x_fetch.sh, cron every
3 min, plain script, no AI) downloads them with yt-dlp, checks them (>=1080p, length, no captions / subtitles /
logos / watermarks / facecams) and adds them to the clip-pool release, while this run waits for them (wait_for_x).
YouTube links are ALSO tried on CI with the RapidAPI download exactly as before (unchanged).
Gemini output is data only: every URL must match YT_RX / x_queue.X_URL_RX, nothing is executed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

from pipeline_lib import clip_pool as P
from pipeline_lib import x_queue as XQ

YT_RX = XQ.YT_RX
ROOT = Path(__file__).resolve().parent.parent

PROMPT = (
    "Use Google Search. Find up to {n} real videos of a full scene or clip for: {topic}. Look on BOTH YouTube "
    "(youtube.com) and X / twitter (x.com posts that contain a video). Prefer official verified uploaders "
    "(studios, streaming services, networks, game publishers, leagues/teams). Clear spoken English dialogue, "
    "at least 30 seconds. Never trailers, teasers, promos, podcasts, fan edits, reactions, compilations, "
    "lyric/music videos, or videos with burned-in subtitles, logos, watermarks or streamer facecams. Only links "
    "you actually found. Answer ONLY a JSON list of objects with keys url (exact https://www.youtube.com/watch?v=<id> "
    "or https://x.com/<user>/status/<id>), title, channel.")


safe_yt_url = XQ.safe_yt_url


def parse(txt: str, n: int) -> tuple[list[dict], list[dict]]:
    """Gemini answer -> (youtube, x) candidates, validated + deduped."""
    m = re.search(r"\[.*\]", txt or "", re.S)
    try:
        items = json.loads(m.group(0)) if m else []
    except ValueError:
        items = []
    yt, xs, seen = [], [], set()
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        raw = it.get("url")
        y, x = safe_yt_url(raw), XQ.safe_x_url(raw)
        u = y or x
        if not u or u in seen:
            continue
        seen.add(u)
        c = {"url": u, "title": str(it.get("title") or "")[:160], "channel": str(it.get("channel") or "")[:60]}
        (yt if y else xs).append(c)
    return yt[:n], xs[:n]


def search(topic: str, n: int = 6) -> tuple[list[dict], list[dict]]:
    keys = [k for k in (os.environ.get("GEMINI_API_KEY_1"), os.environ.get("GEMINI_API_KEY_2"),
                        os.environ.get("GEMINI_API_KEY")) if k]
    if not keys:
        raise RuntimeError("find: no Gemini key")
    from google import genai
    from google.genai import types
    last = ""
    for key in keys:
        for model in ("gemini-3.5-flash", "gemini-3.5-flash-lite"):
            try:
                client = genai.Client(api_key=key)     # keep a reference: a temporary client is closed early
                r = client.models.generate_content(
                    model=model, contents=PROMPT.format(n=n, topic=topic),
                    config=types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())],
                                                       http_options=types.HttpOptions(timeout=120000)))
                yt, xs = parse(r.text or "", n)
                print(f"find [{model}]: {len(yt)} YouTube + {len(xs)} X links", flush=True)
                if yt or xs:
                    return yt, xs
            except Exception as e:
                last = repr(e)[:160]
                print("find fail", model, last, flush=True)
    if last:
        raise RuntimeError(f"find: Gemini search failed ({last})")
    return [], []


def no_push() -> bool:
    """RIYIO_NO_PUSH=1 (branch demo runs): never commit / push anything back to the repo."""
    return os.environ.get("RIYIO_NO_PUSH", "").strip().lower() in ("1", "true", "yes")


def push_queue() -> bool:
    """Commit + push inbox/x_requests.json now so the box sees the links within ~3 min."""
    if not os.environ.get("GITHUB_ACTIONS") or no_push():
        return False
    q = str(XQ.QUEUE.relative_to(ROOT))
    g = ["git", "-c", "user.name=bibi-bot", "-c", "user.email=bot@users.noreply.github.com"]
    run = lambda *a: subprocess.run([*g, *a], cwd=ROOT, capture_output=True, text=True, timeout=120)
    run("add", q)
    if run("diff", "--cached", "--quiet").returncode == 0:
        return True
    run("commit", "-m", "chore: riyio find -> X links for the box downloader", "--", q)
    for i in range(4):
        if run("pull", "--rebase", "--autostash", "-q", "origin", "main").returncode == 0 and \
                run("push", "-q", "origin", "HEAD:main").returncode == 0:
            return True
        time.sleep(10 * (i + 1))
    print("find: could not push the X queue", flush=True)
    return False


BOX_RESULT: dict[str, dict] = {}


def wait_for_x(urls: list[str], load_pool, max_wait: int = 1500, every: int = 60):
    """Poll the clip-pool manifest until every queued X / YouTube link is ready/rejected (or time runs out).
    Yields each newly ready pool entry as soon as it appears. Box results land in BOX_RESULT {pool id: entry}."""
    want = {XQ.pool_id(u): u for u in urls if XQ.pool_id(u)}
    done, t0 = set(), time.time()
    while want.keys() - done and time.time() - t0 < max_wait:
        doc = load_pool() or {}
        for c in P.entries(doc):                    # whole files + complete multi-part videos
            cid = c.get("id")
            if cid in want and cid not in done and c.get("state") in ("ready", "rejected", "used"):
                done.add(cid)
                BOX_RESULT[cid] = c
                print(f"find: box finished {cid}: {c.get('state')} {c.get('note') or ''}"[:200], flush=True)
                if c.get("state") == "ready" and c.get("file"):
                    yield c
        if want.keys() - done:
            time.sleep(every)
    if want.keys() - done:
        print(f"find: {len(want.keys() - done)} links not downloaded in {max_wait // 60} min", flush=True)
