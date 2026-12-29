"""riyio-v2 (RIYIO reference style, docs/REFERENCE_STYLE.md):
RapidAPI -> Gemini Pass 1 (director) -> graded no-crop 4:5 cuts -> whisper words (English) -> Remotion draft
-> Gemini Pass 2 (QC inspector) -> 4K upscale -> Buffer."""
from __future__ import annotations
import traceback
import json, os, re, subprocess, shutil, random, math
from pathlib import Path

from pipeline_lib.gemini_brain import GeminiBillingError
from pipeline_lib.gemini_brain import analyze, qc_inspect, prescreen, pick_shots, find_conversations, pick_song as gemini_pick_song, available as gemini_ok
from pipeline_lib.audio_sync import detect_beats, whisper_words, detect_language
from pipeline_lib.sourcing import search_candidates, download_url, download_bank_song, bank_assets, rapid_available
from pipeline_lib.postprocess import upscale_hdr, buffer_post
from pipeline_lib import style
from pipeline_lib import captions as captions_mod
from pipeline_lib import channel_blocklist, link_queue, channel_source
from pipeline_lib import montage_select as msel
from pipeline_lib import song_mood as SM
from pipeline_lib import shot_library as SL
from pipeline_lib import clip_pool as POOL
from pipeline_lib import x_queue as XQ
from pipeline_lib import on_demand as OD
from pipeline_lib import x_search as XS
from pipeline_lib import dialogue_guard as DG
from pipeline_lib import clip_reserve as CR
from pipeline_lib import story
from pipeline_lib import sourcing as SRC
from pipeline_lib import song_quality as SQ
from pipeline_lib import precut as PRECUT

# No-repeat clip ledger (pipeline_lib/clip_reserve.py, branch clip-state): every source video is reserved
# the moment this run picks it (main clip and montage extras), used for good once the video renders,
# released on failure; unreachable ledger -> the clip is skipped.
RUN_ID = f"{os.environ.get('GITHUB_RUN_ID', 'local')}-{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}"
RES = CR.Reservations(owner=RUN_ID, platform="riyio-v2", video=RUN_ID)


def _claim(url) -> bool:
    """Reserve a source before downloading it; False = used by an earlier video, held by another run,
    or the ledger is unreachable (skip it, never risk a repeat)."""
    if RES.reserve(url):
        return True
    print(f"CLIP SKIPPED (already used / held / ledger down): {url}", flush=True)
    return False


def _video_sources(ctx) -> list:
    pl = (ctx or {}).get("plan") or {}
    src = pl.get("source") or {}
    out = [(ctx or {}).get("source_url"), src.get("url")] + [x.get("url") for x in pl.get("extra_sources") or [] if isinstance(x, dict)]
    return [u for u in out if u]

# Rotating famous-scene bank by GENRE: iconic ENGLISH dialogue (anime = English dub; sports/games may use
# English commentary / team radio / cutscene dialogue). GENRE env forces a genre, QUERY env forces a query.
GENRES = {
    "movies": [
        "Interstellar Cooper and Murph goodbye scene",
        "The Dark Knight interrogation scene Joker Batman",
        "Oppenheimer Truman office scene",
        "John Wick people keep asking if I'm back scene",
        "Gladiator my name is Maximus scene",
        "The Wolf of Wall Street sell me this pen scene",
        "Joker 2019 Murray Franklin show scene",
        "Fight Club rules of fight club scene",
    ],
    "web_series": [
        "Peaky Blinders Tommy Shelby speech scene",
        "Game of Thrones Arya Walder Frey scene",
        "Breaking Bad say my name scene",
        "Stranger Things Eleven Vecna scene",
        "Suits Harvey Specter iconic scene",
        "The Boys Homelander iconic scene",
        "House of the Dragon Daemon iconic scene",
        "Money Heist Professor speech scene English dub",
    ],
    "games": [
        "Red Dead Redemption 2 Arthur Morgan cutscene no subtitles 4K",
        "God of War Kratos and Atreus cutscene no subtitles 4K",
        "The Last of Us Joel hospital cutscene no subtitles 4K",
        "GTA 5 Trevor meets Michael cutscene no subtitles 4K",
        "Cyberpunk 2077 Johnny Silverhand cutscene no subtitles 4K",
        "League of Legends cinematic with dialogue",
        "Ghost of Tsushima Jin Sakai cutscene no subtitles 4K",
        "Marvel's Spider-Man 2 official cutscene no subtitles 4K",
    ],
    "sports": [
        "Verstappen Abu Dhabi 2021 last lap team radio",
        "Lewis Hamilton iconic team radio moments",
        "F1 greatest overtakes with commentary",
        "Aguero 93:20 goal commentary Manchester City",
        "Barcelona 6-1 PSG Sergi Roberto commentary",
        "Liverpool 4-0 Barcelona corner taken quickly commentary",
        "Messi El Clasico shirt celebration commentary",
        "Champions League iconic comeback English commentary",
    ],
    "anime": [
        "Attack on Titan Eren speech scene English dub",
        "Jujutsu Kaisen Gojo throughout heaven and earth English dub",
        "Naruto vs Pain conversation scene English dub",
        "Solo Leveling Jinwoo arise scene English dub",
        "Demon Slayer Rengoku final words English dub",
        "One Piece Luffy I want to live scene English dub",
    ],
    "cartoons": [
        "Kung Fu Panda Oogway peach tree scene",
        "Kung Fu Panda Tai Lung vs Shifu scene",
        "The Lion King Mufasa Simba remember who you are scene",
        "Spider-Man Into the Spider-Verse leap of faith scene",
        "Puss in Boots The Last Wish death scene",
        "How to Train Your Dragon Hiccup Toothless scene",
    ],
}
DIALOGUE_LIGHT = {"sports", "games"}   # commentary / team radio / cutscene lines count as dialogue
NICHE_QUERIES = [q for qs in GENRES.values() for q in qs]

def run(cmd):
    print("+", " ".join(str(c) for c in cmd[:7]), flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        err = ((r.stderr or "") + "\n" + (r.stdout or ""))[-2000:]
        print(err, flush=True)
        raise RuntimeError(err)
    return r


def probe_duration(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(r.stdout.strip())
    except Exception:
        return 60.0


def _num(val, default):
    if val is None or val == "":
        return float(default)
    try:
        return float(val)
    except (TypeError, ValueError):
        return float(default)


def ffmpeg_cut(src, dest, start, duration, audio=True):
    """Re-encode (not stream-copy) so Chromium/Remotion can seek the clip."""
    cmd = [
        "ffmpeg", "-y",
        "-ss", f"{start:.2f}", "-t", f"{duration:.2f}", "-i", str(src),
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
    ]
    if audio:
        cmd += ["-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    else:
        cmd += ["-an"]
    cmd.append(str(dest))
    run(cmd)
    if not dest.exists() or dest.stat().st_size < 1000:
        raise RuntimeError(f"cut produced no file: {dest}")


FPS = style.FPS
MIN_WORDS = 6          # fewer words = captionless video -> reject / shift (5 for sports / games)
MAX_LEAD = 0.9         # max seconds before the first spoken word (intro trim)
INTRO_SKIP = 15.0      # never dialogue_start < 15s on sources longer than 60s
MAX_QC_RETRIES = 2
END_CARD_S = 0.0      # end card removed (BiBi, Nov 22)
# pro-edit / Vice Cartel timeline (BiBi, Nov 23): intro montage -> dialogue in the middle -> drop -> montage.
# RIYIO story edit (BiBi's ref1, Dec 4): 2-3 SEPARATE conversations of the lead, each its own length
# (pipeline_lib/story.py), no single 8-18s window any more. DLG_MIN = shortest speech-scan window only.
DLG_MIN = 8.0
TOTAL_MIN, TOTAL_MAX = style.TIMELINE_MIN_S, style.TIMELINE_MAX_S
BED_GAIN = 0.28                   # ~ -11 dB under the dialogue
BED_SONGS = {"emotional_romance": ["epic_4.mp3", "epic_7.mp3"],
             "default": ["epic_5.mp3", "epic_4.mp3", "dark_6.mp3", "dark_4.mp3"]}
MAX_SONG_TRIES = 8                # songs (mood-allowed, tempo-ranked) tried until one fits the timeline


class CandidateRejected(RuntimeError):
    pass


OUTRO_S = 20.0         # clip channels end with an end screen / "subscribe" outro: never use the last 20s
OUTRO_RE = re.compile(r"^(subscribe|subscribed|subscribing|notification|notifications|patreon|channel|bell|joblo|movieclips)$")


def usable_end(dur):
    return dur - min(OUTRO_S, dur * 0.1)


def cut_outro(words):
    """Drop everything from the first outro word ('subscribe', 'channel', ...) on, plus the 3 words before it."""
    for i, w in enumerate(words):
        if OUTRO_RE.match(style.clean(w.get("word", "")).lower()):
            print(f"OUTRO speech at {w['s']:.1f}s ('{w['word']}') -> words cut there", flush=True)
            return words[: max(0, i - 3)]
    return words


def min_start(dur):
    return INTRO_SKIP if dur > 60 else 0.0


def probe_video(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "json", str(path)], capture_output=True, text=True)
    try:
        st = json.loads(r.stdout)["streams"][0]
        return int(st["width"]), int(st["height"])
    except Exception:
        return 0, 0


LETTERBOX = {"crop": ""}


def detect_letterbox(src, dur, w, h):
    """Find baked-in black bars (e.g. 2.39:1 inside 16:9) so the picture fills the 4:5 width."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-ss", f"{min(30.0, dur / 3):.1f}", "-t", "20", "-i", str(src),
                        "-vf", "fps=2,cropdetect=limit=24:round=2:reset=0", "-an", "-f", "null", "-"],
                       capture_output=True, text=True)
    crop = style.parse_cropdetect(r.stderr, w, h)
    print("LETTERBOX crop:", crop or "none", flush=True)
    return crop


def prep_cut(src, dest, start, duration, audio=True, rgb=False, preset="fast", crop=None):
    """Graded, sharpened, no-crop 4:5 cut (blurred fill top/bottom). Dialogue audio loudness-normalised.
    crop = that source's letterbox crop (extra sources have their own); every source is scaled to the same
    1080 width, graded the same way and resampled to FPS, so mixed sources look like one edit."""
    cmd = ["ffmpeg", "-y", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(src),
           "-filter_complex", style.frame_filter(rgb, LETTERBOX["crop"] if crop is None else crop), "-map", "[v]",
           "-c:v", "libx264", "-preset", preset, "-crf", "14", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    if audio:
        cmd += ["-map", "0:a:0?", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
    else:
        cmd += ["-an"]
    cmd.append(str(dest))
    run(cmd)
    if not dest.exists() or dest.stat().st_size < 1000:
        raise RuntimeError(f"cut produced no file: {dest}")


def frame_luma(path, t, crop=""):
    """Mean luma (0-255) of one frame at t seconds, optional crop w:h:x:y (64x64 grey, cheap)."""
    pre = f"crop={crop}," if crop else ""
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-frames:v", "1",
                        "-vf", f"{pre}scale=64:64,format=gray", "-f", "rawvideo", "-"], capture_output=True)
    return (sum(r.stdout) / len(r.stdout)) if r.stdout else 0.0


def exposure_check(draft, samples, pic):
    """Final picture vs the same source frames: returns (drop, pairs). drop 0.1 = 10% darker than the source."""
    pc = f"{pic['w']}:{pic['h']}:{pic['x']}:{pic['y']}"
    fin, srcs = [], []
    for sm in samples:
        a, b = frame_luma(draft, sm["video_t"], pc), frame_luma(sm["src"], sm["src_t"], sm["crop"])
        if b > 1.0:
            fin.append(round(a, 2))
            srcs.append(round(b, 2))
    return round(style.luma_drop(fin, srcs), 4), list(zip(fin, srcs))


VOICE_BAND = "highpass=f=90,lowpass=f=7500"   # transcription input: the SOURCE's own audio only (never our song)


def extract_wav(src, dest, start, duration):
    """16 kHz mono wav of the source's original audio (before any music is mixed in), voice band only."""
    run(["ffmpeg", "-y", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(src), "-vn", "-af", VOICE_BAND,
         "-ac", "1", "-ar", "16000", str(dest)])
    return dest


def make_sfx(assets_dir):
    """Self-generated SFX (no downloads): low boom hit + noise whoosh."""
    hit, whoosh = assets_dir / "hit.wav", assets_dir / "whoosh.wav"
    run(["ffmpeg", "-y", "-f", "lavfi", "-i",
         "aevalsrc='0.9*sin(2*PI*(45+110*exp(-t*22))*t)*exp(-t*6)':s=48000:d=0.7",
         "-af", "afade=t=out:st=0.5:d=0.2", "-ac", "2", str(hit)])
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anoisesrc=d=0.45:c=pink:r=48000:a=0.6",
         "-af", "highpass=f=700,lowpass=f=7000,afade=t=in:d=0.28:curve=exp,afade=t=out:st=0.28:d=0.17", "-ac", "2", str(whoosh)])
    return hit, whoosh


def find_speech_window(src, dur, length=40.0, scan=240.0, min_words=MIN_WORDS, avoid=None, quote=""):
    """Transcribe up to `scan` seconds after the intro and return the densest-speech window.
    avoid = absolute spans of sung vocals (Gemini song_vocal_spans): their words never count as speech.
    quote = Gemini's dialogue_quote: windows containing those words win."""
    lo = min_start(dur)
    hi = min(usable_end(dur), lo + scan)
    if hi - lo < DLG_MIN:
        return None
    ws = cut_outro(whisper_words(extract_wav(src, Path("clips/scan.wav"), lo, hi - lo)))
    spans = DG.clean_spans(avoid)
    ws = [w for w in ws if not DG.LYRIC_MARK.search(str(w.get("word", "")))
          and not DG.in_spans(lo + (w["s"] + w["e"]) / 2, spans)]
    qset = set(DG.content(DG.tokens(quote)))
    print("SCAN words", len(ws), f"in {lo:.0f}-{hi:.0f}s", flush=True)
    if len(ws) < min_words:
        return None
    best, best_n = None, 0
    for i, w in enumerate(ws):
        start = max(0.0, w["s"] - 1.0)
        end = start + length
        inw = [x for x in ws[i:] if x["e"] <= end]
        n = len(inw)
        if qset:
            n += 3 * len(qset & set(DG.content(DG.tokens(DG.words_text(inw)))))
        if n > best_n:
            best, best_n = (lo + start, lo + min(end, hi - lo)), n
    if best_n < min_words:
        return None
    return best


def transcribe_window(src, ds, length):
    wav = extract_wav(src, Path("clips/dialogue.wav"), ds, length)
    lang, prob = detect_language(wav)
    print(f"LANG {lang} p={prob:.2f}", flush=True)
    if lang not in ("en", "?") and prob > 0.5:
        raise CandidateRejected(f"not English ({lang} p={prob:.2f})")
    words = cut_outro(whisper_words(wav, language="en"))
    print("WORDS", len(words), f"window {ds:.1f}-{ds + length:.1f}s", flush=True)
    return words, lang


def pick_song(pool, mood, out):
    files = list(pool.get(mood) or pool["default"])
    random.shuffle(files)
    for f in files + pool["default"]:
        got = download_bank_song(f, out)
        if got:
            return got, f
    return None, None


def genre_of(query):
    if query.startswith("pool:") and query[5:] in GENRES:
        return query[5:]
    if query.startswith(("url:", "channel:", "name:")):
        g = os.environ.get("GENRE", "").strip().lower()
        return g if g in GENRES else "movies"
    for g, qs in GENRES.items():
        if query in qs:
            return g
    return os.environ.get("GENRE", "movies")


