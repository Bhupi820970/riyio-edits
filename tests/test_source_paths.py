"""riyio-v2 source selection, all without any Gemini call.
- normal run (no link, no name): YouTube only (queue -> YouTube pool, X skipped -> channels -> search), never waits
- link / name: tried on YouTube AND X (keyless X search, box downloads, run waits up to X_WAIT_S); the one that
  works is used; if nothing works the run continues with the normal run instead of failing
- source_url first, then source_name; Gemini X discovery stays off unless RIYIO_X_DISCOVER is on."""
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
from pipeline_lib import x_search as XS  # noqa: E402

YT = [{"id": f"yt{i:09d}", "url": f"https://www.youtube.com/watch?v=yt{i:09d}", "state": "ready", "file": f"yt{i}.mp4",
       "genre": "movies", "title": f"yt {i}", "channel": "Movieclips"} for i in range(3)]
XC = [{"id": f"x17{i:08d}", "url": f"https://x.com/NetflixIndia/status/17{i:08d}", "state": "ready", "via": "box-x",
       "file": f"x17{i:08d}.mp4", "genre": "movies", "title": f"x {i}", "channel": "NetflixIndia"} for i in range(4)]
X_LINK = XC[0]["url"]
YT_LINK = "https://www.youtube.com/watch?v=LUElUV51Epo"
YT_SEARCH = "https://www.youtube.com/watch?v=sesesesese1"
NORMAL = {"q movies": [{"url": YT_SEARCH, "title": "s", "channel": "S"}]}
NEW_X = "https://x.com/MarvelStudios/status/1999999999"
NEW_X_ENTRY = {"id": "x1999999999", "url": NEW_X, "state": "ready", "via": "box-x", "file": "x1999999999.mp4",
               "title": "Iron Man press conference I am Iron Man", "channel": "MarvelStudios"}
IM = [{"url": "https://www.youtube.com/watch?v=im000000001", "title": "Iron Man (2008) - I Am Iron Man Scene", "channel": "A"},
      {"url": "https://www.youtube.com/watch?v=im000000002", "title": "Iron-Man press conference 4K", "channel": "B"},
      {"url": "https://www.youtube.com/watch?v=wrong000001", "title": "Batman Begins train scene", "channel": "C"},
      {"url": "https://x.com/Marvel/status/1888888888", "title": "Iron Man scene on X", "channel": "Marvel"}]


