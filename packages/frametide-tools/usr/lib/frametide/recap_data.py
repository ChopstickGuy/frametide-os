"""Jahresrückblick: Zahlen fürs Jahr sammeln – alles lokal, nichts verlässt den PC.

Quellen:
  * eigener Mini-Tracker (recap_tracker.py, alle 5 Minuten): Spiele und aktive Zeit pro Stunde
  * Systemprotokoll: Starts, Laufzeit (ohne Standby), späteste Nacht
  * Steam (Gesamtspielzeit) als Ersatz, solange der Tracker das Jahr noch nicht abdeckt
  * Store-Installationen (apt-Verlauf, Flatpak), Screenshots, Git-Commits
"""
import calendar
import glob
import gzip
import json
import os
import re
import subprocess
import time

import games

HOME = os.path.expanduser("~")
DATA_HOME = os.environ.get("XDG_DATA_HOME", os.path.join(HOME, ".local", "share"))
CONFIG_HOME = os.environ.get("XDG_CONFIG_HOME", os.path.join(HOME, ".config"))
TRACK_DIR = os.path.join(DATA_HOME, "frametide", "recap")
TRACKING_OFF = os.path.join(CONFIG_HOME, "frametide", "recap-tracking-off")
SAMPLE_MINUTES = 5

# Windows-Programme, die keine Spiele sind (Launcher, Wine-Dienste, Helfer)
WINE_IGNORE = re.compile(
    r"^(explorer|services|winedevice|plugplay|svchost|rpcss|tabtip|conhost|start|wineboot|winemenubuilder|"
    r"steam|steamwebhelper|steamerrorreporter|epicgameslauncher|epicwebhelper|epiconlineservices.*|"
    r"battle\.net.*|agent|blizzard.*|ubisoftconnect|upc|uplaywebcore|eadesktop|eabackgroundservice|"
    r"galaxyclient.*|gog.*|rockstarservice|launcher.*|socialclub.*|crashreport.*|unitycrashhandler.*|"
    r"easyanticheat.*|start_protected_game|beservice.*|vc_redist.*|dxsetup|uninstall.*|setup.*|"
    r"installer.*|iexplore|msedgewebview2|cefsharp.*|qtwebengineprocess)$", re.I)
WINE_MIN_RSS_KB = 300 * 1024
# Schöne Namen für bekannte Spiele außerhalb von Steam
KNOWN_EXES = {
    "fortniteclient-win64-shipping": "Fortnite",
    "wow": "World of Warcraft", "wowclassic": "World of Warcraft Classic",
    "overwatch": "Overwatch 2", "diablo iv": "Diablo IV", "diablo immortal": "Diablo Immortal",
    "hearthstone": "Hearthstone", "rocketleague": "Rocket League", "gta5": "GTA V",
    "valorant": "Valorant", "leagueclient": "League of Legends", "league of legends": "League of Legends",
    "eldenring": "Elden Ring", "cyberpunk2077": "Cyberpunk 2077", "witcher3": "The Witcher 3",
    "fallguys_client_game": "Fall Guys", "genshinimpact": "Genshin Impact",
}


# --------------------------------------------------------------- Hilfen

def _read(path, mode="r"):
    try:
        with open(path, mode) as f:
            return f.read()
    except OSError:
        return b"" if "b" in mode else ""


def _run(argv, timeout=20):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def year_bounds(year):
    return time.mktime((year, 1, 1, 0, 0, 0, 0, 0, -1)), time.mktime((year + 1, 1, 1, 0, 0, 0, 0, 0, -1))


def install_time():
    """Wann Frametide installiert wurde (Anlegedatum des Wurzel-Dateisystems)."""
    out = _run(["stat", "-c", "%W", "/"]).strip()
    return int(out) if out.isdigit() and int(out) > 0 else None


# ------------------------------------------------------- laufende Spiele

def _environ(pid):
    env = {}
    for item in _read(f"/proc/{pid}/environ", "rb").split(b"\0"):
        key, sep, value = item.partition(b"=")
        if sep and key in (b"SteamAppId", b"SteamGameId"):
            env[key.decode()] = value.decode(errors="replace")
    return env


def _rss_kb(pid):
    m = re.search(r"^VmRSS:\s+(\d+)", _read(f"/proc/{pid}/status"), re.M)
    return int(m.group(1)) if m else 0


