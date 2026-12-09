"""Song by mood (idea 3): pick the songs-bank track by the scene's mood + tempo.

Gemini Pass 1 tags the scene with scene_mood (comedy | dark | epic | emotional | hype). Every library song has a
mood (config/songs_catalog.json) plus a cached BPM / loudness tag (config/song_tags.json, written once by
scripts/tag_songs.py and topped up by every run). rank_songs() only returns songs whose mood is allowed for the
scene (an emotional or romance song never goes on a comedy / hype / dark scene), tempo-matched first.
Pure functions except load/save.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

# ONE genre / mood per video (BiBi Dec 4): love/romance, sad/emotional, action, comedy, dark (villain), epic, hype.
# romance and action map to catalog moods that already exist (romance songs, aggressive songs).
SCENE_MOODS = ("comedy", "dark", "epic", "emotional", "hype", "romance", "action")
# allowed song moods per scene mood, best first
ALLOWED = {
    "comedy": ["hype", "aggressive", "epic"],      # epic only as the last resort (never emotional/romance)
    "dark": ["dark", "aggressive", "epic"],
    "epic": ["epic", "aggressive", "dark", "hype"],
    "emotional": ["emotional", "romance", "epic"],
    "hype": ["hype", "aggressive", "epic"],
    "romance": ["romance", "emotional"],
    "action": ["aggressive", "hype", "epic"],
}
# preferred BPM range per scene mood (tempo folded into 70-180 first)
BPM_RANGE = {
    "comedy": (105, 150),
    "dark": (80, 135),
    "epic": (70, 140),
    "emotional": (60, 110),
    "hype": (115, 175),
    "romance": (60, 125),
    "action": (100, 180),
}
# old director mood names -> scene mood (fallback when Gemini gives no scene_mood)
LEGACY = {"dark_hype": "dark", "epic_cinematic": "epic", "emotional_romance": "emotional", "cold_sigma": "dark"}

CATALOG = Path("config/songs_catalog.json")
GENRE_LISTS = Path("config/genre_song_lists.json")


def load_genre_lists(path: Path = GENRE_LISTS) -> dict:
    """{"scene_to_list": {...}, "lists": {name: {what_edits_use, bpm, sources, songs}}} or {} when missing."""
    try:
        d = json.loads(Path(path).read_text())
        return d if isinstance(d, dict) and isinstance(d.get("lists"), dict) else {}
    except Exception:
        return {}


def genre_list(scene: str, lists: dict | None = None) -> dict:
    """The song list of this video's one genre ({} when there is none -> mood fallback)."""
    lists = load_genre_lists() if lists is None else lists
    name = (lists.get("scene_to_list") or {}).get(scene)
    return dict((lists.get("lists") or {}).get(name) or {}, name=name) if name else {}
TAGS = Path("config/song_tags.json")


def scene_mood(plan: dict) -> str:
    """Normalised scene mood from the director plan (scene_mood first, then the legacy mood, else dark)."""
    for key in ("scene_mood", "mood"):
        v = str(plan.get(key) or "").strip().lower().replace("-", "_").replace(" ", "_")
        if v in SCENE_MOODS:
            return v
        if v in LEGACY:
            return LEGACY[v]
        for m in SCENE_MOODS:
            if v.startswith(m):
                return m
        if v in ("funny", "humor", "humour", "comedic", "light"):
            return "comedy"
        if v in ("love", "romantic", "love_romance", "couple"):
            return "romance"
        if v in ("fight", "fighting", "combat", "battle"):
            return "action"
        if v in ("sad", "tragic", "sad_emotional", "goodbye", "grief"):
            return "emotional"
        if v in ("villain", "dark_villain", "thriller", "horror"):
            return "dark"
    return "dark"


def fold_bpm(bpm: float) -> float:
    """librosa often reports half / double time: fold into 70-180."""
    b = float(bpm or 0)
    if b <= 0:
        return 0.0
    while b < 70:
        b *= 2
    while b > 180:
        b /= 2
    return round(b, 1)


def tempo_fit(bpm: float, mood: str) -> float:
    """0 = inside the preferred range, else distance in BPM (unknown tempo = 15, i.e. after good fits)."""
    b = fold_bpm(bpm)
    if not b:
        return 15.0
    lo, hi = BPM_RANGE.get(mood, (70, 180))
    return 0.0 if lo <= b <= hi else float(min(abs(b - lo), abs(b - hi)))


def allowed(scene: str, song_mood: str) -> bool:
    return song_mood in ALLOWED.get(scene, ALLOWED["dark"])