class Harness:
    """Stubs everything around build_with_candidates; records which URLs would be edited, X queue/push/wait."""

    def __init__(self, pool, accept=(), search=None, channel=None, links=None, xsearch=None, arrive=(),
                 yt_title="", tweet_title="", long_search=None, long_channel=None):
        self.pool, self.accept, self.calls = {"clips": [dict(c) for c in pool]}, set(accept), []
        self.search_queries, self.x_added, self.tried = [], [], set()
        self.yt_added, self.yt_pending = [], []
        self.pushes, self.waits, self.xsearches = 0, [], []
        self.search, self.xsearch, self.arrive = search or {}, xsearch or [], [dict(a) for a in arrive]
        self.long_search, self.long_channel = list(long_search or []), list(long_channel or [])
        self.channel = list(channel or [])
        self.patches = [
            mock.patch.object(R, "_attempt", self._attempt),
            mock.patch.object(R.POOL, "load", lambda *_a, **_k: self.pool),
            mock.patch.object(R.link_queue, "pending", lambda: list(links or [])),
            mock.patch.object(R.link_queue, "used_ids", lambda: set()),
            mock.patch.object(R.channel_source, "candidates", self._channel),
            mock.patch.object(R, "search_candidates", self._search),
            mock.patch.object(R.RES, "taken_ids", lambda: set()),
            mock.patch.object(R.channel_blocklist, "is_blocked", lambda ch: False),
            mock.patch.object(R.XQ, "add", self._xadd),
            mock.patch.object(R.XQ, "pending", lambda *a, **k: list(self.yt_pending)),
            mock.patch.object(R, "query_plan", lambda tried: ["q movies 1", "q movies 2"]),
            mock.patch.object(R.XS, "search", self._xs),
            mock.patch.object(R.XS, "tweet_info", lambda u: {"title": tweet_title} if tweet_title else None),
            mock.patch.object(R.OD, "push_queue", self._push),
            mock.patch.object(R.OD, "wait_for_x", self._wait),
            mock.patch.object(R, "yt_title", lambda u: yt_title),
            mock.patch.object(R.XQ, "discover", side_effect=AssertionError("Gemini X discovery must not run")),
            mock.patch.object(R.OD, "search", side_effect=AssertionError("Gemini find must not run")),
        ]

    def _attempt(self, url, hint, query, used_urls, demo, n, link=False, track=None):
        used_urls.add(url)
        self.calls.append((url, query))
        if url in self.accept:
            return {"url": url, "query": query}
        R.REJECTS.append({"n": n, "query": query, "title": url, "reason": "stub reject"})
        return None

    def _channel(self, skip, per_channel=4, long_out=None, **kw):
        if long_out is not None:
            long_out.extend(dict(x) for x in self.long_channel)
        return list(self.channel)

    def _search(self, q, exclude=None, long_out=None, **kw):
        self.search_queries.append(q)
        if long_out is not None:
            long_out.extend(dict(x) for x in self.long_search
                            if not exclude or x["url"] not in exclude)
        for k, v in self.search.items():
            if q.startswith(k):
                return [dict(x) for x in v if not exclude or x["url"] not in exclude]
        return []

    def _xs(self, query, n=4, match=None):
        self.xsearches.append(query)
        return [dict(c) for c in self.xsearch if match is None or match(c["title"])][:n]

    def _xadd(self, url, genre="trusted", title="", via="ci", path=None):
        if R.XQ.is_yt(url):                              # YouTube requests for the box (long official videos)
            self.yt_added.append((url, via, genre))
        else:
            self.x_added.append((url, via))
        return True

    def _push(self):
        self.pushes += 1
        return True

    def _wait(self, urls, load_pool, max_wait=0, every=60):
        self.waits.append((list(urls), max_wait))
        load_pool()
        for a in self.arrive:                          # the box downloaded these while the run waited
            if a["url"] in urls:
                self.pool["clips"].append(dict(a))
                yield dict(a)

    def run(self, env):
        base = {k: "" for k in ("SOURCE_URL", "SOURCE_NAME", "FIND", "GENRE", "QUERY")}
        base["RIYIO_REQUEST_MODES"] = "1"     # these tests exercise the (paused by default) name / link / find code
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


def _yt(ctx):
    return ctx["url"].startswith("https://www.youtube.com/")


def _normal_h(accept_extra=(), pool=None, **kw):
    """Normal path can succeed (YouTube pool + search); X pool clips exist and must never be used by it."""
    return Harness(XC + YT if pool is None else pool, accept={c["url"] for c in YT} | {YT_SEARCH, *accept_extra},
                   search={**NORMAL, **kw.pop("search", {})}, **kw)


