"""Gemini Vision brain (360p token saver). Pass 1 = director, Pass 2 = QC inspector. Zero Groq."""
from __future__ import annotations
import json, os, time
from pathlib import Path

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

KEYS = [os.environ.get("GEMINI_API_KEY_1"), os.environ.get("GEMINI_API_KEY_2"), os.environ.get("GEMINI_API_KEY_3"),
        os.environ.get("GEMINI_API_KEY")]
KEYS = [k for k in KEYS if k]
# gemini-2.5-* now return 404 for these keys (Nov 2026); working 3.x models first, older fallbacks last.
MODELS = ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3-flash-preview",
          "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]  # BiBi Dec 5: one model out of quota -> next (each has its own quota)
_OLD_MODELS_NOTE = None  # 3.8-flash-lite / 2.0-flash: 404 (Nov 2026)
QC_MODELS = MODELS

PROMPT = '''You are the director of a RIYIO cinematic short (vertical 4:5, the conversations + a ~6s montage, at most 60s). Genre: {genre}.
Watch this source clip (360p preview, timestamps in seconds) and return ONLY valid JSON with these keys:
{
  "reject": <bool>,
  "reject_reason": "<string>",
  "language": "<ISO code of the spoken dialogue, e.g. en>",
  "scene": "<show/movie, characters and the moment>",
  "main_character": "<the title's MAIN / famous lead (hero, lead actress, anime / cartoon lead, game protagonist, the star driver / player): the whole edit is about this one character>",
  "conversations": [
    {"start": <seconds>, "end": <seconds>,
     "quote": "<the exact words spoken inside start..end, verbatim>",
     "characters": ["<who talks: ALWAYS includes main_character>"], "other_character": "<who the lead talks to>",
     "lead_present": <bool, the lead is on screen and talks in it>,
     "separate_from_others": <bool, true ONLY if this is a DIFFERENT sitting in a DIFFERENT physical place than every other entry>,
     "place": "<the physical PLACE only, no time of day, e.g. cafe, street, lounge, train station bench>", "time_of_day": "<day|night|sunset|...>",
     "object": {"name": "<a visible thing they talk about, e.g. the car>", "mention_t": <second it is named>,
                "shot_t": <a second in this clip where that thing is clearly on screen>} or null,
     "list_items": [<second each item is spoken when a character lists things>],
     "reaction_shots": [<seconds inside this conversation where the LISTENER is on screen reacting, not talking>],
     "is_last": <bool, true only for the conversation with the punch line>,
     "punch_word": "<last conversation only: the impactful last word>", "punch_time": <seconds>}
  ],
  "punch_word": "<one word: the punch of the LAST conversation>",
  "punch_time": <seconds>,
  "song_vocal_spans": [[<start s>, <end s>]],
  "title": "<movie / show / game name only, e.g. Meet the Parents>",
  "characters": ["<main characters in the dialogue>"],
  "montage_shots": [{"t": <seconds>, "energy": <1-10>, "kind": "<action|reaction|wide|close|hero|reveal>",
                     "lead": <bool>, "fits_mood": <bool>, "situation": "<what the lead is doing>",
                     "reason": "<why this shot fits the lead / mood>"}],
  "montage_sufficient": <bool>,
  "related_queries": ["<YouTube search for more footage of the SAME title/characters>", "<another>"],
  "mood": "<dark_hype|epic_cinematic|emotional_romance|cold_sigma>",
  "scene_mood": "<romance|emotional|action|comedy|dark|epic|hype>",
  "hook_title": "<original 2-4 word title>",
  "post_caption": "<caption with credit: show name | channel | Edited under Fair Use>"
}
Rules:
- reject=true if the spoken dialogue is not English, if an OTT logo / channel watermark / burned-in subtitles
  are visible, or if the clip is a fan edit, compilation, reaction, review, movie trailer or music-only video.
  Genre notes: games = official game cinematics / cutscenes (allowed); sports = F1 team radio / onboard or
  football broadcast moments where English commentary or team radio counts as the dialogue (at least 5 words);
  anime = English dub only; cartoons = animated films / series in English.
- Edit structure (RIYIO story edit, from BiBi's reference): the video STARTS on a conversation (NO action intro
  montage). It is 1, 2 or 3 SEPARATE conversations of the film's MAIN / famous character (main_character: the
  superhero of a superhero film, the lead actress if the lead is a woman, ...), each in a different place / time
  and preferably with a different other person -> white flash + whoosh into conversation 2 -> hard cut into
  conversation 3 (if there is one) -> the music drops on the punch word of the LAST conversation -> ~6s fast
  beat-cut montage of the SAME lead in different situations, no dialogue, no captions, no end card.
  This is the SAME for every genre: movies and web series (the lead actor / actress), anime (English dub) and
  cartoons (the lead character), games (the protagonist in the cutscenes), sports (the star driver / player:
  their team radio, interview or commentary moments count as conversations, the other person can be the engineer,
  reporter or commentator).
- conversations: use YOUR judgement per film: the strongest, most quotable spoken exchanges of the lead (any good
  line, no fixed wording, no required question). Order them as they should play: a short strong opening exchange
  first, the tension / reveal one LAST (it ends on the punch word). 1 is fine when there is only one real
  conversation, 2 is fine; give 3 only if there are 3 good
  SEPARATE ones. NEVER split one long continuous conversation into two entries (same place + same exchange =
  ONE conversation). The SAME SITTING is ONE conversation even if the light changes (day -> sunset), the camera
  angle changes, or there is a pause / time jump inside the talk: two entries need two DIFFERENT physical places
  (a cab and a library, a bar and a street), never the same bench / room / car twice. If this clip has only one conversation return just that one with is_last=true (more clips of
  the same lead are fetched for the others). Every conversation must feature the lead talking; never pick scenes
  of other characters without the lead. Each conversation: start about 0.5 second before its first word, end right
  after its last word; opening ones 4-25s, the last one 6-30s; all together about 28-50 seconds (a single real
  conversation may be shorter, 8-30s: never pad it with another scene). Never start
  before 15.0s if the clip is longer than 60s (skip YouTube intros / "Subscribe" / "Available in 4K" cards).
- A conversation is CONTINUOUS speech: real full lines going back and forth, never single words separated by
  long stretches of animal / creature noises, action sounds, music or silence (no pause over ~3s inside it).
  A scene where the lead says one word, then nothing for many seconds, then one word is NOT a conversation:
  leave it out (reject=true if the clip has no such continuous spoken exchange).
- object: only when they talk about a visible thing (a car, a watch, a gun) and it is clearly shown somewhere;
  list_items: only when a character lists things one by one (the edit cuts to the listener's reaction on each);
  reaction_shots: 2-6 moments where the listener's face is on screen.
- The dialogue must be SPOKEN lines by on-screen characters (talking), never singing, a song with lyrics,
  chanting, a choir or a narrator over music. song_vocal_spans = EVERY time range in the clip where sung vocals /
  a song with lyrics can be heard (soundtrack or characters singing), [] if none; no conversation may
  overlap them. quote = what the characters actually say in that conversation (it is checked against the
  transcript, so never paraphrase). reject=true if the clip has no clean spoken English exchange of 5+ words
  outside sung parts.
- punch_word = the last impactful word of the final line (a name, threat or reveal); punch_time = the exact
  second that word is spoken. The music drop will hit on it.
- montage_shots: 15-30 DIFFERENT camera shots OUTSIDE the conversations for the ending montage: the SAME lead
  (main_character) in DIFFERENT situations (suit / walking / driving / at a table / action / hero moments),
  never other characters alone, never random action without the lead, never the conversations' own sitting
  again. "lead": true ONLY when the lead is clearly the subject of that shot (false for groups where the lead is
  not clear, other characters, scenery, vehicles); ONLY "lead": true shots are used. "fits_mood": false when the
  shot breaks the video's one scene_mood (a gunfight in a sad goodbye, a sad face in a comedy). Each entry is a DIFFERENT shot (a new camera angle or moment, never consecutive seconds
  of the same shot, never the same framing twice). energy = how strong the moment is. reason = one short line.
  Avoid static talking heads, title cards, text, logos and black frames. NEVER return evenly spaced timestamps.
- montage_sufficient = false if this clip alone does not have ~12 different strong shots of the lead in
  different situations; the pipeline then downloads 1-2 more clips of the same title.
- related_queries: YouTube searches for OTHER famous scenes of the SAME lead in this title (other conversations,
  other places), e.g. "<title> <lead> scene", never a trailer-only query.
- scene_mood = the ONE genre / feel of the whole video (one video = one mood, never mixed): romance (love,
  attraction, couples), emotional (sad, goodbye, regret, loss), action (fights, chases, violence), comedy (funny,
  banter), dark (villain, threat, cold tension), epic (heroic, grand, war), hype (swagger, sports, flex). Pick the
  conversations and montage shots that all share it. The song list is picked from it.
- hook_title: an ORIGINAL 2-4 word title-style quote about the lead / these conversations (top banner only).
  Never reuse wording from these instructions; no cliches such as "Built different", "Full throttle",
  "She read him cold". There is NO opening question / hook caption: never write one.
'''


