import plistlib
import subprocess

import pytest

import autorun as ar


@pytest.fixture
def calls(monkeypatch):
    log, table = [], {"text": "0 1 * * * backup\n"}

    def fake(cmd, stdin=None):
        log.append(cmd)
        if cmd == ["crontab", "-"]:
            table["text"] = stdin
        return subprocess.CompletedProcess(cmd, 0, table["text"] if cmd == ["crontab", "-l"] else "", "")

    monkeypatch.setattr(ar, "call", fake)
    return log, table


def test_cron_keeps_other_lines_and_installs_once(calls):
    _, table = calls
    ar.Cron().install()
    ar.Cron().install()
    lines = table["text"].splitlines()
    assert len(lines) == 2 and lines[0] == "0 1 * * * backup" and lines[1].startswith("5 * * * * ") and " run # " in lines[1]
    ar.Cron().remove()
    assert table["text"] == "0 1 * * * backup\n"


def test_unreadable_crontab_is_not_overwritten(monkeypatch):
    seen = []
    monkeypatch.setattr(ar, "call", lambda c, s=None: seen.append(c) or subprocess.CompletedProcess(c, 1, "", "permission denied"))
    with pytest.raises(SystemExit):
        ar.Cron().install()
    assert seen == [["crontab", "-l"]]


def test_launchd_plist(calls, tmp_path, monkeypatch):
    monkeypatch.setattr(ar.Launchd, "path", tmp_path / "a" / "x.plist")
    ar.Launchd().install()
    p = plistlib.loads((tmp_path / "a" / "x.plist").read_bytes())
    assert p["ProgramArguments"] == ar.COMMAND and p["StartCalendarInterval"] == {"Minute": 5}


def test_windows_quotes_paths_with_spaces(calls, monkeypatch):
    monkeypatch.setattr(ar, "COMMAND", [r"C:\Program Files\py\python.exe", r"C:\my dir\autorun.py", "run"])
    ar.Windows().install()
    assert calls[0][-1][-1] == r'"C:\Program Files\py\python.exe" "C:\my dir\autorun.py" run'


def test_run_logs_errors_instead_of_losing_them(tmp_path, monkeypatch):
    import paper
    monkeypatch.setattr(ar, "LOG", tmp_path / "j" / "paper.log")
    monkeypatch.setattr(paper, "main", lambda a: 1 / 0)
    assert ar.run() == 1 and "ZeroDivisionError" in (tmp_path / "j" / "paper.log").read_text()


def test_missing_scheduler_is_explained():
    with pytest.raises(SystemExit, match="not installed"):
        ar.call(["no-such-scheduler-xyz"])