class SourceRejected(CandidateRejected):
    """Rejected because of the upload itself (logo / subtitles / fan edit) -> learn the channel."""


def fetch_and_screen(url, info_hint, used_urls):
    """Download with the RapidAPI downloader, basic checks, then the cheap 5-frame Gemini pre-screen."""
    Path("clips").mkdir(exist_ok=True)
    src = Path("clips/source.mp4")
    src.unlink(missing_ok=True)
    used_urls.add(url)
    pe = POOL.by_url(POOL_DOC, url) if POOL_DOC else None
    info = None
    if pe and pe.get("state") == "ready" and pe.get("file") and POOL.download(pe, src):
        info = {"title": pe.get("title") or "", "channel": pe.get("channel") or "", "url": url}
        print("POOL CLIP", pe.get("id"), flush=True)     # pre-fetched: no RapidAPI call
    elif pe and pe.get("is_group"):
        # parts of one long video that are not all in the pool (yet): never used as the full video, never marked
        raise CandidateRejected("long video parts not usable yet: " + (
            pe.get("note") or ("a part could not be downloaded or joined" if pe.get("state") == "ready" else pe.get("state"))))
    elif XQ.is_x(url):
        # CI cannot download from X: queue it, the box downloads it into the clip pool for a later run
        XQ.add(url, os.environ.get("GENRE", "").strip().lower() or "trusted", (info_hint or {}).get("title", ""), via="riyio-v2")
        raise CandidateRejected("X link queued for the box downloader (used from the clip pool next run)")
    else:
        info = download_url(url, src)
    if not info:
        raise CandidateRejected("no download (RapidAPI)")
    info = {**info, **{k: v for k, v in (info_hint or {}).items() if v}}
    info.setdefault("channel", "")
    dur = probe_duration(src)
    w, h = probe_video(src)
    print("DOWNLOADED", info.get("title"), "|", info.get("channel"), f"{w}x{h}", f"{dur:.1f}s", flush=True)
    if min(w, h) < 700:
        raise CandidateRejected(f"source too low-res {w}x{h}")
    if dur < 30:
        raise CandidateRejected(f"source too short ({dur:.0f}s)")
    frames = []
    for k, frac in enumerate((0.12, 0.3, 0.5, 0.7, 0.88)):
        fp = Path(f"clips/screen_{k}.jpg")
        run(["ffmpeg", "-y", "-ss", f"{dur * frac:.2f}", "-i", str(src), "-frames:v", "1", "-vf", "scale=768:-2", "-q:v", "4", str(fp)])
        if fp.exists():
            frames.append(fp)
    if gemini_ok() and frames:
        ps = prescreen(frames)
        print("PRESCREEN", json.dumps(ps), flush=True)
        if not ps.get("clean"):
            raise SourceRejected("pre-screen: " + str(ps.get("reason") or ps.get("flags")))
    return src, info, dur, w, h


SHOT_LIB = SL.load()


TITLE_RE = re.compile(r"\|\s*([^|]+?)\s*\((?:19|20)\d\d\)")
MAX_EXTRA = 2


def title_key(info, plan):
    """Movie / show name to find more footage of the same story (JoBlo style '| NAME (2000) Movie CLIP')."""
    m = TITLE_RE.search(info.get("title") or "")
    t = (m.group(1) if m else "") or str(plan.get("title") or "")
    return re.sub(r"\s+", " ", t).strip()


def pool_matches(match, limit=None):
    """Ready clip-pool clips (YouTube pre-fetch AND X clips the box / newgrokbot downloaded: all >=1080p and
    overlay-checked) whose title matches, not held by another run / already in a video. Best resolution first."""
    doc = POOL_DOC if POOL_DOC is not None else _load_pool()
    taken = RES.taken_ids()
    out = [e for e in POOL.usable(doc or {}) if e.get("file") and match(e.get("title") or "")
           and CR.base_id(e.get("url")) not in taken and not channel_blocklist.is_blocked(e.get("channel") or "")]
    out = PRECUT.filter_sort(out)   # 1st: box whisper scans -> skip silent clips, talky clips first
    return out[:limit] if limit else out


def download_any(url, out):
    """Clip pool first (no RapidAPI call, clean 1080p), else the RapidAPI / YouTube download; X links that are not
    in the pool cannot be downloaded on CI (None)."""
    pe = POOL.by_url(POOL_DOC, url) if POOL_DOC else None
    if pe and pe.get("state") == "ready" and pe.get("file") and POOL.download(pe, out):
        print("POOL CLIP", pe.get("id"), flush=True)
        return {"title": pe.get("title") or "", "channel": pe.get("channel") or "", "url": url}
    if XQ.is_x(url):
        return None
    return download_url(url, out)


class ExtraGeminiStop(Exception):
    """Gemini billing / busy while looking for EXTRA clips: stop looking for extras, keep the candidate."""


def _extra_gemini(fn, *a):
    """Run a Gemini step on an extra clip. A Gemini billing / busy / quota error never kills the candidate (run
    47354417952): it stops the extra search; the main clip's real conversations are used as they are."""
    try:
        return fn(*a)
    except GeminiBillingError as e:
        print("EXTRA search stopped (Gemini refused):", str(e)[:300], flush=True)
        raise ExtraGeminiStop(str(e)) from e
    except Exception as e:
        t = str(e)
        if any(b in t for b in ("429", "503", "RESOURCE_EXHAUSTED", "UNAVAILABLE", "high demand", "overloaded",
                                "failed:")):
            print("EXTRA search stopped (Gemini busy):", repr(e)[:300], flush=True)
            raise ExtraGeminiStop(t) from e
        raise


def _dialogue_pass(xpath, xd, k, context):
    """Gemini conversation pass on an extra clip (360p WITH audio). None = not usable."""
    prev = Path(f"clips/extra_{k}_360a.mp4")
    run(["ffmpeg", "-y", "-i", str(xpath), "-t", f"{usable_end(xd):.2f}", "-vf", "scale=-2:360", "-c:v", "libx264",
         "-preset", "ultrafast", "-crf", "30", "-c:a", "aac", "-b:a", "64k", str(prev)])
    res = _extra_gemini(find_conversations, prev, context) if gemini_ok() else {"same_story": False, "reject": True}
    if res.get("reject") or res.get("same_story") is False:
        print("EXTRA rejected by Gemini:", res.get("reject_reason") or "not the same story / lead", flush=True)
        return None
    if str(res.get("language") or "en").lower()[:2] != "en":
        print("EXTRA rejected: language", res.get("language"), flush=True)
        return None
    return res


def fetch_extra_sources(info, plan, context, used_urls, mode="shots"):
    """Wrapper: a Gemini billing / busy error on an extra ends the extra search (never the candidate / run)."""
    try:
        yield from _fetch_extra_sources(info, plan, context, used_urls, mode)
    except ExtraGeminiStop:
        return


def _fetch_extra_sources(info, plan, context, used_urls, mode="shots"):
    """Yield up to MAX_EXTRA related, clean sources: (path, crop, info, gemini_result). Same clean-source order:
    other clips of the same title on the trusted channels first, then search (other scenes of the same lead).
    Every extra gets the RapidAPI download, resolution check, logo pre-screen and a Gemini pass:
    mode "shots" = montage shots only (gemini_result = shot list);
    mode "dialogue" = more SEPARATE conversations of the same lead + montage shots (gemini_result = dict with
    conversations / montage_shots / song_vocal_spans; the preview keeps its audio)."""
    dialogue = mode == "dialogue"
    max_tries = 8 if dialogue else 4        # finding a DIFFERENT conversation of the lead takes more candidates
    key = title_key(info, plan)
    if not key:
        print("EXTRA: no title to search for", flush=True)
        return
    main_id = link_queue._vid(info.get("url", "")) if info.get("url") else ""
    got = 0
    tried = 0
    # 1) shot library: known-good sources of this title from earlier videos (already logo-screened and
    #    shot-picked -> no search / channel listing / Gemini shot pass, only the download)
    for ls in SL.sources_for(SHOT_LIB, key, exclude_ids={main_id}, exclude_urls=used_urls)[:MAX_EXTRA]:
        if got >= MAX_EXTRA or tried >= max_tries:
            return
        if not _claim(ls["url"]):
            continue
        tried += 1
        used_urls.add(ls["url"])
        xpath = Path(f"clips/extra_{got + 1}.mp4")
        xpath.unlink(missing_ok=True)
        print(f"=== EXTRA SOURCE (shot library) try {tried}: {ls.get('title', '')[:80]} | {len(ls['shots'])} shots",
              flush=True)
        xi = download_url(ls["url"], xpath)
        if not xi:
            print("EXTRA (library) rejected: no download", flush=True)
            continue
        xi = {**xi, "title": ls.get("title", ""), "channel": ls.get("channel", ""), "url": ls["url"], "library": True}
        xd = probe_duration(xpath)
        xw, xh = probe_video(xpath)
        if min(xw, xh) < 700 or xd < 20:
            print(f"EXTRA (library) rejected: {xw}x{xh} {xd:.0f}s", flush=True)
            continue
        xcrop = detect_letterbox(xpath, xd, xw, xh)
        if dialogue:
            res = _dialogue_pass(xpath, xd, got + 1, context)
            if res is None:
                continue
            got += 1
            res["montage_shots"] = (res.get("montage_shots") or []) + SL.as_gemini_shots(ls["shots"])
            yield xpath, xcrop, xi, res
            continue
        got += 1
        yield xpath, xcrop, xi, SL.as_gemini_shots(ls["shots"])
    # 2) clean clip-pool clips of the same title (>=1080p, overlay-checked, YouTube pre-fetch or X clips the box /
    #    newgrokbot downloaded) -> 3) trusted channels -> 4) search
    cands = [{**e, "pool": True} for e in pool_matches(lambda t: key.lower() in (t or "").lower())
             if e.get("url") not in used_urls and link_queue._vid(e.get("url", "")) != main_id][:3]
    for cu in channel_source.channel_urls():
        try:
            _, vids = channel_source.list_videos(cu)
        except Exception as e:
            print("EXTRA channel listing error", repr(e)[:120], flush=True)
            continue
        same = [v for v in vids if key.lower() in v["title"].lower() and v["id"] != main_id
                and v["url"] not in used_urls and 30 <= (v["duration"] or 0) <= SRC.MAX_SOURCE_MIN * 60]
        cands += sorted(same, key=lambda v: -(v["views"] or 0))[:3]
    lead = str(plan.get("main_character") or "").strip()
    if dialogue:   # other conversations of the SAME lead: scene clips, never trailers (any genre)
        qs = [q for q in (plan.get("related_queries") or []) if isinstance(q, str) and "trailer" not in q.lower()][:2]
        qs += [q for q in story.dialogue_queries(key, lead, context.get("genre") or "movies") if q not in qs]
    else:
        qs = [q for q in (plan.get("related_queries") or []) if isinstance(q, str)][:2] or \
             [f"{key} {lead} scenes".strip(), f"{key} best scenes 4K"]
    for q in [None] + qs:
        if got >= MAX_EXTRA or tried >= max_tries:
            break
        items = cands if q is None else search_candidates(q, exclude=used_urls)[:4 if dialogue else 2]
        for it in items:
            if got >= MAX_EXTRA or tried >= max_tries:
                break
            if it["url"] in used_urls or link_queue._vid(it["url"]) == main_id:
                continue
            if not _claim(it["url"]):
                continue
            tried += 1
            used_urls.add(it["url"])
            xpath = Path(f"clips/extra_{got + 1}.mp4")
            xpath.unlink(missing_ok=True)
            print(f"=== EXTRA SOURCE try {tried}: {it.get('title', '')[:80]} | {it.get('channel', '')}"
                  + (" [clip pool]" if it.get("pool") else ""), flush=True)
            xi = download_any(it["url"], xpath)
            if not xi:
                print("EXTRA rejected: no download", flush=True)
                continue
            xi = {**xi, **{k: v for k, v in it.items() if v}}
            xd = probe_duration(xpath)
            xw, xh = probe_video(xpath)
            if min(xw, xh) < 700 or xd < 20:
                print(f"EXTRA rejected: {xw}x{xh} {xd:.0f}s", flush=True)
                continue
            frames = []
            for j, frac in enumerate((0.15, 0.35, 0.55, 0.75, 0.9)):
                fp = Path(f"clips/xscreen_{got + 1}_{j}.jpg")
                run(["ffmpeg", "-y", "-ss", f"{xd * frac:.2f}", "-i", str(xpath), "-frames:v", "1", "-vf", "scale=768:-2",
                     "-q:v", "4", str(fp)])
                if fp.exists():
                    frames.append(fp)
            if gemini_ok() and frames:
                ps = _extra_gemini(prescreen, frames)
                if not ps.get("clean"):
                    print("EXTRA rejected by logo pre-screen:", ps.get("reason") or ps.get("flags"), flush=True)
                    continue
            xcrop = detect_letterbox(xpath, xd, xw, xh)
            if dialogue:
                res = _dialogue_pass(xpath, xd, got + 1, context)
                if res is None:
                    continue
                got += 1
                print(f"EXTRA SOURCE {got} ok: {len(res.get('conversations') or [])} conversation(s)", flush=True)
                yield xpath, xcrop, xi, res
                continue
            prev = Path(f"clips/extra_{got + 1}_360.mp4")
            run(["ffmpeg", "-y", "-i", str(xpath), "-t", f"{usable_end(xd):.2f}", "-vf", "scale=-2:360", "-c:v", "libx264",
                 "-preset", "ultrafast", "-crf", "30", "-an", str(prev)])
            sp = _extra_gemini(pick_shots, prev, context) if gemini_ok() else {"same_story": True, "montage_shots": []}
            if sp.get("reject") or sp.get("same_story") is False:
                print("EXTRA rejected by Gemini:", sp.get("reject_reason") or "not the same story", flush=True)
                continue
            got += 1
            print(f"EXTRA SOURCE {got} ok: {len(sp.get('montage_shots') or [])} relevant shots", flush=True)
            yield xpath, xcrop, xi, [x for x in (sp.get("montage_shots") or []) if isinstance(x, dict)]


# Conversations of a lead kept across candidates of THIS run (BiBi Dec 4): a scene clip usually holds ONE
# conversation, so when a candidate is rejected for having too few, its good conversations (and the extra clips'
# ones) are kept, and the next clip of the same title / lead adds to them instead of starting from zero.
CONV_BANK: list[dict] = []      # [{"keys": {...}, "sp": source dict, "conv": prepared conversation}]
BANK_MAX = 6


def _bank_keys(info, plan, lead):
    ks = {SL.key(title_key(info, plan)), SL.key(str(plan.get("title") or "")), SL.key(lead)}
    return {k for k in ks if k}


def bank_save(keys, srcs, ready):
    """Keep these prepared conversations (with a private copy of their source file) for later candidates."""
    for r in ready:
        if len(CONV_BANK) >= BANK_MAX:
            CONV_BANK.pop(0)
        if any(b["conv"]["src_url"] == r.get("src_url") and abs(b["conv"]["ds"] - r["ds"]) < 2 for b in CONV_BANK
               if r.get("src_url")):
            continue
        sp = dict(srcs[r["src"]])
        keep = Path(f"clips/bank_{abs(hash((str(sp['path']), r['ds']))) % 10**8}.mp4")
        if not keep.exists():
            try:
                shutil.copy(sp["path"], keep)
            except OSError as e:
                print("CONV BANK copy failed:", e, flush=True)
                continue
        sp["path"] = keep
        CONV_BANK.append({"keys": set(keys), "sp": sp, "conv": dict(r)})
        print(f"CONV BANK + {r['place'] or '?'} ({r['ds']:.1f}s) of {sorted(keys)}", flush=True)


