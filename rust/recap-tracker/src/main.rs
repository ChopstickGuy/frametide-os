//! Mini-Tracker für den Jahresrückblick (systemd-Benutzer-Timer, alle 5 Minuten).
//!
//! Merkt sich nur lokal, ob du am PC aktiv warst und welches Spiel läuft – in
//! ~/.local/share/frametide/recap/<Jahr>.json. Abschalten: Steuerung → System.
//! Ersetzt recap_tracker.py: statt Python mit GObject bei jedem Lauf zu starten, braucht
//! ein Durchlauf nur wenige Millisekunden und kaum Speicher – auch während ein Spiel läuft.

mod games;

use frametide_common::json::{self, Value};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode, Stdio};
use std::time::{SystemTime, UNIX_EPOCH};

const SAMPLE_MINUTES: i64 = 5;
const IDLE_LIMIT_MS: u64 = 10 * 60 * 1000;

fn xdg_dir(var: &str, home: &Path, fallback: &str) -> PathBuf {
    match env::var_os(var) {
        Some(dir) if !dir.is_empty() => PathBuf::from(dir),
        _ => home.join(fallback),
    }
}

/// Eine GNOME-Methode über `gdbus` aufrufen (spart eine D-Bus-Bibliothek; dauert ~2 ms)
fn gdbus(dest: &str, path: &str, method: &str) -> Option<String> {
    let out = Command::new("gdbus")
        .args(["call", "--session", "--timeout", "2", "--dest", dest, "--object-path", path, "--method", method])
        .stderr(Stdio::null())
        .output()
        .ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).into_owned())
}

/// (gesperrt, Leerlauf in ms) über GNOME; ohne Sitzungsbus (None, None).
fn session_state() -> (Option<bool>, Option<u64>) {
    let locked = gdbus("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver.GetActive");
    let idle = gdbus(
        "org.gnome.Mutter.IdleMonitor",
        "/org/gnome/Mutter/IdleMonitor/Core",
        "org.gnome.Mutter.IdleMonitor.GetIdletime",
    );
    match (locked, idle) {
        // Antworten sehen so aus: „(false,)“ bzw. „(uint64 12345,)“
        (Some(locked), Some(idle)) => {
            let ms = idle.chars().filter(char::is_ascii_digit).collect::<String>().parse().ok();
            match ms {
                Some(ms) => (Some(locked.contains("true")), Some(ms)),
                None => (None, None),
            }
        }
        _ => (None, None),
    }
}

// ------------------------------------------------------------ Ortszeit (libc)

#[repr(C)]
#[derive(Default)]
struct Tm {
    sec: i32,
    min: i32,
    hour: i32,
    mday: i32,
    mon: i32,
    year: i32,
    wday: i32,
    yday: i32,
    isdst: i32,
    gmtoff: i64,
    zone: usize,
}

extern "C" {
    fn tzset();
    fn localtime_r(time: *const i64, result: *mut Tm) -> *mut Tm;
}

struct LocalTime {
    year: i32,
    date: String,
    hour: usize,
    minute: i64,
}

fn local_time(unix: i64) -> Option<LocalTime> {
    let mut tm = Tm::default();
    // SAFETY: localtime_r schreibt nur in `tm`, dessen Aufbau glibcs struct tm (x86-64) entspricht
    let ok = unsafe {
        tzset();
        !localtime_r(&unix, &mut tm).is_null()
    };
    ok.then(|| LocalTime {
        year: tm.year + 1900,
        date: format!("{:04}-{:02}-{:02}", tm.year + 1900, tm.mon + 1, tm.mday),
        hour: tm.hour as usize,
        minute: tm.min as i64,
    })
}

// --------------------------------------------------------------- Rückblick-Datei

fn load_track(path: &Path) -> Value {
    let data = fs::read_to_string(path).ok().and_then(|text| json::parse(&text));
    match data {
        Some(data) if data.get("days").is_some_and(Value::is_object) => data,
        _ => Value::Object(vec![
            ("v".into(), Value::int(1)),
            ("days".into(), Value::Object(vec![])),
            ("names".into(), Value::Object(vec![])),
        ]),
    }
}

fn hours() -> Value {
    Value::Array(vec![Value::int(0); 24])
}

fn add_minutes(hours: &mut Value, hour: usize) {
    if let Value::Array(items) = hours {
        if let Some(slot) = items.get_mut(hour) {
            *slot = Value::int(slot.as_i64().unwrap_or(0) + SAMPLE_MINUTES);
        }
    }
}

