"""Working RapidAPI downloader (exact pre-v2 endpoints). No yt-dlp."""
from __future__ import annotations
import json, os, re, subprocess, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

RAPID_HOST = "youtube-info-download-api.p.rapidapi.com"
RAPID_BASE = f"https://{RAPID_HOST}"
UA = "Mozilla/5.0 (X11; Linux x86_64) riyio-pipeline/1.0"
BLACKLIST = {"netflix", "crunchyroll", "prime video", "amazon prime", "hbo", "disney+", "marvel entertainment", "warner bros", "sony pictures", "espn"}

class RapidAPIError(RuntimeError):
    pass

def _keys() -> list[tuple[int, str]]:
    out = []
    for i in range(1, 5):
        # support both old YT_RAPIDAPI_KEY_ and new RAPIDAPI_KEY_
        k = (os.environ.get(f"YT_RAPIDAPI_KEY_{i}") or os.environ.get(f"RAPIDAPI_KEY_{i}") or "").strip()
        if k:
            out.append((i, k))
    return out

class AllKeysExhausted(RapidAPIError):
    """Every RapidAPI key is dead (401/403/429) - stop instead of burning more calls."""


def rapid_available() -> bool:
    return bool(_keys())


_DEAD = set()
_CUR = 0

TRANSIENT = (500, 502, 503, 504, 520, 522, 524)
RETRY_WAITS = (3, 8)          # per key: try, wait 3s, try, wait 8s, try - then the next key


class RapidTransient(RapidAPIError):
    """RapidAPI answered 5xx / timed out on every key and retry: a server hiccup, not 'no results'."""


def _sleep(s: float) -> None:
    time.sleep(s)


def _rapid_get(path: str, params: dict, timeout: int = 60) -> dict:
    """GET on the RapidAPI host. 401/403/429 = key dead for this run -> next key. 5xx / timeout / network error =
    wait and retry, then the next key (BiBi Dec 4, run 47302709939: one 500 used to empty the whole query)."""
    global _CUR
    keys = _keys()
    if not keys:
        raise RapidAPIError("no RapidAPI keys")
    qs = urllib.parse.urlencode(params)
    url = f"{RAPID_BASE}{path}?{qs}"
    n = len(keys)
    transient = None
    for step in range(n):
        slot, key = keys[(_CUR + step) % n]
        if slot in _DEAD:
            continue
        req = urllib.request.Request(url, headers={
            "x-rapidapi-host": RAPID_HOST, "x-rapidapi-key": key, "User-Agent": UA})
        for attempt in range(len(RETRY_WAITS) + 1):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    data = json.loads(r.read().decode("utf-8", errors="ignore") or "{}")
                _CUR = (_CUR + step) % n
                return data
            except urllib.error.HTTPError as e:
                body = ""
                try:
                    body = e.read().decode("utf-8", errors="ignore")[:300]
                except Exception:
                    pass
                print(f"HTTP {e.code} body: {body}")
                if e.code in (401, 403, 429):
                    _DEAD.add(slot)
                    break
                if e.code in TRANSIENT:
                    transient = f"http {e.code} {body}"
                else:
                    raise RapidAPIError(f"http {e.code} {body}") from e
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                transient = f"network {type(e).__name__}: {str(e)[:120]}"
                print("RapidAPI", transient)
            if attempt < len(RETRY_WAITS):
                _sleep(RETRY_WAITS[attempt])
    if transient:
        raise RapidTransient(f"all keys failed after retries: {transient}")
    raise AllKeysExhausted("all keys exhausted")


def _rotate_key() -> None:
    """Next call starts on the next RapidAPI key (a conversion on this key timed out / failed)."""
    global _CUR
    n = len(_keys())
    if n > 1:
        _CUR = (_CUR + 1) % n


def is_blacklisted(title: str, channel: str) -> bool:
    t = (title + " " + channel).lower()
    return any(b in t for b in BLACKLIST)

def rapid_search(query: str) -> list[dict]:
    data = _rapid_get("/api/youtube/search", {"q": query})
    vids = data.get("videos") or data.get("results") or data.get("items") or []
    out = []
    for v in vids:
        if not isinstance(v, dict):
            continue
        vid = v.get("id") or v.get("videoId") or ""
        link = v.get("link") or v.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
        if not link:
            continue
        ch = v.get("channel")
        if isinstance(ch, dict):
            ch = ch.get("name") or ""
        out.append({"id": vid, "title": v.get("title") or "", "url": link, "channel": ch or "",
                    "duration": parse_duration(v.get("duration") or v.get("lengthSeconds") or v.get("length")
                                               or v.get("lengthText") or v.get("duration_raw") or 0)})
    return out


