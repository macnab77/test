#!/usr/bin/env python3
"""Lässt scan.py auf dem Mac jede Woche von selbst laufen, ohne Claude und ohne Tokens.

  python3 automatik.py            montags um 7:40 Uhr scannen, Bericht nach iCloud Drive
  python3 automatik.py --jetzt    dasselbe und sofort einmal starten
  python3 automatik.py --aus      Automatik wieder abschalten

Der Bericht liegt danach als "Flugpreise.html" im Ordner "Flugsuche" in iCloud Drive
und lässt sich auf dem iPhone in der App Dateien öffnen. Schläft der Mac zur
eingestellten Zeit, holt macOS den Lauf beim nächsten Aufwachen nach.
"""

from __future__ import annotations

import argparse
import os
import plistlib
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
LABEL = "de.flugsuche.scan"
DAYS = ("mo", "di", "mi", "do", "fr", "sa", "so")


def job(home: Path, weekday: int, hour: int, minute: int) -> dict:
    """Beschreibung des Auftrags für launchd."""
    cloud = home / "Library/Mobile Documents/com~apple~CloudDocs"
    report = (cloud if cloud.is_dir() else home) / "Flugsuche" / "Flugpreise.html"
    log = str(HERE / "ergebnis" / "automatik.log")
    venv = HERE / ".venv/bin/python"  # auch dann, wenn die Umgebung gerade nicht aktiviert ist
    python = str(venv if venv.exists() else sys.executable)
    return {
        "Label": LABEL,
        # caffeinate hält den Mac wach, solange der Scan läuft
        "ProgramArguments": ["/usr/bin/caffeinate", "-i", python, str(HERE / "scan.py"), "--kopie", str(report)],
        "WorkingDirectory": str(HERE),
        "StartCalendarInterval": {"Weekday": weekday + 1, "Hour": hour, "Minute": minute},  # 1 = Montag
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }


def main(
    argv: list[str] | None = None,
    *,
    home: Path | None = None,
    run: Callable = subprocess.run,
    platform: str = sys.platform,
) -> int:
    parser = argparse.ArgumentParser(description="Wöchentlicher Preis-Scan auf dem Mac, ohne Claude.")
    parser.add_argument("--tag", choices=DAYS, default="mo", help="Wochentag (Standard mo)")
    parser.add_argument("--uhrzeit", default="7:40", metavar="HH:MM", help="Uhrzeit (Standard 7:40)")
    parser.add_argument("--jetzt", action="store_true", help="zusätzlich sofort einmal scannen")
    parser.add_argument("--aus", action="store_true", help="Automatik abschalten")
    args = parser.parse_args(argv)
    if platform != "darwin":
        print("Die Automatik gibt es nur für den Mac. Unter Linux genügt ein Cron-Eintrag, siehe README.", file=sys.stderr)
        return 1
    home = home or Path.home()
    plist = home / "Library/LaunchAgents" / f"{LABEL}.plist"
    domain = f"gui/{os.getuid()}"
    run(["launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True)  # Fehler, wenn noch nicht eingerichtet: egal
    if args.aus:
        plist.unlink(missing_ok=True)
        print("Automatik abgeschaltet.")
        return 0

    if not (HERE / "scan.json").exists():
        print("scan.json fehlt – scan.beispiel.json kopieren und anpassen.", file=sys.stderr)
        return 1
    try:
        hour, minute = (int(part) for part in args.uhrzeit.split(":"))
        if not (0 <= hour < 24 and 0 <= minute < 60):
            raise ValueError
    except ValueError:
        print(f"Ungültige Uhrzeit: {args.uhrzeit}", file=sys.stderr)
        return 1
    settings = job(home, DAYS.index(args.tag), hour, minute)
    plist.parent.mkdir(parents=True, exist_ok=True)
    (HERE / "ergebnis").mkdir(exist_ok=True)  # für die Protokolldatei
    plist.write_bytes(plistlib.dumps(settings))
    started = run(["launchctl", "bootstrap", domain, str(plist)], capture_output=True, text=True)
    if started.returncode:
        print(f"launchd hat den Auftrag abgelehnt: {started.stderr.strip()}", file=sys.stderr)
        return 1
    if args.jetzt:
        run(["launchctl", "kickstart", f"{domain}/{LABEL}"], capture_output=True)
    print(f"Eingerichtet: jeden {args.tag.capitalize()} um {hour}:{minute:02d} Uhr.")
    print(f"Bericht:   {settings['ProgramArguments'][-1]}")
    print(f"Protokoll: {settings['StandardOutPath']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