class DefaultRun(unittest.TestCase):
    def test_pool_skips_x_clips_uses_youtube_and_never_waits(self):
        for _ in range(10):   # pool order is shuffled: repeat
            h = Harness(XC + YT, accept={c["url"] for c in XC + YT})
            ctx = h.run({})
            self.assertTrue(_yt(ctx), ctx)
            self.assertFalse(any(XQ.is_x(u) for u in _urls(h)))
            self.assertEqual((h.x_added, h.waits, h.pushes, h.xsearches), ([], [], 0, []))

    def test_only_x_in_pool_goes_on_to_youtube_channels_and_search(self):
        # BiBi Dec 4: clean X clips the box (newgrokbot) downloaded are used by the normal run too (no wait),
        # then trusted channels and search as before
        ch = [{"url": "https://www.youtube.com/watch?v=chchchchch1", "title": "t", "channel": "C"}]
        h = Harness(XC, accept={YT_SEARCH}, channel=ch, search=NORMAL)
        ctx = h.run({})
        self.assertEqual(ctx["url"], YT_SEARCH)
        urls = _urls(h)
        self.assertEqual(urls[-2:], [ch[0]["url"], YT_SEARCH])
        self.assertTrue(urls[:-2] and all(XQ.is_x(u) for u in urls[:-2]) and len(urls[:-2]) <= R.POOL_X_MAX)
        self.assertEqual(h.waits, [])

    def test_ready_x_pool_clip_can_be_the_source(self):
        h = Harness(XC, accept={c["url"] for c in XC}, search=NORMAL)
        ctx = h.run({})
        self.assertTrue(XQ.is_x(ctx["url"]))
        self.assertEqual((h.waits, h.x_added), ([], []))

    def test_order_links_then_pool_then_channels_then_search(self):
        link = "https://www.youtube.com/watch?v=lnlnlnlnln1"
        ch = [{"url": "https://www.youtube.com/watch?v=chchchchch1", "title": "t", "channel": "C"}]
        h = Harness(XC + YT[:1], accept=set(), channel=ch, search=NORMAL, links=[link])
        with self.assertRaises(RuntimeError):
            h.run({})
        urls = _urls(h)
        self.assertEqual(urls[:2], [link, YT[0]["url"]])
        self.assertEqual(urls[-2:], [ch[0]["url"], YT_SEARCH])
        self.assertTrue(all(XQ.is_x(u) for u in urls[2:-2]))     # box X pool clips between pool and channels

    def test_refill_count_ignores_x_clips(self):
        doc = {"refilling": False, "clips": [dict(c) for c in YT] + [dict(XC[0], id=f"x{i:08d}9") for i in range(200)]}
        self.assertEqual(len(P.youtube_usable(doc)), 3)
        self.assertEqual(P.refill_plan(doc), (True, P.TARGET - 3))
        self.assertTrue(P.is_x_clip({"id": "x1234567"}) and P.is_x_clip({"url": "https://twitter.com/a/status/1"}))
        self.assertFalse(P.is_x_clip(YT[0]))


class YouTubeLink(unittest.TestCase):
    def test_success_is_exclusive_and_does_not_wait(self):
        h = _normal_h(accept_extra={YT_LINK}, yt_title="Iron Man press conference")
        self.assertEqual(h.run({"SOURCE_URL": YT_LINK})["url"], YT_LINK)
        self.assertEqual(_urls(h), [YT_LINK])
        self.assertEqual((h.waits, h.xsearches, h.x_added), ([], [], []))

    def test_fail_then_x_ready_after_wait_is_used(self):
        h = _normal_h(accept_extra={NEW_X}, yt_title="Iron Man (2008) - I Am Iron Man | Movieclips",
                      xsearch=[{"url": NEW_X, "title": "Iron Man 2008 I am Iron Man scene"}], arrive=[NEW_X_ENTRY])
        ctx = h.run({"SOURCE_URL": YT_LINK})
        self.assertEqual(ctx["url"], NEW_X)
        self.assertEqual(_urls(h), [YT_LINK, NEW_X])
        self.assertEqual(h.xsearches, ["Iron Man (2008) - I Am Iron Man"])
        self.assertEqual(h.x_added, [(NEW_X, "riyio-v2-link-x")])
        self.assertEqual(h.pushes, 1)
        self.assertEqual(h.waits, [([NEW_X], R.X_WAIT_S)])

    def test_fail_x_never_arrives_then_normal(self):
        h = _normal_h(yt_title="Iron Man press conference",
                      xsearch=[{"url": NEW_X, "title": "Iron Man press conference full"}])
        ctx = h.run({"SOURCE_URL": YT_LINK})
        self.assertTrue(_yt(ctx) and ctx["url"] != YT_LINK)
        self.assertEqual(len(h.waits), 1)
        self.assertFalse(any(XQ.is_x(u) for u in _urls(h)))

    def test_fail_no_title_no_x_then_normal(self):
        h = _normal_h()
        ctx = h.run({"SOURCE_URL": YT_LINK})
        self.assertTrue(_yt(ctx) and ctx["url"] != YT_LINK)
        self.assertEqual((h.xsearches, h.waits), ([], []))

    def test_x_search_result_with_wrong_title_is_not_queued(self):
        h = _normal_h(yt_title="Iron Man press conference",
                      xsearch=[{"url": NEW_X, "title": "Batman Begins train fight"}])
        h.run({"SOURCE_URL": YT_LINK})
        self.assertEqual((h.x_added, h.waits), ([], []))


