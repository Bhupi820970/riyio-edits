"""RIYIO story structure (BiBi's ref1, Dec 4 2026). Pure functions, no I/O.

An edit is 1, 2 or 3 SEPARATE conversations of the SAME main character (different place / time / other person),
played back to back from video 0 (no action intro): white flash + whoosh into conversation 2, a hard cut into
conversation 3, the music drops on the punch word of the LAST conversation, then a ~6s beat-cut montage of the
same character in different situations. No end card, no "MADE BY". The AI picks the lines per film; there is no
fixed line and no fixed count (2 is fine, 3 when there are 3 good ones)."""
from __future__ import annotations

CONV_MIN_S = 3.0          # shortest usable conversation (a short opening exchange is fine, ref1 conv 1 is ~7s)
CONV_MAX_S = 25.0         # longest opening / middle conversation
LAST_MIN_S = 5.0
LAST_MAX_S = 30.0         # the last conversation builds the tension, it may be longer
SUM_MIN_S, SUM_MAX_S = 27.0, 52.0   # all conversations together (+ ~6s montage = 35-59s)
OBJECT_INSERT_S = 1.2     # cutaway of the thing they talk about (ref1: the green car)
OBJECT_NEAR_S = 20.0      # the object shot must come from the same scene (within this of the conversation)
REACTION_NEAR_S = 2.0     # a listener reaction must come from INSIDE the same conversation (same sitting)
LIST_INSERT_S = 0.45      # listener reaction after each spoken list item (ref1: hair, nails, watch, too perfect)
MAX_LIST_INSERTS = 6


def _f(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _times(xs) -> list[float]:
    out = []
    for x in xs or []:
        t = _f(x.get("t") if isinstance(x, dict) else x)
        if t is not None:
            out.append(t)
    return out


def parse_conversations(plan: dict, src: str = "main") -> tuple[list[dict], bool]:
    """Director JSON -> clean conversation list (Gemini's play order). Returns (conversations, legacy).
    legacy = True when Gemini only sent the OLD single window (dialogue_start / dialogue_end): that one window is
    kept as a candidate, but it is never enough on its own (the caller must find another conversation)."""
    raw = plan.get("conversations")
    legacy = False
    if not isinstance(raw, list) or not raw:
        if plan.get("dialogue_start") is None or plan.get("dialogue_end") is None:
            return [], False
        legacy = True
        raw = [{"start": plan.get("dialogue_start"), "end": plan.get("dialogue_end"),
                "quote": plan.get("dialogue_quote") or "", "characters": plan.get("characters") or [],
                "punch_word": plan.get("punch_word"), "punch_time": plan.get("punch_time"), "is_last": True}]
    out = []
    for i, c in enumerate(raw):
        if not isinstance(c, dict):
            continue
        s, e = _f(c.get("start")), _f(c.get("end"))
        if s is None or e is None or e - s < CONV_MIN_S:
            continue
        obj = c.get("object") if isinstance(c.get("object"), dict) else None
        if obj:
            obj = {"name": str(obj.get("name") or "")[:60], "mention_t": _f(obj.get("mention_t")),
                   "shot_t": _f(obj.get("shot_t"))}
            if obj["mention_t"] is None or obj["shot_t"] is None:
                obj = None
        out.append({
            "src": src, "start": s, "end": e, "quote": str(c.get("quote") or ""),
            "characters": [str(x) for x in (c.get("characters") or []) if x][:4],
            "other": str(c.get("other_character") or ""), "place": str(c.get("place") or ""),
            "time_of_day": str(c.get("time_of_day") or ""), "object": obj,
            "list_items": sorted(_times(c.get("list_items"))),
            "reaction_shots": _times(c.get("reaction_shots")),
            "punch_word": str(c.get("punch_word") or ""), "punch_time": _f(c.get("punch_time")),
            "is_last": bool(c.get("is_last")), "order": i,
            "lead_present": c.get("lead_present") if isinstance(c.get("lead_present"), bool) else None,
            "separate": c.get("separate_from_others") if isinstance(c.get("separate_from_others"), bool) else None,
        })
    # the conversation with the punch: Gemini's flag, else the plan-level punch_time, else the last one
    if out and not any(c["is_last"] for c in out):
        pt = _f(plan.get("punch_time"))
        hit = [c for c in out if pt is not None and c["start"] <= pt <= c["end"] + 0.5]
        (hit[-1] if hit else out[-1])["is_last"] = True
    for c in out:
        if c["is_last"] and not c["punch_word"]:
            c["punch_word"] = str(plan.get("punch_word") or "")
            c["punch_time"] = c["punch_time"] if c["punch_time"] is not None else _f(plan.get("punch_time"))
    lead = plan.get("main_character") or ""
    out = [c for c in out if lead_ok(c, lead)]
    return drop_overlaps(out), legacy


def _place(c: dict) -> str:
    return " ".join(str(c.get("place") or "").lower().split())


# words that describe WHEN or HOW, not WHERE: "train station bench day" and "train station bench sunset" are the
# same place (run 4: one sitting with a nun was labelled day vs sunset and played as two "scenes").
_NOT_PLACE = {
    "day", "daytime", "night", "nighttime", "sunset", "sunrise", "dusk", "dawn", "morning", "evening", "afternoon",
    "noon", "midday", "midnight", "twilight", "later", "earlier", "again", "continued", "continues", "cont",
    "same", "scene", "moment", "time", "golden", "hour", "light", "dark", "rain", "rainy", "snow", "snowy",
    "int", "ext", "interior", "exterior", "inside", "outside", "the", "a", "an", "at", "in", "on", "of", "by",
    "near", "and", "with", "to", "from", "his", "her", "their", "its", "part", "first", "second", "third", "1",
    "2", "3", "i", "ii", "iii", "-", "/", "&"}


def place_core(place: str) -> set[str]:
    """The WHERE of a place label: lower-case words minus time-of-day / weather / filler words."""
    words = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in str(place or "").lower()).split()
    return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
            for w in words if w not in _NOT_PLACE}