def pretty_exe(exe):
    base = re.split(r"[\\/]", exe)[-1]
    stem = re.sub(r"\.exe$", "", base, flags=re.I)
    if stem.lower() in KNOWN_EXES:
        return KNOWN_EXES[stem.lower()]
    stem = re.sub(r"(-Win64-Shipping|-Win64|_x64|x64|_dx12|_dx11|_DX12|_DX11|_BE|_EAC)$", "", stem, flags=re.I)
    stem = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem.replace("_", " ").replace("-", " "))
    return " ".join(stem.split()) or base


def running_games(steam_names=None):
    """Spiele, die gerade laufen: {Schlüssel: Name}. Nur eigene Prozesse werden gelesen."""
    found, wine = {}, []
    uid = os.getuid()
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if os.stat(f"/proc/{pid}").st_uid != uid:
                continue
        except OSError:
            continue
        env = _environ(pid)
        appid = env.get("SteamAppId", "")
        if appid.isdigit() and appid != "0":
            found.setdefault(f"steam:{appid}", None)
            continue
        cmd = _read(f"/proc/{pid}/cmdline", "rb").split(b"\0")
        first = cmd[0].decode(errors="replace") if cmd else ""
        if first.lower().endswith(".exe"):
            stem = re.sub(r"\.exe$", "", re.split(r"[\\/]", first)[-1], flags=re.I)
            if not WINE_IGNORE.match(stem):
                wine.append((_rss_kb(pid), first))
        elif os.path.basename(first) == "java" and b"minecraft" in b" ".join(cmd).lower():
            found["minecraft"] = "Minecraft"
    for rss, exe in sorted(wine, reverse=True):
        if rss >= WINE_MIN_RSS_KB:
            name = pretty_exe(exe)
            found[f"exe:{name.lower()}"] = name
            break
    if any(v is None for v in found.values()):
        names = steam_names if steam_names is not None else dict(games.installed_games())
        for key in [k for k, v in found.items() if v is None]:
            found[key] = names.get(key.split(":", 1)[1], key.split(":", 1)[1])
    return found


# --------------------------------------------------------------- Tracker

def track_file(year):
    return os.path.join(TRACK_DIR, f"{year}.json")


def load_track(year):
    try:
        with open(track_file(year)) as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("days"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"v": 1, "days": {}, "names": {}}


def save_track(year, data):
    os.makedirs(TRACK_DIR, exist_ok=True)
    path = track_file(year)
    tmp = f"{path}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, separators=(",", ":"))
    os.replace(tmp, path)


def record_sample(now, active, running):
    """Eine Messung (alle SAMPLE_MINUTES) eintragen."""
    tm = time.localtime(now)
    data = load_track(tm.tm_year)
    day = data["days"].setdefault(time.strftime("%Y-%m-%d", tm), {"a": [0] * 24, "g": {}})
    if active:
        day["a"][tm.tm_hour] += SAMPLE_MINUTES
        minute = tm.tm_hour * 60 + tm.tm_min
        if tm.tm_hour < 6:
            day["late"] = max(day.get("late", 0), minute)
    for key, name in running.items():
        day["g"].setdefault(key, [0] * 24)[tm.tm_hour] += SAMPLE_MINUTES
        data["names"][key] = name
    save_track(tm.tm_year, data)


# ------------------------------------------------------- Systemprotokoll

def _journal_json(args):
    entries = []
    for line in _run(["journalctl", "--no-pager", "-q", "-o", "json", *args], timeout=60).splitlines():
        try:
            entries.append(json.loads(line))
        except ValueError:
            pass
    return entries