class XLink(unittest.TestCase):
    def test_ready_x_clip_is_used_exclusively(self):
        h = _normal_h(accept_extra={X_LINK})
        ctx = h.run({"SOURCE_URL": X_LINK + "?s=20"})
        self.assertEqual(ctx["url"], X_LINK)
        self.assertEqual(_urls(h), [X_LINK])
        self.assertEqual(h.waits, [])

    def test_not_downloaded_is_queued_pushed_waited_then_used(self):
        h = _normal_h(accept_extra={NEW_X}, arrive=[NEW_X_ENTRY])
        ctx = h.run({"SOURCE_URL": "https://twitter.com/MarvelStudios/status/1999999999/video/1"})
        self.assertEqual(ctx["url"], NEW_X)
        self.assertEqual(h.x_added, [(NEW_X, "riyio-v2-source-url")])
        self.assertEqual(h.pushes, 1)
        self.assertEqual(h.waits, [([NEW_X], R.X_WAIT_S)])

    def test_not_ready_then_youtube_of_same_title(self):
        yt = [{"url": "https://www.youtube.com/watch?v=im000000009", "title": "Iron Man press conference I am Iron Man 4K"}]
        h = _normal_h(accept_extra={yt[0]["url"]}, search={"Iron Man press": yt},
                      tweet_title="Iron Man press conference I am Iron Man #mcu https://t.co/x")
        ctx = h.run({"SOURCE_URL": NEW_X})
        self.assertEqual(ctx["url"], yt[0]["url"])
        self.assertEqual(len(h.waits), 1)
        self.assertTrue(h.search_queries[0].startswith("Iron Man press conference"))

    def test_not_ready_no_youtube_then_normal(self):
        h = _normal_h(tweet_title="Iron Man press conference")
        ctx = h.run({"SOURCE_URL": NEW_X})
        self.assertTrue(_yt(ctx))
        self.assertEqual(h.x_added, [(NEW_X, "riyio-v2-source-url")])
        self.assertFalse(any(XQ.is_x(u) for u in _urls(h)))

    def test_rejected_or_used_skips_wait_and_falls_back(self):
        for state in ("rejected", "used"):
            h = _normal_h(pool=[dict(XC[0], state=state, note="burned-in subtitles")] + YT)
            ctx = h.run({"SOURCE_URL": X_LINK})
            self.assertTrue(_yt(ctx))
            self.assertNotIn(X_LINK, _urls(h))
            self.assertEqual((h.waits, h.x_added), ([], []))

    def test_ready_but_fails_screening_then_youtube_by_pool_title(self):
        pool = [dict(XC[0], title="Iron Man press conference")] + YT
        yt = [{"url": "https://www.youtube.com/watch?v=im000000009", "title": "Iron Man press conference scene"}]
        h = _normal_h(pool=pool, accept_extra={yt[0]["url"]}, search={"Iron Man": yt})
        ctx = h.run({"SOURCE_URL": X_LINK})
        self.assertEqual(_urls(h), [X_LINK, yt[0]["url"]])
        self.assertEqual(ctx["url"], yt[0]["url"])

    def test_bad_https_links_fall_back(self):
        for bad in ("https://x.com/home", "https://x.com/someone", "https://example.com/video", "https://x.com/a/status/12"):
            h = _normal_h()
            ctx = h.run({"SOURCE_URL": bad})
            self.assertTrue(_yt(ctx), bad)
            self.assertNotIn(bad, _urls(h))
            self.assertFalse(any(XQ.is_x(u) for u in _urls(h)), bad)
            self.assertEqual(h.waits, [])