def parse_duration(v) -> float:
    """Seconds from 312 / '312' / '5:12' / '1:02:03' / {'simpleText': '5:12'}; 0 = unknown."""
    if isinstance(v, dict):
        v = v.get("simpleText") or v.get("text") or v.get("seconds") or 0
    if isinstance(v, (int, float)):
        return float(v) if v > 0 else 0.0
    t = str(v or "").strip()
    if not t:
        return 0.0
    if re.fullmatch(r"\d+(\.\d+)?", t):
        return float(t)
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}", t):
        sec = 0
        for part in t.split(":"):
            sec = sec * 60 + int(part)
        return float(sec)
    return 0.0

# RapidAPI plan limit: longer videos fail with http 400 / "duration exceeds" (seen since commit 8ff5bcd). NOT raised
# blindly (BiBi Dec 4): the key lives only in GitHub Secrets, so it could not be re-verified from the box. Long
# official cutscenes (RDR2 25 min, TLOU 22-59 min) come through the clip pool instead: the box / newgrokbot
# downloader takes X videos up to 30 min, and the normal run uses those ready box-x pool clips. After ONE verified
# longer RapidAPI download, raise this with repo variable RIYIO_RAPID_MAX_MIN (no code change needed).
def _max_source_min() -> int:
    try:
        v = int(os.environ.get("RIYIO_RAPID_MAX_MIN", "") or 12)
    except ValueError:
        v = 12
    return max(1, min(v, 60))


MAX_SOURCE_MIN = _max_source_min()


def rapid_download(url: str, out: Path, fmt: str = "1080", max_minutes: int = MAX_SOURCE_MIN) -> dict:
    params = {"url": url, "format": fmt, "max_duration": str(int(max_minutes))}
    if fmt == "mp3":
        params["audio_quality"] = "192"
    job = _rapid_get("/ajax/download.php", params)
    if not job.get("success"):
        raise RapidAPIError(f"start failed: {job}")
    progress = job.get("progress_url")
    if not progress:
        raise RapidAPIError("no progress_url")
    dl = None
    for _ in range(60):
        time.sleep(5)
        try:
            with urllib.request.urlopen(progress, timeout=30) as r:
                p = json.loads(r.read().decode() or "{}")
        except Exception:
            continue
        if int(p.get("progress") or 0) >= 1000 and p.get("download_url"):
            dl = p["download_url"]
            break
    if not dl:
        raise RapidAPIError("conversion timeout")
    out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["curl", "-fsSL", "--retry", "3", "-A", UA, "-o", str(out), dl],
                       capture_output=True, text=True, timeout=600)
    if r.returncode != 0 or not out.exists() or out.stat().st_size < 50_000:
        raise RapidAPIError("file fetch failed")
    return {"title": job.get("title") or "", "id": job.get("id") or "", "path": str(out)}

# channels known to upload without burned-in overlays (studio / publisher / league channels)
CLEAN_CHANNELS = ("formula 1", "rockstar games", "playstation", "santa monica studio", "naughty dog",
                  "cd projekt red", "cyberpunk 2077", "league of legends", "riot games", "insomniac games",
                  "sucker punch productions", "dreamworks", "dreamworks animation", "pixar", "walt disney animation",
                  "sony pictures animation", "universal pictures", "paramount pictures", "lionsgate movies",
                  "a24", "focus features", "searchlight pictures", "20th century studios", "amazon mgm studios",
                  "toho animation", "aniplex usa", "funimation", "uefa", "premier league", "man city", "fc barcelona",
                  "liverpool fc", "real madrid")
# hard skips: compilations, fan splices, multi-language comparisons, reactions
SKIP_TITLE = ("compilation", "all angles", "all commentary", "languages", "multi-language", "multilanguage",
              "vs live action", "live action vs", "comparison", "reaction", "reacts", "fan edit", "fanmade",
              "fan made", "mashup", "amv", "edit audio", "explained", "review", "#shorts", "tiktok",
              "every version", "versions", "in 10 languages", "dubbed in")
