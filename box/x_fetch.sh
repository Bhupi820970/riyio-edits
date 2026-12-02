#!/usr/bin/env bash
# riyio X downloader (box cron every 5 min; riyio-v2 `find` waits for it). No new links -> exits in ~1 s:
#   */5 * * * * /workspace/riyio-edits/box/x_fetch.sh
set -u
DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG=/workspace/riyio_box/x_fetch.log
mkdir -p "$(dirname "$LOG")"
exec 9>/tmp/riyio_x_fetch.lock
flock -n 9 || { echo "$(date '+%F %T') still running -> skip" >> "$LOG"; exit 0; }
cd "$DIR" && git pull -q --ff-only origin main >> "$LOG" 2>&1
timeout 60m nice -n 10 python3 "$DIR/box/x_fetch.py" --max 10 >> "$LOG" 2>&1
