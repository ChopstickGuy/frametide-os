//! Laufende Spiele erkennen – Rust-Fassung von recap_data.running_games() und
//! games.installed_games(). Gelesen werden nur eigene Prozesse aus /proc.

use std::fs;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

/// Windows-Programme, die keine Spiele sind (Launcher, Wine-Dienste, Helfer): exakte Namen …
const WINE_IGNORE: &[&str] = &[
    "explorer", "services", "winedevice", "plugplay", "svchost", "rpcss", "tabtip", "conhost", "start",
    "wineboot", "winemenubuilder", "steam", "steamwebhelper", "steamerrorreporter", "epicgameslauncher",
    "epicwebhelper", "agent", "ubisoftconnect", "upc", "uplaywebcore", "eadesktop", "eabackgroundservice",
    "rockstarservice", "start_protected_game", "dxsetup", "iexplore", "msedgewebview2", "qtwebengineprocess",
];
/// … und Namensanfänge
const WINE_IGNORE_PREFIX: &[&str] = &[
    "epiconlineservices", "battle.net", "blizzard", "galaxyclient", "gog", "launcher", "socialclub",
    "crashreport", "unitycrashhandler", "easyanticheat", "beservice", "vc_redist", "uninstall", "setup",
    "installer", "cefsharp",
];
const WINE_MIN_RSS_KB: u64 = 300 * 1024;
/// Schöne Namen für bekannte Spiele außerhalb von Steam
const KNOWN_EXES: &[(&str, &str)] = &[
    ("fortniteclient-win64-shipping", "Fortnite"),
    ("wow", "World of Warcraft"),
    ("wowclassic", "World of Warcraft Classic"),
    ("overwatch", "Overwatch 2"),
    ("diablo iv", "Diablo IV"),
    ("diablo immortal", "Diablo Immortal"),
    ("hearthstone", "Hearthstone"),
    ("rocketleague", "Rocket League"),
    ("gta5", "GTA V"),
    ("valorant", "Valorant"),
    ("leagueclient", "League of Legends"),
    ("league of legends", "League of Legends"),
    ("eldenring", "Elden Ring"),
    ("cyberpunk2077", "Cyberpunk 2077"),
    ("witcher3", "The Witcher 3"),
    ("fallguys_client_game", "Fall Guys"),
    ("genshinimpact", "Genshin Impact"),
];
const EXE_SUFFIXES: &[&str] =
    &["-Win64-Shipping", "-Win64", "_x64", "x64", "_dx12", "_dx11", "_DX12", "_DX11", "_BE", "_EAC"];
/// Werkzeuge, die Steam wie Spiele installiert
const TOOL_PREFIXES: &[&str] = &["proton", "steam linux runtime", "steamworks common", "steamvr"];

fn wine_ignored(stem: &str) -> bool {
    let stem = stem.to_lowercase();
    WINE_IGNORE.contains(&stem.as_str()) || WINE_IGNORE_PREFIX.iter().any(|p| stem.starts_with(p))
}

/// Letzter Teil eines Windows- oder Linux-Pfads
fn base_name(exe: &str) -> &str {
    exe.rsplit(['\\', '/']).next().unwrap_or(exe)
}

/// Endung „.exe“ (beliebige Schreibweise) entfernen
fn strip_exe(name: &str) -> &str {
    let n = name.len();
    if n >= 4 && name.is_char_boundary(n - 4) && name[n - 4..].eq_ignore_ascii_case(".exe") {
        &name[..n - 4]
    } else {
        name
    }
}

/// Lesbarer Name aus dem Programmpfad: „Game_x64.exe“ → „Game“, „MyCoolGame.exe“ → „My Cool Game“.
pub fn pretty_exe(exe: &str) -> String {
    let base = base_name(exe);
    let mut stem = strip_exe(base);
    let lower = stem.to_lowercase();
    if let Some((_, name)) = KNOWN_EXES.iter().find(|(k, _)| *k == lower) {
        return name.to_string();
    }
    // Erste (= am weitesten links beginnende) Endung entfernen, wie Pythons re.sub(…$)
    'search: for (i, _) in stem.char_indices() {
        for suffix in EXE_SUFFIXES {
            if stem[i..].eq_ignore_ascii_case(suffix) {
                stem = &stem[..i];
                break 'search;
            }
        }
    }
    let replaced = stem.replace(['_', '-'], " ");
    let mut spaced = String::with_capacity(replaced.len() + 8);
    let mut prev = None;
    for c in replaced.chars() {
        if c.is_ascii_uppercase() && prev.is_some_and(|p: char| p.is_ascii_lowercase()) {
            spaced.push(' ');
        }
        spaced.push(c);
        prev = Some(c);
    }
    let joined = spaced.split_whitespace().collect::<Vec<_>>().join(" ");
    if joined.is_empty() { base.to_string() } else { joined }
}