def available() -> bool:
    return bool(KEYS) and genai is not None


def _parse_json(text: str):
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
    data = json.loads(text.strip())
    if isinstance(data, list):
        data = data[0] if data else {}
    return data


def _upload(client, path: Path):
    f = client.files.upload(file=str(path))
    for _ in range(60):
        state = getattr(getattr(f, "state", None), "name", "")
        if state == "ACTIVE":
            return f
        if state == "FAILED":
            raise RuntimeError("Gemini file processing failed")
        time.sleep(3)
        f = client.files.get(name=f.name)
    raise RuntimeError("Gemini file never became ACTIVE")


BUSY = ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "overloaded", "high demand")


# Only a real 403 PERMISSION_DENIED / "free tier is not available" refuses a key+model. The bare word "billing" is
# NOT a refusal: Gemini's 429 RESOURCE_EXHAUSTED text also says "check your plan and billing" (run 47354417952).
DENIED = ("PERMISSION_DENIED", "free tier is not available")
GONE = ("404", "NOT_FOUND")
# Per-run memory (BiBi Dec 4, run 47302709939): a key whose project answered 403 "free tier is not available / set up
# billing" - or a key+model that answered 404 - is never called again in this run. Busy (503/429) is retried.
_DEAD_KEYS: set[int] = set()
_DEAD_MODELS: set[tuple[int, str]] = set()
_DENIED_MODELS: set[tuple[int, str]] = set()   # key+model that answered a real 403 (other models of the key stay live)
_WORKED: set[tuple[int, str]] = set()           # key+model that answered at least once this run
_SEEN_MODELS: set[str] = set()


