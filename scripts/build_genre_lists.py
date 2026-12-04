"""Build config/genre_song_lists.json: the existing songs-bank organised into one song list per edit genre.

Why these lists (looked up Dec 4 2026 in guides that study what YouTube / Instagram / TikTok edits actually use;
sources are written into the JSON):
- sad / emotional: slowed, reverb-heavy, slow tracks (ideally under ~110 BPM), indie-pop / lo-fi / piano, and
  cinematic-orchestral for a big heartbreak or a character's death; goodbyes, solo walks, rain, night drives.
- love / romance: longing, slow-burn indie and swelling strings (Cigarettes After Sex, Arctic Monkeys "I Wanna Be
  Yours", The Neighbourhood, Lord Huron, BORNS... are the named staples); the ache, glances, slow zooms.
- action: aggressive, bass-heavy phonk (and hard rock / metal) with a clear drop; fights / chases cut on every beat.
- comedy: the music sets up and then DROPS OUT or hits a drop exactly on the punchline (brega-funk / phonk / montagem
  drops on the punchline, bouncy party tracks, or mock-epic music for absurd moments).
- dark / villain / anti-hero: dark, slow, gothic / darkwave / moody alt (The Neighbourhood, Arctic Monkeys "Do I Wanna
  Know?", Lana Del Rey...): cold confident moments, slow walks, menacing monologues, long holds.
- epic: orchestral / cinematic build-ups for heroic, legendary moments.
- hype (sports, gym, flex, anime fights): Brazilian funk / drift phonk / aggressive phonk for football and gym,
  rap bangers for boss / flex moments; strong right away, the big moment on the drop.
The lists only HELP: Gemini still picks the track for each video from the matching list. No song is deleted; a song
can sit in several lists. Rerun after the catalog changes: python scripts/build_genre_lists.py
"""
from __future__ import annotations

import json
from pathlib import Path

CATALOG = Path("config/songs_catalog.json")
OUT = Path("config/genre_song_lists.json")

PHONK = {"kordhell", "interworld", "dvrst", "moondeity", "kslv noh", "hensonn", "lxngvx", "g3ox_em", "atlxs",
         "dxrk", "eternxlkz", "lonown", "ogryzek", "sxid", "zwe1hvndxr", "crystal castles", "skrillex", "zxkai"}
# instrumental (no vocals): film scores / orchestral / piano / ambient - edits use them a lot (BiBi Dec 4: phonk and
# instrumental tracks are what these edits use; they are offered in every list where they suit, never forced)
INSTRUMENTAL = {"hans zimmer", "two steps from hell", "john williams", "ramin djawadi", "ludovico einaudi", "yiruma",
                "yann tiersen", "gibran alcocer", "øneheart", "clint mansell", "klaus badelt", "alan silvestri",
                "lalo schifrin", "league of legends", "carpenter brut", "kavinsky", "max richter", "emile mosseri",
                "natalie holt", "jesper kyd"}
INSTRUMENTAL_TITLES = {"cornfield chase", "time", "outro", "solitude (felsmann + tiley)", "experience", "idea 10",
                       "snowfall", "nuvole bianche", "river flows in you", "comptine d'un autre été"}
PIANO_TENDER = {"yiruma", "ludovico einaudi", "yann tiersen", "gibran alcocer"}
ORCHESTRAL_SAD = {"hans zimmer", "clint mansell", "ramin djawadi", "ludovico einaudi", "m83", "john williams",
                  "max richter", "emile mosseri"}
ROMANCE_STAPLES_FROM_DARK = {"arctic monkeys", "the neighbourhood", "tv girl", "lana del rey", "d4vd", "hozier",
                             "the weeknd"}
PARTY = {"lil nas x", "black eyed peas", "macklemore", "mark ronson", "dj snake", "daddy yankee", "dua lipa",
         "doja cat", "rema", "lil jon", "major lazer", "david guetta", "avicii", "martin garrix", "migos",
         "red hot chili peppers", "beastie boys"}
