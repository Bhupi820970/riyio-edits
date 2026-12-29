"""X (Twitter) + YouTube video requests for the box downloader.

GitHub Actions cannot download from X (Cloudflare 403), so CI only *requests* X videos here and the box
(box/x_fetch.py, cron) downloads them with yt-dlp, checks >=1080p / length, and adds them to the clip-pool
release like any other pool clip. Requests are plain data: every URL must match X_URL_RX exactly, nothing from
the queue is ever executed.

YouTube links (riyio-v2 `find`, Dec 4 2026) go through the same queue: the box downloads them with yt-dlp and runs
the same checks (>=1080p, length, no captions / subtitles / logos / watermarks / facecams). Pool id: x<status id>
for X, the 11-char video id for YouTube (same id the clip pool already uses for YouTube clips).

File: inbox/x_requests.json  {"requests": [{"url", "genre", "title", "added", "via"}]}
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUEUE = ROOT / "inbox" / "x_requests.json"
MAX_KEEP = 200
X_URL_RX = re.compile(r"^https://(?:www\.|mobile\.)?(?:x|twitter)\.com/(\w{1,15})/status/(\d{6,20})(?:/video/\d)?/?$")
YT_RX = re.compile(r"^https://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?v=|shorts/)|youtu\.be/)([\w-]{11})(?:[?&].*)?$")


def safe_x_url(u) -> str | None:
    """Canonical https://x.com/<user>/status/<id>, or None for anything else."""
    if not isinstance(u, str) or len(u) > 200:
        return None
    m = X_URL_RX.match(u.strip().split("?")[0])
    return f"https://x.com/{m.group(1)}/status/{m.group(2)}" if m else None


def safe_yt_url(u) -> str | None:
    """Canonical https://www.youtube.com/watch?v=<id>, or None for anything else."""
    if not isinstance(u, str) or len(u) > 200:
        return None
    m = YT_RX.match(u.strip())
    return f"https://www.youtube.com/watch?v={m.group(1)}" if m else None


def safe_url(u) -> str | None:
    """X or YouTube link the box may download, canonical, else None."""
    return safe_x_url(u) or safe_yt_url(u)


def is_x(u) -> bool:
    return safe_x_url(u) is not None


def is_yt(u) -> bool:
    return safe_yt_url(u) is not None


def pool_id(u: str) -> str:
    m = X_URL_RX.match(safe_x_url(u) or "")
    if m:
        return f"x{m.group(2)}"
    m = YT_RX.match(safe_yt_url(u) or "")
    return m.group(1) if m else ""


def load(path: Path = QUEUE) -> dict:
    try:
        d = json.loads(path.read_text())
        if isinstance(d, dict) and isinstance(d.get("requests"), list):
            return d
    except (OSError, ValueError):
        pass
    return {"requests": []}


def pending(path: Path = QUEUE) -> list[dict]:
    out, seen = [], set()
    for r in load(path)["requests"]:
        if not isinstance(r, dict):
            continue
        u = safe_url(r.get("url"))
        if u and u not in seen:
            seen.add(u)
            genre = re.sub(r"[^a-z_]", "", str(r.get("genre") or "trusted").lower())[:20] or "trusted"
            out.append({"url": u, "genre": genre, "title": str(r.get("title") or "")[:160]})
    return out


def add(url: str, genre: str = "trusted", title: str = "", via: str = "ci", path: Path = QUEUE) -> bool:
    u = safe_url(url)
    if not u:
        return False
    d = load(path)
    if any(safe_url(r.get("url")) == u for r in d["requests"] if isinstance(r, dict)):
        return False
    d["requests"].append({"url": u, "genre": genre, "title": (title or "")[:160], "via": via,
                          "added": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})
    d["requests"] = d["requests"][-MAX_KEEP:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n")
    return True


DISCOVER_PROMPT = (
    "Use Google Search. Find up to {n} public X (twitter) posts from OFFICIAL verified accounts (studios, "
    "streaming services, networks, game publishers, leagues/teams) that contain a VIDEO of a full scene or clip "
    "with clear spoken English dialogue, at least 30 seconds long, for: {topic}. Never trailers, teasers, promos, "
    "fan edits, reactions or compilations. Answer ONLY a JSON list of objects with keys url (exact "
    "https://x.com/<user>/status/<id> link), title, channel.")


def discover_enabled() -> bool:
    """Gemini X discovery is PAUSED by default (BiBi, Dec 2 2026). It only runs when the env / repo variable
    RIYIO_X_DISCOVER is 1 / true / yes / on. Explicit X links (source_url) still work without it."""
    return os.environ.get("RIYIO_X_DISCOVER", "").strip().lower() in ("1", "true", "yes", "on")


def discover(genre: str, topic: str, n: int = 4) -> list[dict]:
    """Gemini + Google Search -> X status links (CI side). [] when Gemini is unavailable or fails,
    and [] when discovery is paused (RIYIO_X_DISCOVER not on)."""
    if not discover_enabled():
        return []
    keys = [k for k in (os.environ.get("GEMINI_API_KEY_1"), os.environ.get("GEMINI_API_KEY_2"),
                        os.environ.get("GEMINI_API_KEY")) if k]
    if not keys:
        return []
    try:
        from google import genai
        from google.genai import types
    except Exception:
        return []
    for key in keys:
        for model in ("gemini-3.5-flash", "gemini-3.5-flash-lite"):
            try:
                client = genai.Client(api_key=key)
                r = client.models.generate_content(
                    model=model, contents=DISCOVER_PROMPT.format(n=n, topic=topic),
                    config=types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())],
                                                       http_options=types.HttpOptions(timeout=120000)))
                txt = (r.text or "").strip()
                m = re.search(r"\[.*\]", txt, re.S)
                items = json.loads(m.group(0)) if m else []
                out = []
                for it in items if isinstance(items, list) else []:
                    u = safe_x_url((it or {}).get("url")) if isinstance(it, dict) else None
                    if u:
                        out.append({"url": u, "genre": genre, "title": str(it.get("title") or "")[:160],
                                    "channel": str(it.get("channel") or "")[:60]})
                return out[:n]
            except Exception as e:
                print("x discover fail", model, repr(e)[:120], flush=True)
                continue
    return []
