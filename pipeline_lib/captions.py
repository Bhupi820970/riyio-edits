"""Speaker-side caption styles for riyio's Remotion JuraijEdit.

Copied/adapted (read-only) from Bhupi820970/pro-edit:
  - caption_patterns.py : the 15 beside-speaker patterns P01-P15 (riyio already carries the same file)
  - vicestyle.py        : FILLER, clean_word, chunk rules, style_items, render_block line layout,
                          find_faces (OpenCV YuNet), person_boxes, _inter, place_beside, read_frames
Plus "R00" = the RIYIO reference glow look (Playfair serif, coloured glow) on the same placement engine.
Layout is measured here with PIL using the exact font files Remotion loads (remotion/public/fonts),
then Remotion draws text at the computed boxes with word-level reveal (lip sync).
"""
from __future__ import annotations
import os, re, zlib
from pathlib import Path

import caption_patterns as CP

ROOT = Path(__file__).resolve().parent.parent
FONT_DIR = ROOT / "remotion" / "public" / "fonts"
FONTS = {"anton": FONT_DIR / "Anton-Regular.ttf", "playfair": FONT_DIR / "PlayfairDisplay.ttf"}
YUNET_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
             "face_detection_yunet_2023mar.onnx")

FILLER = set("""a an the to of and or but so is are am was were be been i you he she it we they
me him her us them my your his its our their this that these those in on at for with as by
from up out do does did not no yes yeah oh uh um huh hey just got get gonna gotta will would
can could should there here what who how why when where if then than all some kind""".split())

RED, ORANGE, PINK, GREEN, BLUE, YELLOW = (244, 63, 94), (251, 146, 60), (244, 114, 182), (52, 211, 153), (56, 189, 248), (250, 204, 21)
R00 = {"id": "R00", "name": "RIYIO reference glow (serif)", "y": [0.0], "gap": 0.9, "nudge": 0.0, "words": 4,
       "key": .060, "key_long": .052, "filler": .044, "keys": [RED, ORANGE, PINK, GREEN, BLUE, YELLOW],
       "no_face_y": .55, "classic": False, "font": "playfair", "look": "glow", "place": "center"}

STYLES = {"R00": R00}
for _p in CP.PATTERNS:
    STYLES[_p["id"]] = {**_p, "font": "anton", "look": "shadow"}

# fitting styles per Gemini mood; the run rotates inside the list (all 15 styles P01-P15 are used, never R00)
BY_MOOD = {
    "dark_hype": ["P10", "P08", "P14"],
    "cold_sigma": ["P01", "P09", "P06"],
    "epic_cinematic": ["P04", "P12", "P07", "P11"],
    "emotional_romance": ["P03", "P15", "P13"],
    "hype": ["P05", "P02", "P11", "P06"],
}


# Caption style rotation (BiBi Dec 4 14:08: "captions k 12 style h na vo rept na hone chaye har video m alg").
# The real list is 16 styles, not 12: the 15 pro-edit patterns P01-P15 (caption_patterns.py, the same file in
# pro-edit / skywalker-shorts / riyio) + riyio's R00 reference glow. Every video gets a style that has not been used
# since the last full cycle; only after ALL 16 were used does the cycle start again (and never the same style twice
# in a row across the cycle boundary). The mood's preferred styles are tried first among the unused ones, so a mood
# never forces a repeat. History: config/used_caption_styles.json (committed back by the workflow, like songs).
# CAPTION_STYLE=<id> still forces one style (debug only).
# BiBi Dec 4 14:3x (t611u): "Isko hata ye na aana chaye" -> R00 (serif glow) must NEVER be picked again. Its definition
# stays only so old plans still load; nothing can select it (rotation, mood lists, old history, CAPTION_STYLE force).
BANNED_STYLES = frozenset({"R00"})
ROTATION = [p["id"] for p in CP.PATTERNS if p["id"] not in BANNED_STYLES]     # P01-P15 = 15 styles
USED_STYLES = Path("config/used_caption_styles.json")
USED_STYLES_KEEP = 200


def load_style_state(path: Path = USED_STYLES) -> dict:
    """{"cycle": [styles used in the running cycle, oldest first], "history": [every style used, capped]}."""
    import json
    try:
        d = json.loads(Path(path).read_text())
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}
    cyc = [x for x in d.get("cycle") or [] if isinstance(x, str) and x in ROTATION]
    hist = [x for x in d.get("history") or [] if isinstance(x, str) and x in ROTATION]
    return {"cycle": list(dict.fromkeys(cyc)), "history": hist}


