# Long videos as parts in the riyio clip pool (LOCKED convention, for the box / newgrokbot uploader)

riyio joins the parts itself. `box/x_fetch.py` is NOT edited by riyio. Full request/pool format: `inbox/README.md`.

* WHOLE file under 30 min: unchanged. YouTube `<id>.mp4` (11-char id), X `x<statusId>.mp4`, one pool entry.
* 30-40 min: 3 or 4 PARTS, each under 12 min, no gap, no overlap, original order.
  Files: `<id>.p1.mp4` `<id>.p2.mp4` `<id>.p3.mp4` (+ `<id>.p4.mp4`). X: `x<statusId>.p1.mp4` ...
  e.g. `ffmpeg -i full.mp4 -c copy -f segment -segment_time 600 -segment_start_number 1 -reset_timestamps 1 <id>.p%d.mp4`
* Upload ALL part files to the `clip-pool` release first, then add ALL entries to `pool.json` in ONE save.
  Each part is its own entry, the SAME full-video `url` on every part, `via` = `box-yt` or `box-x`:
  `{"id": "AbC123xyz77.p2", "part": 2, "parts": 4, "file": "AbC123xyz77.p2.mp4", "url": "<full video url>",
    "via": "box-yt", "state": "ready", "title": ..., "channel": ..., "genre": ..., "w": 1920, "h": 1080, "dur": 598.4}`
  (`id` = the file stem; `part` 1..4; `parts` 3 or 4; optional `start` = seconds into the full video, must grow.)
* riyio uses the video ONLY when all `parts` entries exist and are `ready` (same url, same `parts`, `part` matching
  the id, `file` = id + `.mp4`, each part under 12 min, joined at most 45 min). If any part is missing, duplicated,
  rejected or not ready the set is ignored: never MAIN, never marked used/rejected, so it can still be completed.
* The parts are joined in part order into ONE continuous file before Gemini or anything else looks at it, so a part
  boundary is never a scene and never splits a sitting.
* Do not also add a whole-file entry for the same video (a ready whole file is preferred over parts anyway).

Code: `pipeline_lib/clip_pool.py` (`part_of`, `group_entries`, `download_parts`).
The current `x_fetch.py` rejects a file over 30 min, so 30-40 min videos only arrive once the box script uploads parts.
