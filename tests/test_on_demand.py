import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline_lib import on_demand as OD  # noqa: E402


class OnDemandTest(unittest.TestCase):
    def test_yt_url(self):
        self.assertEqual(OD.safe_yt_url("https://youtu.be/abcdefghijk"), "https://www.youtube.com/watch?v=abcdefghijk")
        self.assertEqual(OD.safe_yt_url("https://www.youtube.com/shorts/abcdefghijk"),
                         "https://www.youtube.com/watch?v=abcdefghijk")
        for bad in ("http://youtu.be/abcdefghijk", "https://evil.com/watch?v=abcdefghijk",
                    "https://youtu.be/abc;rm -rf", "--exec x", None, 3):
            self.assertIsNone(OD.safe_yt_url(bad), bad)

    def test_parse_split_dedup(self):
        txt = 'sure: [{"url":"https://youtu.be/abcdefghijk","title":"A"},' \
              '{"url":"https://www.youtube.com/watch?v=abcdefghijk"},' \
              '{"url":"https://twitter.com/Netflix/status/12345678/video/1","title":"B"},' \
              '{"url":"https://evil.com/x"}, 5]'
        yt, xs = OD.parse(txt, 6)
        self.assertEqual([c["url"] for c in yt], ["https://www.youtube.com/watch?v=abcdefghijk"])
        self.assertEqual([c["url"] for c in xs], ["https://x.com/Netflix/status/12345678"])
        self.assertEqual(OD.parse("no json", 6), ([], []))

    def test_wait_for_x_yields_ready(self):
        docs = [{"clips": []}, {"clips": [{"id": "x12345678", "state": "ready", "file": "x12345678.mp4",
                                          "url": "https://x.com/a/status/12345678"}]}]
        got = list(OD.wait_for_x(["https://x.com/a/status/12345678"], lambda: docs.pop(0) if docs else {},
                                 max_wait=5, every=0))
        self.assertEqual([c["id"] for c in got], ["x12345678"])


if __name__ == "__main__":
    unittest.main()


def test_yt_goes_through_box_queue(tmp_path):
    from pipeline_lib import x_queue as XQ
    q = tmp_path / "q.json"
    assert XQ.add("https://youtu.be/dQw4w9WgXcQ", "movies", "t", path=q)
    assert not XQ.add("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=5", path=q)   # dedup on canonical url
    assert XQ.add("https://x.com/netflix/status/1234567890", path=q)
    assert not XQ.add("https://evil.com/watch?v=dQw4w9WgXcQ", path=q)
    urls = [r["url"] for r in XQ.pending(q)]
    assert urls == ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://x.com/netflix/status/1234567890"]
    assert XQ.pool_id(urls[0]) == "dQw4w9WgXcQ" and XQ.pool_id(urls[1]) == "x1234567890"
    assert not XQ.is_x(urls[0]) and XQ.is_yt(urls[0])


def test_box_yt_clip_is_request_only():
    from pipeline_lib import clip_pool as P
    assert P.is_x_clip({"id": "dQw4w9WgXcQ", "via": "box-yt"})
    assert not P.is_x_clip({"id": "dQw4w9WgXcQ", "via": "rapidapi"})