def next_style_id(mood: str, state: dict, seed: str = "", rotation: list[str] | None = None) -> str:
    """A style not used in the running cycle (mood-preferred first). A full cycle starts again, never with the
    style used last."""
    rot = [s for s in (rotation or ROTATION) if s not in BANNED_STYLES]
    cyc = [x for x in state.get("cycle") or [] if x in rot]
    hist = [x for x in state.get("history") or [] if x in rot]
    unused = [s for s in rot if s not in cyc]
    if not unused:
        unused = [s for s in rot if not hist or s != hist[-1]]
    pref = [s for s in BY_MOOD.get(mood or "", []) if s in unused]
    if pref:
        return pref[0]
    return unused[zlib.crc32(seed.encode()) % len(unused)]


def advance(state: dict, sid: str, rotation: list[str] | None = None) -> dict:
    rot = rotation or ROTATION
    cyc = [x for x in state.get("cycle") or [] if x in rot]
    if sid in cyc or len(cyc) >= len(rot):
        cyc = []                                   # the cycle is complete: this style opens the next one
    return {"cycle": cyc + [sid], "history": ((state.get("history") or []) + [sid])[-USED_STYLES_KEEP:]}


def pick_style(mood: str, seed: str = "", state: dict | None = None) -> dict:
    forced = os.environ.get("CAPTION_STYLE", "").strip().upper()
    if forced in STYLES and forced not in BANNED_STYLES:
        return STYLES[forced]
    sid = next_style_id(mood, load_style_state() if state is None else state, seed)
    if sid in BANNED_STYLES:                       # can not happen; belt and braces so R00 never ships
        sid = ROTATION[0]
    return STYLES[sid]


def mark_style_used(sid: str, path: Path = USED_STYLES) -> dict:
    """Record the style of a finished edit (committed back by the workflow, like config/used_songs.json)."""
    import json
    if sid not in ROTATION:
        return load_style_state(path)
    st = advance(load_style_state(path), sid)
    Path(path).write_text(json.dumps(st, indent=1) + "\n")
    return st


def clean_word(w: str) -> str:
    return re.sub(r"[^A-Za-z0-9'?!.,]", "", w).upper().rstrip(".,")


_FONT_CACHE: dict = {}


def _font(name: str, size: int):
    from PIL import ImageFont
    key = (name, size)
    if key not in _FONT_CACHE:
        f = ImageFont.truetype(str(FONTS[name]), size)
        if name == "playfair":
            try:
                f.set_variation_by_axes([800])
            except Exception:
                pass
        _FONT_CACHE[key] = f
    return _FONT_CACHE[key]


# Caption text sizes on the 1080x1350 frame, matched to the reference edits (ref1/ref2: caption cap height
# ~5-6% of the frame, ~45-70 px keys on 1080 wide). Never bigger than this, never unreadably small.
SIZE_LIMITS = {"filler": (34, 60), "key": (52, 96), "punch": (64, 112)}
BASE_FRAC = 0.62      # size_h = W * BASE_FRAC -> pro-edit key .098 ~ 66 px
WORDS_SCALE = {1: 1.22, 2: 1.1, 3: 1.0}   # fewer words -> bigger, 4 words -> 0.92


def clamp_size(px: float, kind: str) -> int:
    lo, hi = SIZE_LIMITS[kind]
    return int(min(max(px, lo), hi))


def free_width(main, pat, W: int) -> float:
    """Width available beside the speaker's face (pro-edit puts the caption next to the speaker)."""
    margin = W * 0.05
    if not main:
        return W * 0.62
    fx = (main[0] + main[2]) / 2 * W
    fw = (main[2] - main[0]) * W
    right = W - margin - (fx + fw * pat["gap"])
    left = fx - fw * pat["gap"] - margin
    return max(W * 0.38, min(W * 0.62, max(left, right)))


