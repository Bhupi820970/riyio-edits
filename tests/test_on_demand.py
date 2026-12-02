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
