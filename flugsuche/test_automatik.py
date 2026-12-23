import plistlib
from types import SimpleNamespace

import pytest

import automatik


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """Nachgebauter Mac: eigener Ordner, eigenes Benutzerverzeichnis, launchctl nur mitgeschrieben."""
    here, home, calls = tmp_path / "flugsuche", tmp_path / "home", []
    here.mkdir()
    (home / "Library/Mobile Documents/com~apple~CloudDocs").mkdir(parents=True)
    (here / "scan.json").write_text("{}", encoding="utf-8")
    (here / ".venv/bin").mkdir(parents=True)
    (here / ".venv/bin/python").touch()
    monkeypatch.setattr(automatik, "HERE", here)

    def run(command, **options):
        calls.append(command[:2])
        return SimpleNamespace(returncode=0, stderr="")

    def main(*arguments, platform="darwin"):
        calls.clear()
        return automatik.main(list(arguments), home=home, run=run, platform=platform)

    return SimpleNamespace(main=main, here=here, home=home, calls=calls,
                           plist=home / "Library/LaunchAgents/de.flugsuche.scan.plist")


def test_weekly_job_writes_report_to_icloud(mac, capsys):
    assert mac.main("--tag", "so", "--uhrzeit", "18:05", "--jetzt") == 0
    job = plistlib.loads(mac.plist.read_bytes())
    assert job["StartCalendarInterval"] == {"Weekday": 7, "Hour": 18, "Minute": 5}
    assert job["ProgramArguments"][2:] == [
        str(mac.here / ".venv/bin/python"), str(mac.here / "scan.py"), "--kopie",
        str(mac.home / "Library/Mobile Documents/com~apple~CloudDocs/Flugsuche/Flugpreise.html"),
    ]
    assert mac.calls == [["launchctl", "bootout"], ["launchctl", "bootstrap"], ["launchctl", "kickstart"]]
    assert "jeden So um 18:05 Uhr" in capsys.readouterr().out


def test_switch_off_removes_job(mac):
    mac.main()
    assert mac.plist.exists() and mac.calls[-1] == ["launchctl", "bootstrap"]
    assert mac.main("--aus") == 0 and not mac.plist.exists() and mac.calls == [["launchctl", "bootout"]]
    assert mac.main("--aus") == 0  # auch, wenn nichts eingerichtet ist


def test_explains_what_is_missing(mac, capsys):
    assert mac.main("--uhrzeit", "25:00") == 1 and not mac.plist.exists()
    (mac.here / "scan.json").unlink()
    assert mac.main() == 1 and "scan.beispiel.json" in capsys.readouterr().err
    assert mac.main(platform="linux") == 1 and mac.calls == []
