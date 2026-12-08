"""BiBi Dec 4 (failed run 47302709939): RapidAPI 5xx retry + key rotation, trailer titles skipped before download,
no channel blocklist for a trailer, Gemini 403-billing keys never called twice, clear stop when every key is 403."""
import io, json, sys, urllib.error
from pathlib import Path
try:
    import pytest
except ImportError:          # CI first runs each file as a plain script; this file runs in the pytest step after it
    if __name__ == "__main__":
        print("test_run_resilience: pytest-only file, runs in the pytest step")
        sys.exit(0)
    raise

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline_lib import sourcing as S, channel_blocklist as CB, gemini_brain as G


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http(code):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b"err"))


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(S, "_sleep", lambda s: None)
    monkeypatch.setattr(S, "_DEAD", set())
    monkeypatch.setattr(S, "_CUR", 0)
    monkeypatch.setattr(S, "_keys", lambda: [(1, "k1"), (2, "k2")])


def test_rapid_500_is_retried_then_succeeds(monkeypatch):
    calls = []

    def fake(req, timeout=0):
        calls.append(req.headers.get("X-rapidapi-key"))
        if len(calls) < 3:
            raise _http(500)
        return _Resp(json.dumps({"ok": 1}).encode())
    monkeypatch.setattr(S.urllib.request, "urlopen", fake)
    assert S._rapid_get("/search", {"q": "x"}) == {"ok": 1}
    assert len(calls) == 3


def test_rapid_500_rotates_to_next_key(monkeypatch):
    seen = []

    def fake(req, timeout=0):
        k = req.headers.get("X-rapidapi-key")
        seen.append(k)
        if k == "k1":
            raise _http(503)
        return _Resp(b'{"ok": 2}')
    monkeypatch.setattr(S.urllib.request, "urlopen", fake)
    assert S._rapid_get("/search", {"q": "x"}) == {"ok": 2}
    assert "k2" in seen and seen.count("k1") == len(S.RETRY_WAITS) + 1


def test_rapid_all_5xx_raises_transient_not_exhausted(monkeypatch):
    monkeypatch.setattr(S.urllib.request, "urlopen", lambda req, timeout=0: (_ for _ in ()).throw(_http(500)))
    with pytest.raises(S.RapidTransient):
        S._rapid_get("/search", {"q": "x"})
    assert not S._DEAD          # a 500 never kills a key


def test_rapid_timeout_retried(monkeypatch):
    n = []

    def fake(req, timeout=0):
        n.append(1)
        if len(n) == 1:
            raise TimeoutError("timed out")
        return _Resp(b"{}")
    monkeypatch.setattr(S.urllib.request, "urlopen", fake)
    assert S._rapid_get("/x", {}) == {}


def test_search_retries_after_transient(monkeypatch):
    n = []

    def fake(q):
        n.append(q)
        if len(n) == 1:
            raise S.RapidTransient("500")
        return []
    monkeypatch.setattr(S, "rapid_search", fake)
    S.search_candidates(["anything"])
    assert len(n) == 2


def test_download_retries_conversion_timeout_on_next_key(monkeypatch, tmp_path):
    out = tmp_path / "s.mp4"
    tries = []

    def fake(url, o, fmt="1080"):
        tries.append(fmt)
        if len(tries) == 1:
            raise S.RapidAPIError("conversion timeout")
        o.write_bytes(b"x")
        return {"fmt": fmt}
    monkeypatch.setattr(S, "rapid_download", fake)
    info = S.download_url("https://youtu.be/a", out)
    assert info and tries == ["1080", "1080"]


@pytest.mark.parametrize("t", ["Marvel's Spider-Man 2 - Be Greater. Together. Trailer I PS5 Games",
                               "Oppenheimer | New Trailer", "Dune Part Two - Official Teaser", "Batman TV Spot",
                               "GTA 6 promo", "Gameplay reveal (Not Actual Gameplay)"])
def test_trailer_titles_skipped(t):
    assert S.is_trailer_title(t)
    assert S.skip_content_reason({"title": t, "channel": "Some Channel"})


@pytest.mark.parametrize("t", ["Gladiator - Are You Not Entertained scene", "The Promotion movie clip",
                               "Interstellar docking scene 4K"])
def test_real_scenes_not_trailers(t):
    assert not S.is_trailer_title(t)


def test_trailer_reject_never_blocklists_channel(monkeypatch, tmp_path):
    monkeypatch.setattr(CB, "PATH", tmp_path / "rc.json")
    assert not CB.learn("PlayStation", "Gemini Pass 1 rejected: game trailer with ESRB rating logo and "
                        "'Not Actual Gameplay' text overlays", "Spider-Man 2 Trailer")
    assert not CB.is_blocked("PlayStation")
    assert CB.learn("FanEdits4K", "burned-in subtitles and channel watermark", "scene")   # real faults still learn


def test_playstation_not_in_blocklist():
    assert "playstation" not in json.loads(CB.PATH.read_text())["channels"]


class _Models:
    def __init__(self, log, key, behave):
        self.log, self.key, self.behave = log, key, behave

    def generate_content(self, model, contents, config):
        self.log.append((self.key, model))
        r = self.behave(self.key, model)
        if isinstance(r, Exception):
            raise r

        class R:
            text = '{"ok": true}'
        return R()