class NamePath(unittest.TestCase):
    X_IM = {"url": NEW_X, "title": "Iron Man (2008) I am Iron Man press conference"}

    def test_youtube_hit_used_without_waiting_x_still_queued_first(self):
        h = _normal_h(accept_extra={IM[1]["url"]}, search={"Iron Man": IM}, xsearch=[self.X_IM])
        ctx = h.run({"SOURCE_NAME": "  Iron   Man "})
        self.assertEqual(ctx["url"], IM[1]["url"])
        self.assertEqual(_urls(h), [IM[0]["url"], IM[1]["url"]])
        self.assertEqual(h.xsearches, ["Iron Man"])
        self.assertEqual((h.x_added, h.pushes, h.waits), ([(NEW_X, "riyio-v2-name")], 1, []))

    def test_youtube_miss_then_x_used(self):
        h = _normal_h(accept_extra={NEW_X}, search={"Iron Man": IM}, xsearch=[self.X_IM], arrive=[NEW_X_ENTRY])
        ctx = h.run({"SOURCE_NAME": "Iron Man"})
        self.assertEqual(ctx["url"], NEW_X)
        self.assertEqual(_urls(h), [IM[0]["url"], IM[1]["url"], NEW_X])
        self.assertNotIn("https://www.youtube.com/watch?v=wrong000001", _urls(h))
        self.assertEqual(h.waits, [([NEW_X], R.X_WAIT_S)])

    def test_both_miss_then_normal(self):
        h = _normal_h(search={"Iron Man": IM}, xsearch=[self.X_IM])
        ctx = h.run({"SOURCE_NAME": "Iron Man"})
        self.assertTrue(_yt(ctx))
        self.assertEqual(_urls(h)[:2], [IM[0]["url"], IM[1]["url"]])
        self.assertFalse(any(XQ.is_x(u) for u in _urls(h)))
        self.assertEqual(len(h.waits), 1)

    def test_no_results_anywhere_then_normal_without_waiting(self):
        h = _normal_h()
        self.assertTrue(_yt(h.run({"SOURCE_NAME": "Some Unknown Title"})))
        self.assertEqual(h.waits, [])

    def test_stops_after_max_youtube_tries(self):
        many = [{"url": f"https://www.youtube.com/watch?v=im{i:09d}", "title": f"Iron Man scene {i}"} for i in range(10)]
        h = _normal_h(search={"Iron Man": many})
        self.assertTrue(_yt(h.run({"SOURCE_NAME": "Iron Man"})))
        self.assertEqual(len([u for u in _urls(h) if "im0000" in u]), R.YT_MATCH_MAX)

    def test_non_https_source_url_is_a_name(self):
        h = _normal_h(accept_extra={IM[0]["url"]}, search={"Iron Man": IM})
        self.assertEqual(h.run({"SOURCE_URL": "Iron Man"})["url"], IM[0]["url"])
        self.assertEqual(h.xsearches, ["Iron Man"])

    def test_url_first_then_name_then_normal(self):
        h = _normal_h(accept_extra={IM[0]["url"]}, search={"Iron Man": IM})
        ctx = h.run({"SOURCE_URL": YT_LINK, "SOURCE_NAME": "Iron Man"})
        self.assertEqual(_urls(h), [YT_LINK, IM[0]["url"]])
        self.assertEqual(ctx["url"], IM[0]["url"])

    def test_url_wins_over_name_when_it_works(self):
        h = _normal_h(accept_extra={YT_LINK}, search={"Iron Man": IM})
        self.assertEqual(h.run({"SOURCE_URL": YT_LINK, "SOURCE_NAME": "Batman"})["url"], YT_LINK)
        self.assertEqual((h.search_queries, h.xsearches), ([], []))

    def test_preferred_source_is_tried_only_once_per_run(self):
        h = _normal_h()
        h.run({"SOURCE_NAME": "Iron Man"})
        h2 = _normal_h(search={"Iron Man": IM})
        h2.tried = h.tried          # a QC retry in the same run: straight to the normal path
        h2.run({"SOURCE_NAME": "Iron Man"})
        self.assertEqual((h2.xsearches, h2.waits), ([], []))
        self.assertFalse(any("im0000" in u for u in _urls(h2)))

    def test_matchers(self):
        self.assertTrue(R.name_matches("Spider Man", "Spider-Man: No Way Home | Final Scene"))
        self.assertTrue(R.name_matches("KGF", "KGF Chapter 2 mass scene"))
        self.assertFalse(R.name_matches("Iron Man", "Batman Begins scene"))
        self.assertFalse(R.name_matches("Iron Man", ""))
        self.assertTrue(R.title_matches("Iron Man (2008) - I Am Iron Man", "I am Iron Man scene, Iron Man 2008"))
        self.assertFalse(R.title_matches("Iron Man (2008) - I Am Iron Man", "Batman Begins"))
        self.assertEqual(R.short_title("Iron Man (2008) - I Am Iron Man | Movieclips"), "Iron Man (2008) - I Am Iron Man")


