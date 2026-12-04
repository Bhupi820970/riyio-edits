import json
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # CI runs `python tests/test_x_queue.py`
from pipeline_lib import x_queue as XQ  # noqa: E402


class XQueueTest(unittest.TestCase):
    def test_safe_url(self):
        self.assertEqual(XQ.safe_x_url("https://twitter.com/NetflixIndia/status/2127764979512201343/video/1"),
                         "https://x.com/NetflixIndia/status/2127764979512201343")
        self.assertEqual(XQ.safe_x_url("https://x.com/a_b/status/1234567?s=20"), "https://x.com/a_b/status/1234567")
        for bad in ("https://x.com/a/status/123;rm -rf /", "--exec=x https://x.com/a/status/1234567",
                    "http://x.com/a/status/1234567", "https://evil.com/a/status/1234567",
                    "https://www.youtube.com/watch?v=abcdefghijk", None, 5):
            self.assertIsNone(XQ.safe_x_url(bad), bad)

    def test_pool_id(self):
        self.assertEqual(XQ.pool_id("https://x.com/a/status/1234567"), "x1234567")
        self.assertEqual(XQ.pool_id("https://youtu.be/abcdefghijk"), "abcdefghijk")   # YouTube via the box (find)

    def test_add_dedup_and_pending(self):
        with tempfile.TemporaryDirectory() as d:
            q = Path(d) / "q.json"
            self.assertTrue(XQ.add("https://x.com/a/status/1234567", "movies", "t", path=q))
            self.assertFalse(XQ.add("https://twitter.com/a/status/1234567/video/1", "movies", path=q))
            self.assertFalse(XQ.add("https://x.com/a/status/1;ls", path=q))
            q.write_text(json.dumps({"requests": json.loads(q.read_text())["requests"] +
                                     [{"url": "$(id)"}, "junk", {"url": "https://x.com/b/status/7654321", "genre": "Ga;mes"}]}))
            p = XQ.pending(q)
            self.assertEqual([r["url"] for r in p], ["https://x.com/a/status/1234567", "https://x.com/b/status/7654321"])
            self.assertEqual(p[1]["genre"], "games")

    def test_bad_file(self):
        with tempfile.TemporaryDirectory() as d:
            q = Path(d) / "q.json"
            q.write_text("not json")
            self.assertEqual(XQ.pending(q), [])


if __name__ == "__main__":
    unittest.main()