def style_items(ch: list[dict], pat: dict, size_h: float, color_i: int, punch_i: int | None):
    """pro-edit style_items: filler words small + white, key words big + next palette colour."""
    items = []
    for w in ch:
        t = clean_word(w["word"])
        base = re.sub(r"[^a-z']", "", t.lower())
        is_punch = punch_i is not None and w.get("i") == punch_i
        if not t:
            continue
        if (base in FILLER or len(base) <= 2) and not is_punch:
            items.append({"t": t, "c": "#FFFFFF", "size": clamp_size(size_h * pat["filler"], "filler"), "small": True,
                          "s": w["s"], "e": w["e"]})
        else:
            col = (255, 46, 60) if is_punch else tuple(pat["keys"][color_i % len(pat["keys"])])
            color_i += 1
            size = clamp_size(size_h * (pat["key"] if len(base) <= 8 else pat["key_long"]) * (1.25 if is_punch else 1.0),
                              "punch" if is_punch else "key")
            items.append({"t": t, "c": "#%02X%02X%02X" % col, "size": size, "small": False, "s": w["s"], "e": w["e"],
                          "punch": is_punch})
    return items, color_i


def layout_block(items: list[dict], font: str, look: str):
    """pro-edit render_block geometry: consecutive small words share a line, big words get their own."""
    lines, cur, cur_small = [], [], None
    for it in items:
        if cur and (not it["small"] or not cur_small):
            lines.append(cur)
            cur = []
        cur.append(it)
        cur_small = it["small"]
    if cur:
        lines.append(cur)
    out = []
    for ln in lines:
        widths, lh = [], 0
        for it in ln:
            bb = _font(font, it["size"]).getbbox(it["t"])
            widths.append(bb[2] - bb[0])
            lh = max(lh, bb[3])
        sp = int(max(it["size"] for it in ln) * 0.25)
        out.append({"words": ln, "w": sum(widths) + sp * (len(ln) - 1), "h": lh, "sp": sp})
    pad = 40 if look == "glow" else 24
    bw = max(l["w"] for l in out) + pad * 2
    bh = sum(l["h"] for l in out) + 6 * (len(out) - 1) + pad * 2
    return out, bw, bh, pad


# ---------- faces (pro-edit find_faces / person_boxes / _inter) ----------
_FACE = None


def _detector():
    global _FACE
    if _FACE is None:
        import cv2
        mp = ROOT / "models" / "face_detection_yunet_2023mar.onnx"
        if not mp.exists():
            mp.parent.mkdir(exist_ok=True)
            import urllib.request
            urllib.request.urlretrieve(YUNET_URL, mp)
        _FACE = cv2.FaceDetectorYN.create(str(mp), "", (640, 360), 0.55)
    return _FACE


def find_faces(frame_bgr) -> list[tuple]:
    import cv2
    det = _detector()
    h, w = frame_bgr.shape[:2]
    sc = 640 / w
    small = cv2.resize(frame_bgr, (640, int(h * sc)))
    det.setInputSize((small.shape[1], small.shape[0]))
    _, faces = det.detect(small)
    if faces is None:
        return []
    sw, sh = small.shape[1], small.shape[0]
    return [(float(f[0] / sw), float(f[1] / sh), float((f[0] + f[2]) / sw), float((f[1] + f[3]) / sh)) for f in faces]


def read_frames(video: Path, idxs: set[int]) -> dict:
    import cv2
    out, cap = {}, cv2.VideoCapture(str(video))
    last = max(idxs) if idxs else -1
    fi = 0
    while fi <= last:
        if not cap.grab():
            break
        if fi in idxs:
            ok, fr = cap.retrieve()
            if ok:
                out[fi] = fr
        fi += 1
    cap.release()
    return out