class GeminiBillingError(RuntimeError):
    """Every Gemini key is refused (403 free tier / billing). Code cannot fix this."""


def _code(e):
    for a in ("code", "status_code"):
        v = getattr(e, a, None)
        if isinstance(v, int):
            return v
    return None


def _busy(e) -> bool:
    c = _code(e)
    return c in (429, 500, 503) or any(b in str(e) for b in BUSY)


def _denied(e) -> bool:
    """True only for a real 403 PERMISSION_DENIED / free-tier refusal - never for 429 / 503 / busy."""
    if _busy(e):
        return False
    t = str(e)
    c = _code(e)
    is403 = c == 403 if c is not None else ("403" in t)
    return is403 and any(d in t for d in DENIED)


def _err(e) -> str:
    """Full error for the log: HTTP code, status and the whole message (not cut at 140 chars)."""
    return f"code={_code(e)} status={getattr(e, 'status', None)} {repr(e)[:1500]}"


def _key_dead(ki: int, models=None) -> bool:
    if ki in _DEAD_KEYS:
        return True
    ms = list(models or _SEEN_MODELS)
    return bool(ms) and all((ki, m) in _DENIED_MODELS or (ki, m) in _DEAD_MODELS for m in ms)


def _all_keys_dead(models=None) -> bool:
    """Stop only when every key x model really answered 403 this run and nothing has worked."""
    if not KEYS or _WORKED:
        return False
    return all(_key_dead(i, models) for i in range(len(KEYS)))