OFFICIAL_HINTS = ("official", "movieclips", "clips", "studios", "pictures", "films", "entertainment",
                  "tv", "channel", "originals", "fandango", "amc", "bbc", "fx", "a24", "lionsgate",
                  "paramount", "universal", "20th century", "focus features", "toho", "aniplex")
BAD_HINTS = ("edit", "status", "whatsapp", "tiktok", "amv", "lyrics", "reaction", "explained", "review",
             "trailer trash", "compilation", "visuals", "fan made", "fanmade", "parody", "breakdown",
             "#shorts", "shorts", "ranking", "top 10", "hindi", "dubbed in", "tamil", "telugu")


def _rank(it: dict, query: str) -> int:
    """Prefer official channel uploads of the actual scene; push fan edits/reactions down."""
    t, ch = it["title"].lower(), (it["channel"] or "").lower()
    score = 0
    if any(ch == c or ch.startswith(c) for c in CLEAN_CHANNELS):
        score += 6
    if any(h in ch for h in OFFICIAL_HINTS):
        score += 3
    if "scene" in t or "clip" in t:
        score += 2
    if "4k" in t or "1080" in t or "hd" in t.split():
        score += 1
    if any(b in t or b in ch for b in BAD_HINTS):
        score -= 5
    words = [w for w in query.lower().split() if len(w) > 3 and w not in ("scene", "english")]
    score += sum(1 for w in words if w in t)
    return score


_BANK = None


def bank_assets(refresh: bool = False) -> set[str] | None:
    """Names of the mp3s really in the songs-bank release (public API, cached). None if listing failed."""
    global _BANK
    if _BANK is not None and not refresh:
        return _BANK
    repo = os.environ.get("REPO", "Bhupi820970/riyio-edits")
    url = f"https://api.github.com/repos/{repo}/releases/tags/songs-bank"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": UA}
    tok = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                data = json.loads(r.read().decode() or "{}")
            names = {a.get("name") for a in data.get("assets") or [] if (a.get("size") or 0) >= 50_000}
            _BANK = {n for n in names if n}
            return _BANK
        except Exception as e:
            print("songs-bank listing failed:", type(e).__name__, flush=True)
            time.sleep(2 * (attempt + 1))
    return None


def download_bank_song(fname: str, out: Path) -> Path | None:
    """One named track from the public songs-bank release."""
    repo = os.environ.get("REPO", "Bhupi820970/riyio-edits")
    out.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/{repo}/releases/download/songs-bank/{fname}"
    r = subprocess.run(["curl", "-fsSL", "-L", "--retry", "3", "--retry-delay", "2", "-o", str(out), url],
                       capture_output=True, text=True, timeout=180)
    if r.returncode == 0 and out.exists() and out.stat().st_size >= 50_000:
        print("SONG from songs-bank", fname, out.stat().st_size, flush=True)
        return out
    out.unlink(missing_ok=True)
    return None


# trailers / teasers / TV spots / promos are never sources: dropped by title before any download or Gemini call,
# and the channel is NOT blocklisted for it (BiBi Dec 4: Spider-Man 2 + Oppenheimer trailers ate the tries)
TRAILER_RE = re.compile(r"\btrailers?\b|\bteasers?\b|\btv[ -]?spots?\b|\bpromos?\b|\bnot actual gameplay\b|"
                        r"\bofficial (?:launch|reveal|announcement)\b|\bsneak peek\b|\bfirst look\b", re.I)


def is_trailer_title(title: str) -> bool:
    return bool(TRAILER_RE.search(title or ""))


def skip_content_reason(it: dict) -> str:
    """Why this result is not a candidate, ignoring the RapidAPI duration cap."""
    from pipeline_lib import channel_blocklist
    t = (it.get("title") or "").lower()
    if is_trailer_title(t):
        return "trailer / teaser / promo (never a source)"
    if is_blacklisted(it.get("title") or "", it.get("channel") or ""):
        return "blacklisted brand"
    if channel_blocklist.is_blocked(it.get("channel") or ""):
        return "learned blocklist (logo/subs/fan edit before)"
    for k in SKIP_TITLE:
        if k in t:
            return f"title has '{k}'"
    return ""


def skip_reason(it: dict) -> str:
    why = skip_content_reason(it)
    if why:
        return why
    if (it.get("duration") or 0) > MAX_SOURCE_MIN * 60:
        return f"too long ({int(it['duration'] // 60)} min > {MAX_SOURCE_MIN} min download limit)"
    return ""