def rank_songs(scene: str, songs: list[dict], tags: dict, rng: random.Random | None = None,
               recent: list[str] | None = None, lists: dict | None = None) -> list[str]:
    """Files for this video's ONE genre: the genre's song list (config/genre_song_lists.json) when there is one,
    else the allowed catalog moods. Then least-recently-used (never-used first), tempo fit, shuffled inside ties.
    This is only the shortlist: Gemini picks the actual track for the video from it (gemini_brain.pick_song)."""
    rng = rng or random.Random()
    last = {f: i for i, f in enumerate(recent or [])}     # higher index = used more recently
    prefs = ALLOWED.get(scene, ALLOWED["dark"])
    in_list = set(genre_list(scene, lists).get("songs") or [])
    lists = load_genre_lists() if lists is None else lists
    bibi = set(lists.get("bibi_files") or [])            # BiBi's own song list (Dec 9 2026)
    cands = []
    for s in songs:
        f, m = s.get("file") or "", s.get("mood") or ""
        if not f or (f not in in_list if in_list else m not in prefs):
            continue
        if in_list and m not in prefs:
            m = prefs[0]
        t = tags.get(f) or {}
        fit = tempo_fit(t.get("bpm") or 0, scene)
        if t.get("bpm") and fit > 30 and f not in bibi:   # far off-tempo: skip (never BiBi's own picks, Dec 9)
            continue
        cands.append((prefs.index(m), last.get(f, -1), min(fit, 20.0) // 10, rng.random(), f))
    if not cands and in_list:
        gl = genre_list(scene, lists)
        if gl.get("old_songs") and set(gl["old_songs"]) != in_list:   # BiBi's songs missing: the old list (backup)
            name = gl.get("name") or scene
            back = {**(lists or {}), "bibi_files": [],
                    "lists": {**((lists or {}).get("lists") or {}), name: {**gl, "songs": gl["old_songs"]}}}
            got = rank_songs(scene, songs, tags, rng, recent, lists=back)
            if got:
                return got
        # the genre's list songs are not in the bank right now: allowed moods instead
        return rank_songs(scene, songs, tags, rng, recent, lists={})
    return [f for *_, f in sorted(cands)]


def mixed_shortlist(ranked: list[str], styles: dict, n: int = 20, per_style: int = 4) -> list[str]:
    """First n songs of the ranked list, but always offering Gemini up to per_style phonk and instrumental tracks
    of this genre's list too when it has them (edits use them a lot; Gemini decides, nothing is forced)."""
    out = list(ranked[:n])
    for st in ("phonk", "instrumental"):
        have = sum(1 for f in out if styles.get(f) == st)
        extra = [f for f in ranked[n:] if styles.get(f) == st][:max(0, per_style - have)]
        for f in extra:
            drop = next((i for i in range(len(out) - 1, -1, -1) if styles.get(out[i], "vocal") == "vocal"), None)
            if drop is None:
                break
            out[drop] = f
    return out


def only_available(songs: list[dict], bank: set[str] | None) -> list[dict]:
    """Catalog entries whose mp3 is really in the songs-bank release (bank=None: listing failed, keep all)."""
    if not bank:
        return list(songs)
    return [s for s in songs if (s.get("file") or "") in bank]


def load_catalog(path: Path = CATALOG) -> list[dict]:
    try:
        return json.loads(Path(path).read_text()).get("songs") or []
    except Exception:
        return []


USED = Path("config/used_songs.json")
USED_KEEP = 400


def load_used(path: Path = USED) -> list[str]:
    try:
        d = json.loads(Path(path).read_text())
        return [x for x in d if isinstance(x, str)] if isinstance(d, list) else []
    except Exception:
        return []


def mark_used(song: str, path: Path = USED) -> list[str]:
    """Append the song used by a finished edit (oldest first, deduped, capped) - committed back by the workflow."""
    used = [x for x in load_used(path) if x != song] + ([song] if song else [])
    used = used[-USED_KEEP:]
    Path(path).write_text(json.dumps(used, indent=1) + "\n")
    return used


def load_tags(path: Path = TAGS) -> dict:
    try:
        d = json.loads(Path(path).read_text())
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_tags(tags: dict, path: Path = TAGS) -> None:
    Path(path).write_text(json.dumps(dict(sorted(tags.items())), indent=1) + "\n")


def tag_entry(mood: str, tempo: float, rms: float | None = None, drop: float | None = None) -> dict:
    e = {"mood": mood, "bpm": fold_bpm(tempo)}
    if rms is not None:
        e["rms"] = round(float(rms), 4)
    if drop is not None:
        e["drop_s"] = round(float(drop), 2)
    return e
