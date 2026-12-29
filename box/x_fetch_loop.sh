#!/usr/bin/env bash
# riyio box downloader, near-instant: runs box/x_fetch.sh every 30 s (no new links -> ~1 s, no GitHub API call,
# no AI). Only one copy runs (flock); cron starts it at boot and every minute re-starts it if it died
# (box/ensure_cron.sh). There is NO 3-min cron. x_fetch.sh still has its own lock so two loops cannot overlap.
main() {
  set -u
  export PATH="$HOME/.local/bin:$HOME/.deno/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"
  local dir
  dir="$(cd "$(dirname "$0")/.." && pwd)"
  exec 8>/tmp/riyio_x_loop.lock
  flock -n 8 || exit 0
  echo "$(date '+%F %T') loop started (pid $$)" >> /workspace/riyio_box/x_fetch.log
  while true; do
    bash "$dir/box/x_fetch.sh"
    sleep 30
  done
}
main "$@"; exit   # whole file is parsed before running, so a git pull that updates it is safe