# A distinct spot INSIDE / NEXT TO a bigger place: "office" vs "office hallway", "hospital" vs "hospital parking"
# are two places (two conversations); "bench" vs "train station bench" is one (the extra words only say where the
# bench is). Plain "room" is left out on purpose: "hospital" vs "hospital room" is usually the same sitting.
SUB_LOCATIONS = {
    "hallway", "hall", "corridor", "parking", "lot", "garage", "carpark", "roof", "rooftop", "lobby", "reception",
    "kitchen", "bathroom", "restroom", "toilet", "bedroom", "basement", "cellar", "attic", "stair", "stairwell",
    "staircase", "elevator", "lift", "entrance", "doorway", "gate", "yard", "backyard", "courtyard", "garden",
    "balcony", "porch", "terrace", "patio", "cell", "ward", "cafeteria", "canteen", "alley", "alleyway", "street",
    "sidewalk", "car", "truck", "van", "cab", "taxi", "platform", "tunnel", "bridge", "deck", "cockpit", "closet",
    "office", "classroom", "gym", "locker", "pool", "bar", "diner", "booth", "waiting", "morgue", "chapel",
    "field", "beach", "forest", "wood", "river", "lake", "cave", "tent", "camp", "barn", "stable", "dock", "pier"}


def same_place(a: dict, b: dict) -> bool:
    """Same physical place (time of day / weather ignored: "bench at sunset" == "bench, day"). Unknown place on
    either side counts as the same place: a place change has to be REAL and visible in the labels, otherwise it
    is not a separate conversation. A distinct sub-location on one side only ("office" vs "office hallway",
    "hospital" vs "hospital parking") is a different place; extra words that only locate the same spot
    ("bench" vs "train station bench") are not."""
    pa, pb = place_core(a.get("place")), place_core(b.get("place"))
    if not pa or not pb:
        return True
    if pa == pb:
        return True
    if (pa ^ pb) & SUB_LOCATIONS:
        return False
    if pa <= pb or pb <= pa:
        return True
    return len(pa & pb) / len(pa | pb) >= 0.5


def _others(c: dict) -> set[str]:
    names = {" ".join(str(x).lower().split()) for x in (c.get("characters") or [])}
    if c.get("other"):
        names.add(" ".join(str(c["other"]).lower().split()))
    return {n for n in names if n}


def same_conversation(a: dict, b: dict, gap: float = 0.3) -> bool:
    """True when b is NOT a separate conversation from a (BiBi Dec 4: never split one conversation, or one sitting,
    into two "scenes"; two scenes = two different PLACES with the lead in a different situation).
    - overlapping / touching windows in the same clip;
    - Gemini says it is not separate;
    - the same place (time-of-day words ignored: day / sunset / later is still the same sitting), from ANY clip,
      whatever the time gap - a real place change is required;
    - the same place label missing on either side (no proof of a place change)."""
    if a["src"] == b["src"] and b["start"] < a["end"] + gap and a["start"] < b["end"] + gap:
        return True
    if a.get("separate") is False or b.get("separate") is False:
        return True
    if same_place(a, b):
        return True
    qa = set(str(a.get("quote") or "").lower().split())
    qb = set(str(b.get("quote") or "").lower().split())
    if qa and qb and len(qa & qb) >= 0.6 * min(len(qa), len(qb)) and min(len(qa), len(qb)) >= 6:
        return True                          # the same lines = the same conversation, whatever the labels say
    return False


