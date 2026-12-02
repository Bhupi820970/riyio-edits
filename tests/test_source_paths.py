"""riyio-v2 source selection: default run (no link, no name) never picks X pool clips; an explicit link / X link /
name is tried first and used exclusively when it works; when it cannot be used the run FALLS BACK to the normal
YouTube-only run (never fails, never X); an X link not downloaded yet is still queued for the box;
source_url wins over source_name; Gemini X discovery is off unless RIYIO_X_DISCOVER is on."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import run_v2 as R  # noqa: E402
from pipeline_lib import clip_pool as P  # noqa: E402
from pipeline_lib import x_queue as XQ  # noqa: E402

YT = [{"id": f"yt{i:09d}", "url": f"https://www.youtube.com/watch?v=yt{i:09d}", "state": "ready", "file": f"yt{i}.mp4",
       "genre": "movies", "title": f"yt {i}", "channel": "Movieclips"} for i in range(3)]
XC = [{"id": f"x17{i:08d}", "url": f"https://x.com/NetflixIndia/status/17{i:08d}", "state": "ready", "via": "box-x",
       "file": f"x17{i:08d}.mp4", "genre": "movies", "title": f"x {i}", "channel": "NetflixIndia"} for i in range(4)]
X_LINK = XC[0]["url"]


class Harness:
    """Stubs everything around build_with_candidates; records which URLs would be edited."""

    def __init__(self, pool, accept=(), search=None, channel=None, links=None):
        self.pool, self.accept, self.calls = {"clips": [dict(c) for c in pool]}, set(accept), []
        self.search_queries, self.x_added, self.tried = [], [], set()
        self.search = search or {}
        self.patches = [
            mock.patch.object(R, "_attempt", self._attempt),
            mock.patch.object(R.POOL, "load", lambda *_a, **_k: self.pool),
            mock.patch.object(R.link_queue, "pending", lambda: list(links or [])),
            mock.patch.object(R.link_queue, "used_ids", lambda: set()),
            mock.patch.object(R.channel_source, "candidates", lambda skip: list(channel or [])),
            mock.patch.object(R, "search_candidates", self._search),
            mock.patch.object(R.RES, "taken_ids", lambda: set()),
            mock.patch.object(R.channel_blocklist, "is_blocked", lambda ch: False),
            mock.patch.object(R.XQ, "add", self._xadd),
            mock.patch.object(R, "query_plan", lambda tried: ["q movies 1", "q movies 2"]),
        ]

    def _attempt(self, url, hint, query, used_urls, demo, n, link=False, track=None):
        used_urls.add(url)
        self.calls.append((url, query))
        if url in self.accept:
            return {"url": url, "query": query}
        R.REJECTS.append({"n": n, "query": query, "title": url, "reason": "stub reject"})
        return None

    def _search(self, q, exclude=None):
        self.search_queries.append(q)
        for k, v in self.search.items():
            if q.startswith(k):
                return [dict(x) for x in v if not exclude or x["url"] not in exclude]
        return []

    def _xadd(self, url, genre="trusted", title="", via="ci", path=None):
        self.x_added.append((url, via))
        return True

    def run(self, env):
        base = {k: "" for k in ("SOURCE_URL", "SOURCE_NAME", "FIND", "GENRE", "QUERY")}
        base.update(env)
        for p in self.patches:
            p.start()
        try:
            with mock.patch.dict(os.environ, base), tempfile.TemporaryDirectory() as d:
                cwd = os.getcwd()
                os.chdir(d)
                try:
                    return R.build_with_candidates(self.tried, set(), True)
                finally:
                    os.chdir(cwd)
        finally:
            for p in reversed(self.patches):
                p.stop()
            R.REJECTS.clear()


def _urls(h):
    return [u for u, _ in h.calls]


class DefaultRun(unittest.TestCase):
    def test_pool_skips_x_clips_and_uses_youtube(self):
        for _ in range(10):   # pool order is shuffled: repeat
            h = Harness(XC + YT, accept={c["url"] for c in XC + YT})
            ctx = h.run({})
            self.assertTrue(ctx["url"].startswith("https://www.youtube.com/"), ctx)
            self.assertFalse(any(XQ.is_x(u) for u in _urls(h)))
            self.assertEqual(h.x_added, [])

    def test_only_x_in_pool_goes_on_to_youtube_channels_and_search(self):
        ch = [{"url": "https://www.youtube.com/watch?v=chchchchch1", "title": "t", "channel": "C"}]
        se = {"q movies": [{"url": "https://www.youtube.com/watch?v=sesesesese1", "title": "s", "channel": "S"}]}
        h = Harness(XC, accept={"https://www.youtube.com/watch?v=sesesesese1"}, channel=ch, search=se)
        ctx = h.run({})
        self.assertEqual(ctx["url"], "https://www.youtube.com/watch?v=sesesesese1")
        self.assertEqual(_urls(h), ["https://www.youtube.com/watch?v=chchchchch1", "https://www.youtube.com/watch?v=sesesesese1"])
        self.assertFalse(any(XQ.is_x(u) for u in _urls(h)))

    def test_order_links_then_pool_then_channels_then_search(self):
        link = "https://www.youtube.com/watch?v=lnlnlnlnln1"
        ch = [{"url": "https://www.youtube.com/watch?v=chchchchch1", "title": "t", "channel": "C"}]
        se = {"q movies": [{"url": "https://www.youtube.com/watch?v=sesesesese1", "title": "s", "channel": "S"}]}
        h = Harness(XC + YT[:1], accept=set(), channel=ch, search=se, links=[link])
        with self.assertRaises(RuntimeError):
            h.run({})
        self.assertEqual(_urls(h), [link, YT[0]["url"], ch[0]["url"], se["q movies"][0]["url"]])

    def test_refill_count_ignores_x_clips(self):
        doc = {"refilling": False, "clips": [dict(c) for c in YT] + [dict(c, id=f"x{i:08d}9") for i in range(200)
                                                                      for c in XC[:1]]}
        self.assertEqual(len(P.youtube_usable(doc)), 3)
        self.assertEqual(P.refill_plan(doc), (True, P.TARGET - 3))
        self.assertTrue(P.is_x_clip({"id": "x1234567"}) and P.is_x_clip({"url": "https://twitter.com/a/status/1"}))
        self.assertFalse(P.is_x_clip(YT[0]))


YT_SEARCH = "https://www.youtube.com/watch?v=sesesesese1"
NORMAL = {"q movies": [{"url": YT_SEARCH, "title": "s", "channel": "S"}]}


def _normal_h(accept_extra=(), **kw):
    """Harness whose normal path can succeed: a YouTube pool clip exists, plus X clips that must never be used."""
    return Harness(XC + YT, accept={YT[0]["url"], YT[1]["url"], YT[2]["url"], YT_SEARCH, *accept_extra}, search=NORMAL, **kw)


class XLink(unittest.TestCase):
    def _no_x_used(self, h, allowed=()):
        self.assertFalse([u for u in _urls(h) if XQ.is_x(u) and u not in allowed], _urls(h))

    def test_ready_x_clip_is_used_exclusively(self):
        h = _normal_h(accept_extra={X_LINK})
        ctx = h.run({"SOURCE_URL": X_LINK + "?s=20"})
        self.assertEqual(ctx["url"], X_LINK)
        self.assertEqual(_urls(h), [X_LINK])

    def test_ready_x_clip_rejected_falls_back_to_normal_youtube(self):
        h = _normal_h()
        ctx = h.run({"SOURCE_URL": X_LINK})
        self.assertEqual(_urls(h)[0], X_LINK)
        self.assertTrue(ctx["url"].startswith("https://www.youtube.com/"), ctx)
        self._no_x_used(h, allowed={X_LINK})

    def test_x_link_not_in_pool_is_queued_then_falls_back(self):
        new = "https://twitter.com/Marvel/status/1999999999/video/1"
        h = _normal_h()
        ctx = h.run({"SOURCE_URL": new})
        self.assertEqual(h.x_added, [("https://x.com/Marvel/status/1999999999", "riyio-v2-source-url")])
        self.assertTrue(ctx["url"].startswith("https://www.youtube.com/"), ctx)
        self._no_x_used(h)

    def test_x_link_rejected_by_box_check_falls_back(self):
        pool = [dict(XC[0], state="rejected", note="burned-in subtitles")] + YT
        h = Harness(pool, accept={c["url"] for c in YT})
        ctx = h.run({"SOURCE_URL": X_LINK})
        self.assertTrue(ctx["url"].startswith("https://www.youtube.com/"))
        self.assertNotIn(X_LINK, _urls(h))
        self.assertEqual(h.x_added, [])

    def test_x_link_already_used_falls_back(self):
        pool = [dict(XC[0], state="used")] + YT
        h = Harness(pool, accept={c["url"] for c in YT})
        ctx = h.run({"SOURCE_URL": X_LINK})
        self.assertTrue(ctx["url"].startswith("https://www.youtube.com/"))
        self.assertNotIn(X_LINK, _urls(h))

    def test_x_link_wins_over_name(self):
        h = Harness(XC, accept={X_LINK}, search={"Iron Man": [{"url": YT[0]["url"], "title": "Iron Man scene"}]})
        ctx = h.run({"SOURCE_URL": X_LINK, "SOURCE_NAME": "Iron Man"})
        self.assertEqual(ctx["url"], X_LINK)
        self.assertEqual(h.search_queries, [])

    def test_failed_url_goes_to_normal_not_to_name(self):
        h = Harness(XC + YT, accept={YT_SEARCH, YT[0]["url"], YT[1]["url"], YT[2]["url"]},
                    search={"Iron Man": NamePath.IM, **NORMAL})
        ctx = h.run({"SOURCE_URL": X_LINK, "SOURCE_NAME": "Iron Man"})
        self.assertFalse(any(q.startswith("Iron Man") for q in h.search_queries))
        self.assertTrue(ctx["url"].startswith("https://www.youtube.com/"))

    def test_x_home_or_bad_https_url_falls_back(self):
        for bad in ("https://x.com/home", "https://x.com/someone", "https://example.com/video", "https://x.com/a/status/12"):
            h = _normal_h()
            ctx = h.run({"SOURCE_URL": bad})
            self.assertTrue(ctx["url"].startswith("https://www.youtube.com/"), bad)
            self.assertNotIn(bad, _urls(h))
            self.assertFalse(any(XQ.is_x(u) for u in _urls(h)), bad)

    def test_youtube_link_works_and_failure_falls_back(self):
        u = "https://www.youtube.com/watch?v=LUElUV51Epo"
        h = _normal_h(accept_extra={u})
        self.assertEqual(h.run({"SOURCE_URL": u})["url"], u)
        self.assertEqual(_urls(h), [u])
        h = _normal_h()
        ctx = h.run({"SOURCE_URL": u})
        self.assertEqual(_urls(h)[0], u)
        self.assertNotEqual(ctx["url"], u)
        self.assertFalse(any(XQ.is_x(x) for x in _urls(h)))

    def test_preferred_source_is_tried_only_once_per_run(self):
        u = "https://www.youtube.com/watch?v=LUElUV51Epo"
        h = _normal_h()
        h.run({"SOURCE_URL": u})
        h2 = _normal_h()
        h2.tried = h.tried          # a QC retry in the same run: straight to the normal path
        h2.run({"SOURCE_URL": u})
        self.assertNotIn(u, _urls(h2))


class NamePath(unittest.TestCase):
    IM = [{"url": "https://www.youtube.com/watch?v=im000000001", "title": "Iron Man (2008) - I Am Iron Man Scene", "channel": "A"},
          {"url": "https://www.youtube.com/watch?v=im000000002", "title": "Iron-Man press conference 4K", "channel": "B"},
          {"url": "https://www.youtube.com/watch?v=wrong000001", "title": "Batman Begins train scene", "channel": "C"},
          {"url": "https://x.com/Marvel/status/1888888888", "title": "Iron Man scene on X", "channel": "Marvel"}]

    def test_name_uses_youtube_search_and_matching_title(self):
        h = Harness(XC + YT, accept={self.IM[1]["url"]}, search={"Iron Man": self.IM})
        ctx = h.run({"SOURCE_NAME": "  Iron   Man "})
        self.assertEqual(ctx["url"], self.IM[1]["url"])
        self.assertEqual(_urls(h), [self.IM[0]["url"], self.IM[1]["url"]])
        self.assertTrue(all(q.startswith("Iron Man") for q in h.search_queries))

    def test_name_failure_falls_back_to_normal_youtube_only(self):
        h = Harness(XC + YT, accept={YT_SEARCH, YT[0]["url"], YT[1]["url"], YT[2]["url"]},
                    search={"Iron Man": self.IM, **NORMAL})
        ctx = h.run({"SOURCE_NAME": "Iron Man"})
        tried = _urls(h)
        self.assertEqual(tried[:2], [self.IM[0]["url"], self.IM[1]["url"]])   # name candidates first (only matching titles)
        self.assertNotIn("https://www.youtube.com/watch?v=wrong000001", tried)
        self.assertTrue(ctx["url"].startswith("https://www.youtube.com/"))
        self.assertFalse(any(XQ.is_x(u) for u in tried))
        self.assertEqual(h.x_added, [])

    def test_name_with_no_results_falls_back(self):
        h = _normal_h()
        ctx = h.run({"SOURCE_NAME": "Some Unknown Title"})
        self.assertTrue(ctx["url"].startswith("https://www.youtube.com/"))

    def test_name_stops_after_max_tries_then_falls_back(self):
        many = [{"url": f"https://www.youtube.com/watch?v=im{i:09d}", "title": f"Iron Man scene {i}"} for i in range(10)]
        h = Harness(XC, accept={YT_SEARCH}, search={"Iron Man": many, **NORMAL})
        ctx = h.run({"SOURCE_NAME": "Iron Man"})
        self.assertEqual(len([u for u in _urls(h) if "im0000" in u]), R.NAME_MAX_TRIES)
        self.assertEqual(ctx["url"], YT_SEARCH)

    def test_non_https_source_url_is_a_name(self):
        h = Harness(XC + YT, accept={self.IM[0]["url"]}, search={"Iron Man": self.IM})
        ctx = h.run({"SOURCE_URL": "Iron Man"})
        self.assertEqual(ctx["url"], self.IM[0]["url"])
        self.assertTrue(h.search_queries[0].startswith("Iron Man"))

    def test_non_https_source_url_name_failure_falls_back(self):
        h = Harness(XC + YT, accept={YT_SEARCH, YT[0]["url"]}, search={"Iron Man": self.IM, **NORMAL})
        ctx = h.run({"SOURCE_URL": "Iron Man"})
        self.assertTrue(ctx["url"].startswith("https://www.youtube.com/"))
        self.assertFalse(any(XQ.is_x(u) for u in _urls(h)))

    def test_youtube_url_wins_over_name(self):
        u = "https://www.youtube.com/watch?v=LUElUV51Epo"
        h = Harness(YT, accept={u}, search={"Iron Man": self.IM})
        ctx = h.run({"SOURCE_URL": u, "SOURCE_NAME": "Batman"})
        self.assertEqual(ctx["url"], u)
        self.assertEqual(h.search_queries, [])

    def test_name_matches(self):
        self.assertTrue(R.name_matches("Spider Man", "Spider-Man: No Way Home | Final Scene"))
        self.assertTrue(R.name_matches("KGF", "KGF Chapter 2 mass scene"))
        self.assertFalse(R.name_matches("Iron Man", "Batman Begins scene"))
        self.assertFalse(R.name_matches("Iron Man", ""))


class FindUntouched(unittest.TestCase):
    def test_find_only_runs_with_find_and_stays_fail_closed(self):
        h = Harness(YT, accept={c["url"] for c in YT})
        with mock.patch.object(R, "build_from_find", side_effect=RuntimeError("find failed")) as bf:
            with self.assertRaisesRegex(RuntimeError, "find failed"):
                h.run({"FIND": "iron man fight"})
            self.assertEqual(bf.call_count, 1)
        h = Harness(YT, accept={c["url"] for c in YT})
        with mock.patch.object(R, "build_from_find", side_effect=AssertionError("no find")) as bf:
            h.run({})                                  # default run: find never called
            h = Harness(YT, accept={c["url"] for c in YT})
            h.run({"SOURCE_NAME": "x", "FIND": "ignored"})   # name/url set: find ignored
            self.assertEqual(bf.call_count, 0)


class XDiscoveryPaused(unittest.TestCase):
    def test_discover_off_by_default(self):
        with mock.patch.dict(os.environ, {"RIYIO_X_DISCOVER": "", "GEMINI_API_KEY": "dummy"}):
            self.assertFalse(XQ.discover_enabled())
            with mock.patch.dict(sys.modules, {"google": None}):
                self.assertEqual(XQ.discover("movies", "t", 3), [])

    def test_queue_x_videos_does_not_call_gemini_unless_opted_in(self):
        import clip_pool as CP
        added = []
        with mock.patch.object(XQ, "add", lambda url, g="trusted", t="", via="ci", **k: added.append((url, via)) or True):
            with mock.patch.dict(os.environ, {"RIYIO_X_DISCOVER": ""}), \
                    mock.patch.object(XQ, "discover", side_effect=AssertionError("discovery must be paused")):
                self.assertEqual(CP.queue_x_videos(), 0)
            self.assertEqual(added, [])
            with mock.patch.dict(os.environ, {"RIYIO_X_DISCOVER": "1"}), \
                    mock.patch.object(CP, "genres", lambda: {"movies": ["topic a"]}), \
                    mock.patch.object(XQ, "discover", return_value=[{"url": "https://x.com/a/status/1234567", "title": "t"}]):
                self.assertTrue(XQ.discover_enabled())
                self.assertEqual(CP.queue_x_videos(), 1)
        self.assertEqual(added, [("https://x.com/a/status/1234567", "clip-pool-gemini")])

    def test_refill_with_discovery_off_queues_nothing(self):
        import clip_pool as CP
        with mock.patch.dict(os.environ, {"RIYIO_X_DISCOVER": ""}), \
                mock.patch.object(XQ, "discover", side_effect=AssertionError("discovery must be paused")), \
                mock.patch("pipeline_lib.sourcing.rapid_available", return_value=True), \
                mock.patch.object(CP.P, "load", return_value={"refilling": True, "clips": []}), \
                mock.patch.object(CP, "used_source_ids", return_value=set()), \
                mock.patch.object(CP.P, "ensure_release", return_value=None), \
                mock.patch.object(CP, "candidates", return_value=[]), \
                mock.patch.object(CP.P, "save", return_value=True):
            self.assertEqual(CP.refill(1, 1), 0)

    def test_workflows_wire_inputs(self):
        v2 = (ROOT / ".github/workflows/riyio-v2.yml").read_text()
        self.assertIn("SOURCE_NAME: ${{ inputs.source_name }}", v2)
        self.assertIn("SOURCE_URL: ${{ inputs.source_url }}", v2)
        self.assertIn("FIND: ${{ inputs.find }}", v2)
        self.assertNotIn("run stops", v2)
        self.assertNotIn("Nothing else is tried", v2)
        self.assertIn("does NOT fail", v2)
        self.assertIn("default: true", v2)
        cp = (ROOT / ".github/workflows/clip-pool.yml").read_text()
        self.assertIn("RIYIO_X_DISCOVER: ${{ vars.RIYIO_X_DISCOVER }}", cp)


if __name__ == "__main__":
    unittest.main()