# bouncy / party tracks and montagem / phonk-house drops (no slow or sentimental dance tracks)
COMEDY = {"lxngvx", "g3ox_em", "beastie boys", "lil jon", "macklemore", "mark ronson", "dua lipa", "lil nas x",
          "migos", "doja cat", "black eyed peas", "red hot chili peppers", "dj snake", "major lazer", "rema",
          "daddy yankee", "martin garrix",
          # added Dec 4 2026: tracks trending YouTube Shorts use under comedy / meme clips
          # (evidence per song: config/songs_trending_sources.json)
          "imael angel", "temporex", "memes india", "kevin macleod", "patrick sébastien", "dj kass",
          "george michael", "caramella girls", "flo rida", "naomi", "daniel licht", "don miguelo",
          "shmovin", "zxkai"}
# comedy / meme tracks that are not hype songs: comedy list only, kept out of the hype list
COMEDY_NOT_HYPE = {"temporex", "memes india", "kevin macleod", "patrick sébastien", "george michael",
                   "caramella girls", "naomi", "daniel licht", "shmovin"}
# whole-name matches (a substring match on "abba" would also catch "Black Sabbath")
COMEDY_EXACT = {"abba"}
RAP = {"eminem", "travis scott", "kanye west", "kendrick lamar", "50 cent", "dmx", "drake", "future", "central cee",
       "sheck wes", "post malone", "21 savage", "playboi carti", "dave"}

SOURCES = {
    "sad_emotional": ["https://www.editlibrary.com/en/guides/sound-by-edit-type",
                      "https://explore.oreateai.com/explore/how-to-find-and-create-highquality-sad-edits-for-tiktok-and-beyond",
                      "https://clippingcalc.com/guides/movie-and-tv-edits-guide"],
    "love_romance": ["https://dontblamechar.substack.com/p/how-everything-is-romantic-became",
                     "https://leclaireur.fnac.com/selection/cp72462-16-chansons-redevenues-incontournables-grace-aux-edits-tiktok/",
                     "https://indiemono.com/playlist/tiktok-love-romantic-songs/"],
    "action": ["https://clippingcalc.com/guides/movie-and-tv-edits-guide",
               "https://www.editlibrary.com/en/guides/sound-by-edit-type"],
    "comedy": ["https://sonilo.com/music-for/funny-videos",
               "https://licensing.routenote.com/blog/finding-music-to-make-your-content-funnier/",
               "https://giveupinternet.com/w/dung-ding-brega/"],
    "dark_villain": ["https://clippingcalc.com/guides/movie-and-tv-edits-guide",
                     "https://www.reddit.com/r/SpotifyPlaylists/comments/rq67hl/songs_that_give_off_villain_energy_the_1975_lana/"],
    "epic": ["https://clippingcalc.com/guides/movie-and-tv-edits-guide"],
    "hype": ["https://www.editlibrary.com/en/guides/sound-by-edit-type"],
}
WHAT = {
    "sad_emotional": "slow (ideally under ~110 BPM), slowed/reverb feel, piano / indie / ballad, or an instrumental "
                     "film score / piano piece for a big heartbreak or death; goodbyes, regret, loss",
    "love_romance": "longing slow-burn indie, dreamy or swelling strings, tender ballads; glances, the ache, "
                    "the almost-touch",
    "action": "aggressive bass-heavy phonk or hard rock / metal with a clear drop; fights and chases cut on the beat",
    "comedy": "a track whose drop (or a sudden stop) lands right on the punchline: brega-funk / phonk / montagem drops, "
              "bouncy party tracks, or mock-epic for absurd moments",
    "dark_villain": "dark, slow, gothic / darkwave / moody alt, or dark phonk; cold confident villain or anti-hero "
                    "moments, long holds",
    "epic": "orchestral / cinematic instrumental build-ups (film scores) for heroic, legendary, against-all-odds "
            "moments",
    "hype": "Brazilian funk / drift phonk / aggressive phonk and rap bangers; strong from the start, the big moment "
            "on the drop (sports, gym, flex, anime fights)",
}
BPM = {"sad_emotional": [55, 115], "love_romance": [60, 125], "action": [100, 180], "comedy": [95, 150],
       "dark_villain": [70, 140], "epic": [70, 150], "hype": [100, 180]}
