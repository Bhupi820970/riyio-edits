# inbox/ : requests from riyio-v2 to the box / newgrokbot downloader

riyio-v2 (GitHub Actions) cannot download these videos itself, so it writes **requests** here, pushes them to `main`,
and does NOT wait. A later run uses the clip once the box has put it into the `clip-pool` release (`pool.json`).
Everything here is plain data: nothing in these files is ever executed. Validate every URL before using it.

## `x_requests.json`  (X posts AND YouTube videos, read by `box/x_fetch.py`)
`inbox/x_requests.json` = `{"requests": [{"url", "genre", "title", "via", "added"}]}`
`url` is `https://x.com/<user>/status/<id>` or `https://www.youtube.com/watch?v=<11-char id>` (`x_queue.safe_url`).
Pool id: `x<status id>` for X, the 11-character id for YouTube.

### Long YouTube videos asked for by the normal automatic run
When the normal run finds an otherwise-good official YouTube video **over 12 and at most 40 minutes** (RapidAPI cannot
download those), it adds, without waiting (a few per run, new ones only):
```json
{"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "genre": "games", "title": "RDR2 Dutch's Gang cutscene",
 "via": "riyio-v2-long-yt", "added": "2026-12-04T08:00:00+00:00"}
```
(for 12-30 min it also queues X posts of the same scene, `"via": "riyio-v2-long-yt"`.) A later normal run uses a ready
box clip (`"via": "box-x"` / `"box-yt"`) as its main source.

### What the box puts in `pool.json` for a long video (LOCKED; details in `box/POOL_PARTS.md`)
x_fetch.py (unchanged, `MAX_DUR` = 30 min) rejects a whole file over 30 min. **x_fetch.py is NOT edited by riyio.**
* Whole file under 30 min: `<id>.mp4` (YouTube 11-char id) or `x<statusId>.mp4`, one entry, as now.
* 30-40 min: 3 or 4 PARTS, each under 12 min, no gap, no overlap, original order. Files `<id>.p1.mp4` `<id>.p2.mp4`
  `<id>.p3.mp4` (+ `<id>.p4.mp4`); X: `x<statusId>.p1.mp4` ... Upload all files first, then write all entries in one save.
* Each part is its own `pool.json` entry, the same full-video `url` on every part, `"via": "box-yt"` or `"box-x"`:
  `{"id": "<id>.p<i>", "part": <i 1..4>, "parts": <3 or 4>, "file": "<id>.p<i>.mp4", "url": ..., "via": "box-yt",
  "state": "ready", "title", "channel", "genre", "w", "h", "dur"}`  (`id` = the file stem, e.g. `AbC123xyz77.p1`, `x123.p1`).
* Used only when ALL parts are present and ready; any missing / rejected part means the set is not used (never MAIN).
* riyio joins the parts in part order into ONE continuous timeline: a part boundary is never a scene or a sitting split.
Code: `pipeline_lib/clip_pool.py` (`part_of`, `group_entries`, `download_parts`).