class FindFallsBack(unittest.TestCase):
    """`find` never fails the render (BiBi Dec 4): Gemini search failure / 429 / nothing usable -> normal YouTube run."""

    def _run(self, search_effect, accept=(), arrive=()):
        h = _normal_h(accept_extra=accept, arrive=arrive)
        h.patches[-1] = mock.patch.object(R.OD, "search", **search_effect)
        return h, h.run({"FIND": "John Wick fight scene"})

    def test_gemini_429_then_normal_run(self):
        h, ctx = self._run({"side_effect": RuntimeError("find: Gemini search failed (429 RESOURCE_EXHAUSTED)")})
        self.assertTrue(_yt(ctx))
        self.assertEqual(h.waits, [])

    def test_client_closed_then_normal_run(self):
        h, ctx = self._run({"side_effect": RuntimeError("Cannot send a request, as the client has been closed.")})
        self.assertTrue(_yt(ctx))

    def test_links_found_but_none_pass_then_normal_run(self):
        yt = [{"url": "https://www.youtube.com/watch?v=findbad0001", "title": "JW", "channel": "c"}]
        h, ctx = self._run({"return_value": (yt, [])})
        self.assertIn("https://www.youtube.com/watch?v=findbad0001", _urls(h))      # it was tried first
        self.assertTrue(_yt(ctx) and ctx["url"] != yt[0]["url"])                    # then the normal run made the video

    def test_nothing_found_then_normal_run(self):
        h, ctx = self._run({"return_value": ([], [])})
        self.assertTrue(_yt(ctx))

    def test_good_find_is_used_exclusively(self):
        yt = [{"url": "https://www.youtube.com/watch?v=findok00001", "title": "JW", "channel": "c"}]
        h, ctx = self._run({"return_value": (yt, [])}, accept={yt[0]["url"]})
        self.assertEqual(ctx["url"], yt[0]["url"])

    def test_x_links_still_queued_and_run_continues(self):
        xs = [{"url": "https://x.com/a/status/123456", "title": "JW"}]
        h, ctx = self._run({"return_value": ([], xs)})
        self.assertEqual(h.x_added, [("https://x.com/a/status/123456", "riyio-find")])
        self.assertTrue(_yt(ctx))

    def test_find_step_exception_never_escapes(self):
        h = _normal_h()
        h.patches.append(mock.patch.object(R, "build_from_find", side_effect=ValueError("boom")))
        self.assertTrue(_yt(h.run({"FIND": "x"})))