def _mmss(x):
    """Gemini sometimes writes 2:43 as 243.0 (MM.SS digits). 243 -> 163.0; None when it cannot be MM:SS."""
    if x is None:
        return None
    whole = int(x)
    sec = whole % 100 + (x - whole)
    if sec >= 60:
        return None
    return (whole // 100) * 60 + sec


def mmss_variant(conv: dict, dur: float) -> dict | None:
    """The same conversation with its times read as MM:SS digits, or None when that reading does not fit the clip
    (both ends must fit and the reading must change something). Every time field is remapped together."""
    s, e = _mmss(conv.get("start")), _mmss(conv.get("end"))
    if s is None or e is None or e - s < CONV_MIN_S or e > dur or abs(s - conv["start"]) < 1.0:
        return None
    out = {**conv, "start": s, "end": e, "times": "mmss"}
    if conv.get("punch_time") is not None:
        out["punch_time"] = _mmss(conv["punch_time"])
    for k in ("list_items", "reaction_shots"):
        out[k] = [t for t in (_mmss(x) for x in conv.get(k) or []) if t is not None]
    if conv.get("object"):
        o = dict(conv["object"])
        o["mention_t"], o["shot_t"] = _mmss(o.get("mention_t")), _mmss(o.get("shot_t"))
        out["object"] = o if o["mention_t"] is not None and o["shot_t"] is not None else None
    return out


def drop_overlaps(convs: list[dict], gap: float = 0.3) -> list[dict]:
    """Keep only SEPARATE conversations (different place / time); the punch conversation wins a clash."""
    keep: list[dict] = []
    for c in sorted(convs, key=lambda c: (not c["is_last"], c["order"])):
        if any(same_conversation(k, c, gap) for k in keep):
            continue
        keep.append(c)
    return sorted(keep, key=lambda c: c["order"])


def lead_ok(conv: dict, lead: str) -> bool:
    """Every conversation must feature the film's lead (BiBi Dec 4). Unknown lead -> accept."""
    lead = " ".join(str(lead or "").lower().split())
    if not lead:
        return True
    names = [" ".join(str(x).lower().split()) for x in conv.get("characters") or []]
    if conv.get("lead_present") is False:
        return False
    if not names:
        return conv.get("lead_present") is not False
    stop = {"the", "a", "an", "of", "mr", "mrs", "ms", "dr", "de", "la", "van", "von"}
    toks = {t for t in lead.split() if len(t) >= 3 and t not in stop}
    return any(n == lead or toks & {t for t in n.split() if t not in stop} for n in names)


def arrange(main: list[dict], extra: list[dict], max_n: int = 3) -> list[dict]:
    """Final play order: the punch conversation last; before it the other good conversations (main source first,
    then extra clips of the same title), at most max_n in total. Places that differ from their neighbour win."""
    pool = list(main)
    for c in extra:
        if not any(same_conversation(k, c) for k in pool):
            pool.append(c)
    if not pool:
        return []
    lasts = [c for c in pool if c["is_last"]]
    last = lasts[0] if lasts else pool[-1]
    rest = [c for c in pool if c is not last]
    picked: list[dict] = []
    for c in rest:
        if len(picked) >= max_n - 1:
            break
        prev = picked[-1] if picked else None
        if prev and same_place(prev, c) and any(x not in picked and not same_place(x, prev) for x in rest if x is not c):
            continue
        picked.append(c)
    order = picked + [last]
    for i, c in enumerate(order):
        c["is_last"] = i == len(order) - 1
    return order


def trim_to_budget(lens: list[float], budget: float = SUM_MAX_S) -> list[float]:
    """Pure: shorten the opening conversations (never the last one) so all fit inside the budget."""
    lens = list(lens)
    over = sum(lens) - budget
    for i in range(len(lens) - 1):
        if over <= 0:
            break
        cut = min(over, max(0.0, lens[i] - 6.0))
        lens[i] -= cut
        over -= cut
    return lens


def plan_inserts(conv: dict, ds: float, length: float, punch_rel: float | None = None) -> list[dict]:
    """Cutaways inside one conversation (the conversation's own audio keeps playing under them):
    - object: the thing they talk about (ref1: the green car), OBJECT_INSERT_S right after it is mentioned;
    - list: when a character lists things, cut to the listener's reaction right after each item
      (speaker on the word, reaction after it = ping-pong).
    ds = source second where the conversation clip starts; returns [{kind, at, dur, src_t}] (at = clip seconds)."""
    out: list[dict] = []
    stop = (punch_rel - 0.15) if punch_rel is not None else length - 0.4   # never cover the punch word

    def free(at, dur):
        return at >= 0.3 and at + dur <= stop and all(at + dur <= o["at"] - 0.1 or at >= o["at"] + o["dur"] + 0.1
                                                      for o in out)
    obj = conv.get("object")
    if obj and obj.get("mention_t") is not None and obj.get("shot_t") is not None:
        at = obj["mention_t"] - ds + 0.3
        st = obj["shot_t"]
        near = ds - OBJECT_NEAR_S <= st <= ds + length + OBJECT_NEAR_S     # a picture that belongs to this line
        if near and free(at, OBJECT_INSERT_S) and not (ds - 0.5 <= st <= ds + length + 0.5 and abs(st - (ds + at)) < 1.0):
            out.append({"kind": "object", "at": round(at, 3), "dur": OBJECT_INSERT_S, "src_t": round(st, 3),
                        "name": obj.get("name", "")})
    # picture must belong to the spoken line: only reactions from this same conversation, never another scene
    reacts = [t for t in conv.get("reaction_shots") or [] if ds - REACTION_NEAR_S <= t <= ds + length + REACTION_NEAR_S]
    items = [t for t in conv.get("list_items") or [] if ds <= t <= ds + length]
    if len(items) >= 2 and reacts:
        k = 0
        for t in items[:MAX_LIST_INSERTS]:
            at = t - ds + 0.35
            if not free(at, LIST_INSERT_S):
                continue
            out.append({"kind": "reaction", "at": round(at, 3), "dur": LIST_INSERT_S,
                        "src_t": round(reacts[k % len(reacts)], 3)})
            k += 1
    return sorted(out, key=lambda o: o["at"])


def weight_lead_shots(shots: list[dict]) -> list[dict]:
    """Ending montage = the SAME lead in different situations (BiBi Dec 4): Gemini shots with the lead get +2
    energy, shots Gemini marks as NOT showing the lead get -3 (other characters / random action sink)."""
    out = []
    for sh in shots or []:
        if not isinstance(sh, dict):
            continue
        en = _f(sh.get("energy"), 6.0)
        if sh.get("lead") is True:
            en = min(10.0, en + 2.0)
        elif sh.get("lead") is False:
            en = max(1.0, en - 3.0)
        out.append({**sh, "energy": en})
    return out


# extra-clip searches for MORE conversations of the same lead, per genre (never trailers)
DIALOGUE_QUERIES = {
    "movies": ["{t} {l} scene", "{t} {l} conversation scene", "{t} {l} famous scene", "{t} {l} best scenes"],
    "web_series": ["{t} {l} scene", "{t} {l} conversation scene", "{t} {l} best moments", "{t} {l} famous scene"],
    "anime": ["{t} {l} english dub scene", "{t} {l} english dub conversation", "{t} {l} best moments english dub",
              "{t} {l} english dub clip"],
    "cartoons": ["{t} {l} scene", "{t} {l} conversation scene", "{t} {l} best moments", "{t} {l} clip"],
    "games": ["{t} {l} cutscene", "{t} {l} cutscenes", "{t} {l} story scene", "{t} {l} dialogue cutscene"],
    "sports": ["{t} {l} team radio", "{t} {l} interview", "{t} {l} radio best moments", "{t} {l} press conference"],
}


def dialogue_queries(title: str, lead: str, genre: str) -> list[str]:
    tpl = DIALOGUE_QUERIES.get(genre) or DIALOGUE_QUERIES["movies"]
    return [" ".join(x.format(t=title, l=lead).split()) for x in tpl]


def structure_facts(conv_meta: list[dict], tl: dict) -> dict:
    """QC facts for the story structure (also written to plan.json)."""
    return {"structure": (f"{len(conv_meta)} separate conversations of the same character" if len(conv_meta) > 1
                          else "1 conversation of the main character (no scene change)") + " -> drop on the last "
                         "punch word -> short same-character montage (no end card)",
            "conversations": len(conv_meta),
            "conversation_starts_s": tl.get("conversation_starts_s"),
            "scene_change_flash_s": tl.get("flash_s"), "scene_change_hard_cut_s": tl.get("hard_cut_s"),
            "intro_montage_s": 0.0, "montage_start_s": tl.get("dialogue_end_s"), "outro_s": tl.get("outro_s"),
            "end_card": "none", "made_by": "none",
            "conversation_places": [c.get("place") for c in conv_meta],
            "conversation_quotes": [c.get("quote", "")[:120] for c in conv_meta]}