# scene_mood (Gemini) -> list name
SCENE_TO_LIST = {"emotional": "sad_emotional", "romance": "love_romance", "action": "action", "comedy": "comedy",
                 "dark": "dark_villain", "epic": "epic", "hype": "hype"}


def _has(artist: str, names: set[str]) -> bool:
    a = artist.lower()
    return any(n in a for n in names)


def style_of(s: dict) -> str:
    """phonk | instrumental | vocal (for Gemini and for a mixed shortlist)."""
    a, t = (s.get("artist") or "").lower(), (s.get("title") or "").lower()
    if _has(a, PHONK) or "phonk" in t or "montagem" in t:
        return "phonk"
    if _has(a, INSTRUMENTAL) or t in INSTRUMENTAL_TITLES:
        return "instrumental"
    return "vocal"


def build(songs: list[dict]) -> dict:
    lists = {k: [] for k in WHAT}
    styles = {}
    for s in songs:
        f, m, a = s.get("file") or "", s.get("mood") or "", s.get("artist") or ""
        if not f:
            continue
        st = styles[f] = style_of(s)
        # phonk / instrumental where edits of that genre use them
        if st == "phonk":
            lists["action"].append(f)
            lists["hype"].append(f)
            lists["dark_villain"].append(f)          # dark / drift phonk under cold villain moments
        if st == "instrumental":
            lists["epic"].append(f)
            if m == "emotional" or _has(a, PIANO_TENDER | ORCHESTRAL_SAD):
                lists["sad_emotional"].append(f)
            if _has(a, {"two steps from hell", "league of legends", "carpenter brut", "hans zimmer", "lalo schifrin"}):
                lists["action"].append(f)             # driving film-score / synth instrumentals under fights
            if _has(a, PIANO_TENDER):
                lists["love_romance"].append(f)       # tender piano under a slow-burn couple moment
            if m == "dark" or _has(a, {"carpenter brut", "kavinsky", "clint mansell", "lalo schifrin"}):
                lists["dark_villain"].append(f)
        if m == "emotional" or (m == "epic" and _has(a, ORCHESTRAL_SAD)):
            lists["sad_emotional"].append(f)
        if m == "romance" or (m == "dark" and _has(a, ROMANCE_STAPLES_FROM_DARK)):
            lists["love_romance"].append(f)
        if m == "aggressive" or (m == "hype" and _has(a, RAP)):
            lists["action"].append(f)
        if m in ("hype", "aggressive") and (_has(a, COMEDY) or a.lower() in COMEDY_EXACT):
            lists["comedy"].append(f)
        if m == "dark":
            lists["dark_villain"].append(f)
        if m == "epic":
            lists["epic"].append(f)
        if (m == "hype" and not _has(a, COMEDY_NOT_HYPE) and a.lower() not in COMEDY_EXACT) or (m == "aggressive" and _has(a, PHONK)):
            lists["hype"].append(f)
    for k in lists:
        lists[k] = sorted(set(lists[k]), key=lambda x: (x.split("_")[0], int("".join(ch for ch in x if ch.isdigit()) or 0)))
    return {"note": "Built by scripts/build_genre_lists.py from config/songs_catalog.json. Gemini picks the song "
                    "for each video FROM the list of that video's one genre; the lists only guide it.",
            "scene_to_list": SCENE_TO_LIST,
            "styles": dict(sorted(styles.items())),
            "lists": {k: {"what_edits_use": WHAT[k], "bpm": BPM[k], "sources": SOURCES[k], "songs": lists[k],
                          "styles": {st: sum(1 for f in lists[k] if styles.get(f) == st)
                                     for st in ("phonk", "instrumental", "vocal")}}
                      for k in WHAT}}


if __name__ == "__main__":
    songs = json.loads(CATALOG.read_text()).get("songs") or []
    data = build(songs)
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    print({k: (len(v["songs"]), v["styles"]) for k, v in data["lists"].items()})
