"""Keyless X (twitter) video search for a source_url / source_name run. No Gemini, no login, no API key.

1. A public web search (DuckDuckGo HTML, a few endpoints) for `site:x.com <query>` -> x.com/<user>/status/<id> links.
2. Each link is checked with X's public embed data (the same data an embedded post on a website uses):
   it must still exist and contain a VIDEO of at least 30 s and >= 1080p (what the box downloader accepts),
   and its text must not look like a fan edit / trailer / reaction / meme.
3. Verified accounts first, at most `n` links. Every URL goes through x_queue.safe_x_url; results are data only.

Search engines can rate-limit; then this returns [] (never raises) and the run tries the other platform.
CI never downloads X videos: the links are queued for the box (box/x_fetch.py), which downloads them and runs the
overlay check (captions / logos / watermarks) before a clip reaches the pool.
"""
from __future__ import annotations

import html as _html
import json
import math
import re
import time
import urllib.parse
import urllib.request

from pipeline_lib import x_queue as XQ

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
STATUS_RX = re.compile(r"(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/(\d{6,20})")
NOT_USERS = {"i", "home", "search", "intent", "share", "explore", "hashtag", "settings", "login"}
BAD_TEXT = re.compile(r"\b(fan[\s-]?edit|edits?|amv|trailer|teaser|promo|reacts?|reaction|compilation|tiktok|"
                      r"ai[\s-]?generated|parody|meme|edit\s*audio|fanmade|fan made)\b", re.I)
MIN_DUR_S, MIN_LONG_SIDE = 30.0, 1920
ENGINES = (
    ("GET", "https://duckduckgo.com/html/?q={q}&kl=us-en"),
    ("POST", "https://html.duckduckgo.com/html/"),
    ("POST", "https://lite.duckduckgo.com/lite/"),
)


def parse_status_urls(page: str) -> list[str]:
    """Search-result HTML -> unique canonical https://x.com/<user>/status/<id> links, in page order."""
    t = urllib.parse.unquote(urllib.parse.unquote(_html.unescape(page or ""))).replace("\\/", "/")
    out = []
    for m in STATUS_RX.finditer(t):
        if m.group(1).lower() in NOT_USERS:
            continue
        u = XQ.safe_x_url(f"https://x.com/{m.group(1)}/status/{m.group(2)}")
        if u and u not in out:
            out.append(u)
    return out


def _get(method: str, url: str, q: str, timeout: int = 15) -> str:
    data = None
    if method == "POST":
        data = urllib.parse.urlencode({"q": q, "kl": "us-en", "b": ""}).encode()
    else:
        url = url.format(q=urllib.parse.quote_plus(q))
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept": "text/html",
                                                          "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            return ""
        return r.read(2_000_000).decode("utf-8", "ignore")


def web_status_urls(query: str, limit: int = 12) -> list[str]:
    urls: list[str] = []
    for q in (f'site:x.com "{query}" scene', f"site:x.com {query} video"):
        for method, ep in ENGINES:
            try:
                got = parse_status_urls(_get(method, ep, q))
            except Exception as e:
                print("x search: engine failed", ep.split("/")[2], type(e).__name__, flush=True)
                got = []
            if got:
                urls += [u for u in got if u not in urls]
                break
            time.sleep(2)
        if len(urls) >= limit:
            break
    return urls[:limit]


def _token(tid: str) -> str:
    """Token the public embed endpoint expects (same formula as X's embed script)."""
    x = (int(tid) / 1e15) * math.pi
    digits, ip = "0123456789abcdefghijklmnopqrstuvwxyz", int(x)
    s = ""
    while ip:
        ip, r = divmod(ip, 36)
        s = digits[r] + s
    frac, f = "", x - int(x)
    for _ in range(12):
        f *= 36
        frac += digits[int(f)]
        f -= int(f)
    return re.sub(r"(0+|\.)", "", (s or "0") + "." + frac)


def parse_tweet(url: str, d: dict) -> dict | None:
    """Public embed JSON -> candidate dict, or None when it is not a usable video post."""
    if not isinstance(d, dict) or d.get("__typename") not in (None, "Tweet") or not d.get("id_str", d.get("text")):
        return None
    best = None
    for m in d.get("mediaDetails") or []:
        if not isinstance(m, dict) or m.get("type") != "video":
            continue
        dur = ((m.get("video_info") or {}).get("duration_millis") or 0) / 1000
        oi = m.get("original_info") or {}
        w, h = int(oi.get("width") or 0), int(oi.get("height") or 0)
        if best is None or dur > best[0]:
            best = (dur, w, h)
    if not best:
        return None
    text = re.sub(r"https?://\S+", "", str(d.get("text") or "")).strip()
    user = d.get("user") or {}
    return {"url": url, "title": re.sub(r"\s+", " ", text)[:160], "channel": str(user.get("screen_name") or "")[:60],
            "verified": bool(user.get("is_blue_verified") or user.get("verified") or user.get("verified_type")),
            "dur": best[0], "w": best[1], "h": best[2]}


def tweet_info(url: str) -> dict | None:
    tid = url.rsplit("/", 1)[-1]
    req = urllib.request.Request(
        f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&lang=en&token={_token(tid)}",
        headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return parse_tweet(url, json.loads(r.read(1_000_000).decode("utf-8", "ignore")))
    except Exception:
        return None


def usable(c: dict | None, match=None) -> bool:
    if not c:
        return False
    if c["dur"] < MIN_DUR_S or max(c["w"], c["h"]) < MIN_LONG_SIDE:
        return False
    if BAD_TEXT.search(c["title"]):
        return False
    return match is None or bool(match(c["title"]))


def search(query: str, n: int = 4, match=None) -> list[dict]:
    """Keyless: up to n X video posts for the query (verified accounts first). [] on any failure."""
    query = re.sub(r"\s+", " ", (query or "")).strip()[:80]
    if not query:
        return []
    try:
        urls = web_status_urls(query)
    except Exception as e:
        print("x search failed:", type(e).__name__, flush=True)
        return []
    out = []
    for u in urls:
        c = tweet_info(u)
        if usable(c, match):
            out.append(c)
    out.sort(key=lambda c: (not c["verified"], -c["h"]))
    print(f"x search '{query}': {len(urls)} links, {len(out)} usable video posts", flush=True)
    return out[:n]