def _backup(prompt: str, tag: str, backup_ctx=None):
    """Every Gemini key x model failed: OpenRouter (frames) then Groq (text). Returns (data, model) or None."""
    try:
        from . import llm_backup as LB
    except Exception:
        return None
    if not LB.available():
        return None
    images, extra = [], ""
    if backup_ctx is not None:
        try:
            images, extra = backup_ctx()
        except Exception as e:
            print(f"{tag}: backup context failed", repr(e)[:200], flush=True)
    print(f"{tag}: no Gemini answer -> OpenRouter/Groq backup", flush=True)
    out = LB.generate_json(prompt + extra, images, purpose=tag, temperature=0.3)
    return (out, "backup") if isinstance(out, dict) else None


def _generate(make_contents, prompt: str, models: list[str], tag: str, backup_ctx=None) -> tuple[dict, str]:
    try:
        return _generate_gemini(make_contents, prompt, models, tag)
    except Exception:
        got = _backup(prompt, tag, backup_ctx)
        if got is not None:
            return got
        raise


# One Gemini call may never hang the run: a reply slower than this moves on to the next model/key
# (a stuck call used to hang 15-20 min and push riyio-v2 past its 150 min timeout).
GEN_TIMEOUT_MS = int(os.environ.get("RIYIO_GEMINI_TIMEOUT_S", "180")) * 1000


def _generate_gemini(make_contents, prompt: str, models: list[str], tag: str) -> tuple[dict, str]:
    """Try every live key x model. Busy / quota errors (503 / 429) move to the next model at once;
    only after a whole round fails do we back off (10s, then 25s) and go round again. A key refused with 403
    (free tier / billing) or a model that is 404 for a key is skipped for the rest of the run."""
    last = None
    _SEEN_MODELS.update(models)
    for rnd, wait in enumerate((0, 10, 25, 60)):
        if _all_keys_dead(models):
            break
        if wait:
            print(f"{tag}: all models busy, backing off {wait}s", flush=True)
            time.sleep(wait)
        for ki, key in enumerate(KEYS):
            if ki in _DEAD_KEYS:
                continue
            live = [m for m in models if (ki, m) not in _DEAD_MODELS and (ki, m) not in _DENIED_MODELS]
            if not live:
                continue
            client = genai.Client(api_key=key)
            try:
                contents, cleanup = make_contents(client)
            except Exception as e:
                last = e
                print(f"{tag} prepare error", _err(e), flush=True)
                if _denied(e):
                    _DEAD_KEYS.add(ki)
                    print(f"{tag}: Gemini key {ki + 1} refused (403 free tier / billing) - not used again this run", flush=True)
                continue
            try:
                for model in live:
                    try:
                        resp = client.models.generate_content(
                            model=model, contents=contents + [prompt],
                            config=types.GenerateContentConfig(temperature=0.3, response_mime_type="application/json",
                                                         http_options=types.HttpOptions(timeout=GEN_TIMEOUT_MS)),
                        )
                        print(f"{tag} RAW ({model}):", (resp.text or "")[:700], flush=True)
                        _WORKED.add((ki, model))
                        return _parse_json(resp.text), model
                    except Exception as e:
                        last = e
                        busy = _busy(e)
                        print(f"{tag} {model} {'busy' if busy else 'error'}:", _err(e), flush=True)
                        if _denied(e):
                            _DENIED_MODELS.add((ki, model))
                            print(f"{tag}: Gemini key {ki + 1} / {model} refused (real 403) - only this key+model "
                                  "skipped this run, other models of the key stay live", flush=True)
                            continue
                        if not busy and any(g in str(e) for g in GONE):
                            _DEAD_MODELS.add((ki, model))
                        continue
            finally:
                cleanup()
    if _all_keys_dead(models) and last is not None and _denied(last):
        raise GeminiBillingError(f"{tag}: every Gemini key x model answered a real 403 free tier - "
                                 "Gemini project pe billing lagani hogi (code cannot fix this)")
    raise RuntimeError(f"{tag} failed: {str(last)[:300]}")


