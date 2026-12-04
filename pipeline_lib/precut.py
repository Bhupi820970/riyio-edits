"""riyio 1st (Skywalker-style pre-cut): the box whisper-scans every clip-pool clip once and uploads
<stem>.speech.json to the `precut` release. CI only READS those JSON files (data, never code) to skip
near-silent pool clips before any Gemini call and to try the most talky clips first."""
from __future__ import annotations
import json, os, subprocess, tempfile
from pathlib import Path

RELEASE = "precut"
MIN_SPEECH_S = float(os.environ.get("PRECUT_MIN_SPEECH_S", "20"))
_CACHE: dict | None = None


def _repo() -> str:
    return os.environ.get("REPO") or os.environ.get("GITHUB_REPOSITORY") or "Bhupi820970/riyio-edits"


def load(force: bool = False) -> dict:
    """{clip file name: speech seconds}. Empty dict when the release / gh is not available."""
    global _CACHE
    if _CACHE is not None and not force:
        return _CACHE
    out: dict = {}
    try:
        d = Path(tempfile.mkdtemp(prefix="precut_"))
        subprocess.run(["gh", "release", "download", RELEASE, "--repo", _repo(), "-p", "*.speech.json", "-D", str(d),
                        "--clobber"], capture_output=True, text=True, timeout=300)
        for f in d.glob("*.speech.json"):
            try:
                j = json.loads(f.read_text())
                out[f.name[: -len(".speech.json")] + ".mp4"] = float(j.get("speech_s") or 0)
            except Exception:
                continue
    except Exception as e:
        print("precut: scans not loaded:", repr(e)[:200], flush=True)
    _CACHE = out
    print(f"precut: {len(out)} box speech scan(s) loaded", flush=True)
    return out


def speech_of(file: str, scans: dict | None = None):
    s = load() if scans is None else scans
    return s.get(file)


def filter_sort(entries: list, scans: dict | None = None) -> list:
    """Drop scanned clips with < MIN_SPEECH_S of speech; scanned talky clips first, unscanned after them
    (kept, the old Gemini path still checks them), each group best resolution first."""
    s = load() if scans is None else scans
    keep = []
    for e in entries:
        sp = s.get(e.get("file") or "")
        if sp is not None and sp < MIN_SPEECH_S:
            print(f"precut: skip {e.get('file')} (only {sp:.0f}s speech)", flush=True)
            continue
        keep.append(e)
    def key(e):
        sp = s.get(e.get("file") or "")
        return (0 if sp is not None else 1, -(sp or 0), -(int(e.get("w") or 0) * int(e.get("h") or 0)))
    keep.sort(key=key)
    return keep