fn read(path: &str) -> Vec<u8> {
    fs::read(path).unwrap_or_default()
}

fn steam_app_id(pid: &str) -> Option<String> {
    let environ = read(&format!("/proc/{pid}/environ"));
    let value = environ.split(|&b| b == 0).find_map(|item| item.strip_prefix(b"SteamAppId="))?;
    let value = String::from_utf8_lossy(value).into_owned();
    (!value.is_empty() && value.bytes().all(|b| b.is_ascii_digit()) && value != "0").then_some(value)
}

fn rss_kb(pid: &str) -> u64 {
    let status = String::from_utf8_lossy(&read(&format!("/proc/{pid}/status"))).into_owned();
    status
        .lines()
        .find_map(|l| l.strip_prefix("VmRSS:"))
        .and_then(|v| v.split_whitespace().next()?.parse().ok())
        .unwrap_or(0)
}

/// Spiele, die gerade laufen: (Schlüssel, Name) in Fundreihenfolge.
pub fn running_games(home: &Path) -> Vec<(String, String)> {
    let mut found: Vec<(String, Option<String>)> = Vec::new();
    let mut wine: Vec<(u64, String)> = Vec::new();
    let Ok(uid) = fs::metadata("/proc/self").map(|m| m.uid()) else { return Vec::new() };
    let Ok(entries) = fs::read_dir("/proc") else { return Vec::new() };
    for entry in entries.flatten() {
        let pid = entry.file_name().to_string_lossy().into_owned();
        if pid.is_empty() || !pid.bytes().all(|b| b.is_ascii_digit()) {
            continue;
        }
        if fs::metadata(format!("/proc/{pid}")).map(|m| m.uid()).ok() != Some(uid) {
            continue;
        }
        if let Some(appid) = steam_app_id(&pid) {
            let key = format!("steam:{appid}");
            if !found.iter().any(|(k, _)| *k == key) {
                found.push((key, None));
            }
            continue;
        }
        let cmdline = read(&format!("/proc/{pid}/cmdline"));
        let mut args = cmdline.split(|&b| b == 0);
        let first = String::from_utf8_lossy(args.next().unwrap_or_default()).into_owned();
        if first.to_lowercase().ends_with(".exe") {
            if !wine_ignored(strip_exe(base_name(&first))) {
                wine.push((rss_kb(&pid), first));
            }
        } else if first.rsplit('/').next() == Some("java") && cmdline.to_ascii_lowercase().windows(9).any(|w| w == b"minecraft") {
            match found.iter_mut().find(|(k, _)| k == "minecraft") {
                Some(entry) => entry.1 = Some("Minecraft".into()),
                None => found.push(("minecraft".into(), Some("Minecraft".into()))),
            }
        }
    }
    // Das Windows-Programm mit dem meisten Speicher ist das Spiel (Launcher & Co. sind kleiner)
    if let Some((rss, exe)) = wine.into_iter().max() {
        if rss >= WINE_MIN_RSS_KB {
            let name = pretty_exe(&exe);
            let key = format!("exe:{}", name.to_lowercase());
            match found.iter_mut().find(|(k, _)| *k == key) {
                Some(entry) => entry.1 = Some(name),
                None => found.push((key, Some(name))),
            }
        }
    }
    let libraries = if found.iter().any(|(_, n)| n.is_none()) { steam_libraries(home) } else { Vec::new() };
    found
        .into_iter()
        .map(|(key, name)| {
            let name = name.unwrap_or_else(|| {
                let appid = key.split_once(':').map_or(key.as_str(), |(_, id)| id);
                steam_game_name(&libraries, appid).unwrap_or_else(|| appid.to_string())
            });
            (key, name)
        })
        .collect()
}

// ------------------------------------------------------------ Steam-Dateien