def _ask(video: Path, prompt: str, models: list[str], tag: str) -> tuple[dict, str]:
    def make(client):
        f = _upload(client, video)

        def cleanup():
            try:
                client.files.delete(name=f.name)
            except Exception:
                pass
        return [f], cleanup
    return _generate(make, prompt, models, tag, backup_ctx=lambda: _video_ctx(video))


def _video_ctx(video: Path):
    """Backup LLMs cannot watch video: 8 timed frames + the Whisper word-timed transcript instead."""
    import subprocess, tempfile
    d = Path(tempfile.mkdtemp(prefix="bk_"))
    try:
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                    str(video)], capture_output=True, text=True, timeout=60).stdout.strip() or 0)
    except Exception:
        dur = 0.0
    frames, stamps = [], []
    for i in range(8):
        t = dur * (i + 0.5) / 8 if dur else i * 5.0
        fp = d / f"f{i}.jpg"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                        "-vf", "scale=-2:360", "-y", str(fp)], capture_output=True, timeout=60)
        if fp.exists():
            frames.append(fp); stamps.append(round(t, 1))
    lines, cur = [], None
    try:
        from .audio_sync import whisper_words
        for w in whisper_words(video):
            ws, we, tx = float(w.get("start", w.get("s", 0))), float(w.get("end", w.get("e", 0))), str(w.get("word", "")).strip()
            if cur and ws - cur[1] <= 0.7:
                cur[1] = we; cur[2].append(tx)
            else:
                if cur:
                    lines.append(cur)
                cur = [ws, we, [tx]]
        if cur:
            lines.append(cur)
    except Exception as e:
        print("backup transcript failed", repr(e)[:160], flush=True)
    tr = "\n".join(f"[{a:.1f}-{b:.1f}] {' '.join(t)}" for a, b, t in lines)[:9000]
    extra = (f"\n\nNOTE: you cannot watch this video ({dur:.0f}s). You get {len(frames)} frames taken at "
             f"{stamps} s and the full Whisper transcript with times below. Use ONLY these times for start/end.\n"
             f"TRANSCRIPT:\n{tr or '(no speech)'}")
    return frames, extra


SONG_PROMPT = """You choose the song for ONE RIYIO story edit (YouTube Shorts / Instagram Reels movie edit).
The video: {video}
It plays the conversations with the music low under them; the music DROPS exactly on the punch word of the last
line, then ~6s of beat-cut montage of the lead with the song loud (no dialogue). Genre / mood of the whole video:
{mood}. What edits of this genre on YouTube / Instagram typically use: {what}.
Candidate songs (all from this genre's list, least-used first): {songs}
Pick the song that fits THIS video best: the feeling of these conversations, the last line and what the lead goes
through (e.g. a sad goodbye -> a slow aching track; a couple's slow-burn -> a dreamy longing track; a fight -> a
hard phonk / rock drop; a punchline -> a drop or bouncy hit that lands as the joke lands). Prefer songs whose
title / lyrics theme fits the moment. Do not pick a song whose mood fights the scene. "style" tells you phonk /
instrumental / vocal: phonk and instrumental tracks (film scores, piano, ambient) are used a lot in these edits and
an instrumental never fights the dialogue - pick one when it suits THIS video, but nothing is forced.
Pick the BEST, most famous, most fitting track - a real song people know from top edits. Never a meme / joke beat,
a "goofy" sound, a ringtone-like or notification-like beep melody, a sound effect or a toy / cartoon jingle.
Return ONLY JSON: {{"order": ["<file of your best pick>", "<2nd>", "<3rd>", ...up to 6 files from the candidates],
"why": "<one short line>"}}"""


def pick_song(video_ctx: dict, mood: str, what: str, songs: list[dict]) -> dict:
    """Gemini picks the track for this video from the genre list shortlist. Returns {order, why, model} or {}."""
    if not available() or not songs:
        return {}
    prompt = SONG_PROMPT.format(video=json.dumps(video_ctx, ensure_ascii=False)[:1800], mood=mood, what=what,
                                songs=json.dumps(songs, ensure_ascii=False)[:5000])
    try:
        data, model = _generate(lambda client: ([], lambda: None), prompt, MODELS, "SONG")
    except Exception as e:
        print("SONG pick: Gemini unavailable -> list order", repr(e)[:160], flush=True)
        return {}
    files = {x["file"] for x in songs}
    order = [f for f in (data.get("order") or []) if isinstance(f, str) and f in files] if isinstance(data, dict) else []
    return {"order": list(dict.fromkeys(order)), "why": str((data or {}).get("why") or "")[:200], "model": model}


