"""Captions = what a character SAYS, never song lyrics (BiBi Nov 24: "caption m song ka aa gya kisi character ka nhi").

Root cause of that demo: the dialogue window landed on a stretch of the source where the film's own soundtrack is
a sung song (Mockingjay "The Hanging Tree"), and whisper transcribed the sung lyrics as if they were dialogue.
These helpers decide whether a transcribed window is real spoken dialogue and strip lyric / out-of-window words.
"""
from __future__ import annotations
import re

LYRIC_MARK = re.compile(r"[\u266a\u266b\u266c\u266f]|\b(singing|sings|vocali[sz]ing|humming|lyrics|chanting)\b", re.I)
STOP = set("""a an the to of and or but so is are am was were be been i you he she it we they me him her us them my
your his its our their this that these those in on at for with as by from up out do does did not no yes yeah oh uh um
just got get will would can could should there here what who how why when where if then than all im youre dont its
thats ill ive id""".split())

QUOTE_MIN_OVERLAP = 0.30     # share of Gemini's quoted dialogue words that whisper must also hear
REPEAT_MAX = 0.30            # share of words inside immediately repeated 2-4 word phrases ("are you, are you")
REPEAT_HARD = 0.8          # this much repetition is a chorus even when it matches the quote
SPAN_MAX = 0.40              # share of words inside a span Gemini marked as sung vocals


def tokens(text: str) -> list[str]:
    return [t for t in re.sub(r"[^a-z0-9' ]", " ", (text or "").lower().replace("\u2019", "'")).replace("'", "").split() if t]


def content(toks: list[str]) -> list[str]:
    return [t for t in toks if t not in STOP and len(t) > 1]


def words_text(words: list[dict]) -> str:
    return " ".join(str(w.get("word", "")) for w in words)


def quote_overlap(words: list[dict], quote: str) -> float | None:
    """Share of the quote's content words that whisper also heard. None = no usable quote."""
    q = set(content(tokens(quote)))
    if len(q) < 3:
        return None
    heard = set(content(tokens(words_text(words))))
    return len(q & heard) / len(q)


def repetition_score(words: list[dict]) -> float:
    """Share of words that sit in a 2-4 word phrase repeated right after itself (sung hooks repeat; talk rarely)."""
    t = tokens(words_text(words))
    hit = [False] * len(t)
    for n in (2, 3, 4):
        for i in range(len(t) - 2 * n + 1):
            if t[i:i + n] == t[i + n:i + 2 * n] and len(set(t[i:i + n])) > 1:   # "no no no no" is talk
                for k in range(i, i + 2 * n):
                    hit[k] = True
    # the same line sung again a bit later (chorus): 4+ word phrase seen twice
    for i in range(len(t) - 3):
        g = t[i:i + 4]
        for j in range(i + 4, len(t) - 3):
            if t[j:j + 4] == g:
                for k in list(range(i, i + 4)) + list(range(j, j + 4)):
                    hit[k] = True
    return (sum(hit) / len(t)) if t else 0.0


def clean_spans(spans) -> list[tuple[float, float]]:
    out = []
    for sp in spans or []:
        try:
            a, b = (float(sp[0]), float(sp[1])) if isinstance(sp, (list, tuple)) else (float(sp["start"]), float(sp["end"]))
        except Exception:
            continue
        if b > a:
            out.append((a, b))
    return out


def in_spans(t: float, spans: list[tuple[float, float]]) -> bool:
    return any(a - 0.2 <= t <= b + 0.2 for a, b in spans)


def lyric_reasons(words: list[dict], window_start: float = 0.0, quote: str = "",
                  song_spans=None, check_quote: bool = True) -> list[str]:
    """Why this transcribed window looks like song lyrics / not the character's dialogue ([] = real dialogue).
    words: whisper words relative to window_start; song_spans: absolute source seconds of sung vocals."""
    if not words:
        return []
    why = []
    marks = sum(1 for w in words if LYRIC_MARK.search(str(w.get("word", ""))))
    if marks:
        why.append(f"whisper marked {marks} word(s) as music / singing")
    spans = clean_spans(song_spans)
    inside = 0
    if spans:
        inside = sum(1 for w in words if in_spans(window_start + (w["s"] + w["e"]) / 2, spans))
        if inside / len(words) >= SPAN_MAX:
            why.append(f"{inside}/{len(words)} words inside the source's sung-song part")
    rep = repetition_score(words)
    if rep >= REPEAT_MAX and len(words) >= 6:
        # Dec 5 (Fight Club "homework"): a scripted speech that repeats its own line ("you're going to start a
        # fight...") is dialogue, not lyrics, when the director's quote is what Whisper hears and nothing else
        # points to a song (no music marks, no sung span). Heavy repetition (>= REPEAT_HARD) still drops it.
        ov_q = quote_overlap(words, quote) if quote else None
        spoken = (ov_q is not None and ov_q >= QUOTE_MIN_OVERLAP and not marks and not
                  (spans and inside / len(words) > 0) and rep < REPEAT_HARD)
        if not spoken:
            why.append(f"repeated lyric-like phrases ({rep:.0%} of words)")
    if check_quote:
        ov = quote_overlap(words, quote)
        if ov is not None and ov < QUOTE_MIN_OVERLAP:
            why.append(f"words do not match the scene's spoken lines (overlap {ov:.0%})")
    return why


MIN_SPEECH_WPS = 0.2         # under 1 word per 5s is no spoken conversation (silence / music)


def speech_reasons(words: list[dict], window_len: float, min_words: int = 4) -> list[str]:
    """Why a transcribed window is not spoken dialogue at all (no speech / too little speech). [] = speech."""
    if len(words) < min_words:
        return [f"only {len(words)} spoken word(s)"]
    if window_len > 0 and len(words) / window_len < MIN_SPEECH_WPS:
        return [f"almost no speech ({len(words)} words in {window_len:.0f}s)"]
    return []


