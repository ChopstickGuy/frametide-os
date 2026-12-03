#!/usr/bin/python3
"""Mini-Tracker für den Jahresrückblick (systemd-Benutzer-Timer, alle 5 Minuten).

Merkt sich nur lokal, ob du am PC aktiv warst und welches Spiel läuft – in
~/.local/share/frametide/recap/<Jahr>.json. Abschalten: Steuerung → System.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import recap_data  # noqa: E402

IDLE_LIMIT_MS = 10 * 60 * 1000


def session_state():
    """(gesperrt, Leerlauf in ms) über GNOME; ohne Sitzungsbus (None, None)."""
    try:
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

        def call(name, path, iface, method):
            return bus.call_sync(name, path, iface, method, None, None, Gio.DBusCallFlags.NONE, 2000, None)[0]
        locked = call("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver", "GetActive")
        idle = call("org.gnome.Mutter.IdleMonitor", "/org/gnome/Mutter/IdleMonitor/Core",
                    "org.gnome.Mutter.IdleMonitor", "GetIdletime")
        return bool(locked), int(idle)
    except Exception:
        return None, None


def main():
    if os.path.exists(recap_data.TRACKING_OFF) or "boot=casper" in recap_data._read("/proc/cmdline"):
        return 0
    locked, idle = session_state()
    running = {} if locked else recap_data.running_games()
    # Mit Controller spielen zählt nicht als Eingabe für GNOME → laufendes Spiel heißt aktiv
    active = not locked and (bool(running) or (idle is not None and idle < IDLE_LIMIT_MS))
    if active or running:
        recap_data.record_sample(time.time(), active, running)
    return 0


if __name__ == "__main__":
    sys.exit(main())