PRESCREEN_PROMPT = """These are {n} still frames sampled across one YouTube upload. Check ONLY for overlays.
Return ONLY JSON: {{"clean": true, "logo": false, "subtitles": false, "fan_edit": false, "reason": ""}}
- logo = ANY channel/network/studio logo, bug or watermark anywhere (even small, in a corner).
- subtitles = burned-in subtitle / caption text.
- fan_edit = split screens, side-by-side comparisons, multi-feed compilations, reaction cams, text overlays.
clean = true only if all three are false."""


def prescreen(frames: list[Path]) -> dict:
    """Cheap pre-check on a few JPEG frames (no video upload) before the full director pass."""
    if not available():
        return {"clean": True, "reason": "gemini unavailable"}

    def make(client):
        parts = [types.Part.from_bytes(data=Path(fp).read_bytes(), mime_type="image/jpeg") for fp in frames]
        return parts, (lambda: None)
    order = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-3.6-flash", "gemini-3.8-flash"]
    data, model = _generate(make, PRESCREEN_PROMPT.format(n=len(frames)), order, "PRESCREEN",
                            backup_ctx=lambda: (list(frames), ""))
    flags = [k for k in ("logo", "subtitles", "fan_edit") if data.get(k)]
    clean = bool(data.get("clean", not flags)) and not flags
    return {"clean": clean, "flags": flags, "reason": data.get("reason") or ", ".join(flags), "model": model}


def analyze(video_360p: Path, genre: str = "movies") -> dict:
    """Pass 1: director."""
    if not available():
        raise RuntimeError("Gemini keys or google-genai missing")
    data, model = _ask(video_360p, PROMPT.replace("{genre}", genre), MODELS, "GEMINI")
    data["director_model"] = model
    return data


