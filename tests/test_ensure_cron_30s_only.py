"""BiBi Dec 4 2026: box cron is ONLY the 30-s loop. install must never add the old 3-min x_fetch.sh line,
and must strip any existing one. Must not strip x_fetch_loop.sh. Do not change x_fetch.sh itself."""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENSURE = ROOT / "box" / "ensure_cron.sh"
LOOP = ROOT / "box" / "x_fetch_loop.sh"
FETCH = ROOT / "box" / "x_fetch.sh"


def test_script_lines_are_loop_only():
    code = [ln.strip() for ln in ENSURE.read_text().splitlines() if ln.strip() and not ln.strip().startswith("#")]
    scheduled = [ln for ln in code if ln.startswith('"')]
    assert scheduled == [
        '"@reboot $B/x_fetch_loop.sh"                 # 30-s downloader loop at boot',
        '"* * * * * $B/x_fetch_loop.sh"               # watchdog: restarts the loop if it died (exits at once if running)',
    ] or [ln.split("#")[0].strip() for ln in scheduled] == [
        '"@reboot $B/x_fetch_loop.sh"',
        '"* * * * * $B/x_fetch_loop.sh"',
    ]
    assert all("*/3" not in ln.split("#")[0] for ln in code)
    for ln in code:
        if "x_fetch.sh" in ln.split("#")[0]:
            assert "grep -vF" in ln or "grep -qF" in ln, ln


def test_x_fetch_sh_file_unchanged_comment_still_there():
    # locked: do not edit x_fetch.sh; its comment may still mention the old 3-min example
    sh = FETCH.read_text()
    assert "*/3 * * * * /workspace/riyio-edits/box/x_fetch.sh" in sh
    assert "every 3 min" in sh


def _fake_crontab_env(tmp: Path, initial: list[str]) -> dict:
    cronf = tmp / "cron"
    cronf.write_text("".join(l if l.endswith("\n") else l + "\n" for l in initial))
    bin_ = tmp / "bin"
    bin_.mkdir()
    stub = bin_ / "crontab"
    stub.write_text(
        f"""#!/usr/bin/env bash
set -e
F="{cronf}"
if [ "${{1:-}}" = "-l" ]; then
  cat "$F"
  exit 0
fi
if [ "${{1:-}}" = "-" ]; then
  cat > "$F"
  exit 0
fi
if [ -n "${{1:-}}" ] && [ -f "$1" ]; then
  cat "$1" > "$F"
  exit 0
fi
exit 2
"""
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    env = os.environ.copy()
    env["PATH"] = f"{bin_}:{env.get('PATH', '')}"
    env["HOME"] = str(tmp / "home")
    (tmp / "home").mkdir()
    return env, cronf


def test_install_never_adds_three_min_and_strips_old(tmp_path):
    B = str(ENSURE.parent)
    old_three = f"*/3 * * * * PATH=/usr/bin:/bin {B}/x_fetch.sh"
    other = "*/5 * * * * /somewhere/else/job.sh"
    already_loop = f"* * * * * {B}/x_fetch_loop.sh"
    env, cronf = _fake_crontab_env(tmp_path, [old_three, other, already_loop])
    r = subprocess.run(["bash", str(ENSURE), "install"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    got = cronf.read_text().splitlines()
    assert old_three not in got
    assert any(B + "/x_fetch.sh" in l for l in got) is False
    assert other in got
    assert f"@reboot {B}/x_fetch_loop.sh" in got
    assert f"* * * * * {B}/x_fetch_loop.sh" in got
    assert sum(1 for l in got if l.endswith("x_fetch_loop.sh") or "/x_fetch_loop.sh" in l) == 2
    # second install stays idempotent, still no 3-min
    r2 = subprocess.run(["bash", str(ENSURE), "install"], env=env, capture_output=True, text=True)
    assert r2.returncode == 0, r2.stdout + r2.stderr
    got2 = cronf.read_text().splitlines()
    assert got2.count(f"@reboot {B}/x_fetch_loop.sh") == 1
    assert got2.count(f"* * * * * {B}/x_fetch_loop.sh") == 1
    assert not any("x_fetch.sh" in l and "x_fetch_loop" not in l for l in got2)
    st = subprocess.run(["bash", str(ENSURE), "status"], env=env, capture_output=True, text=True)
    assert st.returncode == 0, st.stdout + st.stderr
    assert "BAD" not in st.stdout


def test_loop_script_is_30_seconds_and_no_three_min_backup():
    t = LOOP.read_text()
    assert "sleep 30" in t
    assert "backup 3-min" not in t
    assert "*/3" not in t