/// Zeichenketten aus Valves KeyValues-Format (libraryfolders.vdf, appmanifest_*.acf) als
/// flache Liste von (Schlüssel, Wert) – für die paar Felder hier reicht das.
fn vdf_pairs(text: &str) -> Vec<(String, String)> {
    let mut tokens: Vec<Option<String>> = Vec::new(); // None = Klammer
    let mut chars = text.chars();
    while let Some(c) = chars.next() {
        match c {
            '{' | '}' => tokens.push(None),
            '"' => {
                let mut s = String::new();
                while let Some(c) = chars.next() {
                    match c {
                        '"' => break,
                        '\\' => match chars.next() {
                            Some('\\') => s.push('\\'),
                            Some(other) => {
                                s.push('\\');
                                s.push(other)
                            }
                            None => break,
                        },
                        _ => s.push(c),
                    }
                }
                tokens.push(Some(s));
            }
            _ => {}
        }
    }
    let mut pairs = Vec::new();
    let mut key: Option<String> = None;
    for token in tokens {
        match (token, key.take()) {
            (Some(s), None) => key = Some(s),
            (Some(value), Some(k)) => pairs.push((k, value)),
            (None, _) => {}
        }
    }
    pairs
}

fn steam_libraries(home: &Path) -> Vec<PathBuf> {
    let roots = [".local/share/Steam", ".steam/steam", ".var/app/com.valvesoftware.Steam/.local/share/Steam"];
    let mut libraries: Vec<PathBuf> = Vec::new();
    for root in roots {
        let Ok(text) = fs::read(home.join(root).join("steamapps/libraryfolders.vdf")) else { continue };
        for (key, value) in vdf_pairs(&String::from_utf8_lossy(&text)) {
            if key != "path" || value.is_empty() {
                continue;
            }
            let path = Path::new(&value).join("steamapps");
            let real = fs::canonicalize(&path).unwrap_or_else(|_| path.clone());
            if path.is_dir() && !libraries.iter().any(|l| fs::canonicalize(l).unwrap_or_else(|_| l.clone()) == real) {
                libraries.push(path);
            }
        }
    }
    libraries
}

fn steam_game_name(libraries: &[PathBuf], appid: &str) -> Option<String> {
    libraries.iter().find_map(|library| {
        let text = fs::read(library.join(format!("appmanifest_{appid}.acf"))).ok()?;
        let name = vdf_pairs(&String::from_utf8_lossy(&text)).into_iter().find(|(k, _)| k == "name")?.1;
        let lower = name.to_lowercase();
        (!name.is_empty() && !TOOL_PREFIXES.iter().any(|p| lower.starts_with(p))).then_some(name)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pretty_names() {
        for (exe, want) in [
            ("C:\\Games\\FortniteClient-Win64-Shipping.exe", "Fortnite"),
            ("Z:/x/MyCoolGame-Win64-Shipping.EXE", "My Cool Game"),
            ("Game_x64.exe", "Game"),
            ("Gamex64.exe", "Game"),
            ("Some_Game_DX12_BE.exe", "Some Game DX12"),
            ("hello-world.exe", "hello world"),
            ("_x64.exe", "_x64.exe"),
            ("Pokémon_Spiel.exe", "Pokémon Spiel"),
            ("eldenring.exe", "Elden Ring"),
        ] {
            assert_eq!(pretty_exe(exe), want, "{exe}");
        }
    }

    #[test]
    fn wine_helpers_ignored() {
        assert!(wine_ignored("Battle.net Launcher"));
        assert!(wine_ignored("EasyAntiCheat_EOS"));
        assert!(wine_ignored("steam"));
        assert!(!wine_ignored("steamgame"));
        assert!(!wine_ignored("Cyberpunk2077"));
    }

    #[test]
    fn steam_manifest_name() {
        let dir = std::env::temp_dir().join(format!("ft-recap-test-{}", std::process::id()));
        let lib = dir.join("lib/steamapps");
        fs::create_dir_all(&lib).unwrap();
        fs::create_dir_all(dir.join(".local/share/Steam/steamapps")).unwrap();
        fs::write(
            dir.join(".local/share/Steam/steamapps/libraryfolders.vdf"),
            format!("\"libraryfolders\"\n{{\n\t\"0\"\n\t{{\n\t\t\"path\"\t\t\"{}\"\n\t}}\n}}\n", dir.join("lib").display()),
        )
        .unwrap();
        fs::write(lib.join("appmanifest_570.acf"), "\"AppState\"\n{\n\t\"appid\"\t\"570\"\n\t\"name\"\t\"Dota 2\"\n}\n").unwrap();
        fs::write(lib.join("appmanifest_1.acf"), "\"AppState\"\n{\n\t\"name\"\t\"Proton 9.0\"\n}\n").unwrap();
        let libraries = steam_libraries(&dir);
        assert_eq!(libraries.len(), 1);
        assert_eq!(steam_game_name(&libraries, "570").as_deref(), Some("Dota 2"));
        assert_eq!(steam_game_name(&libraries, "1"), None);
        assert_eq!(steam_game_name(&libraries, "2"), None);
        fs::remove_dir_all(&dir).unwrap();
    }
}