def bank_take(keys, exclude_urls):
    """Banked conversations of the same title / lead (not from the clips this candidate already uses)."""
    return [b for b in CONV_BANK if b["keys"] & set(keys) and b["sp"]["info"].get("url", "") not in exclude_urls]


def prepare_conversation(c, sp, min_words):
    """Like _prepare_conversation; when the director's times do not fit the clip / the words, the same
    conversation is tried once with its times read as MM:SS digits (Gemini writes 2:43 as 243)."""
    got = _prepare_conversation(c, sp, min_words)
    if got is None and c.get("times") != "mmss":
        alt = story.mmss_variant(c, sp["dur"])
        if alt:
            print(f"CONVERSATION retry with MM:SS times: {c['start']:.1f}-{c['end']:.1f}s -> "
                  f"{alt['start']:.1f}-{alt['end']:.1f}s", flush=True)
            got = _prepare_conversation(alt, sp, min_words)
    return got


def _prepare_conversation(c, sp, min_words):
    """One director conversation in its source (sp = {path, dur, lo, ue, sung, crop}): transcribe it, English +
    lyrics guards, no dead lead-in. Returns the conversation with ds / words_all / win_end, or None (dropped)."""
    # A real conversation is never thrown away for sitting late (or early) in a long clip: the end is clamped to
    # the real file length (Gemini times can run slightly past it), not to the blanket 10% outro trim; channel
    # outro / "subscribe" speech is still removed word by word (cut_outro), end screens by the overlay / QC checks.
    # The 15s intro skip applies only while it still leaves a usable conversation.
    eof = sp["dur"] - 0.3
    e = min(eof, c["end"])
    s = max(sp["lo"], c["start"])
    if e - s < story.CONV_MIN_S or c["start"] < sp["lo"] < e:
        # Dec 5 (Fight Club 8.8-25.6s): the intro skip never cuts the opening lines off a conversation that
        # already started; channel intros / logos are still caught by the overlay checks.
        s = max(1.0 if sp["dur"] > 60 else 0.0, c["start"])
    pt = c.get("punch_time")
    if c["is_last"] and pt is not None and s < pt < eof:
        e = max(e, min(eof, pt + 1.0))
    cap = story.LAST_MAX_S if c["is_last"] else story.CONV_MAX_S
    if e - s > cap:
        s, e = (e - cap, e) if c["is_last"] else (s, s + cap)
    tag = f"[{c['src']}] {c['start']:.1f}-{c['end']:.1f}s {c['place'] or ''}"
    if e - s < story.CONV_MIN_S:
        print("CONVERSATION dropped (outside the clip / shorter than a conversation):", tag, flush=True)
        return None
    try:
        words, _ = transcribe_window(sp["path"], s, e - s + 1.0)
    except CandidateRejected as ex:
        print("CONVERSATION dropped:", tag, ex, flush=True)
        return None
    # Run 5 (BiBi Dec 4): real conversations were thrown away only because Whisper's words did not match Gemini's
    # quote (Ellie hospital 6%, field 0%). Root causes: Gemini's window is often long / off (263-416s) and the
    # 20-30s cut taken from it misses the quoted line, and Gemini's quote is often a paraphrase. So: (1) the hard
    # reasons (music-marked words, sung-song part, lyric hooks, no / too little speech) still drop it; (2) a quote
    # mismatch first LOOKS for the quoted line in the whole Gemini window and moves the cut there; (3) if the line
    # is not found, the conversation is still kept: Gemini marked it as the lead's spoken dialogue and Whisper
    # hears real speech, so the quote alone is never a reason to drop it.
    hard = DG.lyric_reasons(words, s, c.get("quote") or "", sp["sung"], check_quote=False) + \
        DG.speech_reasons(words, e - s, max(4, min_words - 2))
    if hard:
        print("CONVERSATION dropped (no real speech / lyrics):", tag, len(words), hard, flush=True)
        return None
    ov = DG.quote_overlap(words, c["quote"]) if c.get("quote") else None
    if ov is not None and ov < DG.QUOTE_MIN_OVERLAP and not c.get("_relocated"):
        moved = _relocate_to_quote(c, sp, s, e, eof, min_words)
        if moved is not None:
            return moved
        print(f"CONVERSATION kept: quote not heard (overlap {ov:.0%}) but Whisper hears real speech of the "
              f"scene -> using Gemini's window: {tag}", flush=True)
    # BiBi Dec 4 14:08: a conversation is ONE continuous run of real spoken lines. Speech split by long pauses
    # (creature noises / music / silence between single words) is cut down to its real run of lines, or dropped
    # when there are only fragments. Never a one-word scene with random sounds in between.
    pt_rel = (c["punch_time"] - s) if (c["is_last"] and c.get("punch_time") is not None) else None
    run_w, why = DG.pick_speech_run(words, max(DG.MIN_RUN_WORDS, min_words), keep_end=bool(c.get("_extend")),
                                    punch_rel=pt_rel)
    if run_w is None:
        print("CONVERSATION dropped (not real spoken lines):", tag, why, flush=True)
        return None
    if run_w[0] is not words[0] or run_w[-1] is not words[-1]:
        a = max(0.0, run_w[0]["s"] - 0.4)
        b = min(run_w[-1]["e"] + (1.0 if c["is_last"] else 0.6), (e - s) + 1.0)
        if b - a < story.CONV_MIN_S:
            print("CONVERSATION dropped (spoken run shorter than a conversation):", tag, flush=True)
            return None
        print(f"CONVERSATION trimmed to its continuous spoken lines: {s:.1f}-{e:.1f}s -> {s + a:.1f}-{s + b:.1f}s "
              f"({len(run_w)}/{len(words)} words)", flush=True)
        words = [{**x, "s": x["s"] - a, "e": x["e"] - a} for x in run_w]
        s, e = s + a, s + b
    if words[0]["s"] > MAX_LEAD:     # first spoken word within ~1s (no silent lead-in)
        sh = words[0]["s"] - 0.5
        s += sh
        words = [{**x, "s": x["s"] - sh, "e": x["e"] - sh} for x in words if x["s"] - sh >= 0.0]
    win_end = e - s
    return {**c, "ds": s, "words_all": words, "win_end": win_end, "natural_len": win_end,
            "src_url": sp["info"].get("url", "")}


QUOTE_SEARCH_S = 240.0     # longest stretch of a Gemini window searched for its quoted line


def _relocate_to_quote(c, sp, s, e, eof, min_words):
    """Find Gemini's quoted line inside the whole (often long / shifted) Gemini window, +-10s, and prepare the
    conversation there. None = the line is not heard anywhere (caller keeps the original window)."""
    a = max(0.0, min(s, c["start"]) - 10.0)
    b = min(eof, max(e, c["end"]) + 10.0)
    if b - a > QUOTE_SEARCH_S:
        mid = (s + e) / 2
        a, b = max(0.0, mid - QUOTE_SEARCH_S / 2), min(eof, mid + QUOTE_SEARCH_S / 2)
    if b - a <= (e - s) + 2.0:
        return None
    try:
        allw, _ = transcribe_window(sp["path"], a, b - a)
    except CandidateRejected:
        return None
    length = e - s
    hit = DG.locate_quote(allw, c["quote"], length)
    if not hit or hit[1] < DG.QUOTE_MIN_OVERLAP:
        return None
    ns = max(0.0, a + hit[0] - 1.5)
    ne = min(eof, ns + length)
    if abs(ns - s) < 1.0:
        return None
    print(f"CONVERSATION moved to its quoted line: {s:.1f}-{e:.1f}s -> {ns:.1f}-{ne:.1f}s "
          f"(quote heard {hit[1]:.0%})", flush=True)
    pt = c.get("punch_time")
    keep_pt = pt if pt is not None and ns < pt < ne + 1.0 else None
    return _prepare_conversation({**c, "start": ns, "end": ne, "punch_time": keep_pt, "_relocated": True},
                                 sp, min_words)


def own_scene_floor(r, order, sp):
    """Earliest start conversation r may grow back to: inside its own clip (after the intro skip) and never into
    another conversation of the same clip that ends before it (one conversation never swallows another)."""
    floor = sp["lo"]
    for o in order:
        if o is not r and o["src"] == r["src"]:
            oe = o["ds"] + o.get("win_end", o.get("natural_len", 0.0))
            if oe <= r["ds"] + 0.05:
                floor = max(floor, oe + 0.3)
    return floor


def extend_to_fit(order, srcs, min_words, target=None):
    """Real scene clips often give tight, short conversations. Give each more of ITS OWN scene: start earlier in
    the same clip (the lines that lead up to it). Same conversation, never a new one, never into another chosen
    conversation; every guard (English, lyrics) runs again. Tries the punch conversation first, then the others,
    each with whatever own-scene time is left (at least a few seconds, so a small leftover need still grows).
    Short is fine: the edit is built either way. Returns True when anything grew."""
    target = story.SUM_MIN_S + 1.0 if target is None else target
    grew = False
    for r in sorted(order, key=lambda x: not x["is_last"]):
        need = target - sum(x["natural_len"] for x in order)
        if need <= 0.3:
            break
        cap = (story.LAST_MAX_S if r["is_last"] else story.CONV_MAX_S) - r["natural_len"]
        room = r["ds"] - own_scene_floor(r, order, srcs[r["src"]])
        add = min(cap, room, max(need + 1.0, 3.0))
        if add < 0.8:
            continue
        c = {**r, "start": r["ds"] - add, "end": r["ds"] + r["win_end"], "quote": "", "_extend": True}
        new = _prepare_conversation(c, srcs[r["src"]], min_words)
        if new and new["natural_len"] > r["natural_len"] + 0.5 and not other_scene(srcs[r["src"]], new["ds"], r):
            print(f"CONVERSATION extended: {r['place'] or '?'} {r['natural_len']:.1f}s -> {new['natural_len']:.1f}s "
                  f"(earlier lines of the same scene)", flush=True)
            r.update({k: new[k] for k in ("ds", "words_all", "win_end", "natural_len")})
            grew = True
    return grew


EXTEND_SAME_SCENE_SIM = 0.45   # colour match of the new first second vs the conversation (run 4: same bench with
                               # other light 0.68; other scenes 0.13-0.47)


def other_scene(sp, new_ds, r):
    """Picture must belong to the line (BiBi Dec 4): earlier lines are only added when their picture is still the
    same scene, never a shot of another place that happens to sit before the conversation in the clip."""
    if new_ds >= r["ds"] - 0.5:
        return False
    try:
        a = msel.color_hist(sp["path"], new_ds + 0.5, sp.get("crop") or "")
        b = msel.color_hist(sp["path"], r["ds"] + min(2.0, r["win_end"] / 2), sp.get("crop") or "")
    except Exception:
        return False
    sim = msel.hist_sim(a, b)
    if a.sum() and b.sum() and sim < EXTEND_SAME_SCENE_SIM:
        print(f"CONVERSATION not extended: earlier picture is another scene (colour match {sim:.2f})", flush=True)
        return True
    return False


MIN_MONTAGE_CUTS = 5
def song_candidates(catalog, tags):
    """Songs that may be offered at all: not a meme / ringtone / sound-effect title, not already measured as
    ringtone-like (config/song_tags.json "ringtone"). Nothing is deleted - the file stays in the bank and the list."""
    out = [x for x in catalog if not SQ.meme_title(x) and not (tags.get(x.get("file")) or {}).get("ringtone")]
    skipped = sorted({x.get("file") for x in catalog} - {x.get("file") for x in out})
    if skipped:
        print("SONG skipped (meme / ringtone-like, file kept):", skipped, flush=True)
    return out


def song_sounds_ok(f, path, tags):
    """Listen to the downloaded track once: a repeating high pure beep (phone ringtone / notification sound) never
    ships. Verdict cached in config/song_tags.json (committed back), so the file is measured only once."""
    t = tags.setdefault(f, {})
    if "ringtone" not in t:
        try:
            bad, score = SQ.ringtone_like(path)
        except Exception as e:
            print("SONG ringtone check failed (song skipped):", f, repr(e)[:120], flush=True)
            return False
        t.update({"ringtone": bool(bad), "ringtone_score": score})
        SM.save_tags(tags)
    if t.get("ringtone"):
        print("SONG", f, f"sounds like a ringtone (score {t.get('ringtone_score')}) -> next", flush=True)
        return False
    return True


SONG_SHORTLIST = 20


def choose_song_pool(smood, catalog, tags, plan, info, lead, genre, order):
    """Songs to try, best first. The video's ONE genre picks its song list (config/genre_song_lists.json, built from
    what YouTube / Instagram edits of that genre use); Gemini then picks the track for THIS video from that list
    (the conversations, the last line, the drop on it). Gemini's order is tried first, then the rest of the list
    (least-used first) in case a song does not fit the timeline. No Gemini -> list order."""
    lists = SM.load_genre_lists()
    gl = SM.genre_list(smood, lists)
    ranked = SM.rank_songs(smood, catalog, tags, recent=SM.load_used(), lists=lists)
    styles = lists.get("styles") or {}
    short = SM.mixed_shortlist(ranked, styles, SONG_SHORTLIST)
    by_file = {x.get("file"): x for x in catalog}
    cands = [{"file": f, "title": by_file.get(f, {}).get("title", ""), "artist": by_file.get(f, {}).get("artist", ""),
              "style": styles.get(f, "vocal"), "bpm": (tags.get(f) or {}).get("bpm")} for f in short]
    last = order[-1] if order else {}
    video = {"title": plan.get("title") or info.get("title", ""), "lead": lead, "genre": genre,
             "scene": plan.get("scene", ""), "hook_title": plan.get("hook_title", ""),
             "conversations": [{"place": r.get("place", ""), "line": DG.words_text(r.get("words") or [])[:220]}
                               for r in order],
             "last_line": DG.words_text(last.get("words") or [])[-200:], "punch_word": last.get("punch_word", "")}
    got = gemini_pick_song(video, smood, gl.get("what_edits_use", smood), cands) if cands else {}
    first = [f for f in got.get("order") or [] if f in short]
    pool = (first + [f for f in ranked if f not in first])[:MAX_SONG_TRIES]
    info_pick = {"list": gl.get("name") or f"mood:{smood}", "gemini_order": first, "why": got.get("why", ""),
                 "model": got.get("model", "")}
    print("SONG PICK", json.dumps(info_pick, ensure_ascii=False), flush=True)
    return pool, info_pick


def conversation_hists(order, srcs):
    """Colour fingerprints of every conversation (3 frames each) - a montage shot that looks like one of them is the
    same sitting again, not the lead in a different situation."""
    out = []
    for r in order:
        sp = srcs[r["src"]]
        L = r.get("len") or r.get("win_end") or 3.0
        for f in (0.2, 0.5, 0.8):
            try:
                out.append(msel.color_hist(sp["path"], r["ds"] + L * f, sp.get("crop") or ""))
            except Exception as e:
                print("conversation fingerprint skipped:", repr(e)[:100], flush=True)
    return out


def finalize_conversation(r, is_last, max_len=None):
    """Final words / length: an opening conversation ends just after its last word (never mid-word); the last
    conversation ends on its punch word (the drop). max_len shortens an opening one at a word boundary."""
    ws = r["words_all"]
    if is_last:
        prel = (r["punch_time"] - r["ds"]) if r.get("punch_time") is not None else None
        cand = [x for x in ws if x["s"] <= r["win_end"] + 0.6] or ws
        pidx = style.find_punch(cand, r.get("punch_word") or "", prel)
        r.update({"words": ws[:pidx + 1], "pidx": pidx, "punch_s": ws[pidx]["s"], "punch_e": ws[pidx]["e"],
                  "len": ws[pidx]["e"] + 0.06})
        return r
    limit = (r["win_end"] + 0.3) if max_len is None else max_len - 0.35
    keep = [x for x in ws if x["e"] <= limit] or ws[:1]
    end = keep[-1]["e"] + 0.35
    if len(keep) < len(ws):
        end = min(end, max(keep[-1]["e"] + 0.05, ws[len(keep)]["s"] - 0.03))
    r.update({"words": keep, "pidx": len(keep) - 1, "punch_s": None, "punch_e": None, "len": end})
    return r