QC_PROMPT = """You are a strict QC inspector for a RIYIO 4:5 cinematic short (RIYIO story edit):
1) The video STARTS on a conversation (no action intro montage). It has 1, 2 or 3 SEPARATE conversations of the SAME
   main / famous character (the lead, see facts main_character; any genre: movie / web series / anime dub /
   cartoon / game cutscene / sports team radio or interview), each in a DIFFERENT PHYSICAL PLACE (the same bench /
   room / car with other light or another camera angle is the SAME sitting, not a new conversation): a white flash + whoosh marks the change into conversation 2, a hard cut the
   change into conversation 3. 1 or 2 conversations are fully OK (with 1 there is no scene change). Inside a conversation the film cuts between speaker
   and listener; short cutaways of a thing they talk about or of the listener's reaction are fine.
   Framed without crop (blurred darkened fill above/below), 1-4 word captions (centred around the speaking
   character, revealed word by word in sync with the speech) showing ONLY what a character says out loud. The
   same song plays under the conversations, ducked (quieter) but audible.
2) The beat drops exactly on the punch word of the LAST conversation (white flash); from there NO dialogue and NO
   captions: a fast (~5-8 s) beat-synced montage of the SAME lead in DIFFERENT situations (not other characters,
   not the same conversation continuing, not talking heads), music at full level, to the end. NO shot twice.
   There is NO end card and NO "MADE BY" text. A small, faint, glass-like "RIYIO" watermark sits inside the movie
   picture, bottom-center. White top banner with black title text, sitting directly on top of the movie picture (no blurred gap between
the banner and the picture). Light film grain.
Measured facts from the pipeline: {facts}
Fail if ANY: YouTube intro / "Subscribe" / "Available in 4K" card; an action / montage intro before the first
conversation; one conversation split into parts in the same place (a single conversation played whole, as the
facts' conversations=1 says, is FINE); two "conversations" that are the SAME sitting (same place and same people, even if the light
changes from day to sunset or the angle changes); a picture under a caption that does not belong to that spoken line
(a shot from another scene / place while the line is said); conversations that do not feature the lead; dead air / no spoken word within ~1.2s after a
conversation starts; audible speech / dialogue or ANY caption after the drop; the ending montage is the same
conversation / talking heads / other characters instead of the lead in different situations; ANY montage shot
that does not clearly show the lead (other characters, a group without the lead, scenery) or that goes back to a
conversation's place; the video mixing moods / genres (e.g. a sad goodbye with a gunfight montage, a comedy with a
sad song);
spoken language not English; caption text that is song lyrics / sung words or does not match what the
on-screen character says (compare with caption_text in the facts and the audio); any question / hook caption;
captions missing, covering a face, or clearly out of sync with the speech; black frames; music not audible at some
point; drop not on the last punch word or dead air before the montage; a montage that repeats a shot / near-identical
framing; captions too big (covering much of the picture) or too small to read;
a picture clearly darker / murkier than a normal movie frame (crushed blacks, faces lost in shadow, heavy vignette);
an end card or "MADE BY" text; watermark missing, big / bold / opaque, or on the black/blurred bars; any logo other
than RIYIO; total length over 60 seconds;
ANY channel outro / end screen / "like & subscribe" graphic or promo speech ANYWHERE in the video (also mid-video),
or captions showing words like SUBSCRIBE / CHANNEL / SUPPORT US.
Return ONLY JSON:
{{"pass": true, "issues": [], "trim_start": 0.0, "trim_end": 0.0, "retry_new_clip": false,
  "captions_match_dialogue": true, "captions_are_lyrics": false}}
captions_match_dialogue = the caption words are what a character says on screen; captions_are_lyrics = they are
words of a song / singing instead.
trim_start / trim_end = seconds to cut from the start / end only if a problem sits at an edge.
retry_new_clip = true if the source clip itself is unusable."""


DIALOGUE_PROMPT = """You find more conversations for a RIYIO story edit. Main context: {context}
Watch this extra clip (360p WITH audio, timestamps in seconds) of the same title and return ONLY JSON:
{{"same_story": <bool>, "reject": <bool>, "reject_reason": "<string>", "language": "<ISO code>",
  "conversations": [{{"start": <s>, "end": <s>, "quote": "<verbatim words>", "characters": ["<who talks>"],
     "other_character": "<who the lead talks to>", "lead_present": <bool>, "separate_from_others": <bool>,
     "place": "<the physical place only, no time of day>", "time_of_day": "<day|night|sunset>",
     "object": {{"name": "<thing>", "mention_t": <s>, "shot_t": <s>}} or null,
     "list_items": [<s>], "reaction_shots": [<s>], "is_last": false}}],
  "song_vocal_spans": [[<s>, <s>]],
  "montage_shots": [{{"t": <s>, "energy": <1-10>, "kind": "<action|reaction|wide|close|hero|reveal>",
                      "lead": <bool>, "fits_mood": <bool>, "situation": "<what the lead does>", "reason": "<why>"}}]}}
- same_story = true only if this is the SAME title (movie, web series, anime, cartoon, game, sports event /
  team) AND the lead (main_character) is in it. Genre in the context: anime = English dub only; games = official
  cutscenes; sports = the lead's team radio / interview / commentary exchanges count as conversations.
- reject = true if a channel / network logo or watermark, burned-in subtitles, split screen, reaction cam, fan-edit
  text, trailer voice-over or non-English speech is what you would use.
- conversations: 0-2 good SPOKEN English exchanges where the LEAD talks (any strong lines, your judgement), in a
  DIFFERENT PHYSICAL PLACE than the conversations listed in the context (never the same exchange or the same
  sitting again; another light or angle of the same place does not count), with the same feel as the context's
  edit_mood (one mood per video), 4-25s each,
  start ~0.5s before the first word, end right after the last word; skip the first 15s if the clip is longer than
  60s; never singing / lyrics / narration. [] if none.
- montage_shots: 8-20 DIFFERENT camera shots of the lead in different situations (no talking heads, no title cards).
  "lead": true ONLY when the lead is clearly the subject (only those are used); "fits_mood": false when the shot
  breaks the context's edit_mood."""


