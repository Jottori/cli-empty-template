#!/usr/bin/env python3
"""Schedule paper.py on this computer (Linux cron, macOS launchd, Windows Task Scheduler).

    python autorun.py install    # every hour at minute 5
    python autorun.py status
    python autorun.py remove     # the journal files stay

Hourly, not daily: the entry window is 00:00-02:00 UTC, whose local time moves with daylight saving. The journal
decides on entries once per UTC day, so the other runs only settle open trades.
"""
import contextlib
import plistlib
import shlex
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "perp-paper-journal"
LABEL = f"local.{NAME}"
LOG = HERE / "journal" / "paper.log"
COMMAND = [sys.executable, str(HERE / "autorun.py"), "run"]


def call(cmd, stdin=None):
    try:
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True)
    except FileNotFoundError:
        sys.exit(f"'{cmd[0]}' is not installed on this computer; nothing was scheduled")


def must(result):
    if result.returncode:
        sys.exit(f"failed: {' '.join(map(str, result.args))}\n{result.stderr or result.stdout}")
    return result.stdout


def without_ours(table):
    return "".join(x + "\n" for x in table.splitlines() if not x.endswith(f"# {NAME}"))


class Cron:
    def read(self):
        r = call(["crontab", "-l"])
        if r.returncode and "no crontab" not in r.stderr.lower():
            must(r)  # do not overwrite a table that could not be read
        return r.stdout if not r.returncode else ""

    def install(self):
        line = "5 * * * * " + shlex.join(COMMAND).replace("%", r"\%") + f" # {NAME}\n"
        must(call(["crontab", "-"], without_ours(self.read()) + line))

    def remove(self):
        must(call(["crontab", "-"], without_ours(self.read())))

    def installed(self):
        return NAME in self.read()


class Launchd:
    path = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"

    def install(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        call(["launchctl", "unload", str(self.path)])
        self.path.write_bytes(plistlib.dumps({"Label": LABEL, "ProgramArguments": COMMAND, "StartCalendarInterval": {"Minute": 5}}))
        must(call(["launchctl", "load", str(self.path)]))

    def remove(self):
        call(["launchctl", "unload", str(self.path)])
        self.path.unlink(missing_ok=True)

    def installed(self):
        return call(["launchctl", "list", LABEL]).returncode == 0


class Windows:
    def install(self):
        must(call(["schtasks", "/Create", "/F", "/SC", "HOURLY", "/ST", "00:05", "/TN", NAME, "/TR", subprocess.list2cmdline(COMMAND)]))

    def remove(self):
        must(call(["schtasks", "/Delete", "/F", "/TN", NAME]))

    def installed(self):
        return call(["schtasks", "/Query", "/TN", NAME]).returncode == 0


def run():
    """One scheduled run; everything it prints goes to the log."""
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", buffering=1, encoding="utf-8") as f, contextlib.redirect_stdout(f), contextlib.redirect_stderr(f):
        print(f"\n=== {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC")
        try:
            import paper
            return paper.main([])
        except Exception:
            traceback.print_exc()
            return 1


def main(argv):
    if sys.version_info < (3, 12):
        sys.exit("Python 3.12 or newer is needed")
    action = argv[0] if len(argv) == 1 else ""
    if action == "run":
        return run()
    system = {"darwin": Launchd, "win32": Windows}.get(sys.platform, Cron)()
    if action in ("install", "remove"):
        getattr(system, action)()
    elif action != "status":
        sys.exit(__doc__)
    on = system.installed()
    print("scheduled: every hour at minute 5" if on else "not scheduled")
    print("last run:", datetime.fromtimestamp(LOG.stat().st_mtime).strftime("%Y-%m-%d %H:%M local time") if LOG.exists() else "none yet")
    print("log:", LOG)
    return int(action == "install" and not on)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