WHOOSH_LEAD_F = 6       # whoosh starts this many frames before the scene-change flash ...
WHOOSH_FRAMES = 14      # ... and lasts this long (Remotion JuraijEdit)


def sfx_frames(drop_frame, flash_frames, conv_from, order):
    """(hit_frames, whoosh_frames). Exactly one hit, on the drop. One whoosh per scene-change flash (ref1 has one,
    into conversation 2), starting after the previous conversation's last spoken word, never before it."""
    whoosh = []
    for f in flash_frames:
        i = conv_from.index(f) if f in conv_from else -1
        prev_end = 0
        if i > 0 and order[i - 1].get("words"):
            prev_end = conv_from[i - 1] + int(math.ceil(order[i - 1]["words"][-1]["e"] * FPS))
        whoosh.append(min(f, max(f - WHOOSH_LEAD_F, prev_end)))
    return [drop_frame], sorted(whoosh)


def sfx_inside_speech(frames, length_f, conv_from, order):
    """SFX frames whose sound overlaps a spoken word of any conversation (must be empty)."""
    bad = []
    for f in frames:
        for i, r in enumerate(order):
            for wd in r.get("words") or []:
                a, b = conv_from[i] + wd["s"] * FPS, conv_from[i] + wd["e"] * FPS
                if f < b - 0.5 and f + length_f > a + 0.5:
                    bad.append((f, wd.get("word")))
    return bad