class KeylessXSearch(unittest.TestCase):
    PAGE = ('<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fx.com%2FMarvelStudios%2Fstatus%2F2128119133577609523&amp;rut=1">'
            'Iron Man</a> <a href="https://twitter.com/SceneinCinema/status/2029189741619646543?s=20">x</a>'
            ' https://x.com/MarvelStudios/status/2128119133577609523 https://x.com/i/status/1234567890'
            ' https://x.com/home https://x.com/a/status/12 https://evil.com/a/status/1234567890'
            ' https:\\/\\/x.com\\/NetflixIndia\\/status\\/1700000000000000000')

    def test_parser_accepts_status_urls_and_rejects_junk(self):
        self.assertEqual(XS.parse_status_urls(self.PAGE), [
            "https://x.com/MarvelStudios/status/2128119133577609523",
            "https://x.com/SceneinCinema/status/2029189741619646543",
            "https://x.com/NetflixIndia/status/1700000000000000000"])
        self.assertEqual(XS.parse_status_urls(""), [])
        self.assertEqual(XS.parse_status_urls("<html>no results</html>"), [])

    def test_tweet_filter(self):
        d = {"__typename": "Tweet", "id_str": "1", "text": "Iron Man 2 (2010) great scene https://t.co/a",
             "user": {"screen_name": "CineVantaVerse", "is_blue_verified": True},
             "mediaDetails": [{"type": "video", "video_info": {"duration_millis": 129997},
                               "original_info": {"width": 1920, "height": 1080}}]}
        c = XS.parse_tweet("https://x.com/a/status/1234567", d)
        self.assertEqual((c["dur"] > 100, c["w"], c["verified"], c["title"]), (True, 1920, True, "Iron Man 2 (2010) great scene"))
        self.assertTrue(XS.usable(c))
        self.assertFalse(XS.usable(dict(c, dur=7.5)))
        self.assertFalse(XS.usable(dict(c, w=720, h=1280)))
        self.assertFalse(XS.usable(dict(c, title="Iron Man fan edit 4k")))
        self.assertFalse(XS.usable(c, match=lambda t: "batman" in t.lower()))
        self.assertIsNone(XS.parse_tweet("u", {"__typename": "TweetTombstone"}))
        self.assertIsNone(XS.parse_tweet("u", dict(d, mediaDetails=[{"type": "animated_gif"}])))

    def test_search_never_raises_and_uses_no_gemini(self):
        with mock.patch.object(XS, "_get", side_effect=OSError("blocked")), mock.patch.object(XS.time, "sleep"), \
                mock.patch.object(XQ, "discover", side_effect=AssertionError("no Gemini")):
            self.assertEqual(XS.search("Iron Man"), [])
        self.assertEqual(XS.search(""), [])

    def test_search_ranks_verified_first(self):
        infos = {"https://x.com/a/status/1111111": {"url": "https://x.com/a/status/1111111", "title": "Iron Man scene",
                                                     "channel": "a", "verified": False, "dur": 60, "w": 1920, "h": 1080},
                 "https://x.com/b/status/2222222": {"url": "https://x.com/b/status/2222222", "title": "Iron Man scene",
                                                     "channel": "b", "verified": True, "dur": 60, "w": 1920, "h": 1080}}
        with mock.patch.object(XS, "web_status_urls", return_value=list(infos)), \
                mock.patch.object(XS, "tweet_info", side_effect=lambda u: infos[u]):
            self.assertEqual([c["channel"] for c in XS.search("Iron Man")], ["b", "a"])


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
        self.assertIn("17 min", v2)
        self.assertIn("default: true", v2)
        cp = (ROOT / ".github/workflows/clip-pool.yml").read_text()
        self.assertIn("RIYIO_X_DISCOVER: ${{ vars.RIYIO_X_DISCOVER }}", cp)


if __name__ == "__main__":
    unittest.main()