def _fake_genai(monkeypatch, behave, log):
    class Client:
        def __init__(self, api_key):
            self.models = _Models(log, api_key, behave)

    class T:
        @staticmethod
        def GenerateContentConfig(**k):
            return k

        @staticmethod
        def HttpOptions(**k):
            return k
    monkeypatch.setattr(G, "genai", type("g", (), {"Client": Client}))
    monkeypatch.setattr(G, "types", T)
    monkeypatch.setattr(G, "_DEAD_KEYS", set())
    monkeypatch.setattr(G, "_DEAD_MODELS", set())
    monkeypatch.setattr(G, "_DENIED_MODELS", set())
    monkeypatch.setattr(G, "_WORKED", set())
    monkeypatch.setattr(G, "_SEEN_MODELS", set())
    monkeypatch.setattr(G.time, "sleep", lambda s: None)


DENY = RuntimeError("403 PERMISSION_DENIED. Gemini API free tier is not available in your project; set up billing")


def test_gemini_403_key_not_called_again(monkeypatch):
    log = []
    monkeypatch.setattr(G, "KEYS", ["bad", "good"])
    _fake_genai(monkeypatch, lambda k, m: DENY if k == "bad" else None, log)
    mk = lambda c: ([], lambda: None)
    for _ in range(3):
        assert G._generate(mk, "p", G.MODELS, "T")[0] == {"ok": True}
    # each model of the refused key is refused once (real 403), then never asked again this run
    assert sum(1 for k, _ in log if k == "bad") == len(G.MODELS)


def test_gemini_all_403_stops_with_billing_message(monkeypatch):
    log = []
    monkeypatch.setattr(G, "KEYS", ["a", "b"])
    _fake_genai(monkeypatch, lambda k, m: DENY, log)
    with pytest.raises(G.GeminiBillingError, match="billing lagani hogi"):
        G._generate(lambda c: ([], lambda: None), "p", G.MODELS, "T")
    assert len(log) == 2 * len(G.MODELS)


QUOTA = RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota, please check your plan and billing "
                     "details.")


def test_gemini_429_with_billing_text_never_kills_key(monkeypatch):
    # run 47354417952: a 429 whose text says "plan and billing" killed key 2 and stopped the whole run
    log = []
    monkeypatch.setattr(G, "KEYS", ["a"])
    _fake_genai(monkeypatch, lambda k, m: QUOTA if len(log) <= 2 else None, log)
    assert not G._denied(QUOTA)
    assert G._generate(lambda c: ([], lambda: None), "p", G.MODELS, "T")[0] == {"ok": True}
    assert not G._DEAD_KEYS and not G._DENIED_MODELS


def test_gemini_403_on_one_model_keeps_other_models_of_key(monkeypatch):
    log = []
    monkeypatch.setattr(G, "KEYS", ["a"])
    first = G.MODELS[0]
    _fake_genai(monkeypatch, lambda k, m: DENY if m == first else None, log)
    assert G._generate(lambda c: ([], lambda: None), "p", G.MODELS, "T")[0] == {"ok": True}
    assert G._generate(lambda c: ([], lambda: None), "p", G.MODELS, "T")[0] == {"ok": True}
    assert sum(1 for _, m in log if m == first) == 1 and not G._DEAD_KEYS


def test_gemini_no_billing_stop_after_a_model_worked(monkeypatch):
    log = []
    monkeypatch.setattr(G, "KEYS", ["a"])
    state = {"n": 0}

    def behave(k, m):
        state["n"] += 1
        return None if state["n"] == 1 else QUOTA
    _fake_genai(monkeypatch, behave, log)
    G._generate(lambda c: ([], lambda: None), "p", G.MODELS, "T")
    with pytest.raises(RuntimeError) as ei:
        G._generate(lambda c: ([], lambda: None), "p", G.MODELS, "T")
    assert not isinstance(ei.value, G.GeminiBillingError)


def test_extra_search_billing_error_keeps_main_conversation(monkeypatch):
    # 1 real conversation in the main clip + GeminiBillingError on the extra -> extra search ends, no crash
    import run_v2 as R

    def gen():
        yield "x1"
        R._extra_gemini(lambda: (_ for _ in ()).throw(G.GeminiBillingError("all keys 403")))
        yield "never"
    monkeypatch.setattr(R, "_fetch_extra_sources", lambda *a, **k: gen())
    assert list(R.fetch_extra_sources({}, {}, {}, set(), "dialogue")) == ["x1"]

    def gen2():
        R._extra_gemini(lambda: (_ for _ in ()).throw(RuntimeError("PRESCREEN failed: 429 RESOURCE_EXHAUSTED")))
        yield "never"
    monkeypatch.setattr(R, "_fetch_extra_sources", lambda *a, **k: gen2())
    assert list(R.fetch_extra_sources({}, {}, {}, set(), "shots")) == []


def test_gemini_503_busy_backs_off_and_retries(monkeypatch):
    log = []
    monkeypatch.setattr(G, "KEYS", ["a"])
    _fake_genai(monkeypatch, lambda k, m: RuntimeError("503 UNAVAILABLE high demand") if len(log) <= 3 else None, log)
    assert G._generate(lambda c: ([], lambda: None), "p", G.MODELS, "T")[0] == {"ok": True}
    assert not G._DEAD_KEYS


def test_run_v2_counts_only_real_downloads():
    src = (Path(__file__).resolve().parent.parent / "run_v2.py").read_text()
    assert "downloads -= 1" in src and "MAX_DOWNLOADS = 12" in src
    assert "except GeminiBillingError" in src