def build_draft(src, info, dur, w, h, query, demo, cand, used_urls=None):
    """One screened source: Pass 1 -> words -> cuts -> render draft. Returns ctx dict."""
    genre = genre_of(query)
    min_words = 5 if genre in DIALOGUE_LIGHT else MIN_WORDS
    print(f"=== BUILD candidate {cand} [{genre}]: {info.get('title')} | {info.get('channel')}", flush=True)
    LETTERBOX["crop"] = detect_letterbox(src, dur, w, h)

    prev = Path("preview360.mp4")
    # preview stops before the channel outro / end screen, so Gemini never judges or picks it
    run(["ffmpeg", "-y", "-i", str(src), "-t", f"{usable_end(dur):.2f}", "-vf", "scale=-2:360", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-c:a", "aac", "-b:a", "64k", str(prev)])

    print("[2] Gemini Pass 1 (director)", flush=True)
    plan = analyze(prev, genre) if gemini_ok() else {"dialogue_start": 15, "dialogue_end": 50, "action_cuts": [], "mood": "dark_hype"}
    if plan.get("reject"):
        why = "Gemini Pass 1 rejected: " + str(plan.get("reject_reason") or "unspecified")
        raise (SourceRejected if channel_blocklist.LEARN.search(why) else CandidateRejected)(why)
    if str(plan.get("language") or "en").lower()[:2] != "en":
        raise CandidateRejected(f"Gemini says language={plan.get('language')}")
    lo = min_start(dur)
    ue = usable_end(dur)

    # ---- conversations (RIYIO story edit, BiBi's ref1): 2-3 SEPARATE conversations of the film's lead ----
    lead = str(plan.get("main_character") or "").strip()
    convs, legacy = story.parse_conversations(plan, "main")
    print(f"DIRECTOR lead='{lead}': {len(convs)} conversation(s)" + (" (OLD single-window answer -> treated as ONE "
          "conversation; more conversations are fetched, never the old one-scene edit)" if legacy else ""), flush=True)
    srcs = {"main": {"path": src, "dur": dur, "lo": lo, "ue": ue, "crop": LETTERBOX["crop"],
                     "sung": DG.clean_spans(plan.get("song_vocal_spans")), "info": info}}
    main_ready = [r for r in (prepare_conversation(c, srcs["main"], min_words) for c in convs) if r]
    extra_ready, extras_used, extra_shots = [], [], {}
    used_urls = used_urls if used_urls is not None else set()
    context = {"title": plan.get("title") or info.get("title", ""), "main_character": lead, "genre": genre,
               "edit_mood": SM.scene_mood(plan),
               "characters": plan.get("characters") or [], "mood": plan.get("mood") or "",
               "already_chosen_conversations": [{"place": r["place"], "quote": r["quote"][:160]} for r in main_ready]}

    def enough():          # BiBi: 2 SEPARATE conversations of the lead are enough (banked ones count); 3 optional
        return len(story.arrange(main_ready, extra_ready)) >= 2
    bkeys = _bank_keys(info, plan, lead)
    for k, b in enumerate(bank_take(bkeys, {info.get("url", "")})):
        if enough():
            break
        sid = f"b{k + 1}"
        srcs[sid] = b["sp"]
        extra_ready.append({**b["conv"], "src": sid, "is_last": False, "order": 50 + k})
        extras_used.append({"id": sid, "title": b["sp"]["info"].get("title", ""), "channel": b["sp"]["info"].get("channel", ""),
                            "url": b["sp"]["info"].get("url", ""), "conversations": 1, "chunks": 0, "banked": True})
        print(f"CONVERSATIONS +{sid}: banked '{b['conv']['place']}' from an earlier clip of the same lead", flush=True)
    if not enough():
        print(f"CONVERSATIONS: {len(main_ready)} usable in the main clip -> fetching more clips of the same lead",
              flush=True)
        for k, (xpath, xcrop, xinfo, res) in enumerate(fetch_extra_sources(info, plan, context, used_urls,
                                                                           mode="dialogue")):
            sid = f"x{k + 1}"
            xd = probe_duration(xpath)
            srcs[sid] = {"path": xpath, "dur": xd, "lo": min_start(xd), "ue": usable_end(xd), "crop": xcrop,
                         "sung": DG.clean_spans(res.get("song_vocal_spans")), "info": xinfo}
            xconvs, _ = story.parse_conversations({**res, "main_character": lead, "punch_time": None}, sid)
            for c in xconvs:
                c["is_last"] = False
                c["order"] += 100 * (k + 1)
            got = [r for r in (prepare_conversation(c, srcs[sid], min_words) for c in xconvs) if r]
            extra_ready += got
            extra_shots[sid] = story.weight_lead_shots([x for x in (res.get("montage_shots") or []) if isinstance(x, dict)])
            extras_used.append({"id": sid, "title": xinfo.get("title", ""), "channel": xinfo.get("channel", ""),
                                "url": xinfo.get("url", ""), "conversations": len(got), "chunks": 0})
            context["already_chosen_conversations"] += [{"place": r["place"], "quote": r["quote"][:160]} for r in got]
            print(f"CONVERSATIONS +{sid}: {len(got)} usable", flush=True)
            if enough():
                break
    order = story.arrange(main_ready, extra_ready)

    def bank_and_reject(why):
        bank_save(bkeys, srcs, [r for r in main_ready + extra_ready if not str(r["src"]).startswith("b")])
        raise CandidateRejected(why)
    # BiBi Dec 4 11:33: 1 good conversation of the lead is enough when no 2nd SEPARATE one exists (2-3 are still
    # preferred and searched for above). One sitting is never split into two fake scenes (story.same_conversation).
    if not order:
        bank_and_reject(f"no usable conversation of '{lead or 'the lead'}' found "
                        f"(main clip + {len(extras_used)} extra clip(s))")
    if len(order) == 1:
        print(f"CONVERSATIONS: only 1 separate conversation of '{lead or 'the lead'}' -> 1-scene edit "
              "(dialogue -> drop on its punch -> ~6s montage)", flush=True)
    # final cut of every conversation: openings end after their last word, the last one on its punch word
    for i, r in enumerate(order):
        finalize_conversation(r, i == len(order) - 1)
    if sum(r["len"] for r in order) < story.SUM_MIN_S:      # short real conversations: more of their own scene
        for r in order:
            r["natural_len"] = r["len"]
        if extend_to_fit(order, srcs, min_words):
            for i, r in enumerate(order):
                finalize_conversation(r, i == len(order) - 1)
    budget = story.trim_to_budget([r["len"] for r in order])
    for r, b in zip(order, budget):
        if b < r["len"] - 0.05:
            finalize_conversation(r, False, max_len=b)
    order = [r for r in order if r["len"] >= story.CONV_MIN_S] if len(order) > 2 else order
    lens = [r["len"] for r in order]
    last = order[-1]
    punch_s, punch_e = last["punch_s"], last["punch_e"]
    for i, r in enumerate(order):
        print(f"CONVERSATION {i + 1}/{len(order)} [{r['src']}] {r['place'] or '?'} | {r['ds']:.2f}s +{r['len']:.2f}s | "
              f"{DG.words_text(r['words'])[:120]}", flush=True)
    print(f"PUNCH '{last['words'][last['pidx']]['word']}' at {punch_s:.2f}-{punch_e:.2f}s of the last conversation",
          flush=True)

    # ---- song + story timeline: conv 1 at 0s -> flash -> conv 2 -> hard cut -> conv 3 -> drop -> ~6s montage ----
    mood = plan.get("mood") or "dark_hype"
    smood = SM.scene_mood(plan)
    catalog = SM.only_available(SM.load_catalog(), bank_assets())   # only songs really in the songs-bank
    tags = SM.load_tags()
    catalog = song_candidates(catalog, tags)        # no meme / ringtone-like tracks (files and lists untouched)
    cat_mood = {x.get("file"): x.get("mood") for x in catalog}
    pool, song_pick = choose_song_pool(smood, catalog, tags, plan, info, lead, genre, order)
    print(f"SONG POOL scene_mood={smood} list={song_pick.get('list')}:", pool, flush=True)
    song = song_name = tl = None
    for f in pool:
        got = download_bank_song(f, Path("clips/song.mp3"))
        if not got:
            continue
        if not song_sounds_ok(f, got, tags):
            continue
        beats = detect_beats(got)
        if not (tags.get(f) or {}).get("bpm"):      # tag once, cached in config/song_tags.json (committed back)
            tags[f] = {**(tags.get(f) or {}), **SM.tag_entry(cat_mood.get(f) or "", _num(beats.get("tempo"), 0), None, beats.get("drop"))}
            SM.save_tags(tags)
        if SM.tempo_fit(tags[f].get("bpm") or 0, smood) > 30:
            print("SONG", f, "tempo", tags[f].get("bpm"), f"off for {smood} -> next", flush=True)
            continue
        bl = sorted(b for b in (beats.get("beats") or []) if isinstance(b, (int, float)))
        if len(bl) < 16:
            iv = 60.0 / max(60.0, _num(beats.get("tempo"), 120))
            bl = [k * iv for k in range(int(probe_duration(got) / iv))]
        try:
            tl = style.plan_story_timeline(bl, _num(beats.get("drop"), 0.0), probe_duration(got), lens, punch_s)
        except ValueError as e:
            print("SONG", f, "does not fit:", e, flush=True)
            if "conversation" in str(e):
                bank_and_reject(f"story timeline: {e}")
            continue
        song, song_name = got, f
        break
    if not tl:
        why = "no songs of an allowed mood in songs-bank" if not pool else f"tried {len(pool)}"
        raise CandidateRejected(f"no {smood} song fits the timeline (conversations {sum(lens):.1f}s; {why})")
    print("TIMELINE", json.dumps({k: v for k, v in tl.items() if not k.endswith("_cuts")}),
          f"outro {len(tl['outro_cuts'])} cuts, song {song_name}", flush=True)

    # global frame grid: every boundary is quantised once so the drop stays exactly on the punch word
    conv_from = [int(round(x * FPS)) for x in tl["conversation_starts_s"]]
    d_end_f = int(round(tl["dialogue_end_s"] * FPS))
    conv_frames = [b - a for a, b in zip(conv_from, conv_from[1:] + [d_end_f])]
    bounds, acc = [tl["dialogue_end_s"]], tl["dialogue_end_s"]
    for c, _ in tl["outro_cuts"]:
        acc += c
        bounds.append(acc)
    fb = [int(round(x * FPS)) for x in bounds]
    outro_lens = [fb[i + 1] - fb[i] for i in range(len(fb) - 1)]
    kinds = [k for _, k in tl["outro_cuts"]]
    dialogue_frames = d_end_f
    drop_frame = conv_from[-1] + int(round(punch_s * FPS))
    flash_frames = conv_from[1:2]          # 1-scene edit: no scene-change flash

    print("[3] FFmpeg graded cuts", flush=True)
    conv_meta = []
    for i, r in enumerate(order):
        sp = srcs[r["src"]]
        r["clip"] = Path(f"clips/conv_{i}.mp4")
        prep_cut(sp["path"], r["clip"], r["ds"], conv_frames[i] / FPS + 0.3, audio=True, preset="medium", crop=sp["crop"])
        if int(math.floor(probe_duration(r["clip"]) * FPS)) < conv_frames[i]:
            raise CandidateRejected(f"conversation {i + 1} cut shorter than planned")
        r["inserts"] = []
        for j, ins in enumerate(story.plan_inserts(r, r["ds"], conv_frames[i] / FPS,
                                                   punch_s if i == len(order) - 1 else None)):
            if not (0.0 <= ins["src_t"] <= sp["dur"] - ins["dur"] - 0.2):
                continue
            ip = Path(f"clips/ins_{i}_{j}.mp4")
            try:
                prep_cut(sp["path"], ip, ins["src_t"], ins["dur"] + 0.15, audio=False, crop=sp["crop"])
            except RuntimeError as e:
                print("INSERT skipped:", e, flush=True)
                continue
            ins_f = int(round(ins["dur"] * FPS))
            if int(math.floor(probe_duration(ip) * FPS)) < ins_f:
                continue
            r["inserts"].append({**ins, "path": ip, "at_f": int(round(ins["at"] * FPS)), "frames": ins_f})
        print(f"CONVERSATION {i + 1} inserts:", [(x["kind"], x["at"], x["src_t"]) for x in r["inserts"]], flush=True)
        conv_meta.append({"src": r["src"], "source_url": sp["info"].get("url", ""), "place": r["place"],
                          "other": r["other"], "quote": DG.words_text(r["words"]), "window_start": round(r["ds"], 2),
                          "from_s": round(conv_from[i] / FPS, 3), "len_s": round(conv_frames[i] / FPS, 3),
                          "inserts": [{k: x[k] for k in ("kind", "at", "dur", "src_t")} for x in r["inserts"]]})

    # ---- ending montage: the SAME lead in different situations (no repeats, multi-source) ----
    need = len(outro_lens)
    outro_s = [f / FPS for f in outro_lens]
    sources = {sid: (sp["path"], sp["crop"]) for sid, sp in srcs.items()}
    src_ids = {sid: (link_queue._vid(sp["info"].get("url", "")) if sp["info"].get("url") else "", sp["info"])
               for sid, sp in srcs.items()}

    def blocked_for(sid):
        return [(r["ds"] - 0.5, r["ds"] + r["len"] + 0.5) for r in order if r["src"] == sid]
    chunks = msel.inventory(src, "main", lo, ue, crop=LETTERBOX["crop"], blocked=blocked_for("main"))
    gshots = [x for x in (plan.get("montage_shots") or []) if isinstance(x, dict)]
    if msel.lazy_times([x.get("t") for x in gshots]):
        print("Gemini montage_shots look evenly spaced (not real picks) -> ignored", flush=True)
        gshots = []
    if not gshots and not msel.lazy_times(plan.get("action_cuts") or []):
        gshots = [{"t": t, "energy": 5, "kind": "action", "reason": "director action cut"}
                  for t in plan.get("action_cuts") or [] if isinstance(t, (int, float))]
    msel.apply_gemini(chunks, story.weight_lead_shots(gshots), "main")
    main_id = link_queue._vid(info.get("url", "")) if info.get("url") else ""
    lib_main = [x for x in SL.sources_for(SHOT_LIB, title_key(info, plan)) if x["id"] == main_id]
    if lib_main:   # this source was used before: its saved good shots count too
        print(f"SHOT LIBRARY: {msel.apply_gemini(chunks, SL.as_gemini_shots(lib_main[0]['shots']), 'main')} "
              "main chunks boosted from earlier picks", flush=True)
    min_len = min(outro_s)
    for ex in extras_used:   # clips fetched for conversations: their other moments of the lead feed the montage
        sid = ex["id"]
        sp = srcs[sid]
        xc = msel.inventory(sp["path"], sid, min(3.0, sp["dur"] * 0.05), sp["ue"], crop=sp["crop"], blocked=blocked_for(sid))
        msel.apply_gemini(xc, extra_shots.get(sid) or [], sid)
        xc = [c for c in xc if c.energy >= 4 or c.motion >= 14]
        ex["chunks"] = len(xc)
        chunks += xc
    conv_hists = conversation_hists(order, srcs)

    def lead_pool_of(chs):
        """Only the named lead, in the video's one mood, and not the conversations' own sitting again."""
        fresh = [c for c in chs if c.extra.get("lead") is True and "conversation_look" not in c.extra]
        for c in fresh:
            c.extra["conversation_look"] = False
        msel.mark_conversation_looks(fresh, conv_hists,
                                     lambda c: msel.color_hist(sources[c.src][0], (c.s + c.e) / 2, sources[c.src][1]))
        return msel.lead_chunks(chs)
    pool = msel.unique_pool(lead_pool_of(chunks), min_len)
    strong = [c for c in pool if msel.is_strong(c)]
    want_extra, why_extra = msel.needs_extra(pool, need, plan.get("montage_sufficient"))
    print(f"MONTAGE: {len(chunks)} chunks, {len(pool)} unique moving looks, {len(strong)} strong, need {need}; "
          f"director says sufficient={plan.get('montage_sufficient')} -> extra sources: {want_extra} ({why_extra})",
          flush=True)
    if want_extra and len(extras_used) < MAX_EXTRA:
        mctx = {"title": plan.get("title") or info.get("title", ""), "main_character": lead,
                "characters": plan.get("characters") or [], "mood": smood, "edit_mood": smood,
                "hook": plan.get("hook_title", "")}
        for k, (xpath, xcrop, xinfo, xshots) in enumerate(fetch_extra_sources(info, plan, mctx, used_urls)):
            sid = f"m{k + 1}"
            xd = probe_duration(xpath)
            xc = msel.inventory(xpath, sid, min(3.0, xd * 0.05), usable_end(xd), crop=xcrop)
            msel.apply_gemini(xc, story.weight_lead_shots(xshots), sid)
            xc = [c for c in xc if c.energy >= 4 or c.motion >= 14]
            chunks += xc
            sources[sid] = (xpath, xcrop)
            src_ids[sid] = (link_queue._vid(xinfo.get("url", "")), xinfo)
            extras_used.append({"id": sid, "title": xinfo.get("title", ""), "channel": xinfo.get("channel", ""),
                                "url": xinfo.get("url", ""), "chunks": len(xc)})
            pool = msel.unique_pool(lead_pool_of(chunks), min_len)
            more, why_extra = msel.needs_extra(pool, need)
            print(f"MONTAGE +{sid}: {len(xc)} relevant chunks -> {len(pool)} unique ({why_extra})", flush=True)
            if not more:
                break
    # ending montage = ONLY shots Gemini confirmed show the named lead (never other characters, never the
    # conversation's own sitting again, never a shot outside the video's one mood). Fewer lead shots than beat
    # cuts -> fewer, longer cuts (still on the beat, same ~6s), never a filler shot of someone else.
    mchunks = lead_pool_of(chunks)
    n_lead = len(msel.unique_pool(mchunks, min_len, min_motion=0.0))
    print(f"MONTAGE lead check: {len(mchunks)} chunks of '{lead or 'the lead'}' "
          f"({sum(1 for c in chunks if c.extra.get('lead') is False)} not the lead, "
          f"{sum(1 for c in chunks if c.extra.get('conversation_look'))} same sitting as a conversation, "
          f"{sum(1 for c in chunks if c.extra.get('off_mood'))} off-mood) -> {n_lead} distinct", flush=True)
    if n_lead < need:
        if n_lead < MIN_MONTAGE_CUTS:
            raise CandidateRejected(f"only {n_lead} distinct montage shots of '{lead or 'the lead'}' "
                                    f"(need {MIN_MONTAGE_CUTS}) even with {len(extras_used)} extra source(s)")
        merged = msel.merge_cuts(outro_lens, n_lead)
        print(f"MONTAGE {need} beat cuts -> {len(merged)} longer cuts (only {n_lead} lead shots)", flush=True)
        outro_lens = merged
        kinds = kinds[:len(outro_lens)]
        outro_s = [f / FPS for f in outro_lens]
        need = len(outro_lens)
    try:
        try:
            picks = msel.select(mchunks, [], outro_s)
        except msel.NotEnough as e:   # motion floor leaves too few shots: relax it rather than drop the clip
            print(f"MONTAGE motion floor relaxed ({e})", flush=True)
            picks = msel.select(mchunks, [], outro_s, min_motion=0.0)
    except msel.NotEnough as e:
        raise CandidateRejected(f"not enough distinct montage shots of the lead ({e}) "
                                f"even with {len(extras_used)} extra source(s)")
    bad = msel.audit(picks)
    if bad:
        raise CandidateRejected("montage audit: " + "; ".join(bad[:3]))
    print("MONTAGE picks:", json.dumps([{k: p[k] for k in ("src", "start", "dur", "role", "energy", "loud", "kind", "hit")}
                                        for p in picks]), flush=True)
    lib_title = title_key(info, plan)
    for sid, (vid, sinfo) in src_ids.items():
        n_saved = SL.add(SHOT_LIB, lib_title, vid, sinfo, [c for c in chunks if c.src == sid])
        if n_saved:
            print(f"SHOT LIBRARY '{SL.key(lib_title)}' {vid}: {n_saved} shots saved", flush=True)
    SL.save(SHOT_LIB)
    lens_f = outro_lens
    paths = []
    for i, (pk, want) in enumerate(zip(picks, lens_f)):
        ap = Path(f"clips/action_{i}.mp4")
        xpath, xcrop = sources[pk["src"]]
        prep_cut(xpath, ap, pk["start"], want / FPS + 0.15, audio=False, rgb=bool(pk.get("hit")), crop=xcrop)
        if not ap.exists() or int(math.floor(probe_duration(ap) * FPS)) < want:
            raise CandidateRejected(f"montage cut {i} too short at {pk['src']}@{pk['start']:.1f}s")
        paths.append(ap)
    if len(paths) != need or need < MIN_MONTAGE_CUTS:
        raise CandidateRejected(f"only {len(paths)}/{need} montage cuts")

    total = dialogue_frames + sum(outro_lens)
    if not (TOTAL_MIN * FPS <= total <= 60 * FPS):
        raise CandidateRejected(f"length {total / FPS:.1f}s outside {TOTAL_MIN:.0f}-60s")

    # ---- picture rect inside the 4:5 frame (for watermark + caption band) ----
    cw, ch = (w, h)
    if LETTERBOX["crop"]:
        cw, ch = (int(v) for v in LETTERBOX["crop"].split(":")[:2])
    sc = min(style.W / cw, style.H / ch)
    pw, ph = cw * sc, ch * sc
    pic = {"x": round((style.W - pw) / 2), "y": round((style.H - ph) / 2), "w": round(pw), "h": round(ph)}
    banner_h = int(style.H * 0.10)
    band = (max(pic["y"], banner_h + 8) + 6, pic["y"] + pic["h"] - 6)

    # ---- captions per conversation: speaker-side styles, word-level timing; none after the drop ----
    cap_style = captions_mod.pick_style(mood, info.get("url", "") + query)
    song_meta = next((x for x in catalog if x.get("file") == song_name), None)
    all_cap_words, all_dropped, lyric_check, n_events = [], [], [], 0
    for i, r in enumerate(order):
        is_last = i == len(order) - 1
        clen = conv_frames[i] / FPS
        cw_, dropped = DG.filter_words(r["words"], clen, r["ds"], srcs[r["src"]]["sung"], song_meta)
        all_dropped += dropped
        cap_pidx = next((k for k, x in enumerate(cw_) if x is r["words"][r["pidx"]]), len(cw_) - 1) if is_last else -1
        groups = style.group_captions(cw_, cap_pidx, clen, max_words=min(4, cap_style["words"] + 1))
        groups = [{"start": g["start"], "end": g["end"], "words": g["raw"]} for g in groups]
        ev, cinfo = captions_mod.build_events(groups, cap_pidx if is_last else None, cap_style, r["clip"],
                                              style.W, style.H, band, FPS)
        r["captions"] = DG.captions_in_window(ev, clen)
        n_events += len(r["captions"])
        all_cap_words += cw_
        lyric_check += DG.lyric_reasons(cw_, r["ds"], r["quote"], srcs[r["src"]]["sung"], check_quote=False)
        print(f"CAPTIONS conversation {i + 1}:", len(r["captions"]), "events", cinfo, flush=True)
    if all_dropped:
        print("CAPTION GUARD dropped:", all_dropped, flush=True)
    if len(all_cap_words) < 3:
        raise CandidateRejected(f"only {len(all_cap_words)} caption words left after the lyrics guard")
    hook = (plan.get("hook_title") or plan.get("hook") or "").strip().strip('"')
    if not style.good_hook(hook):
        hook = " ".join((plan.get("scene") or info.get("title") or "The Moment").split()[:3])
    # no opening question / hook caption any more (BiBi, Nov 24): stripped from the plan, never rendered
    style.strip_intro_question(plan)
    plan.update({"hook_title": hook})
    if not plan.get("post_caption"):
        plan["post_caption"] = f"Clip: {info.get('title','')} | Credit: {info.get('channel','')} | Edited under Fair Use."

    assets_dir = Path("remotion/public/assets")
    assets_dir.mkdir(parents=True, exist_ok=True)
    for f in assets_dir.glob("*"):
        f.unlink(missing_ok=True)
    scenes = []
    for i, r in enumerate(order):
        shutil.copy(r["clip"], assets_dir / f"conv_{i}.mp4")
        ins = []
        for j, x in enumerate(r["inserts"]):
            shutil.copy(x["path"], assets_dir / f"ins_{i}_{j}.mp4")
            ins.append({"src": f"assets/ins_{i}_{j}.mp4", "at": x["at_f"], "frames": x["frames"], "kind": x["kind"]})
        scenes.append({"src": f"assets/conv_{i}.mp4", "from": conv_from[i], "frames": conv_frames[i],
                       "captions": r["captions"], "inserts": ins})
    rel = []
    for i, ap in enumerate(paths):
        shutil.copy(ap, assets_dir / f"action_{i}.mp4")
        rel.append(f"assets/action_{i}.mp4")
    # one song through the whole video: starts at song_start so its drop beat lands on the last punch word;
    # ducked to BED_GAIN (~-11 dB) under the conversations in Remotion, full level in the montage
    run(["ffmpeg", "-y", "-ss", f"{tl['song_start']:.3f}", "-t", f"{total / FPS + 0.5:.3f}", "-i", str(song),
         "-map", "0:a:0", "-vn", "-af", "loudnorm=I=-11:TP=-1.0:LRA=9,afade=t=in:d=0.05", "-ar", "48000", "-ac", "2",
         "-c:a", "aac", "-b:a", "256k", str(assets_dir / "music.m4a")])
    make_sfx(assets_dir)
    wm_size = captions_mod.watermark_size("RIYIO", style.W, style.WM_FRAC)
    # SFX (BiBi Dec 4 14:08: "bich m alg alg sound", "koi chutiya sound n aani chaye"): ONE hit on the drop (the
    # last punch word) and ONE whoosh into the first scene change, after conversation 1's last word. Nothing else:
    # no hit / whoosh on montage cuts, never inside a spoken line.
    hit_frames, whoosh_frames = sfx_frames(drop_frame, flash_frames, conv_from, order)
    clash = sfx_inside_speech(whoosh_frames, WHOOSH_FRAMES, conv_from, order)
    if clash:
        print("SFX whoosh dropped (would sound over a spoken word):", clash, flush=True)
        whoosh_frames = [f for f in whoosh_frames if f not in {c[0] for c in clash}]
        clash = sfx_inside_speech(whoosh_frames, WHOOSH_FRAMES, conv_from, order)

    props = {
        "hook": hook,
        "introClips": [],
        "introFrames": [],
        "scenes": scenes,
        "sceneFlashFrames": flash_frames,
        "dialogueSrc": "",
        "dialogueFrom": 0,
        "dialogueFrames": dialogue_frames,
        "dropFrame": drop_frame,
        "actionClips": rel,
        "actionFrames": outro_lens,
        "actionKinds": kinds,
        "musicSrc": "assets/music.m4a",
        "captions": [],
        "captionFont": cap_style["font"],
        "captionLook": cap_style["look"],
        "bedSrc": "",
        "bedVolume": BED_GAIN,
        "dropSrc": "",
        "hitSrc": "assets/hit.wav",
        "whooshSrc": "assets/whoosh.wav",
        "hitFrames": hit_frames,
        "whooshFrames": whoosh_frames,
        "wmOpacity": style.WM_OPACITY,
        "picture": pic,
        "wmSize": wm_size,
        "durationInFrames": total,
        "post_caption": plan.get("post_caption", ""),
    }
    Path("remotion-props.json").write_text(json.dumps(props, indent=2))
    words = [x for r in order for x in r["words"]]
    caption_last_end = max([conv_from[i] / FPS + ev["end"] for i, r in enumerate(order) for ev in r["captions"]] or [0])
    meta = {**plan, "genre": genre_of(query), "query": query, "source": info, "source_res": f"{w}x{h}",
            "letterbox_crop": LETTERBOX["crop"], "picture": pic, "window_start": round(order[0]["ds"], 2),
            "main_character": lead, "legacy_director_answer": legacy,
            "first_word_s": round(order[0]["words"][0]["s"], 2), "punch": last["words"][last["pidx"]]["word"],
            "punch_s": round(conv_from[-1] / FPS + punch_s, 3), "drop_s": round(drop_frame / FPS, 3),
            **story.structure_facts(conv_meta, tl),
            "conversation_detail": conv_meta,
            "intro_s": 0.0, "intro_cuts": 0, "dialogue_start_s": 0.0,
            "montage_start_s": round(dialogue_frames / FPS, 3), "caption_last_end_s": round(caption_last_end, 3),
            "montage_sources": 1 + len(extras_used), "extra_sources": extras_used,
            "montage_picks": [{k: p[k] for k in ("src", "start", "dur", "role", "energy", "loud", "motion", "kind", "hit",
                                                 "reason")} for p in picks],
            "montage_repeats": len(msel.audit(picks)),
            "scene_mood": smood, "song_mood": cat_mood.get(song_name), "song_bpm": (tags.get(song_name) or {}).get("bpm"),
            "hit_cuts": len(hit_frames), "intro_caption": "none", "fps_out": 60,
            "song": song_name, "song_pick": song_pick, "song_start_s": tl["song_start"], "song_drop_beat_s": tl["song_drop_beat"],
            "beat_s": tl["ibi"], "words": len(words), "language": "en",
            "dialogue_s": round(dialogue_frames / FPS, 2), "montage_s": round(sum(outro_lens) / FPS, 2),
            "montage_cuts": len(outro_lens), "total_s": round(total / FPS, 2), "captions": n_events,
            "caption_text": DG.words_text(all_cap_words), "caption_dropped": all_dropped,
            "dialogue_quote": " / ".join(r["quote"] for r in order), "song_vocal_spans": srcs["main"]["sung"],
            "lyric_check": lyric_check,
            "caption_style": f"{cap_style['id']} {cap_style['name']}", "caption_style_id": cap_style["id"],
            "conversation_speech": [{"words": len(r["words"]), "max_gap_s": round(DG.max_inner_gap(r["words"]), 2)}
                                    for r in order],
            "whoosh_s": [round(f / FPS, 3) for f in whoosh_frames], "sfx_in_speech": clash,
            "caption_face_overlap": sum(int(ev.get("overlap") or 0) for r in order for ev in r["captions"]),
            "song_meme": SQ.meme_title(song_meta), "song_ringtone": bool((tags.get(song_name) or {}).get("ringtone"))}
    Path("plan.json").write_text(json.dumps(meta, indent=2, default=str))
    print("PLAN", json.dumps({k: meta.get(k) for k in ("genre", "scene", "punch", "punch_s", "drop_s", "intro_s",
                                                  "dialogue_start_s", "montage_start_s", "first_word_s", "song",
                                                  "dialogue_s", "montage_s",
                                                  "montage_cuts", "total_s", "words", "captions", "caption_style",
                                                  "hook_title", "scene_mood", "song_bpm", "hit_cuts", "main_character",
                                                  "conversations", "conversation_starts_s",
                                                  "scene_change_flash_s", "scene_change_hard_cut_s", "outro_s")},
                             default=str), flush=True)

    print("[5] Remotion render (draft)", flush=True)
    draft = Path("out_remotion.mp4")
    draft.unlink(missing_ok=True)
    flags = "--props=../remotion-props.json --jpeg-quality=95 --crf=16 --x264-preset=medium --audio-bitrate=192k"
    run(["bash", "-c", f"cd remotion && ./node_modules/.bin/remotion render src/index.ts JuraijEdit ../out_remotion.mp4 {flags} || npx --no-install remotion render src/index.ts JuraijEdit ../out_remotion.mp4 {flags}"])
    if not draft.exists() or draft.stat().st_size < 1000:
        raise RuntimeError("Remotion produced no output")
    print("REMOTION OK", draft.stat().st_size, "dur", probe_duration(draft), "expected", round(total / FPS, 2), flush=True)
    # exposure guard (BiBi Nov 24 "jyada hi dark"): montage picture vs the same source frames + 2 dialogue points
    starts = [sum(outro_lens[:i]) for i in range(len(outro_lens))]
    samples = []
    for i in range(1, len(picks), max(1, len(picks) // 8)):
        pk = picks[i]
        vf = starts[i] + dialogue_frames
        samples.append({"video_t": vf / FPS + pk["dur"] / 2, "src": sources[pk["src"]][0], "src_t": pk["start"] + pk["dur"] / 2,
                        "crop": sources[pk["src"]][1] or ""})
    for i, r in enumerate(order):
        clen = conv_frames[i] / FPS
        for k in (0.35, 0.7):
            t = clen * k
            if any(x["at"] - 0.1 <= t <= x["at"] + x["dur"] + 0.1 for x in r["inserts"]):
                continue
            sp = srcs[r["src"]]
            samples.append({"video_t": conv_from[i] / FPS + t, "src": sp["path"], "src_t": r["ds"] + t,
                            "crop": sp["crop"] or ""})
    try:
        drop_l, pairs = exposure_check(draft, samples, pic)
    except Exception as e:
        drop_l, pairs = 0.0, []
        print("EXPOSURE check error", repr(e)[:150], flush=True)
    print(f"EXPOSURE final vs source luma: {drop_l * 100:+.1f}% darker (limit {style.LUMA_MAX_DROP * 100:.0f}%)", pairs,
          flush=True)
    meta.update({"luma_drop": drop_l, "luma_pairs": pairs})
    Path("plan.json").write_text(json.dumps(meta, indent=2, default=str))
    return {"draft": draft, "props": props, "plan": meta, "info": info}


GENRE_FALLBACK = ["movies", "web_series", "cartoons", "anime", "games", "sports"]
MAX_DOWNLOADS = 12        # sources downloaded + screened per run before giving up
PER_QUERY = 3             # results tried per search query
MAX_QUERIES = 14          # search calls per run (RapidAPI quota)
REJECTS: list[dict] = []


def genre_order():
    forced = os.environ.get("GENRE", "").strip().lower()
    start = forced if forced in GENRES else \
        list(GENRES)[int(os.environ.get("GITHUB_RUN_NUMBER") or random.randint(0, 99)) % len(GENRES)]
    return [start] + [g for g in GENRE_FALLBACK if g != start]


def search_terms(q):
    """Steer search toward clean uploads (no burned-in subs / logos)."""
    g = genre_of(q)
    if g == "sports":
        return q + " official"
    if g == "games" or "no subtitles" in q:
        return q
    if g == "anime":
        return q + " no subtitles"
    return q + (" 4K clean no subtitles" if "scene" in q else " scene 4K clean no subtitles")


def query_plan(tried):
    """Queries alternating across genres (never more than one query in a row per genre)."""
    env_q = os.environ.get("QUERY")
    out = [env_q] if env_q and env_q not in tried else []
    pools = {g: [q for q in random.sample(GENRES[g], len(GENRES[g])) if q not in tried] for g in genre_order()}
    while any(pools.values()):
        for g in genre_order():
            if pools[g]:
                out.append(pools[g].pop(0))
    return out


POOL_DOC = None          # clip-pool manifest, loaded once per run (pipeline_lib/clip_pool.py)


def _pool_mark(url, state, note=""):
    """A pool clip is used once: mark it used (video made) or rejected (failed QC) and save the manifest."""
    if OD.no_push():
        return
    if POOL_DOC and POOL.set_state(POOL_DOC, url, state, note):
        try:
            POOL.save(POOL_DOC, Path("clips/_pool"))
        except Exception as e:
            print("pool manifest save failed (next run retries):", repr(e)[:120], flush=True)


NO_DL_REASONS = ("no download", "source too low-res")   # never counted against MAX_DOWNLOADS (BiBi Dec 4)
MAX_DL_FAILS = 24          # but a dead downloader still ends the run instead of looping forever


def _no_download(before: int) -> bool:
    """True if the last _attempt never got a usable >=1080p file (download failed / too low-res)."""
    return len(REJECTS) > before and str(REJECTS[-1].get("reason", "")).startswith(NO_DL_REASONS)


def _attempt(url, hint, query, used_urls, demo, n, link=False, track=None):
    from pipeline_lib.sourcing import is_trailer_title
    if is_trailer_title((hint or {}).get("title", "")):
        used_urls.add(url)
        REJECTS.append({"n": n, "query": query, "title": (hint or {}).get("title", ""),
                        "reason": "trailer / teaser / promo title (never a source, skipped before download)"})
        print("SKIP trailer/teaser/promo title:", (hint or {}).get("title", "")[:90], flush=True)
        return None
    if not _claim(url):
        used_urls.add(url)
        REJECTS.append({"n": n, "query": query, "title": (hint or {}).get("title", "") or url,
                        "reason": "clip already used in a video / held by another run"})
        return None
    try:
        src, info, dur, w, h = fetch_and_screen(url, hint, used_urls)
        ctx = build_draft(src, info, dur, w, h, query, demo, n, used_urls)
        ctx["source_url"] = url
        _pool_mark(url, "used")
        Path("rejects.json").write_text(json.dumps(REJECTS, indent=2))
        if link or track:
            link_queue.mark(url, track or "used", info.get("title", ""))
        return ctx
    except CandidateRejected as e:
        ch = (hint or {}).get("channel") or ""
        if isinstance(e, SourceRejected) and not track:  # trusted channels: learned after 2 rejects (below)
            channel_blocklist.learn(ch, str(e), (hint or {}).get("title", ""))
        REJECTS.append({"n": n, "query": query, "title": (hint or {}).get("title", "") or url, "channel": ch,
                        "reason": str(e)[:200]})
        print("CANDIDATE REJECTED:", e, flush=True)
        RES.release([url])
        _pool_mark(url, "rejected", str(e))
        if link or track:
            link_queue.mark(url, "rejected", str(e))
    except GeminiBillingError as e:   # every Gemini key refused: stop clearly, no point trying more clips
        RES.release([url])
        print("STOP:", e, flush=True)
        raise
    except Exception as e:  # one bad source/tool step must not kill the whole run
        REJECTS.append({"n": n, "query": query, "title": (hint or {}).get("title", "") or url, "reason": "error: " + repr(e)[:180]})
        traceback.print_exc()
        print("CANDIDATE FAILED (trying next):", repr(e)[:300], flush=True)
        RES.release([url])
        _pool_mark(url, "rejected", "error: " + repr(e)[:120])
        if link or track:
            link_queue.mark(url, "rejected", "error: " + repr(e)[:150])
    return None


def _load_pool():
    global POOL_DOC
    try:
        POOL_DOC = POOL.load(Path("clips/_pool"))
    except Exception as e:
        POOL_DOC = None
        print("clip pool unavailable:", repr(e)[:120], flush=True)
    return POOL_DOC


def _x_pool_entry(url):
    pid = XQ.pool_id(url)
    for c in POOL.entries(POOL_DOC or {}):        # whole files + multi-part videos (parts are never entries)
        if (pid and c.get("id") == pid) or XQ.safe_x_url(c.get("url")) == url:
            return c
    return None


def _fallback(why):
    print(f"FALLBACK: {why}", flush=True)


# Wait for the box to download an X clip during THIS run (source_url / source_name only, never the normal run):
# box cron every 3 min (box/x_fetch.sh) + ~6 min typical download (YouTube 1080p RapidAPI download in run
# 46906987794 took ~1-5 min; no X timing log yet) + 8 min extra margin (BiBi: 5-10 min more) = 17 min.
X_WAIT_S = 17 * 60
X_POLL_S = 60
X_SEARCH_MAX = 4
YT_MATCH_MAX = 8          # YouTube results downloaded + screened for one title / name
POOL_NAME_MAX = 4         # clean clip-pool clips of the named title tried before any YouTube search
POOL_X_MAX = 3            # box (newgrokbot) X clips tried by the normal run after the YouTube pool clips
# Otherwise-good official YT videos over RapidAPI's 12 min (at most 30 min, the box downloader max)
# are not RapidAPI-downloaded. The normal run searches X for the same title/scene and queues a few
# matches for box/x_fetch.py (cron every 3 min, unchanged). It never waits for those downloads.
LONG_YT_X_TITLES_MAX = 3
X_BRIDGE_PER_TITLE = 2
_long_yt_x_queued = 0
# The same long official YouTube videos (over 12, at most 40 min) are ALSO requested as YouTube URLs in the same inbox
# (inbox/x_requests.json, x_queue.add): the box downloader (yt-dlp, same checks as X, via box-yt) puts them into the
# clip pool, as one file or as 3-4 parts of ONE video (inbox/README.md), and a later run uses them as MAIN through the
# box clips (x_entries). Never RapidAPI, never waited for. The box script rejects a whole file over 30 min, so
# 30-40 min videos only arrive as parts.
LONG_YT_REQUESTS_MAX = 3
_long_yt_requested = 0


def _queue_long_official_on_yt(items, skip_ids=(), genre=""):
    """Request otherwise-good official 12-40 min YouTube videos for the box downloader (a few per run, new ones
    only). Returns the URLs newly requested. Does not wait and does not RapidAPI-download."""
    global _long_yt_requested
    if OD.no_push():
        print("YT request: skipped (RIYIO_NO_PUSH branch demo)", flush=True)
        return []
    room = LONG_YT_REQUESTS_MAX - _long_yt_requested
    if room <= 0 or not items:
        return []
    skip = set(skip_ids) | {XQ.pool_id(r["url"]) for r in XQ.pending()}
    genre = genre or os.environ.get("GENRE", "").strip().lower() or "trusted"
    added = []
    for it in SRC.pick_yt_queue([x for x in items if XQ.pool_id(x.get("url") or "") not in skip], limit=room):
        u = XQ.safe_yt_url(it.get("url"))
        if u and XQ.add(u, genre, it.get("title") or "", via="riyio-v2-long-yt"):
            added.append(u)
            _long_yt_requested += 1
            print(f"LONG YT ({int((it.get('duration') or 0) // 60)} min, over RapidAPI {SRC.MAX_SOURCE_MIN} min): "
                  f"requested for the box downloader: {(it.get('title') or '')[:80]!r}", flush=True)
    if added:
        pushed = OD.push_queue()
        print(f"YT: requested {len(added)} long video(s) for the box downloader" + (" (pushed)" if pushed else ""),
              flush=True)
    return added


def _queue_long_official_on_x(items, via="riyio-v2-long-yt"):
    """Search X for the same title/scene of otherwise-good official 12-30 min YouTube videos
    and queue matches for the box downloader. Does not wait and does not RapidAPI-download."""
    global _long_yt_x_queued
    room = LONG_YT_X_TITLES_MAX - _long_yt_x_queued
    if room <= 0 or not items:
        return
    for it in SRC.pick_x_bridge(items, limit=room):
        title = (it.get("title") or "").strip()
        if not title:
            continue
        mins = int((it.get("duration") or 0) // 60)
        print(f"LONG YT ({mins} min, over RapidAPI {SRC.MAX_SOURCE_MIN} min, "
              f"at most {SRC.X_BRIDGE_MAX_MIN} min): not downloading {title[:80]!r} "
              f"— searching X for the same scene", flush=True)
        try:
            xs = XS.search(title, n=X_BRIDGE_PER_TITLE)
        except Exception as e:
            print("x search for long official YT failed:", type(e).__name__, flush=True)
            xs = []
        _queue_x(xs, via)          # push only; never _use_x_when_ready
        _long_yt_x_queued += 1


def _queue_x(cands, via):
    """Queue X links for the box and push the queue right away (the box checks every 3 min)."""
    if OD.no_push():     # branch demo: the queue cannot reach the box, so never wait for X
        print("X: skipped (RIYIO_NO_PUSH branch demo)", flush=True)
        return []
    urls = []
    genre = os.environ.get("GENRE", "").strip().lower() or "trusted"
    for c in cands:
        u = XQ.safe_x_url(c.get("url"))
        if u and u not in urls:
            XQ.add(u, genre, c.get("title", ""), via=via)
            urls.append(u)
    if urls:
        pushed = OD.push_queue()
        print(f"X: queued {len(urls)} link(s) for the box downloader" + (" (pushed)" if pushed else ""), flush=True)
    return urls


def _use_x_when_ready(urls, query, used_urls, demo, wait_s=None):
    """Poll the pool until these X clips are downloaded (max X_WAIT_S); use the first that passes."""
    if not urls:
        return None
    wait_s = X_WAIT_S if wait_s is None else wait_s
    print(f"X: waiting up to {wait_s // 60} min for the box to download {len(urls)} clip(s)", flush=True)
    n = 0
    for pe in OD.wait_for_x(urls, _load_pool, max_wait=wait_s, every=X_POLL_S):
        if pe.get("url") in used_urls:
            continue
        n += 1
        print(f"=== X CLIP {n}: {pe.get('id')} {(pe.get('title') or '')[:70]}", flush=True)
        ctx = _attempt(pe["url"], {"title": pe.get("title") or "", "channel": pe.get("channel") or ""},
                       query, used_urls, demo, n)
        if ctx:
            return ctx
    return None


NAME_STOP = {"the", "a", "an", "of", "and", "movie", "film", "scene", "scenes", "show", "series", "full", "hd",
             "4k", "official", "clip", "video", "best", "in", "on", "to", "is", "with", "from", "for"}
NAME_QUERIES = ("{} scene", "{} movie clip HD", "{} best scene", "{} clip")
NAME_MAX_TRIES = YT_MATCH_MAX


def _words(s):
    return [w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(w) >= 2 and w not in NAME_STOP]


def name_matches(name, title):
    """Every real word of the name appears in the video title (spaces / punctuation ignored)."""
    squash = re.sub(r"[^a-z0-9]", "", (title or "").lower())
    words = _words(name) or [re.sub(r"[^a-z0-9]", "", (name or "").lower())]
    return bool(squash) and all(w and w in squash for w in words)


def title_matches(query, title, need=0.6):
    """Most real words of a longer title (a link's title / an X post text) appear in the other title."""
    words = _words(query)[:8]
    squash = re.sub(r"[^a-z0-9]", "", (title or "").lower())
    if not words or not squash:
        return False
    return sum(w in squash for w in words) >= max(1, math.ceil(need * len(words)))


def short_title(t):
    """'Iron Man (2008) - I Am Iron Man Scene | Movieclips' -> 'Iron Man (2008) - I Am Iron Man Scene'."""
    t = re.sub(r"https?://\S+|#\w+|@\w+", " ", t or "")
    t = re.split(r"\s[|•]\s|\n", t)[0]
    return re.sub(r"\s+", " ", t).strip()[:70]


def _yt_search(query, match, tried, used_urls, demo, label):
    """YouTube search (RapidAPI) for this title; only results whose title matches; max YT_MATCH_MAX tries."""
    taken = RES.taken_ids()
    tries = 0
    for tmpl in NAME_QUERIES:
        q = tmpl.format(query)
        tried.add(q)
        print(f"=== YT SEARCH [{label}]: {q}", flush=True)
        for it in search_candidates(search_terms(q), exclude=used_urls):
            if tries >= YT_MATCH_MAX:
                break
            url = it.get("url") or ""
            if not url or XQ.is_x(url) or url in used_urls or CR.base_id(url) in taken:
                continue
            if not match(it.get("title")):
                print("  skip (title does not match):", (it.get("title") or "")[:70], flush=True)
                continue
            tries += 1
            ctx = _attempt(url, it, f"{label}:{query}", used_urls, demo, tries)
            if ctx:
                return ctx
        if tries >= YT_MATCH_MAX:
            break
    return None


def yt_title(url):
    """Public YouTube oEmbed title (no key); '' when unavailable."""
    try:
        import requests
        r = requests.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"}, timeout=15)
        return str(r.json().get("title") or "")[:160] if r.ok else ""
    except Exception:
        return ""


def build_from_youtube_link(url, tried, used_urls, demo):
    """YouTube link: that exact clip first; else the same scene on X (keyless search, box download, wait)."""
    if url not in used_urls:
        ctx = _attempt(url, {}, f"url:{url}", used_urls, demo, 1)
        if ctx:
            return ctx
        _fallback(f"YouTube link could not be used ({REJECTS[-1]['reason'] if REJECTS else 'unknown'}) -> trying X")
    title = short_title(yt_title(url))
    if not title:
        _fallback("no title for this YouTube link, so no X search")
        return None
    xs = XS.search(title, X_SEARCH_MAX, match=lambda t: title_matches(title, t))
    if not xs:
        _fallback(f"no X video found for '{title}'")
        return None
    return _use_x_when_ready(_queue_x(xs, "riyio-v2-link-x"), f"url:{url}", used_urls, demo)


def _x_title(x_url, pe):
    if pe and pe.get("title"):
        return pe["title"]
    for r in XQ.pending():
        if r.get("url") == x_url and r.get("title"):
            return r["title"]
    info = XS.tweet_info(x_url)
    return (info or {}).get("title", "")


def build_from_x_link(x_url, tried, used_urls, demo):
    """X link: this exact clip (box-downloaded; queued + pushed + waited for when missing); else the same scene on
    YouTube (title from the pool / queue / the post text)."""
    _load_pool()
    pe = _x_pool_entry(x_url)
    state = (pe or {}).get("state")
    if x_url in used_urls:
        pass
    elif pe and state == "ready" and pe.get("file"):
        print("X LINK found in clip pool:", pe.get("id"), flush=True)
        ctx = _attempt(x_url, {"title": pe.get("title") or "", "channel": pe.get("channel") or ""},
                       f"url:{x_url}", used_urls, demo, 1)
        if ctx:
            return ctx
        _fallback(f"X clip could not be used ({REJECTS[-1]['reason'] if REJECTS else 'unknown'}) -> trying YouTube")
    elif state in ("rejected", "used"):
        _fallback(f"X clip is {state} ({(pe or {}).get('note') or 'no reason'}) -> trying YouTube")
    else:
        ctx = _use_x_when_ready(_queue_x([{"url": x_url}], "riyio-v2-source-url"), f"url:{x_url}", used_urls, demo)
        if ctx:
            return ctx
        _fallback("X clip was not downloaded / did not pass in time -> trying YouTube")
        _load_pool()
        pe = _x_pool_entry(x_url)
    title = short_title(_x_title(x_url, pe))
    if not title:
        _fallback("no title for this X link, so no YouTube search")
        return None
    return _yt_search(title, lambda t: title_matches(title, t), tried, used_urls, demo, "x-link-yt")


def build_from_name(name, tried, used_urls, demo):
    """Name: X links are searched (keyless) and queued first so the box downloads while YouTube is tried;
    a matching YouTube scene is used at once; else wait for the X clips. Returns None when nothing passes."""
    # 1) clean clips of this title already in the clip pool (YouTube pre-fetch / X clips the box downloaded):
    #    no RapidAPI 360p / subtitle / logo lottery
    n = 0
    for e in pool_matches(lambda t: name_matches(name, t), POOL_NAME_MAX):
        if e["url"] in used_urls:
            continue
        n += 1
        print(f"=== POOL MATCH {n} [name]: {(e.get('title') or '')[:80]} | {e.get('channel', '')}", flush=True)
        ctx = _attempt(e["url"], e, f"name:{name}", used_urls, demo, n)
        if ctx:
            return ctx
    # 2) X links searched + queued for the box (newgrokbot) so it downloads while YouTube is tried
    xs = XS.search(name, X_SEARCH_MAX, match=lambda t: name_matches(name, t))
    x_urls = _queue_x(xs, "riyio-v2-name")
    ctx = _yt_search(name, lambda t: name_matches(name, t), tried, used_urls, demo, "name")
    if ctx:
        return ctx
    _fallback(f"no matching YouTube scene for '{name}'" + (" -> waiting for X" if x_urls else ", no X video found"))
    return _use_x_when_ready(x_urls, f"name:{name}", used_urls, demo)


def build_from_find(topic, used_urls, demo):
    """`find` input: Gemini searches YouTube + X for this topic NOW (only when the user asks).
    1. X links AND YouTube links go to the box at once (NEW, Dec 4 2026): box/x_fetch.sh (cron every 3 min)
       downloads them with yt-dlp and runs the same checks for both (>=1080p, length, no captions / subtitles /
       logos / watermarks / facecams).
    2. YouTube links are tried here with the RapidAPI download exactly as before (unchanged) while the box works.
    3. Then the box clips (X + YouTube) are used as soon as they are ready.
    Never raises: no clip -> None and the caller continues with the normal run."""
    genre = os.environ.get("GENRE", "").strip().lower() or "trusted"
    try:
        yt, xs = OD.search(topic)
    except Exception as e:
        _fallback(f"find '{topic}': Gemini search failed ({repr(e)[:150]})")
        return None
    taken = RES.taken_ids()
    yt = [c for c in yt if c["url"] not in used_urls and CR.base_id(c["url"]) not in taken
          and not channel_blocklist.is_blocked(c["channel"])]
    box_urls, meta = [], {}
    if not OD.no_push():
        for c in xs + yt:
            XQ.add(c["url"], genre, c["title"], via="riyio-find")
            box_urls.append(c["url"])
            meta[c["url"]] = c
    if box_urls:
        print(f"find: sent {len(xs)} X + {len(yt)} YouTube links to the box",
              "(pushed)" if OD.push_queue() else "(push failed)", flush=True)
    n = 0
    for c in yt:                       # RapidAPI path, same as before
        n += 1
        print(f"=== FIND YT {n}: {c['title'][:80]} | {c['channel']}", flush=True)
        ctx = _attempt(c["url"], c, f"find:{topic}", used_urls, demo, n)
        if ctx:
            return ctx
    for pe in OD.wait_for_x(box_urls, _load_pool):
        n += 1
        c = meta.get(pe.get("url"), {})
        print(f"=== FIND BOX {n}: {pe.get('id')} {(pe.get('title') or '')[:70]}", flush=True)
        used_urls.discard(pe["url"])   # a YouTube link RapidAPI failed on gets its box-downloaded copy
        ctx = _attempt(pe["url"], {"title": pe.get("title") or c.get("title") or "",
                                   "channel": pe.get("channel") or c.get("channel") or ""},
                       f"find:{topic}", used_urls, demo, n)
        if ctx:
            return ctx
    Path("rejects.json").write_text(json.dumps(REJECTS, indent=2))
    _fallback(f"find '{topic}': Gemini found {len(yt)} YouTube + {len(xs)} X links, none passed the checks "
              "(rejects in rejects.json)")
    return None


def request_modes_on():
    """BiBi Dec 4 11:41: the name / link / find modes are put ASIDE (code kept, inactive). The normal automatic
    run is the main path. Turn them back on later with repo variable RIYIO_REQUEST_MODES=1."""
    return os.environ.get("RIYIO_REQUEST_MODES", "").strip().lower() in ("1", "true", "yes", "on")


def _preferred_source(tried, used_urls, demo):
    """BiBi's link and/or name first (YouTube + X each). Returns a build, or None -> the normal automatic
    YouTube run (never raises). Only tried once per run (a QC retry goes straight to the normal path).
    Paused unless request_modes_on()."""
    src_url = os.environ.get("SOURCE_URL", "").strip()
    src_name = re.sub(r"\s+", " ", os.environ.get("SOURCE_NAME", "")).strip()[:80]
    if not src_url and not src_name:
        return None
    if not request_modes_on():
        print("source_url / source_name are PAUSED (set repo variable RIYIO_REQUEST_MODES=1 to use them) "
              "-> normal automatic run", flush=True)
        return None
    if "__preferred__" in tried:
        return None
    tried.add("__preferred__")
    names = []
    if src_url and not re.match(r"^https?://", src_url, re.I):
        names.append(re.sub(r"\s+", " ", src_url).strip()[:80])    # a name typed into the link box is a name
        print(f"source_url is not a link, using it as the name: {names[0]!r}", flush=True)
        src_url = ""
    if src_name and src_name.lower() not in [n.lower() for n in names]:
        names.append(src_name)
    steps = []
    if src_url:
        if XQ.is_x(src_url):
            steps.append(("X link", lambda: build_from_x_link(XQ.safe_x_url(src_url), tried, used_urls, demo)))
        elif link_queue.YT.search(src_url):
            steps.append(("YouTube link", lambda: build_from_youtube_link(src_url, tried, used_urls, demo)))
        else:
            _fallback("source_url is not a YouTube link or an X post link (x.com/<account>/status/<number>)")
    for nm in names:
        steps.append((f"name '{nm}'", lambda nm=nm: build_from_name(nm, tried, used_urls, demo)))
    for label, step in steps:
        try:
            ctx = step()
        except Exception as e:
            traceback.print_exc()
            ctx = None
            _fallback(f"{label} step failed ({repr(e)[:150]})")
        if ctx:
            return ctx
        _fallback(f"{label}: nothing usable on YouTube or X")
    _fallback("continuing with the normal automatic YouTube run")
    return None


def build_with_candidates(tried, used_urls, demo):
    global _long_yt_x_queued, _long_yt_requested
    _long_yt_x_queued = _long_yt_requested = 0
    # 1) workflow_dispatch source_url (YouTube or X), else source_name: tried first. If it cannot be used the
    #    run continues with the normal path below instead of failing.
    ctx = _preferred_source(tried, used_urls, demo)
    if ctx:
        return ctx
    # 1c) workflow_dispatch find: Gemini searches YouTube + X right now (only when no source_url / source_name)
    if not (os.environ.get("SOURCE_URL", "").strip() or os.environ.get("SOURCE_NAME", "").strip()):
        find = re.sub(r"\s+", " ", os.environ.get("FIND", "")).strip()[:100]
        if find and not request_modes_on():
            print("find is PAUSED (set repo variable RIYIO_REQUEST_MODES=1 to use it) -> normal automatic run",
                  flush=True)
            find = ""
        if find:
            try:
                ctx = build_from_find(find, used_urls, demo)
            except Exception as e:
                traceback.print_exc()
                ctx = None
                _fallback(f"find '{find}' step failed ({repr(e)[:150]})")
            if ctx:
                return ctx
            _fallback("continuing with the normal automatic YouTube run")
    n = 0
    # 2) links/queue.txt first (each link once; used / rejected logged in links/used.txt)
    for url in link_queue.pending():
        if url in used_urls:
            continue
        n += 1
        print(f"=== LINK {n}: {url}", flush=True)
        ctx = _attempt(url, {}, f"url:{url}", used_urls, demo, n, link=True)
        if ctx:
            return ctx
    # 2b) pre-fetched clip pool (release clip-pool): no search / RapidAPI download needed
    _load_pool()
    forced_genre = os.environ.get("GENRE", "").strip().lower()
    taken = RES.taken_ids()
    # pre-fetched YouTube pool clips first; box-downloaded clips (X, and long YouTube videos) come after them below
    pool_entries = [e for e in POOL.youtube_usable(POOL_DOC or {}) if CR.base_id(e.get("url")) not in taken]
    if forced_genre:
        pool_entries = [e for e in pool_entries if e.get("genre") in (forced_genre, "trusted")]
    random.shuffle(pool_entries)
    # clean clips the box (newgrokbot) downloaded into the pool (X clips, long YouTube videos, whole or joined parts)
    # are used by the normal run too (after 6 YouTube pool clips), not only for their exact link
    x_entries = [e for e in POOL.usable(POOL_DOC or {}) if POOL.is_x_clip(e) and e.get("file")
                 and CR.base_id(e.get("url")) not in taken]
    if forced_genre:
        x_entries = [e for e in x_entries if e.get("genre") in (forced_genre, "trusted")]
    random.shuffle(x_entries)
    for e in pool_entries[:6] + x_entries[:POOL_X_MAX]:
        if e["url"] in used_urls or channel_blocklist.is_blocked(e.get("channel") or ""):
            continue
        n += 1
        print(f"=== POOL CLIP {n}: {e.get('title', '')[:80]} | {e.get('channel', '')}", flush=True)
        ctx = _attempt(e["url"], e, f"pool:{e.get('genre')}", used_urls, demo, n)
        if ctx:
            return ctx
    # 3) trusted channels (channels/channels.txt): recent/popular scene clips, still pre-screened
    skip_ids = link_queue.used_ids() | {link_queue._vid(u) for u in used_urls} | \
        {k[3:] for k in taken if k.startswith("yt:")}
    ch_rejects = {}
    long_official = []
    long_skip = {k[3:] for k in taken if k.startswith("yt:")} | POOL.known_ids(POOL_DOC or {})
    channel_cands = channel_source.candidates(skip_ids, long_out=long_official)
    _queue_long_official_on_x(long_official)
    _queue_long_official_on_yt(long_official, long_skip)
    for v in channel_cands:
        if ch_rejects.get(v["channel"], 0) >= 2 or channel_blocklist.is_blocked(v["channel"]):
            continue
        n += 1
        print(f"=== CHANNEL VIDEO {n}: {v['title'][:80]} | {v['channel']}", flush=True)
        before = len(REJECTS)
        ctx = _attempt(v["url"], v, f"channel:{v['channel']}", used_urls, demo, n, track="channel-used")
        if ctx:
            return ctx
        if len(REJECTS) > before and channel_blocklist.LEARN.search(REJECTS[-1]["reason"]):
            ch_rejects[v["channel"]] = ch_rejects.get(v["channel"], 0) + 1
            if ch_rejects[v["channel"]] >= 2:
                channel_blocklist.learn(v["channel"], REJECTS[-1]["reason"], v["title"])
    # 4) auto search across genres with ranked, pre-filtered results
    downloads = 0
    dl_fails = 0
    for qi, q in enumerate(query_plan(tried)):
        if qi >= MAX_QUERIES:
            break
        tried.add(q)
        print(f"=== QUERY [{genre_of(q)}]: {q}", flush=True)
        long_official = []
        short = [c for c in search_candidates(search_terms(q), exclude=used_urls, long_out=long_official)
                 if CR.base_id(c.get("url")) not in taken][:PER_QUERY]
        _queue_long_official_on_x(long_official)
        _queue_long_official_on_yt(long_official, long_skip, genre_of(q))
        for it in short:
            if downloads >= MAX_DOWNLOADS:
                break
            if dl_fails >= MAX_DL_FAILS:
                break
            downloads += 1
            n += 1
            before = len(REJECTS)
            ctx = _attempt(it["url"], it, q, used_urls, demo, n)
            if ctx:
                return ctx
            if _no_download(before) or (len(REJECTS) > before and
                                        str(REJECTS[-1].get("reason", "")).startswith("trailer")):
                downloads -= 1     # nothing real was screened: this does not use up a try
                dl_fails += 1
        if downloads >= MAX_DOWNLOADS or dl_fails >= MAX_DL_FAILS:
            break
    Path("rejects.json").write_text(json.dumps(REJECTS, indent=2))
    raise RuntimeError(f"no usable candidate after {downloads} downloads; rejects in rejects.json")


def story_checks(pl):
    """Local structure checks (BiBi's ref1): 1-3 conversations, video starts on dialogue, nothing spoken or
    captioned after the drop, a short ending montage, no end card."""
    bad = []
    n = int(_num(pl.get("conversations"), 0))
    if not (1 <= n <= 3):
        bad.append(f"{n} conversation(s): the story edit needs 1-3 separate ones")
    if _num(pl.get("intro_s"), 0) > 0.01:
        bad.append("action intro before the first conversation")
    if _num(pl.get("caption_last_end_s"), 0) > _num(pl.get("montage_start_s"), 0) + 0.05:
        bad.append("captions continue after the drop")
    o = _num(pl.get("outro_s"), 0)
    if not (style.OUTRO_MIN_S - 0.5 <= o <= style.OUTRO_MAX_S + 0.5):
        bad.append(f"ending montage {o:.1f}s (want ~{style.OUTRO_TARGET_S:.0f}s)")
    if str(pl.get("end_card") or "none") != "none" or str(pl.get("made_by") or "none") != "none":
        bad.append("end card / MADE BY present")
    return bad


def quality_checks(pl):
    """Local checks for the How to Train Your Dragon mistake (run 47290970787, BiBi Dec 4 14:08). Any hit fails QC:
    a conversation that is not one continuous run of real spoken lines (one-word fragments with noise between
    them), more than the one drop hit, a whoosh that is not a scene change or sounds over a spoken word, a
    meme / ringtone-like song."""
    bad = []
    for i, cs in enumerate(pl.get("conversation_speech") or []):
        if int(_num(cs.get("words"), 0)) < DG.MIN_RUN_WORDS:
            bad.append(f"conversation {i + 1} has only {cs.get('words')} spoken word(s) (not a real line)")
        if _num(cs.get("max_gap_s"), 0) > DG.MAX_SPEECH_GAP_S + 0.25:
            bad.append(f"conversation {i + 1} has {cs.get('max_gap_s')}s without speech between its words")
    if int(_num(pl.get("hit_cuts"), 0)) > 1:
        bad.append(f"{pl.get('hit_cuts')} hit SFX (only the drop may have one)")
    if len(pl.get("whoosh_s") or []) > len(pl.get("scene_change_flash_s") or []):
        bad.append("whoosh SFX outside the scene change")
    if pl.get("sfx_in_speech"):
        bad.append(f"SFX over spoken words: {pl['sfx_in_speech']}")
    if int(_num(pl.get("caption_face_overlap"), 0)) > 0:
        bad.append(f"a caption covers a face ({pl.get('caption_face_overlap')} px)")
    if pl.get("song_meme") or pl.get("song_ringtone"):
        bad.append(f"song {pl.get('song')} is a meme / ringtone-like track")
    return bad


def trim_video(src, dest, trim_start, trim_end):
    d = probe_duration(src)
    ts = max(0.0, min(trim_start, d / 3))
    te = max(0.0, min(trim_end, d / 3))
    run(["ffmpeg", "-y", "-ss", f"{ts:.2f}", "-t", f"{d - ts - te:.2f}", "-i", str(src),
         "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(dest)])
    return dest


def black_segments(video, until):
    """Local black-frame check (ignores the dark end card)."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-t", f"{until:.2f}", "-i", str(video), "-vf",
                        "blackdetect=d=0.2:pix_th=0.08", "-an", "-f", "null", "-"], capture_output=True, text=True)
    return [ln.split("blackdetect")[-1].strip() for ln in r.stderr.splitlines() if "black_start" in ln]


def silent_segments(video):
    """Local check: music must be audible the whole video (no gaps below -45 dB for 0.4s+)."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(video), "-af", "silencedetect=noise=-45dB:d=0.4",
                        "-vn", "-f", "null", "-"], capture_output=True, text=True)
    return [ln.split("]")[-1].strip() for ln in r.stderr.splitlines() if "silence_start" in ln]


def tail_freeze(video, dlen):
    """Local last-frame freeze check (BIBI: no last-frame freeze): any frozen picture >= 0.6s in the last 3s."""
    st = max(0.0, dlen - 3.0)
    r = subprocess.run(["ffmpeg", "-hide_banner", "-ss", f"{st:.2f}", "-i", str(video), "-vf",
                        "freezedetect=n=0.003:d=0.6", "-an", "-f", "null", "-"], capture_output=True, text=True)
    return [ln.split("]")[-1].strip() for ln in r.stderr.splitlines() if "freeze_start" in ln]


LOCAL_QC = os.environ.get("RIYIO_LOCAL_QC", "1") != "0"


def strict_local_verdict(verdict, local):
    """Gemini Pass 2 unavailable (quota/429): the strict local checks are the gate (BIBI Dec 9). Pass only when
    every local check ran clean; any issue = reject + fresh clip. Off with RIYIO_LOCAL_QC=0."""
    v = dict(verdict or {})
    err = v.pop("qc_error", None)
    v["qc_via"] = f"local (Gemini unavailable: {str(err)[:80]})"
    v["pass"] = not local
    v["issues"] = list(local)
    v["retry_new_clip"] = bool(local)
    v["trim_start"] = v["trim_end"] = 0
    return v


def preflight():
    """Fail early with a clear message instead of 30 minutes of rejected candidates."""
    if not rapid_available():
        raise SystemExit("ERROR: no RapidAPI key - set repo secret RAPIDAPI_KEY_1 (Settings > Secrets > Actions)")
    bank = bank_assets()
    cat = SM.load_catalog()
    if bank is None:
        print("SONGS-BANK listing failed - songs are tried one by one", flush=True)
        return
    have = SM.only_available(cat, bank)
    missing = sorted({x.get("file") for x in cat} - {x.get("file") for x in have})
    by = {}
    for x in have:
        by[x.get("mood")] = by.get(x.get("mood"), 0) + 1
    print(f"SONGS-BANK {len(have)}/{len(cat)} catalog songs present, by mood {by}", flush=True)
    if missing:
        print(f"SONGS-BANK missing {len(missing)} (run sync-songs-bank to fill): {missing}", flush=True)
    if not have:
        raise SystemExit("ERROR: songs-bank release has no catalog songs - run the sync-songs-bank workflow")
    for scene in SM.SCENE_MOODS:
        if not SM.rank_songs(scene, have, {}):
            print(f"SONGS-BANK WARNING: no song for {scene} scenes", flush=True)


def main():
    demo = os.environ.get("DEMO_ONLY", "false").lower() in ("1", "true", "yes")
    print("DEMO", demo, "GEMINI", gemini_ok(), flush=True)
    preflight()
    tried, used_urls = set(), set()
    ctx = build_with_candidates(tried, used_urls, demo)
    if (ctx.get("plan") or {}).get("song"):
        SM.mark_used(ctx["plan"]["song"])          # no-repeat song rotation (config/used_songs.json)
    if (ctx.get("plan") or {}).get("caption_style_id") and not os.environ.get("CAPTION_STYLE", "").strip():
        captions_mod.mark_style_used(ctx["plan"]["caption_style_id"])   # 15-style no-repeat cycle (P01-P15, never R00)
    draft = ctx["draft"]

    verdict = None
    for attempt in range(MAX_QC_RETRIES + 1):
        print(f"[6] Gemini Pass 2 (QC) attempt {attempt + 1}", flush=True)
        dlen = probe_duration(draft)
        blacks = black_segments(draft, dlen)
        silences = silent_segments(draft)
        pl = ctx["plan"]
        facts = {"duration_s": round(dlen, 2), "genre": pl.get("genre"), "language": pl.get("language"),
                 "whisper_words": pl.get("words"), "caption_groups": pl.get("captions"),
                 "caption_text": pl.get("caption_text"), "scene_dialogue_quote": pl.get("dialogue_quote"),
                 "caption_style": pl.get("caption_style"), "first_word_s": pl.get("first_word_s"),
                 "punch_word": pl.get("punch"), "punch_word_s": pl.get("punch_s"), "drop_s": pl.get("drop_s"),
                 "intro_montage_s": pl.get("intro_s"), "dialogue_start_s": pl.get("dialogue_start_s"),
                 "montage_start_s": pl.get("montage_start_s"), "montage_cuts": pl.get("montage_cuts"),
                 "dialogue_s": pl.get("dialogue_s"), "montage_s": pl.get("montage_s"), "end_card": "none",
                 "montage_unique_shots": len(pl.get("montage_picks") or []), "montage_sources": pl.get("montage_sources"),
                 "montage_repeats_found": pl.get("montage_repeats"),
                 "watermark": f"small faint glass RIYIO ({style.WM_OPACITY:.0%} opacity) inside the picture, bottom-center",
                 "intro_caption": "none (no opening question caption)", "scene_mood": pl.get("scene_mood"),
                 "song_mood": pl.get("song_mood"), "hit_cuts": pl.get("hit_cuts"),
                 "luma_vs_source": f"{-_num(pl.get('luma_drop'), 0) * 100:+.1f}%", "black_segments": blacks,
                 "silent_segments": silences,
                 "main_character": pl.get("main_character"), "structure": pl.get("structure"),
                 "conversations": pl.get("conversations"), "conversation_starts_s": pl.get("conversation_starts_s"),
                 "conversation_places": pl.get("conversation_places"),
                 "scene_change_flash_s": pl.get("scene_change_flash_s"),
                 "scene_change_hard_cut_s": pl.get("scene_change_hard_cut_s"),
                 "ending_montage_s": pl.get("outro_s"), "captions_end_s": pl.get("caption_last_end_s"),
                 "made_by_text": "none"}
        print("QC FACTS", json.dumps(facts), flush=True)
        qc360 = Path("draft360.mp4")
        run(["ffmpeg", "-y", "-i", str(draft), "-vf", "scale=-2:360", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-c:a", "aac", "-b:a", "64k", str(qc360)])
        verdict = qc_inspect(qc360, facts)
        local = []
        if not (TOTAL_MIN - 0.5 <= dlen <= 60.0):
            local.append(f"length {dlen:.1f}s outside {TOTAL_MIN:.0f}-60s")
        if blacks:
            local.append(f"black frames: {blacks[:3]}")
        if silences:
            local.append(f"music not audible: {silences[:3]}")
        if pl.get("montage_repeats"):
            local.append(f"montage repeats {pl.get('montage_repeats')} shot(s)")
        if _num(pl.get("luma_drop"), 0) > style.LUMA_MAX_DROP:
            local.append(f"picture {pl['luma_drop'] * 100:.0f}% darker than the source (max {style.LUMA_MAX_DROP:.0%})")
        if abs(_num(pl.get("drop_s"), 0) - _num(pl.get("punch_s"), -9)) > 0.05:
            local.append("drop not on the punch word")
        local += story_checks(pl)
        local += quality_checks(pl)
        try:
            tone, tone_sc = SQ.ringtone_like(draft, max(0.0, _num(pl.get("drop_s"), 0) - 0.5))
        except Exception as e:
            tone, tone_sc = False, None
            print("QC ringtone check error:", repr(e)[:120], flush=True)
        if tone:
            local.append(f"ending sounds like a ringtone (high repeating beep, score {tone_sc})")
        if pl.get("lyric_check"):
            local.append(f"captions look like song lyrics: {pl['lyric_check']}")
        try:
            fz = tail_freeze(draft, dlen)
        except Exception as e:
            fz = [f"freeze check could not run: {type(e).__name__}"]
        if fz:
            local.append(f"last-frame freeze: {fz[:2]}")
        if verdict.get("qc_error") and LOCAL_QC:
            print("QC: Gemini Pass 2 unavailable -> strict local QC is the gate", flush=True)
            verdict = strict_local_verdict(verdict, local)
        if verdict.get("captions_lyrics"):
            verdict["retry_new_clip"] = True
        if local:
            verdict["pass"] = False
            verdict["issues"] = list(verdict.get("issues") or []) + local
            verdict["retry_new_clip"] = True
        print("QC PASS2 JSON:", json.dumps(verdict), flush=True)
        Path("qc.json").write_text(json.dumps(verdict, indent=2))
        if verdict.get("qc_error"):
            raise RuntimeError("Gemini Pass 2 unavailable: " + verdict["qc_error"])
        if verdict.get("pass"):
            break
        if attempt == MAX_QC_RETRIES:
            raise RuntimeError(f"QC failed after {MAX_QC_RETRIES} retries: {verdict.get('issues')}")
        ts, te = _num(verdict.get("trim_start"), 0), _num(verdict.get("trim_end"), 0)
        if not verdict.get("retry_new_clip") and (ts > 0 or te > 0) and dlen - ts - te >= TOTAL_MIN:
            print(f"QC -> trim start {ts}s end {te}s", flush=True)
            draft = trim_video(draft, Path(f"draft_trim{attempt}.mp4"), ts, te)
        else:
            print("QC -> retry with a fresh clip", flush=True)
            ctx = build_with_candidates(tried, used_urls, demo)
            draft = ctx["draft"]

    if draft != Path("out_remotion.mp4"):
        shutil.copy(draft, "out_remotion.mp4")
    print("[7] 60 fps smoothing + 4K upscale 2160x2700", flush=True)
    final = Path("out.final.mp4")
    upscale_hdr(draft, final, preset="medium", fps60=True)   # 60 fps smoothing, then 4K
    print("FINAL", final.stat().st_size, "dur", probe_duration(final), flush=True)
    try:   # rendered: its sources are used for good; anything else this run held is given back
        RES.confirm(_video_sources(ctx), video=RUN_ID)
    except Exception as e:
        print("clip ledger confirm failed:", type(e).__name__, flush=True)
    RES.release()
    buffer_post("", ctx["props"]["post_caption"], demo)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        traceback.print_exc()
        RES.release()          # render failed: the clips go back (a killed job expires after 8 h)
        raise
