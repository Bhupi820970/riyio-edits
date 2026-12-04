#!/usr/bin/env bash
# riyio-edits box cron lines (separate from pro-edit's). Idempotent. Re-added from ~/.profile / ~/.bashrc on shell
# start, because a box reset wipes the crontab.
#   bash box/ensure_cron.sh install | status | remove | hook
set -u
B="$(cd "$(dirname "$0")" && pwd)"
P="PATH=$HOME/.local/bin:$HOME/.deno/bin:/usr/local/bin:/usr/bin:/bin"
LINES=(
  "@reboot $B/x_fetch_loop.sh"                 # 30-s downloader loop at boot
  "* * * * * $B/x_fetch_loop.sh"               # watchdog: restarts the loop if it died (exits at once if running)
  "*/3 * * * * $P $B/x_fetch.sh"               # backup: plain 3-min run (shares x_fetch.sh's lock)
)
MARK="riyio-edits-box-cron"
HOOK_LINE="[ -x $B/ensure_cron.sh ] && $B/ensure_cron.sh install >/dev/null 2>&1"
case "${1:-install}" in
  status) for l in "${LINES[@]}"; do crontab -l 2>/dev/null | grep -qxF "$l" && echo "on : $l" || echo "off: $l"; done ;;
  install)
    command -v crontab >/dev/null 2>&1 || { echo "cron is not installed"; exit 1; }
    for l in "${LINES[@]}"; do
      crontab -l 2>/dev/null | grep -qxF "$l" || { { crontab -l 2>/dev/null; echo "$l"; } | crontab -; echo "added: $l"; }
    done ;;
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