# box/x_fetch.py accepts X videos up to 30 min (MAX_DUR=1800). RapidAPI stays at MAX_SOURCE_MIN (12).
# Otherwise-good official YouTube videos in (12, 30] min are not RapidAPI-downloaded; the normal run
# searches X for the same title/scene and queues matches for the box downloader.
X_BRIDGE_MAX_MIN = 30
# The YouTube video itself is also requested for the box downloader (inbox/x_requests.json via x_queue.add)
# up to 40 min; those long ones come back to the pool as 3-4 parts of one video (box/POOL_PARTS.md).
YT_QUEUE_MAX_MIN = 40


def is_official_looking(it: dict) -> bool:
    """Studio / publisher channel, or an official / cutscene title, or a trusted-channel listing."""
    ch = (it.get("channel") or "").lower()
    t = (it.get("title") or "").lower()
    if it.get("trusted_channel"):
        return True
    if any(ch == c or ch.startswith(c) or c in ch for c in CLEAN_CHANNELS):
        return True
    if any(h in ch for h in OFFICIAL_HINTS):
        return True
    return "official" in t or "cutscene" in t


def _is_long_official(it: dict, max_min: int) -> bool:
    dur = it.get("duration") or 0
    if not (MAX_SOURCE_MIN * 60 < dur <= max_min * 60):
        return False
    return not skip_content_reason(it) and is_official_looking(it)


def is_x_bridge_candidate(it: dict) -> bool:
    """Otherwise-good official YT video that RapidAPI cannot download: over 12 min, at most 30 min."""
    return _is_long_official(it, X_BRIDGE_MAX_MIN)


def is_yt_queue_candidate(it: dict) -> bool:
    """Same, up to 40 min: the YouTube URL itself is requested for the box downloader (never RapidAPI)."""
    return _is_long_official(it, YT_QUEUE_MAX_MIN)


def pick_x_bridge(items: list[dict], limit: int = 3, query: str = "") -> list[dict]:
    """Best official-looking 12-30 min YT items, unique by URL, at most `limit`."""
    seen, out = set(), []
    good = [it for it in items if is_x_bridge_candidate(it)]
    good.sort(key=lambda it: -_rank(it, query or it.get("title") or ""))
    for it in good:
        u = it.get("url") or ""
        if not u or u in seen:
            continue
        seen.add(u)
        out.append(it)
        if len(out) >= max(0, limit):
            break
    return out


def pick_yt_queue(items: list[dict], limit: int = 3, query: str = "") -> list[dict]:
    """Best official-looking 12-40 min YT items to request for the box downloader, unique by URL, at most `limit`."""
    seen, out = set(), []
    good = [it for it in items if is_yt_queue_candidate(it)]
    good.sort(key=lambda it: -_rank(it, query or it.get("title") or ""))
    for it in good:
        u = it.get("url") or ""
        if u and u not in seen:
            seen.add(u)
            out.append(it)
            if len(out) >= max(0, limit):
                break
    return out


def search_candidates(query: str, exclude: set | None = None, long_out: list | None = None) -> list[dict]:
    """Ranked, pre-filtered search results (no download).

    Results over MAX_SOURCE_MIN are never returned (so they are not RapidAPI-downloaded).
    Otherwise-good official videos in (12, 40] min are appended to long_out: pick_x_bridge keeps the (12, 30] min
    ones for an X search + box-downloader queue, pick_yt_queue the (12, 40] min ones for a YouTube request to the
    box downloader; the caller must not wait on any of them.
    """
    print("RapidAPI search:", query[:70], flush=True)
    results = None
    for attempt in range(2):
        try:
            results = rapid_search(query)
            break
        except AllKeysExhausted as e:
            print("search fail", e)
            return []
        except RapidTransient as e:      # server hiccup on every key: wait once more, then give up this query only
            print("search fail (temporary)", e)
            if attempt == 0:
                _sleep(15)
                continue
            return []
        except Exception as e:
            print("search fail", e)
            return []
    if results is None:
        return []
    out = []
    for it in sorted(results[:15], key=lambda it: -_rank(it, query)):
        why = "used before" if exclude and it["url"] in exclude else skip_reason(it)
        if why:
            print("  skip:", it["title"][:50], "|", it["channel"], "->", why)
            if long_out is not None and why != "used before" and is_yt_queue_candidate(it):
                long_out.append(it)
            continue
        out.append(it)
    print("  usable results:", len(out), flush=True)
    return out