def find_conversations(video_360p: Path, context: dict) -> dict:
    """Gemini pass on an extra clip of the same title: more SEPARATE conversations of the same lead."""
    try:
        data, model = _ask(video_360p, DIALOGUE_PROMPT.format(context=json.dumps(context)[:2000]), MODELS, "DIALOGUE")
        data["model"] = model
        return data
    except Exception as e:
        print("DIALOGUE pass failed:", repr(e)[:200], flush=True)
        return {"same_story": False, "reject": True, "reject_reason": "gemini dialogue pass failed"}


SHOTS_PROMPT = """You pick montage shots for a RIYIO fan edit. Main scene context: {context}
Watch this extra clip (360p, timestamps in seconds) and return ONLY JSON:
{{"same_story": <bool>, "reject": <bool>, "reject_reason": "<string>",
  "montage_shots": [{{"t": <seconds>, "energy": <1-10>, "kind": "<action|reaction|wide|close|hero|reveal>",
                     "lead": <bool>, "fits_mood": <bool>, "situation": "<what the lead does>", "reason": "<why it fits>"}}]}}
- same_story = true only if this is the SAME movie / show / game (same characters or story world).
- reject = true if a channel / network logo or watermark, burned-in subtitles, split screen, reaction cam or
  fan-edit text is visible in the shots you would use.
- montage_shots: 10-25 DIFFERENT camera shots (no consecutive seconds of one shot) of the SAME lead
  (main_character in the context) in DIFFERENT situations (walking, driving, suit, at a table, action, hero
  moments); lead=true ONLY when the lead is clearly the subject of the shot (false for other characters, groups
  where the lead is not clear, scenery, vehicles) - only lead=true shots are used. Never other characters alone.
  fits_mood=false when the shot breaks the context's edit_mood (one mood per video: no gunfight in a sad
  goodbye edit, no crying in a comedy).
  Skip title cards, rating cards, studio logos, release-date text, black frames and talking heads."""


def pick_shots(video_360p: Path, context: dict) -> dict:
    """Gemini pass on an extra source: same story? clean? which shots are relevant."""
    try:
        data, model = _ask(video_360p, SHOTS_PROMPT.format(context=json.dumps(context)[:1500]), MODELS, "SHOTS")
        data["model"] = model
        return data
    except Exception as e:
        print("SHOTS pass failed:", repr(e)[:200], flush=True)
        return {"same_story": False, "reject": True, "reject_reason": "gemini shot pass failed"}


def _flag(v, default: bool) -> bool:
    if v is None:
        return default
    return v.strip().lower() == "true" if isinstance(v, str) else bool(v)


def qc_inspect(video_360p: Path, facts: dict | None = None) -> dict:
    """Pass 2: inspect rendered draft (360p). qc_error is set only if Gemini is unreachable."""
    if not available():
        return {"pass": False, "issues": ["gemini unavailable"], "qc_error": "Gemini keys or google-genai missing"}
    try:
        data, model = _ask(video_360p, QC_PROMPT.format(facts=json.dumps(facts or {})), QC_MODELS, "QC")
    except Exception as e:
        return {"pass": False, "issues": [str(e)[:300]], "qc_error": str(e)[:300]}
    p = data.get("pass")
    ok = (p.lower() == "true") if isinstance(p, str) else bool(p)
    issues = list(data.get("issues") or [])
    lyr, match = _flag(data.get("captions_are_lyrics"), False), _flag(data.get("captions_match_dialogue"), True)
    if lyr or not match:
        ok = False
        issues.append("captions are song lyrics, not the character's dialogue" if lyr
                      else "captions do not match what the character says")
    return {
        "pass": ok,
        "issues": issues,
        "captions_lyrics": lyr or not match,
        "trim_start": float(data.get("trim_start") or 0.0),
        "trim_end": float(data.get("trim_end") or 0.0),
        "retry_new_clip": bool(data.get("retry_new_clip")),
        "model": model,
    }
