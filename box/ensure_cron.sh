#!/usr/bin/env bash
# riyio-edits box cron. ONLY the 30-second downloader loop, never the old 3-min x_fetch.sh cron.
# BiBi Dec 4 2026: 30-s loop yes, 3-min must NOT also run. install never adds */3, and strips any
# existing cron line that runs THIS repo's box/x_fetch.sh (does not match x_fetch_loop.sh).
# Idempotent. Optional hook (not recommended) also calls install, so it cannot put 3-min back.
#   bash box/ensure_cron.sh install | status | remove | hook
set -u
B="$(cd "$(dirname "$0")" && pwd)"
LINES=(
  "@reboot $B/x_fetch_loop.sh"                 # 30-s downloader loop at boot
  "* * * * * $B/x_fetch_loop.sh"               # watchdog: restarts the loop if it died (exits at once if running)
)
MARK="riyio-edits-box-cron"
HOOK_LINE="[ -x $B/ensure_cron.sh ] && $B/ensure_cron.sh install >/dev/null 2>&1"

# Drop only this repo's x_fetch.sh cron lines. Fixed-string x_fetch.sh does not match x_fetch_loop.sh.
strip_three_min() {
  crontab -l 2>/dev/null | grep -vF "$B/x_fetch.sh" || true
}

case "${1:-install}" in
  status) for l in "${LINES[@]}"; do crontab -l 2>/dev/null | grep -qxF "$l" && echo "on : $l" || echo "off: $l"; done
          if crontab -l 2>/dev/null | grep -qF "$B/x_fetch.sh"; then echo "BAD: 3-min x_fetch.sh still in crontab"; exit 1; fi ;;
  install)
    command -v crontab >/dev/null 2>&1 || { echo "cron is not installed"; exit 1; }
    tmp="$(mktemp)"
    strip_three_min > "$tmp"
    for l in "${LINES[@]}"; do
      grep -qxF "$l" "$tmp" || { echo "$l" >> "$tmp"; echo "added: $l"; }
    done
    crontab "$tmp"
    rm -f "$tmp"
    if crontab -l 2>/dev/null | grep -qF "$B/x_fetch.sh"; then echo "FAILED: 3-min x_fetch.sh still present"; exit 1; fi
    echo "cron is 30-s loop + watchdog only" ;;
  remove)
    crontab -l 2>/dev/null | grep -vF "$B/x_fetch" | crontab -
    for f in "$HOME/.profile" "$HOME/.bashrc"; do
      [ -f "$f" ] && grep -q "$MARK" "$f" && sed -i.bak "/# $MARK\$/,/# $MARK-end\$/d" "$f" && rm -f "$f.bak"
    done ;;
  hook)
    for f in "$HOME/.profile" "$HOME/.bashrc"; do
      [ -f "$f" ] || continue
      grep -q "$MARK" "$f" 2>/dev/null && continue
      printf '\n# %s\n%s\n# %s-end\n' "$MARK" "$HOOK_LINE" "$MARK" >> "$f"
    done ;;
  *) echo "usage: $0 install|status|remove|hook"; exit 2 ;;
esac