DL_RETRY = ("conversion timeout", "file fetch failed", "http 5", "network", "all keys failed after retries",
            "no progress_url")


def download_url(url: str, out: Path) -> dict | None:
    """Same RapidAPI downloader, 1080 then 720 ('mp4' / 'best' always answer 422 Unknown format). A conversion
    timeout / 5xx / failed fetch is retried once on the next RapidAPI key before stepping down."""
    for fmt in ("1080", "720"):
        for attempt in range(2):
            try:
                info = rapid_download(url, out, fmt=fmt)
                info["url"] = url
                print("DOWNLOADED", fmt, out.stat().st_size, flush=True)
                return info
            except AllKeysExhausted:
                raise
            except Exception as e:
                print(f"dl fail {fmt}", e)
                msg = str(e).lower()
                if "duration" in msg and "exceed" in msg:
                    return None    # too long for the plan: 720 fails the same way
                if attempt == 0 and any(k in msg for k in DL_RETRY):
                    _rotate_key()
                    print(f"dl retry {fmt} on the next RapidAPI key", flush=True)
                    _sleep(3)
                    continue
                break
    return None


def search_and_download(query: str, out: Path, exclude: set | None = None) -> dict | None:
    print("RapidAPI search:", query[:50])
    try:
        results = rapid_search(query)
    except Exception as e:
        print("search fail", e)
        return None
    print("got", len(results), "results")
    results = sorted(results[:12], key=lambda it: -_rank(it, query))
    for it in results[:6]:
        if is_blacklisted(it["title"], it["channel"]):
            print("skip", it["title"][:40])
            continue
        if exclude and it["url"] in exclude:
            print("skip used", it["title"][:40])
            continue
        for fmt in ("1080", "720", "mp4", "best"):
            try:
                info = rapid_download(it["url"], out, fmt=fmt)
                info["title"] = it["title"]
                info["channel"] = it["channel"]
                info["url"] = it["url"]
                print("DOWNLOADED", fmt, out.stat().st_size)
                return info
            except Exception as e:
                print(f"dl fail {fmt}", e)
                continue
    return None

def pick_or_download_song(mood: str, songs_dir: Path, out: Path) -> Path | None:
    if songs_dir.exists():
        for p in songs_dir.glob("*.mp3"):
            if mood.split("_")[0] in p.name.lower():
                return p
        mp3s = list(songs_dir.glob("*.mp3"))
        if mp3s:
            return mp3s[0]
    try:
        got = _download_song_from_bank(mood, out)
        if got:
            return got
    except Exception as e:
        print("songs-bank fetch failed", e)
    return None


def _download_song_from_bank(mood: str, out: Path) -> Path | None:
    """Pull a mood-matched track from the public songs-bank release."""
    repo = os.environ.get("REPO", "Bhupi820970/riyio-edits")
    token = (mood or "dark").lower().replace("-", "_")
    prefixes = []
    for pref in (token, token.split("_")[0], "dark", "epic"):
        if pref and pref not in prefixes:
            prefixes.append(pref)
    candidates: list[str] = []
    catalog = Path("config/songs_catalog.json")
    if catalog.exists():
        songs = json.loads(catalog.read_text()).get("songs") or []
        for pref in prefixes:
            for s in songs:
                fname = s.get("file") or ""
                if s.get("mood") == pref or fname.startswith(pref + "_"):
                    candidates.append(fname)
        candidates.extend(s.get("file") or "" for s in songs)
    else:
        for pref in prefixes:
            candidates.extend(f"{pref}_{i}.mp3" for i in range(1, 11))
    files: list[str] = []
    for f in candidates:
        if f and f not in files:
            files.append(f)
    out.parent.mkdir(parents=True, exist_ok=True)
    for fname in files[:8]:
        url = f"https://github.com/{repo}/releases/download/songs-bank/{fname}"
        r = subprocess.run(
            ["curl", "-fsSL", "-L", "-o", str(out), url],
            capture_output=True, text=True, timeout=180,
        )
        if r.returncode == 0 and out.exists() and out.stat().st_size >= 50_000:
            print("SONG from songs-bank", fname, out.stat().st_size)
            return out
        if out.exists():
            out.unlink(missing_ok=True)
    return None