/// Eine Messung (alle SAMPLE_MINUTES) eintragen.
fn record_sample(track_dir: &Path, now: i64, active: bool, running: &[(String, String)]) -> std::io::Result<()> {
    let tm = local_time(now).ok_or_else(|| std::io::Error::other("localtime_r fehlgeschlagen"))?;
    let path = track_dir.join(format!("{}.json", tm.year));
    let mut data = load_track(&path);
    {
        let new_day = || Value::Object(vec![("a".into(), hours()), ("g".into(), Value::Object(vec![]))]);
        let day = data.entry("days", || Value::Object(vec![])).entry(&tm.date, new_day);
        if !day.is_object() {
            *day = new_day();
        }
        if active {
            add_minutes(day.entry("a", hours), tm.hour);
            if tm.hour < 6 {
                let minute = tm.hour as i64 * 60 + tm.minute;
                let late = day.get("late").and_then(Value::as_i64).unwrap_or(0);
                day.set("late", Value::int(late.max(minute)));
            }
        }
        let played = day.entry("g", || Value::Object(vec![]));
        if !played.is_object() {
            *played = Value::Object(vec![]);
        }
        for (key, _) in running {
            add_minutes(played.entry(key, hours), tm.hour);
        }
    }
    let names = data.entry("names", || Value::Object(vec![]));
    if !names.is_object() {
        *names = Value::Object(vec![]);
    }
    for (key, name) in running {
        names.set(key, Value::String(name.clone()));
    }
    fs::create_dir_all(track_dir)?;
    let tmp = path.with_extension("json.tmp");
    fs::write(&tmp, json::to_string(&data))?;
    fs::rename(&tmp, &path)
}

fn main() -> ExitCode {
    let Some(home) = env::var_os("HOME").map(PathBuf::from) else { return ExitCode::SUCCESS };
    let track_dir = xdg_dir("XDG_DATA_HOME", &home, ".local/share").join("frametide/recap");
    let tracking_off = xdg_dir("XDG_CONFIG_HOME", &home, ".config").join("frametide/recap-tracking-off");
    let cmdline = fs::read_to_string("/proc/cmdline").unwrap_or_default();
    if tracking_off.exists() || cmdline.contains("boot=casper") {
        return ExitCode::SUCCESS;
    }
    let (locked, idle) = session_state();
    let locked = locked == Some(true);
    let running = if locked { Vec::new() } else { games::running_games(&home) };
    // Mit Controller spielen zählt nicht als Eingabe für GNOME → laufendes Spiel heißt aktiv
    let active = !locked && (!running.is_empty() || idle.is_some_and(|ms| ms < IDLE_LIMIT_MS));
    if active || !running.is_empty() {
        let now = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_secs() as i64);
        if let Err(err) = record_sample(&track_dir, now, active, &running) {
            eprintln!("frametide-recap-tracker: {err}");
            return ExitCode::FAILURE;
        }
    }
    ExitCode::SUCCESS
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn records_like_python() {
        let dir = env::temp_dir().join(format!("ft-recap-sample-{}", std::process::id()));
        // 2026-03-01 02:07 UTC
        env::set_var("TZ", "UTC");
        let now = 1772330820;
        let games = vec![("steam:570".to_string(), "Dota 2".to_string())];
        record_sample(&dir, now, true, &games).unwrap();
        record_sample(&dir, now, false, &games).unwrap();
        let text = fs::read_to_string(dir.join("2026.json")).unwrap();
        let mut a = vec!["0"; 24];
        a[2] = "5";
        let mut g = vec!["0"; 24];
        g[2] = "10";
        assert_eq!(
            text,
            format!(
                r#"{{"v":1,"days":{{"2026-03-01":{{"a":[{}],"g":{{"steam:570":[{}]}},"late":127}}}},"names":{{"steam:570":"Dota 2"}}}}"#,
                a.join(","),
                g.join(",")
            )
        );
        // Kaputte Datei → neu anfangen statt abbrechen
        fs::write(dir.join("2026.json"), "{kaputt").unwrap();
        record_sample(&dir, now, true, &[]).unwrap();
        assert!(fs::read_to_string(dir.join("2026.json")).unwrap().starts_with(r#"{"v":1,"days":{"2026-03-01""#));
        fs::remove_dir_all(&dir).unwrap();
    }
}