def journal_sessions(year):
    """Zeiträume, in denen der PC lief (Starts minus Standby), auf das Jahr begrenzt.
    Rückgabe: (Liste von (Start, Ende) in Sekunden, Anzahl Starts im Jahr)."""
    start, end = year_bounds(year)
    try:
        boots = json.loads(_run(["journalctl", "--list-boots", "-o", "json", "--no-pager"], timeout=60) or "[]")
    except ValueError:
        boots = []
    intervals, count = [], 0
    for boot in boots:
        a, b = boot.get("first_entry", 0) / 1e6, boot.get("last_entry", 0) / 1e6
        if b <= start or a >= end:
            continue
        if a >= start:
            count += 1
        intervals.append([max(a, start), min(b, end)])
    if not intervals:
        return [], 0
    # Standby herausrechnen (systemd-sleep schreibt Beginn und Ende ins Protokoll)
    since = time.strftime("%Y-%m-%d", time.localtime(start))
    until = time.strftime("%Y-%m-%d", time.localtime(end))
    sleeps, pending = [], None
    for e in _journal_json(["-t", "systemd-sleep", "--since", since, "--until", until]):
        msg, ts = e.get("MESSAGE", ""), int(e.get("__REALTIME_TIMESTAMP", 0)) / 1e6
        if isinstance(msg, str) and msg.startswith(("Performing sleep operation", "Entering sleep state")):
            pending = ts
        elif isinstance(msg, str) and msg.startswith(("System returned from sleep", "System resumed")) and pending:
            sleeps.append((pending, ts))
            pending = None
    result = []
    for a, b in intervals:
        cuts = sorted((s, e) for s, e in sleeps if s < b and e > a)
        cur = a
        for s, e in cuts:
            if s > cur:
                result.append((cur, s))
            cur = max(cur, e)
        if b > cur:
            result.append((cur, b))
    return result, count


def spread(intervals):
    """Minuten pro Stunde (24) und pro Wochentag (7, Montag = 0) aus Zeiträumen."""
    hours, weekdays = [0.0] * 24, [0.0] * 7
    for a, b in intervals:
        t = a
        while t < b:
            tm = time.localtime(t)
            nxt = min(b, t + (60 - tm.tm_min) * 60 - tm.tm_sec)
            if nxt <= t:
                nxt = min(b, t + 60)
            hours[tm.tm_hour] += (nxt - t) / 60
            weekdays[tm.tm_wday] += (nxt - t) / 60
            t = nxt
    return [round(h) for h in hours], [round(d) for d in weekdays]


def latest_night(intervals):
    """Spätestes Ende einer Sitzung zwischen 0 und 6 Uhr: (Datum, Minute des Tages)."""
    best, now = None, time.time()
    for _a, b in intervals:
        if b > now - 900:  # die laufende Sitzung ist noch nicht zu Ende
            continue
        tm = time.localtime(b)
        if tm.tm_hour < 6:
            minute = tm.tm_hour * 60 + tm.tm_min
            if best is None or minute > best[1]:
                best = (time.strftime("%Y-%m-%d", tm), minute)
    return best


# ------------------------------------------------------------------ Steam

def steam_playtime(year):
    """Gesamtspielzeit (Minuten) aller Steam-Spiele, die im Jahr gespielt wurden."""
    start, end = year_bounds(year)
    names = dict(games.installed_games())
    result = {}
    for root in games.STEAM_ROOTS:
        for path in glob.glob(os.path.join(root, "userdata", "*", "config", "localconfig.vdf")):
            data = games.parse_vdf(_read(path))
            node = data.get("UserLocalConfigStore", data)
            for key in ("Software", "Valve", "Steam"):
                node = next((v for k, v in node.items() if k.lower() == key.lower() and isinstance(v, dict)), {})
            apps = next((v for k, v in node.items() if k.lower() == "apps" and isinstance(v, dict)), {})
            for appid, info in apps.items():
                if not isinstance(info, dict) or appid not in names:
                    continue
                try:
                    last, minutes = int(info.get("LastPlayed", 0)), int(info.get("Playtime", 0))
                except ValueError:
                    continue
                if start <= last < end and minutes > 0:
                    result[names[appid]] = max(result.get(names[appid], 0), minutes)
    return result


# ------------------------------------------------- Apps, Bilder, Commits

def _birth_times(paths):
    out = _run(["stat", "-c", "%W %n", *paths]) if paths else ""
    result = {}
    for line in out.splitlines():
        stamp, _sep, path = line.partition(" ")
        if stamp.isdigit():
            result[path] = int(stamp)
    return result