def _inter(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return float(w * h) if w > 0 and h > 0 else 0.0


def person_boxes(faces, W, H):
    out = []
    for x0, y0, x1, y1 in faces:
        X0, Y0, X1, Y1 = x0 * W, y0 * H, x1 * W, y1 * H
        fw, fh = X1 - X0, Y1 - Y0
        out.append((X0 - 0.25 * fw, Y0 - 0.25 * fh, X1 + 0.25 * fw, Y1 + 0.25 * fh))
    return out


def place_beside(bw, bh, pat, step, faces, main, W, H, band, alt):
    """pro-edit place_beside: beside the speaker, away from the face, mirrored/shifted so no face is covered.
    band = (top, bottom) of the movie picture, captions stay inside it."""
    margin = int(W * 0.05)
    top, bot = band
    dy = pat["y"][step % len(pat["y"])]
    cands = []
    if main:
        fx = (main[0] + main[2]) / 2 * W
        fw = (main[2] - main[0]) * W
        fh = (main[3] - main[1]) * H
        fy = (main[1] + main[3]) / 2 * H
        side = "right" if fx < W / 2 else "left"
        for sd in (side, "left" if side == "right" else "right"):
            for ddy in (dy, dy - 0.7, dy + 0.7, 0.0):
                x = int(min(fx + fw * pat["gap"], W - margin - bw)) if sd == "right" else int(max(fx - fw * pat["gap"] - bw, margin))
                cx = x + bw / 2
                x += int(pat["nudge"] * W * (1 if cx < W / 2 else -1))
                y = int(fy + ddy * fh - bh * 0.5)
                cands.append((x, y, "left" if sd == "right" else "right", "beside" if sd == side else "beside-mirror"))
    else:
        sd = "left" if alt % 2 == 0 else "right"
        for s2 in (sd, "right" if sd == "left" else "left"):
            x = margin if s2 == "left" else W - margin - bw
            y = int(top + (bot - top) * pat["no_face_y"] - bh / 2)
            cands.append((x, y, "left" if s2 == "left" else "right", f"noface-{s2}"))
    best = None
    for x, y, align, zone in cands:
        y = max(top, min(y, bot - bh))
        x = max(margin // 2, min(x, W - bw - margin // 2))
        box = (x + 12, y + 12, x + bw - 12, y + bh - 12)
        ov = int(sum(_inter(box, pb) for pb in person_boxes(faces, W, H)))
        if best is None or ov < best[3]:
            best = (x, y, align, ov, zone)
        if ov == 0:
            break
    return best


def place_center(bw, bh, pat, faces, main, W, H, band):
    """ref1/ref2 placement: horizontally centred on the speaker, at chin / upper-chest height (just under the
    face), or mid-picture when no face is found. Moves above the face / to picture centre if it would cover one."""
    margin = int(W * 0.05)
    top, bot = band
    cands = []
    if main:
        fx = (main[0] + main[2]) / 2 * W
        fh = (main[3] - main[1]) * H
        cx = min(max(fx, margin + bw / 2), W - margin - bw / 2)
        cands.append((int(cx - bw / 2), int(main[3] * H + 0.3 * fh), "center-chin"))   # clear of the padded face box
        cands.append((int(W / 2 - bw / 2), int(top + (bot - top) * pat["no_face_y"] - bh / 2), "center-mid"))
        cands.append((int(cx - bw / 2), int(main[1] * H - 0.1 * fh - bh), "center-above"))
    else:
        cands.append((int(W / 2 - bw / 2), int(top + (bot - top) * pat["no_face_y"] - bh / 2), "center-noface"))
    best = None
    for x, y, zone in cands:
        y = max(top, min(y, bot - bh))
        x = max(margin // 2, min(x, W - bw - margin // 2))
        box = (x + 12, y + 12, x + bw - 12, y + bh - 12)
        ov = int(sum(_inter(box, pb) for pb in person_boxes(faces, W, H)))
        if best is None or ov < best[3]:
            best = (x, y, "center", ov, zone)
        if ov == 0:
            break
    return best


def face_free_spot(bw, bh, faces, W, H, band):
    """Never on a face (BiBi Dec 4 14:19): when the style's own spots all touch a face, scan the picture for a spot
    that touches none (both sides, top to bottom), then the strip just under the picture (outside the movie
    picture, so it can never cover a face). (x, y, align, overlap, zone) or None."""
    margin = int(W * 0.05)
    top, bot = band
    boxes = person_boxes(faces, W, H)
    xs = [margin // 2, int(W / 2 - bw / 2), W - bw - margin // 2]
    step = max(12, int(bh / 3))
    ys = list(range(int(top), int(max(top, bot - bh)) + 1, step)) or [int(top)]
    for y in ys:
        for x, align in zip(xs, ("left", "center", "right")):
            box = (x + 12, y + 12, x + bw - 12, y + bh - 12)
            if not any(_inter(box, pb) for pb in boxes):
                return (x, y, align, 0, "facefree-scan")
    y = int(max([bot + 8] + [pb[3] + 4 for pb in boxes]))
    if y + bh <= H - 8:
        x = int(W / 2 - bw / 2)
        box = (x + 12, y + 12, x + bw - 12, y + bh - 12)
        ov = int(sum(_inter(box, pb) for pb in boxes))
        return (x, y, "center", ov, "under-picture")
    return None


def build_events(groups: list[dict], punch_i: int | None, pat: dict, dialogue_video: Path,
                 W: int, H: int, band: tuple, fps: int) -> tuple[list[dict], dict]:
    """groups: [{'start','end','words':[{word,s,e,i}]}] -> Remotion caption events with x/y/lines."""
    size_h = W * BASE_FRAC  # sized to the frame width like the reference edits (old: ~H -> 150 px, too big)
    need = set()
    for g in groups:
        f0, f1 = int(round(g["start"] * fps)), int(round(g["end"] * fps))
        need |= {f0, (f0 + f1) // 2, max(f0, f1 - 1)}
    faces_at, face_ok = {}, True
    try:
        frames = read_frames(dialogue_video, need)
        faces_at = {fi: find_faces(fr) for fi, fr in frames.items()}
    except Exception as e:
        face_ok = False
        print("FACE detection unavailable, using no-face placement:", repr(e)[:200], flush=True)
    events, color_i, alt, zones = [], 0, 0, {}
    for n, g in enumerate(groups):
        f0, f1 = int(round(g["start"] * fps)), int(round(g["end"] * fps))
        fset = []
        for fi in (f0, (f0 + f1) // 2, max(f0, f1 - 1)):
            fset += faces_at.get(fi, [])
        mid = faces_at.get((f0 + f1) // 2, []) or faces_at.get(f0, [])
        main = max(mid, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])) if mid else None
        nwords = len([w for w in g["words"] if clean_word(w["word"])])
        ci0, k = color_i, WORDS_SCALE.get(nwords, 0.92)
        avail = W * 0.8 if pat.get("place") == "center" else free_width(main, pat, W)
        while True:  # pro-edit proportions; shrink (down to the readable minimum) until it fits beside the speaker
            items, color_i = style_items(g["words"], pat, size_h * k, ci0, punch_i)
            if not items:
                break
            lines, bw, bh, pad = layout_block(items, pat["font"], pat["look"])
            if (bh <= 0.6 * (band[1] - band[0]) and bw <= avail) or k < 0.7:
                break
            k *= 0.93
        if not items:
            continue
        if pat.get("place") == "center":
            x, y, align, ov, zone = place_center(bw, bh, pat, fset, main, W, H, band)
        else:
            x, y, align, ov, zone = place_beside(bw, bh, pat, n, fset, main, W, H, band, alt)
        kk = k
        while ov > 0:       # the style's spots touch a face: a face-free spot, smaller if needed - never on a face
            spot = face_free_spot(bw, bh, fset, W, H, band)
            if spot and spot[3] == 0:
                x, y, align, ov, zone = spot
                break
            if kk < 0.6:
                break
            kk *= 0.88
            items, color_i = style_items(g["words"], pat, size_h * kk, ci0, punch_i)
            lines, bw, bh, pad = layout_block(items, pat["font"], pat["look"])
            if pat.get("place") == "center":
                x, y, align, ov, zone = place_center(bw, bh, pat, fset, main, W, H, band)
            else:
                x, y, align, ov, zone = place_beside(bw, bh, pat, n, fset, main, W, H, band, alt)
        if not main:
            alt += 1
        zones[zone.split("-")[0]] = zones.get(zone.split("-")[0], 0) + 1
        events.append({"start": g["start"], "end": g["end"], "x": x, "y": y, "w": bw, "h": bh, "pad": pad,
                       "align": align, "zone": zone, "overlap": ov,
                       "punch": any(it.get("punch") for it in items),
                       "lines": [{"h": l["h"], "sp": l["sp"],
                                  "words": [{"t": it["t"], "c": it["c"], "size": it["size"], "s": round(it["s"], 3)}
                                            for it in l["words"]]} for l in lines]})
    return events, {"faces": face_ok, "zones": zones}


def watermark_size(text: str, W: int, frac: float = 0.07) -> int:
    """Anton font size whose text width is ~7% of the frame width (VICE CARTEL mark look)."""
    size = 10
    for s in range(10, 120):
        bb = _font("anton", s).getbbox(text)
        if bb[2] - bb[0] > W * frac:
            break
        size = s
    return size