# BiBi Dec 4 14:08 (run 47290970787, How to Train Your Dragon): a 29.7s "conversation" had only 7 words -
# "Chief" ... 4.5s ... "I don't have any more" ... 21.7s of dragon noises ... "Thanks". It passed the old density
# floor (7 words / 31s = 0.23 > 0.2) and looked like one word, random sounds, one word. A scene must be REAL spoken
# lines: speech is cut into runs at every pause longer than MAX_SPEECH_GAP_S, and a conversation is only the one
# run that carries real lines (enough words); one-word fragments with noise / music between them are never a scene.
MAX_SPEECH_GAP_S = 3.0       # longer silence / non-speech inside a conversation = not one continuous exchange
MIN_RUN_WORDS = 5            # a usable conversation run has at least this many spoken words


def speech_runs(words: list[dict], max_gap: float = MAX_SPEECH_GAP_S) -> list[list[dict]]:
    """Words split into continuous speech runs (a new run after every pause > max_gap seconds)."""
    runs: list[list[dict]] = []
    for w in words:
        if runs and w["s"] - runs[-1][-1]["e"] <= max_gap:
            runs[-1].append(w)
        else:
            runs.append([w])
    return runs


def pick_speech_run(words: list[dict], min_words: int = MIN_RUN_WORDS, keep_end: bool = False,
                    punch_rel: float | None = None, max_gap: float = MAX_SPEECH_GAP_S):
    """(run, reason). The continuous spoken run to use as the conversation, or (None, why) when there is only
    fragments. keep_end: the run that ends the window (an extension keeps its own last lines). Otherwise the run
    holding the punch moment when it is a real run, else the run with the most words (later wins a tie)."""
    runs = speech_runs(words, max_gap)
    if not runs:
        return None, "no speech"
    sizes = [len(r) for r in runs]
    if keep_end:
        r = runs[-1]
        return (r, "") if len(r) >= min_words else (None, f"last lines are a fragment ({sizes} words per run)")
    good = [r for r in runs if len(r) >= min_words]
    if not good:
        return None, f"only fragments of speech ({sizes} words per run, pauses > {max_gap:.0f}s between them)"
    if punch_rel is not None:
        hit = [r for r in good if r[0]["s"] - 0.5 <= punch_rel <= r[-1]["e"] + 1.0]
        if hit:
            return hit[-1], ""
    best = max(len(r) for r in good)
    return [r for r in good if len(r) == best][-1], ""


def max_inner_gap(words: list[dict]) -> float:
    return max((b["s"] - a["e"] for a, b in zip(words, words[1:])), default=0.0)


def locate_quote(words: list[dict], quote: str, length: float) -> tuple[float, float] | None:
    """Where in a longer transcription Gemini's quoted line really is: (start s relative to the words, overlap)
    of the `length`-second stretch whose words cover most of the quote's content words. None = no usable quote."""
    q = set(content(tokens(quote)))
    if len(q) < 3 or not words:
        return None
    best = (words[0]["s"], 0.0)
    for i, w in enumerate(words):
        heard = set()
        for x in words[i:]:
            if x["s"] > w["s"] + length:
                break
            heard |= set(content(tokens(str(x.get("word", "")))))
        ov = len(q & heard) / len(q)
        if ov > best[1] + 1e-9:
            best = (w["s"], ov)
    return best


def song_ngrams(song_meta: dict | None) -> set[tuple[str, ...]]:
    """2-gram+ phrases of the chosen song's title / lyrics (catalog 'title' and optional 'lyrics')."""
    out: set[tuple[str, ...]] = set()
    if not song_meta:
        return out
    for field in ("title", "lyrics"):
        t = tokens(str(song_meta.get(field) or ""))
        for n in (2, 3):
            for i in range(len(t) - n + 1):
                g = tuple(t[i:i + n])
                if content(list(g)):
                    out.add(g)
    return out


def filter_words(words: list[dict], end_s: float, window_start: float = 0.0, song_spans=None,
                 song_meta: dict | None = None) -> tuple[list[dict], list[str]]:
    """Keep only words that can be a character's line: inside the dialogue section (0..end_s), not inside a sung
    span, not music-marked, not part of a 2-3 word run that matches the chosen song's title / lyrics."""
    spans = clean_spans(song_spans)
    grams = song_ngrams(song_meta)
    toks = [(tokens(str(w.get("word", ""))) or [""])[0] for w in words]
    drop = set()
    for n in (2, 3):
        for i in range(len(toks) - n + 1):
            if tuple(toks[i:i + n]) in grams:
                drop.update(range(i, i + n))
    kept, dropped = [], []
    for i, w in enumerate(words):
        reason = ""
        if w["s"] < -0.05 or w["e"] > end_s + 0.05:
            reason = "outside dialogue"
        elif LYRIC_MARK.search(str(w.get("word", ""))):
            reason = "music mark"
        elif spans and in_spans(window_start + (w["s"] + w["e"]) / 2, spans):
            reason = "sung part"
        elif i in drop:
            reason = "song title/lyrics"
        if reason:
            dropped.append(f"{w.get('word')}({reason})")
        else:
            kept.append(w)
    return kept, dropped


def captions_in_window(events: list[dict], end_s: float) -> list[dict]:
    """Caption events never start before the dialogue or run into the montage (times relative to dialogue start)."""
    out = []
    for ev in events:
        if ev.get("start", 0) >= end_s or ev.get("end", 0) <= 0:
            continue
        out.append({**ev, "start": max(0.0, ev["start"]), "end": min(end_s, ev["end"])})
    return out