def apps_installed(year, installed_at=None):
    """Apps, die im Jahr dazugekommen sind (Flatpak + ausdrücklich installierte Pakete)."""
    start, end = year_bounds(year)
    start = max(start, (installed_at or 0) + 86400)  # Erstinstallation nicht mitzählen
    count = 0
    dirs = glob.glob("/var/lib/flatpak/app/*") + glob.glob(os.path.join(DATA_HOME, "flatpak", "app", "*"))
    count += sum(1 for t in _birth_times(dirs).values() if start <= t < end)
    for path in sorted(glob.glob("/var/log/apt/history.log*")):
        try:
            text = gzip.open(path, "rt", errors="replace").read() if path.endswith(".gz") else _read(path)
        except OSError:
            continue
        for block in text.split("\n\n"):
            m = re.search(r"^Start-Date: (\d{4}-\d\d-\d\d)\s+(\d\d:\d\d:\d\d)", block, re.M)
            inst = re.search(r"^Install: (.*)$", block, re.M)
            if not m or not inst:
                continue
            stamp = time.mktime(time.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S"))
            if start <= stamp < end:
                count += sum(1 for p in re.findall(r"[^ ,]+ \(([^)]*)\)", inst.group(1)) if "automatic" not in p)
    return count


def _user_dir(name, fallback):
    text = _read(os.path.join(CONFIG_HOME, "user-dirs.dirs"))
    m = re.search(rf'^XDG_{name}_DIR="(.*)"', text, re.M)
    return m.group(1).replace("$HOME", HOME) if m else os.path.join(HOME, fallback)


SCREENSHOT_DIRS = ("Screenshots", "Bildschirmfotos", "Capturas de pantalla", "Schermate", "Capturas de ecrã",
                   "Capturas de tela")


def screenshots(year):
    start, end = year_bounds(year)
    pictures = _user_dir("PICTURES", "Pictures")
    files = []
    for name in SCREENSHOT_DIRS:
        files += glob.glob(os.path.join(pictures, name, "*"))
    for root in games.STEAM_ROOTS:
        files += glob.glob(os.path.join(root, "userdata", "*", "760", "remote", "*", "screenshots", "*.*"))
    count = 0
    for path in set(map(os.path.realpath, files)):
        try:
            st = os.stat(path)
        except OSError:
            continue
        if path.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) and start <= st.st_mtime < end:
            count += 1
    return count


SKIP_DIRS = {"node_modules", "snap", "venv", ".venv", "__pycache__", "target", "build", "out", "Steam"}


def git_repos(root=HOME, depth=4, limit=300):
    repos = []
    for path, dirs, _files in os.walk(root):
        if ".git" in dirs:
            repos.append(path)
            if len(repos) >= limit:
                break
        level = path[len(root):].count(os.sep)
        dirs[:] = [] if level >= depth else [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
    return repos


def commits(year):
    """Eigene Git-Commits im Jahr (alle Repos unter ~) und das fleißigste Repo."""
    who = [w for w in (_run(["git", "config", "--global", "user.email"]).strip(),
                       _run(["git", "config", "--global", "user.name"]).strip()) if w]
    if not who:
        return 0, None
    authors = [f"--author={re.escape(w)}" for w in who]
    seen, per_repo = set(), {}
    for repo in git_repos():
        out = _run(["git", "-C", repo, "log", "--all", "--no-merges", f"--since={year}-01-01",
                    f"--until={year + 1}-01-01", "--format=%H", *authors], timeout=15)
        hashes = set(out.split())
        new = hashes - seen
        seen |= hashes
        if new:
            per_repo[os.path.basename(repo)] = per_repo.get(os.path.basename(repo), 0) + len(new)
    top = max(per_repo, key=per_repo.get) if per_repo else None
    return len(seen), top


def first_name():
    import pwd
    try:
        entry = pwd.getpwuid(os.getuid())
    except KeyError:
        return ""
    real = entry.pw_gecos.split(",")[0].strip()
    return (real.split() or [entry.pw_name])[0]


# --------------------------------------------------------------- Auswertung

TYPES = ("coder", "night_owl", "marathon", "loyal", "weekend", "collector", "early_bird", "allrounder")


def player_type(s):
    """Spielertyp mit der höchsten Punktzahl – und der Wert, der ihn begründet."""
    hours, weekdays = s["hours"], s["weekdays"]
    total = sum(hours) or 1
    night = sum(hours[h] for h in (22, 23, 0, 1, 2, 3)) / total
    early = sum(hours[h] for h in (5, 6, 7, 8)) / total
    weekend = (weekdays[5] + weekdays[6]) / (sum(weekdays) or 1)
    game_h = s["game_minutes"] / 60
    top_share = s["games"][0]["minutes"] / s["game_minutes"] if s["games"] and s["game_minutes"] else 0
    scores = {"allrounder": (0.3, None)}
    if s["commits"] >= 50:
        scores["coder"] = (0.5 + min(1, s["commits"] / 500), s["commits"])
    if sum(hours) and night >= 0.3:
        scores["night_owl"] = (night * 2, round(night * 100))
    if game_h >= 250:
        scores["marathon"] = (0.4 + game_h / 1000, round(game_h))
    if top_share >= 0.6 and game_h >= 20:
        scores["loyal"] = (top_share, s["games"][0]["name"])
    if sum(weekdays) and weekend >= 0.45:
        scores["weekend"] = (weekend * 1.5, round(weekend * 100))
    if (s["apps_installed"] or 0) >= 25 or s["game_count"] >= 15:
        scores["collector"] = (0.6, max(s["apps_installed"] or 0, s["game_count"]))
    if sum(hours) and early >= 0.2:
        scores["early_bird"] = (early * 2, round(early * 100))
    best = max(scores, key=lambda k: scores[k][0])
    return {"id": best, "value": scores[best][1]}


def build(year=None):
    """Alle Zahlen für den Rückblick eines Jahres."""
    year = year or time.localtime().tm_year
    start, _end = year_bounds(year)
    installed_at = install_time()
    track = load_track(year)
    days = track["days"]
    names = track.get("names", {})

    # Spiele: Tracker, wenn er (fast) das ganze Jahr kennt – sonst Steams Gesamtspielzeit
    per_game, months = {}, [0] * 12
    for date, day in days.items():
        month = int(date[5:7]) - 1
        for key, mins in day.get("g", {}).items():
            per_game[names.get(key, key)] = per_game.get(names.get(key, key), 0) + sum(mins)
            months[month] += sum(mins)
    first_day = min(days) if days else None
    tracker_covers = bool(first_day) and first_day <= f"{year}-01-31"
    games_source = "tracker" if per_game and tracker_covers else None
    if not games_source:
        steam = steam_playtime(year)
        if steam:
            games_source, per_game, months = "steam", steam, None
        elif per_game:
            games_source = "tracker"
    ranked = sorted(per_game.items(), key=lambda kv: kv[1], reverse=True)

    # Aktive Zeit: Tracker (genau) oder Systemprotokoll (PC an, ohne Standby)
    sessions, boots = journal_sessions(year)
    pc_minutes = round(sum(b - a for a, b in sessions) / 60) if sessions else None
    if tracker_covers:
        hours = [sum(d["a"][h] for d in days.values()) for h in range(24)]
        weekdays = [0] * 7
        for date, day in days.items():
            weekdays[time.strptime(date, "%Y-%m-%d").tm_wday] += sum(day["a"])
        late = [(date, d["late"]) for date, d in days.items() if "late" in d]
        night = max(late, key=lambda x: x[1]) if late else None
    else:
        hours, weekdays = spread(sessions)
        night = latest_night(sessions)
        # Tracker-Nächte aus dem laufenden Jahr ergänzen
        for date, day in days.items():
            if "late" in day and (night is None or day["late"] > night[1]):
                night = (date, day["late"])

    n_commits, top_repo = commits(year)
    stats = {
        "year": year,
        "name": first_name(),
        "games_source": games_source,
        "game_minutes": sum(per_game.values()),
        "games": [{"name": n, "minutes": m} for n, m in ranked[:5]],
        "game_count": len(per_game),
        "months": months if games_source == "tracker" and any(months or []) else None,
        "pc_minutes": pc_minutes,
        "boots": boots or None,
        "hours": hours,
        "weekdays": weekdays,
        "weekday": max(range(7), key=lambda i: weekdays[i]) if any(weekdays) else None,
        "night": {"date": night[0], "minute": night[1]} if night else None,
        "apps_installed": apps_installed(year, installed_at),
        "screenshots": screenshots(year),
        "commits": n_commits,
        "top_repo": top_repo,
        "days_with_frametide": int((time.time() - installed_at) // 86400) if installed_at else None,
        "tracker_since": first_day,
        "calendar_days": 366 if calendar.isleap(year) else 365,
        "year_start": start,
    }
    stats["type"] = player_type(stats)
    return stats


def has_enough(stats):
    """Lohnt sich ein Rückblick? (mindestens ein paar Stunden Daten)"""
    return stats["game_minutes"] >= 60 or (stats["pc_minutes"] or 0) >= 600


if __name__ == "__main__":
    import sys
    print(json.dumps(build(int(sys.argv[1]) if len(sys.argv) > 1 else None), indent=1, ensure_ascii=False))
