//! frametide-helper – privilegierte Aktionen für Store und Center.
//!
//! Wird ausschließlich per pkexec aufgerufen (Polkit-Aktion org.frametide.helper)
//! und führt nur fest definierte, geprüfte Befehle aus – keine beliebigen Kommandos.
//!
//! Rust-Fassung mit denselben Befehlen und Ausgaben wie frametide-helper.py, die als
//! Rückfallebene mitgeliefert wird: Gerät dieses Programm in einen unerwarteten Zustand
//! (panic), übernimmt die Python-Fassung mit denselben Argumenten. Liegt die Datei
//! /etc/frametide/helper-python vor, wird immer die Python-Fassung verwendet.

mod sys;

use frametide_common::json::Value;
use frametide_common::sha256;
use std::fs;
use std::os::unix::fs::{symlink, PermissionsExt};
use std::path::Path;
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;
use sys::{capture, download, fetch_json, mkdirs, path, read, remove_if_exists, run, write, TempDir, R};

const USAGE: &str = "frametide-helper – privilegierte Aktionen für Store und Center.

Wird ausschließlich per pkexec aufgerufen (Polkit-Aktion org.frametide.helper)
und führt nur fest definierte, geprüfte Befehle aus – keine beliebigen Kommandos.
";
const PYTHON_HELPER: &str = "/usr/lib/frametide/frametide-helper.py";
const FORCE_PYTHON: &str = "/etc/frametide/helper-python";

const CRAFT_REPOS: &[(&str, &str)] = &[
    ("wordcraft", "wordcraft"), ("gridcraft", "gridcraft"), ("deckcraft", "deckcraft"),
    ("pdfcraft", "pdfcraft"), ("photocraft", "photocraft"), ("lightcraft", "lightcraft"),
    ("vectorcraft", "vectorcraft"), ("filmcraft", "filmcraft"), ("effectcraft", "effectcraft"),
    ("soundcraft", "soundcraft"), ("designcraft", "designcraft"), ("figcraft", "figcraft"),
    ("cadcraft", "cadcraft"), ("artcraft-launcher", "craft-launcher"),
];
/// Hersteller-Pakete (.deb von der offiziellen Adresse; der Paketname wird geprüft)
const VENDOR_DEBS: &[(&str, &str, &str)] = &[
    ("curseforge", "https://curseforge.overwolf.com/downloads/curseforge-latest-linux.deb", "curseforge"),
    ("sniffnet", "https://github.com/GyulyVGC/sniffnet/releases/latest/download/Sniffnet_LinuxDEB_amd64.deb", "sniffnet"),
    (
        "epic-games",
        "https://launcher-public-service-prod06.ol.epicgames.com/launcher/api/installer/download/EpicGamesLauncher-x86_64.deb",
        "epic-games-launcher",
    ),
];

/// Dateiname eines Release-Anhangs: Anfang, Ende und erlaubte Zeichen dazwischen
struct AssetName {
    prefix: &'static str,
    middle: Option<&'static str>,
    suffix: &'static str,
}

impl AssetName {
    fn matches(&self, name: &str) -> bool {
        let Some(rest) = name.strip_prefix(self.prefix).and_then(|r| r.strip_suffix(self.suffix)) else {
            return false;
        };
        match self.middle {
            Some(chars) => !rest.is_empty() && rest.chars().all(|c| chars.contains(c)),
            None => true,
        }
    }
}

/// Hersteller-Pakete aus GitHub-Releases (SHA256 aus der Release-API, Paketname wird geprüft);
/// „Aktualisieren“ in der Steuerung holt neue Versionen
struct GithubDeb {
    id: &'static str,
    repo: &'static str,
    asset: AssetName,
    package: &'static str,
    service: Option<&'static str>,
}

const GITHUB_DEBS: &[GithubDeb] = &[GithubDeb {
    id: "lact",
    repo: "ilya-zlobintsev/LACT",
    asset: AssetName { prefix: "lact-", middle: Some("0123456789."), suffix: "-0.amd64.ubuntu-2604.deb" },
    package: "lact",
    service: Some("lactd.service"),
}];

/// Werkzeuge aus GitHub-Releases (SHA256-geprüft, nur die erwartete Programmdatei wird übernommen)
struct GithubTool {
    id: &'static str,
    repo: &'static str,
    asset: AssetName,
    binary: &'static str,
    caps: Option<&'static str>,
    exec: &'static str,
    name: &'static str,
    comment: &'static str,
    icon: &'static str,
}

const GITHUB_TOOLS: &[GithubTool] = &[GithubTool {
    id: "net-merge",
    repo: "net-merge/net-merge",
    asset: AssetName { prefix: "", middle: None, suffix: "-linux-x86_64.tar.gz" },
    binary: "net-merge",
    caps: Some("cap_net_admin,cap_net_raw+ep"),
    exec: "net-merge tray",
    name: "net-merge",
    comment: "Alle Internetverbindungen gleichzeitig nutzen",
    icon: "network-transmit-receive",
}];

const TOOLS_DIR: &str = "/opt/frametide/tools";
const LOCAL_BIN: &str = "/usr/local/bin";
const LOCAL_APPS: &str = "/usr/local/share/applications";
const FAN_DRIVERS: &[&str] = &["it87-dkms", "nct6687d-dkms"];
const OPTIONS: &[&str] = &["AMD64V3", "AMD_OVERDRIVE", "SMBUS_LAX", "MITIGATIONS_OFF", "AC_PERFORMANCE"];
const CONF: &str = "/etc/frametide/hwsetup.conf";
/// sched_ext-CPU-Scheduler (Paket frametide-scx); "default" = Standard-Scheduler des Kernels
const SCHEDULERS: &[&str] = &["default", "lavd", "bpfland"];
const SCX_SERVICE: &str = "frametide-scx.service";
/// Optionale neueste Mesa-Treiber (Kisak-PPA, enthält auch 32-Bit-Pakete für Steam)
const MESA_SOURCE: &str = "/etc/apt/sources.list.d/frametide-mesa-latest.sources";
const MESA_KEY: &str = "/usr/share/frametide/keyrings/kisak-mesa.gpg";
const MESA_URL: &str = "https://ppa.launchpadcontent.net/kisak/kisak-mesa/ubuntu";
const MESA_PIN: &str = "/etc/apt/preferences.d/frametide-mesa-revert";
const LOCK: &str = "DPkg::Lock::Timeout=300";

/// apt-get mit Fortschritt als "dlstatus:/pmstatus:" für Store und Center
fn apt(rest: &[&str]) -> Vec<String> {
    let mut argv = args![
        "apt-get", "-y", "-o", LOCK, "-o", "Dpkg::Options::=--force-confold", "-o", "APT::Status-Fd=1"
    ]
    .to_vec();
    argv.extend(rest.iter().map(|s| s.to_string()));
    argv
}

fn apt_update() -> R {
    run(&args!["apt-get", "-o", LOCK, "update"], true).map(drop)
}

// ------------------------------------------------------------------ Texte

static ENGLISH: AtomicBool = AtomicBool::new(false);

fn t(text: &str) -> &str {
    if !ENGLISH.load(Ordering::Relaxed) {
        return text;
    }
    match text {
        "neueste Version wird ermittelt" => "looking up latest version",
        "ist aktuell" => "is up to date",
        "wird heruntergeladen" => "downloading",
        "Prüfsumme OK, wird installiert" => "checksum OK, installing",
        "Paketquellen werden aktualisiert" => "Refreshing package sources",
        "System-Pakete werden aktualisiert" => "Updating system packages",
        "Flatpak-Apps werden aktualisiert" => "Updating Flatpak apps",
        "ArtCraft-Apps werden aktualisiert" => "Updating ArtCraft apps",
        "Wird installiert" => "Installing",
        "Wird entfernt" => "Removing",
        "NVIDIA-Treiber wird installiert" => "Installing NVIDIA driver",
        "Fertig – bitte neu starten" => "Done – please restart",
        "wird installiert (bei Secure Boot fragt der nächste Start nach dem MOK-Passwort)" => {
            "installing (with Secure Boot the next boot asks for the MOK password)"
        }
        "Firmware-Updates (fwupd)" => "Firmware updates (fwupd)",
        "gespeichert, Einstellungen werden angewendet" => "saved, applying settings",
        "Fertig" => "Done",
        "wird aktualisiert" => "updating",
        "Neueste Mesa-Treiber werden eingerichtet" => "Setting up latest Mesa drivers",
        "Mesa-Treiber von Ubuntu werden wiederhergestellt" => "Restoring Ubuntu's Mesa drivers",
        "Prüfsumme stimmt nicht – Download verworfen" => "checksum mismatch – download discarded",
        "sched_ext-Scheduler werden installiert" => "Installing sched_ext schedulers",
        "CPU-Scheduler" => "CPU scheduler",
        "ist aktiv" => "is active",
        "Standard-Scheduler des Kernels ist aktiv" => "Kernel's default scheduler is active",
        "ließ sich nicht laden – Standard-Scheduler bleibt aktiv. Details: journalctl -u frametide-scx" => {
            "could not be loaded – the default scheduler stays active. Details: journalctl -u frametide-scx"
        }
        _ => text,
    }
}

/// Statuszeile; Teile in t() werden übersetzt, Namen/Versionen bleiben.
fn say(parts: &[&str]) {
    println!("» {}", parts.join(" "));
}

// ------------------------------------------------------------ Prüfungen

/// Paketname wie ^[a-z0-9][a-z0-9+.-]{1,80}(:i386)?$
fn valid_package(name: &str) -> bool {
    let base = name.strip_suffix(":i386").unwrap_or(name);
    let mut chars = base.chars();
    let first_ok = chars.next().is_some_and(|c| c.is_ascii_lowercase() || c.is_ascii_digit());
    let rest = chars.as_str();
    first_ok
        && (1..=80).contains(&rest.len())
        && rest.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || "+.-".contains(c))
}

fn packages(args: &[String]) -> R<Vec<String>> {
    let bad: Vec<&str> = args.iter().filter(|p| !valid_package(p)).map(String::as_str).collect();
    if args.is_empty() || !bad.is_empty() {
        let list = if bad.is_empty() { "(keine)".to_string() } else { bad.join(" ") };
        return Err(format!("Ungültige Paketnamen: {list}"));
    }
    Ok(args.to_vec())
}

/// nvidia-driver-<Nummer>[-open|-server|-server-open] → Nummer
fn nvidia_driver(name: &str) -> Option<&str> {
    let rest = name.strip_prefix("nvidia-driver-")?;
    let end = rest.find(|c: char| !c.is_ascii_digit()).unwrap_or(rest.len());
    let (number, flavor) = rest.split_at(end);
    (!number.is_empty() && ["", "-open", "-server", "-server-open"].contains(&flavor)).then_some(number)
}

fn release_of(repo: &str) -> R<Value> {
    fetch_json(&format!("https://api.github.com/repos/{repo}/releases/latest"))
}

fn text<'a>(value: &'a Value, key: &str) -> &'a str {
    value.get(key).and_then(Value::as_str).unwrap_or("")
}

fn tag_version(release: &Value) -> &str {
    let tag = text(release, "tag_name");
    tag.trim_start_matches('v')
}

/// Prüfsumme aus der Release-API („sha256:…“), leer wenn GitHub keine liefert
fn digest(asset: &Value) -> &str {
    let d = text(asset, "digest");
    d.strip_prefix("sha256:").unwrap_or(d)
}

/// Anhang-Dateiname als sicherer Name im Temp-Ordner (keine Pfadteile)
fn asset_file(tmp: &TempDir, asset: &Value) -> R<std::path::PathBuf> {
    let name = text(asset, "name");
    if name.is_empty() || name.contains('/') || name == "." || name == ".." {
        return Err(format!("Ungültiger Dateiname „{name}“"));
    }
    Ok(tmp.path().join(name))
}

fn sha256_of(path: &Path) -> R<String> {
    sha256::file_hex(path).map_err(|e| format!("{}: {e}", path.display()))
}

fn is_newer(package: &str, version: &str) -> R<bool> {
    let (_, out) = capture(&args!["dpkg-query", "-W", "-f=${Version}", package])?;
    let current = out.split('-').next().unwrap_or("");
    Ok(current.is_empty() || run(&args!["dpkg", "--compare-versions", version, "gt", current], false)? == 0)
}

/// Welche der Pakete installiert sind (Status „ii“)
fn installed(packages: &[&str]) -> R<Vec<String>> {
    let mut argv = args!["dpkg-query", "-W", "-f=${Package} ${db:Status-Abbrev}\n"].to_vec();
    argv.extend(packages.iter().map(|p| p.to_string()));
    let (_, out) = capture(&argv)?;
    Ok(out
        .lines()
        .filter_map(|l| {
            let mut words = l.split_whitespace();
            let name = words.next()?;
            (words.next() == Some("ii")).then(|| name.to_string())
        })
        .collect())
}

// ------------------------------------------------------------ ArtCraft

fn craft_install(apps: &[String], only_newer: bool) -> R {
    for app in apps {
        let Some((_, repo)) = CRAFT_REPOS.iter().find(|(id, _)| id == app) else {
            return Err(format!("Unbekannte Craft-App: {app}"));
        };
        say(&[&format!("{app}:"), t("neueste Version wird ermittelt")]);
        let release = release_of(&format!("storytold/{repo}"))?;
        let asset = release
            .get("assets")
            .map(Value::as_array)
            .unwrap_or_default()
            .iter()
            .find(|a| text(a, "name").ends_with("-linux-x86_64.deb"))
            .ok_or_else(|| format!("{app}: kein Linux-Paket im Release"))?;
        if only_newer && !is_newer(app, tag_version(&release))? {
            say(&[app, t("ist aktuell")]);
            continue;
        }
        let expected = digest(asset);
        if expected.is_empty() {
            return Err(format!("{app}: keine Prüfsumme veröffentlicht – Abbruch"));
        }
        let url = text(asset, "browser_download_url");
        if !url.starts_with("https://github.com/storytold/") {
            return Err(format!("{app}: unerwartete Download-Adresse"));
        }
        let tmp = TempDir::new()?;
        let file = asset_file(&tmp, asset)?;
        let size = asset.get("size").and_then(Value::as_i64).unwrap_or(0) / 1_000_000;
        say(&[app, text(&release, "tag_name"), t("wird heruntergeladen"), &format!("({size} MB)")]);
        download(url, &file, Some(app))?;
        if sha256_of(&file)? != expected {
            return Err(format!("{app}: Prüfsumme stimmt nicht – Download verworfen"));
        }
        say(&[&format!("{app}:"), t("Prüfsumme OK, wird installiert")]);
        tmp.open_for_apt()?;
        run(&apt(&["install", &file.to_string_lossy()]), true)?;
    }
    Ok(())
}

fn craft_installed() -> R<Vec<String>> {
    installed(&CRAFT_REPOS.iter().map(|(id, _)| *id).collect::<Vec<_>>())
}

// ----------------------------------------------------- Hersteller-Pakete

fn github_deb_install(spec: &GithubDeb, only_newer: bool) -> R {
    let app = spec.id;
    say(&[&format!("{app}:"), t("neueste Version wird ermittelt")]);
    let release = release_of(spec.repo)?;
    let asset = release
        .get("assets")
        .map(Value::as_array)
        .unwrap_or_default()
        .iter()
        .find(|a| spec.asset.matches(text(a, "name")))
        .ok_or_else(|| format!("{app}: kein passendes Paket im Release {}", text(&release, "tag_name")))?;
    if only_newer && !is_newer(spec.package, tag_version(&release))? {
        say(&[app, t("ist aktuell")]);
        return Ok(());
    }
    let expected = digest(asset);
    let url = text(asset, "browser_download_url");
    if expected.is_empty() || !url.starts_with(&format!("https://github.com/{}/", spec.repo)) {
        return Err(format!("{app}: keine Prüfsumme oder unerwartete Adresse – Abbruch"));
    }
    {
        let tmp = TempDir::new()?;
        tmp.open_for_apt()?;
        let file = asset_file(&tmp, asset)?;
        let size = asset.get("size").and_then(Value::as_i64).unwrap_or(0) / 1_000_000;
        say(&[app, text(&release, "tag_name"), t("wird heruntergeladen"), &format!("({size} MB)")]);
        download(url, &file, Some(app))?;
        if sha256_of(&file)? != expected {
            return Err(format!("{app}: {}", t("Prüfsumme stimmt nicht – Download verworfen")));
        }
        let (_, name) = capture(&args!["dpkg-deb", "-f", file.to_string_lossy(), "Package"])?;
        if name.trim() != spec.package {
            return Err(format!("{app}: unerwartetes Paket „{}“ – Abbruch", name.trim()));
        }
        say(&[&format!("{app}:"), t("Prüfsumme OK, wird installiert")]);
        run(&apt(&["install", &file.to_string_lossy()]), true)?;
    }
    if let Some(service) = spec.service {
        run(&args!["systemctl", "enable", "--now", service], false)?;
    }
    Ok(())
}

fn github_debs_installed() -> R<Vec<&'static GithubDeb>> {
    let names: Vec<&str> = GITHUB_DEBS.iter().map(|s| s.package).collect();
    let present = installed(&names)?;
    Ok(GITHUB_DEBS.iter().filter(|s| present.iter().any(|p| p == s.package)).collect())
}

fn vendor_install(app_id: &str) -> R {
    if let Some(spec) = GITHUB_DEBS.iter().find(|s| s.id == app_id) {
        return github_deb_install(spec, false);
    }
    let Some((_, url, expected)) = VENDOR_DEBS.iter().find(|(id, _, _)| *id == app_id) else {
        return Err(format!("Unbekanntes Hersteller-Paket: {app_id}"));
    };
    let tmp = TempDir::new()?;
    tmp.open_for_apt()?;
    let file = tmp.path().join(format!("{app_id}.deb"));
    say(&[app_id, t("wird heruntergeladen")]);
    download(url, &file, Some(app_id))?;
    let (_, name) = capture(&args!["dpkg-deb", "-f", file.to_string_lossy(), "Package"])?;
    if name.trim() != *expected {
        return Err(format!("{app_id}: unerwartetes Paket „{}“ – Abbruch", name.trim()));
    }
    run(&apt(&["install", &file.to_string_lossy()]), true).map(drop)
}

// ------------------------------------------------------ GitHub-Werkzeuge

fn github_tool(tool_id: &str) -> R<&'static GithubTool> {
    GITHUB_TOOLS.iter().find(|t| t.id == tool_id).ok_or_else(|| format!("Unbekanntes Werkzeug: {tool_id}"))
}

/// Die erste reguläre Datei mit diesem Namen aus dem Archiv holen (ohne den Rest zu entpacken)
fn extract_binary(archive: &Path, binary: &str) -> R<Vec<u8>> {
    let (rc, listing) = capture(&args!["tar", "-tvzf", archive.to_string_lossy()])?;
    let (_, names) = capture(&args!["tar", "-tzf", archive.to_string_lossy()])?;
    if rc != 0 {
        return Err(format!("{}: kein lesbares Archiv", archive.display()));
    }
    // Zeilen von „tar -tv“ beginnen mit dem Typ („-“ = reguläre Datei), „tar -t“ liefert die Namen
    let member = listing
        .lines()
        .zip(names.lines())
        .find(|(long, name)| long.starts_with('-') && Path::new(name).file_name() == Some(binary.as_ref()))
        .map(|(_, name)| name.to_string())
        .ok_or_else(|| format!("{binary} fehlt im Archiv"))?;
    let out = std::process::Command::new("tar")
        .args(["-xzOf", &archive.to_string_lossy(), "--", &member])
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .output()
        .map_err(|e| format!("tar: {e}"))?;
    if !out.status.success() {
        return Err(format!("{binary} ließ sich nicht entpacken"));
    }
    Ok(out.stdout)
}

fn github_tool_install(tool_id: &str, only_newer: bool) -> R {
    let tool = github_tool(tool_id)?;
    let release = release_of(tool.repo)?;
    let version = tag_version(&release).to_string();
    let version_file = path(TOOLS_DIR).join(tool_id).join("VERSION");
    if only_newer && read(&version_file).is_some_and(|v| v.trim() == version) {
        say(&[tool_id, t("ist aktuell")]);
        return Ok(());
    }
    let asset = release
        .get("assets")
        .map(Value::as_array)
        .unwrap_or_default()
        .iter()
        .find(|a| tool.asset.matches(text(a, "name")))
        .ok_or_else(|| format!("{tool_id}: kein passendes Archiv im Release"))?;
    let expected = digest(asset);
    let url = text(asset, "browser_download_url");
    if expected.is_empty() || !url.starts_with(&format!("https://github.com/{}/", tool.repo)) {
        return Err(format!("{tool_id}: keine Prüfsumme oder unerwartete Adresse – Abbruch"));
    }
    let data = {
        let tmp = TempDir::new()?;
        let file = asset_file(&tmp, asset)?;
        say(&[tool_id, text(&release, "tag_name"), t("wird heruntergeladen")]);
        download(url, &file, None)?;
        if sha256_of(&file)? != expected {
            return Err(format!("{tool_id}: Prüfsumme stimmt nicht – Download verworfen"));
        }
        say(&[&format!("{tool_id}:"), t("Prüfsumme OK, wird installiert")]);
        extract_binary(&file, tool.binary)?
    };
    let target_dir = path(TOOLS_DIR).join(tool_id);
    mkdirs(&target_dir)?;
    let binary = target_dir.join(tool.binary);
    let staged = target_dir.join(format!("{}.new", tool.binary));
    fs::write(&staged, &data).map_err(|e| format!("{}: {e}", staged.display()))?;
    fs::set_permissions(&staged, fs::Permissions::from_mode(0o755)).map_err(|e| e.to_string())?;
    fs::rename(&staged, &binary).map_err(|e| e.to_string())?;
    if let Some(caps) = tool.caps {
        run(&args!["setcap", caps, binary.to_string_lossy()], true)?;
    }
    let link = path(LOCAL_BIN).join(tool.binary);
    let is_link = fs::symlink_metadata(&link).is_ok_and(|m| m.file_type().is_symlink());
    if is_link || !link.exists() {
        if is_link {
            remove_if_exists(&link)?;
        }
        // Ziel ist der echte Pfad, auch im Test
        symlink(&binary, &link).map_err(|e| format!("{}: {e}", link.display()))?;
    }
    let apps = path(LOCAL_APPS);
    mkdirs(&apps)?;
    write(
        &apps.join(format!("frametide-tool-{tool_id}.desktop")),
        &format!(
            "[Desktop Entry]\nType=Application\nName={}\nComment={}\nExec={}\nIcon={}\nTerminal=false\nCategories=Network;\n",
            tool.name, tool.comment, tool.exec, tool.icon
        ),
    )?;
    write(&version_file, &format!("{version}\n"))
}

fn github_tool_remove(tool_id: &str) -> R {
    let tool = github_tool(tool_id)?;
    let link = path(LOCAL_BIN).join(tool.binary);
    if fs::symlink_metadata(&link).is_ok_and(|m| m.file_type().is_symlink()) {
        remove_if_exists(&link)?;
    }
    remove_if_exists(&path(LOCAL_APPS).join(format!("frametide-tool-{tool_id}.desktop")))?;
    let _ = fs::remove_dir_all(path(TOOLS_DIR).join(tool_id));
    Ok(())
}

// ------------------------------------------------------------ Optionen

fn write_conf(key: &str, value: &str) -> R {
    let conf = path(CONF);
    let prefix = format!("{key}=");
    let mut lines: Vec<String> =
        read(&conf).unwrap_or_default().lines().filter(|l| !l.starts_with(&prefix)).map(String::from).collect();
    lines.push(format!("{key}={value}"));
    if let Some(dir) = conf.parent() {
        mkdirs(dir)?;
    }
    write(&conf, &(lines.join("\n") + "\n"))
}

fn set_option(key: &str, value: &str) -> R {
    if !OPTIONS.contains(&key) || !["yes", "no"].contains(&value) {
        return Err("Ungültige Option".into());
    }
    write_conf(key, value)?;
    say(&[&format!("{key}={value}"), t("gespeichert, Einstellungen werden angewendet")]);
    if key == "AC_PERFORMANCE" {
        // nur das Energieprofil, kein Treiber-Durchlauf
        if value == "no" {
            run(&args!["powerprofilesctl", "set", "balanced"], false)?;
        }
        run(&args!["systemctl", "start", "frametide-power-profile.service"], false)?;
        return Ok(());
    }
    run(&args!["/usr/sbin/frametide-hwsetup", "--apply"], true).map(drop)
}

/// (Zustand, Name) des laufenden sched_ext-Schedulers, z. B. ("enabled", "lavd_1.1.5")
fn scx_state() -> (String, String) {
    let get = |p: &str| read(&path(p)).unwrap_or_default().trim().to_string();
    (get("/sys/kernel/sched_ext/state"), get("/sys/kernel/sched_ext/root/ops"))
}

/// sched_ext-Scheduler wählen. Lädt er nicht, bleibt der Standard-Scheduler des Kernels aktiv.
fn set_scheduler(name: &str) -> R {
    if !SCHEDULERS.contains(&name) {
        return Err("Ungültiger Scheduler".into());
    }
    if name != "default" && !path("/usr/lib/frametide/scx-start").exists() {
        say(&[t("sched_ext-Scheduler werden installiert")]);
        apt_update()?;
        run(&apt(&["install", "frametide-scx"]), true)?;
    }
    write_conf("SCX_SCHEDULER", name)?;
    if name == "default" {
        run(&args!["systemctl", "disable", "--now", SCX_SERVICE], false)?;
        say(&[t("Standard-Scheduler des Kernels ist aktiv")]);
        return Ok(());
    }
    run(&args!["systemctl", "reset-failed", SCX_SERVICE], false)?;
    run(&args!["systemctl", "enable", SCX_SERVICE], true)?;
    run(&args!["systemctl", "restart", SCX_SERVICE], true)?;
    for _ in 0..40 {
        // Laden dauert meist unter einer Sekunde
        let (state, ops) = scx_state();
        if state == "enabled" && ops.starts_with(name) {
            say(&[&format!("{} {name}", t("CPU-Scheduler")), t("ist aktiv")]);
            return Ok(());
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    run(&args!["systemctl", "disable", "--now", SCX_SERVICE], false)?;
    write_conf("SCX_SCHEDULER", "default")?;
    Err(format!(
        "{name} {}",
        t("ließ sich nicht laden – Standard-Scheduler bleibt aktiv. Details: journalctl -u frametide-scx")
    ))
}

fn ubuntu_codename() -> R<String> {
    read(&path("/etc/os-release"))
        .unwrap_or_default()
        .lines()
        .find_map(|l| l.strip_prefix("UBUNTU_CODENAME="))
        .map(|v| v.trim().trim_matches('"').to_string())
        .ok_or_else(|| "UBUNTU_CODENAME fehlt in /etc/os-release".into())
}

/// Entfernt die Pin-Datei auch dann, wenn apt unterwegs scheitert
struct RemoveOnDrop(std::path::PathBuf);

impl Drop for RemoveOnDrop {
    fn drop(&mut self) {
        let _ = remove_if_exists(&self.0);
    }
}

/// Neueste Mesa-Version (Kisak-PPA) ein- oder ausschalten. Beim Ausschalten werden alle
/// Pakete aus der PPA auf die Ubuntu-Version zurückgesetzt.
fn mesa_latest(enable: bool) -> R {
    if enable {
        say(&[t("Neueste Mesa-Treiber werden eingerichtet")]);
        write(
            &path(MESA_SOURCE),
            &format!(
                "# Frametide: neueste Mesa-Treiber (Steuerung → Treiber)\nTypes: deb\nURIs: {MESA_URL}\nSuites: {}\n\
                 Components: main\nSigned-By: {MESA_KEY}\n",
                ubuntu_codename()?
            ),
        )?;
        apt_update()?;
        return run(&apt(&["full-upgrade"]), true).map(drop);
    }
    say(&[t("Mesa-Treiber von Ubuntu werden wiederhergestellt")]);
    let (_, out) = capture(&args!["dpkg-query", "-W", "-f=${Package}\t${Version}\n"])?;
    let mut kisak: Vec<&str> =
        out.lines().filter(|l| l.contains("kisak")).filter_map(|l| l.split('\t').next()).collect();
    kisak.sort_unstable();
    kisak.dedup();
    remove_if_exists(&path(MESA_SOURCE))?;
    let _pin = RemoveOnDrop(path(MESA_PIN));
    if !kisak.is_empty() {
        write(&path(MESA_PIN), &format!("Package: {}\nPin: release o=Ubuntu\nPin-Priority: 1001\n", kisak.join(" ")))?;
    }
    apt_update()?;
    if !kisak.is_empty() {
        run(&apt(&["--allow-downgrades", "full-upgrade"]), true)?;
    }
    Ok(())
}

// ------------------------------------------------------------- Befehle

fn upgrade() -> R {
    say(&[t("System-Pakete werden aktualisiert")]);
    apt_update()?;
    run(&apt(&["full-upgrade"]), true)?;
    say(&[t("Flatpak-Apps werden aktualisiert")]);
    run(&args!["flatpak", "update", "-y", "--noninteractive", "--system"], false)?;
    let crafts = craft_installed()?;
    if !crafts.is_empty() {
        say(&[t("ArtCraft-Apps werden aktualisiert")]);
        craft_install(&crafts, true)?;
    }
    for spec in github_debs_installed()? {
        say(&[spec.id, t("wird aktualisiert")]);
        github_deb_install(spec, true)?;
    }
    for tool in GITHUB_TOOLS {
        if path(TOOLS_DIR).join(tool.id).join("VERSION").exists() {
            say(&[tool.id, t("wird aktualisiert")]);
            github_tool_install(tool.id, true)?;
        }
    }
    run(&apt(&["autoremove", "--purge"]), false).map(drop)
}

fn install(args: &[String]) -> R {
    let mut parts = vec![format!("{}:", t("Wird installiert"))];
    parts.extend(args.iter().cloned());
    say(&parts.iter().map(String::as_str).collect::<Vec<_>>());
    let names = packages(args)?;
    // Paket noch nicht in der lokalen Liste (z. B. neu in der Frametide-Quelle)? Erst abgleichen.
    let mut argv = args!["apt-cache", "policy"].to_vec();
    argv.extend(names.iter().cloned());
    let (_, policy) = capture(&argv)?;
    let known: Vec<&str> = policy
        .lines()
        .filter(|l| l.ends_with(':') && !l.starts_with(' '))
        .map(|l| &l[..l.len() - 1])
        .collect();
    if policy.contains("Candidate: (none)") || !names.iter().all(|n| known.contains(&n.as_str())) {
        apt_update()?;
    }
    let mut argv = apt(&["install"]);
    argv.extend(names);
    run(&argv, true).map(drop)
}

fn dispatch(mut argv: Vec<String>) -> R {
    #[cfg(feature = "sandbox")]
    if std::env::var_os("FT_SANDBOX_PANIC").is_some() {
        panic!("Test: interner Fehler");
    }
    if argv.first().is_some_and(|a| a.starts_with("--lang=")) {
        ENGLISH.store(argv.remove(0) != "--lang=de", Ordering::Relaxed);
    }
    if argv.is_empty() {
        return Err(USAGE.trim_end().into());
    }
    let cmd = argv[0].as_str();
    let args = &argv[1..];
    let one = args.len() == 1;
    match cmd {
        "refresh" => {
            say(&[t("Paketquellen werden aktualisiert")]);
            apt_update()?;
            run(&args!["flatpak", "update", "--appstream", "--system"], false)?;
        }
        "upgrade" => upgrade()?,
        "install" => install(args)?,
        "remove" => {
            let mut parts = vec![format!("{}:", t("Wird entfernt"))];
            parts.extend(args.iter().cloned());
            say(&parts.iter().map(String::as_str).collect::<Vec<_>>());
            let mut argv = apt(&["remove"]);
            argv.extend(packages(args)?);
            run(&argv, true)?;
        }
        "craft-install" => craft_install(args, false)?,
        "vendor-install" if one => vendor_install(&args[0])?,
        "tool-install" if one => github_tool_install(&args[0], false)?,
        "tool-remove" if one => github_tool_remove(&args[0])?,
        "driver-install" => {
            let number = (if one { nvidia_driver(&args[0]) } else { None }).ok_or("Ungültiger Treiber")?;
            say(&[&format!("{}:", t("NVIDIA-Treiber wird installiert")), &args[0]]);
            run(&apt(&["install", &args[0], &format!("libnvidia-gl-{number}:i386")]), true)?;
            say(&[t("Fertig – bitte neu starten")]);
        }
        "driver-auto" => drop(run(&args!["/usr/sbin/frametide-hwsetup", "--apply"], true)?),
        "fan-driver" => {
            if !one || !FAN_DRIVERS.contains(&args[0].as_str()) {
                return Err("Ungültiger Lüftertreiber".into());
            }
            say(&[&args[0], t("wird installiert (bei Secure Boot fragt der nächste Start nach dem MOK-Passwort)")]);
            run(&apt(&["install", &args[0]]), true)?;
            run(&args!["sensors-detect", "--auto"], false)?;
        }
        "sensors-detect" => drop(run(&args!["sensors-detect", "--auto"], false)?),
        "firmware-update" => {
            say(&[t("Firmware-Updates (fwupd)")]);
            run(&args!["fwupdmgr", "refresh", "--force"], false)?;
            run(&args!["fwupdmgr", "update", "-y", "--no-reboot-check"], false)?;
        }
        "mesa-latest" if one && ["on", "off"].contains(&args[0].as_str()) => mesa_latest(args[0] == "on")?,
        "set-option" if args.len() == 2 => set_option(&args[0], &args[1])?,
        "scheduler" if one => set_scheduler(&args[0])?,
        _ => return Err(format!("Unbekannter Befehl: {cmd}")),
    }
    say(&[t("Fertig")]);
    Ok(())
}

// ------------------------------------------------------------ Start

fn euid() -> u32 {
    extern "C" {
        fn geteuid() -> u32;
    }
    // SAFETY: geteuid hat keine Vorbedingungen
    unsafe { geteuid() }
}

/// Mit denselben Argumenten an die Python-Fassung übergeben (kehrt nur bei Fehlern zurück)
fn exec_python(argv: &[String]) -> ExitCode {
    use std::os::unix::process::CommandExt;
    let err = std::process::Command::new("/usr/bin/python3")
        .arg("-I")
        .arg(path(PYTHON_HELPER))
        .args(argv)
        .exec();
    eprintln!("frametide-helper: Python-Fassung nicht startbar: {err}");
    ExitCode::FAILURE
}

fn main() -> ExitCode {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    if sys::sandbox().is_none() && euid() != 0 {
        eprintln!("frametide-helper muss über pkexec laufen");
        return ExitCode::FAILURE;
    }
    if path(FORCE_PYTHON).exists() {
        return exec_python(&argv);
    }
    match std::panic::catch_unwind(|| dispatch(argv.clone())) {
        Ok(Ok(())) => ExitCode::SUCCESS,
        Ok(Err(message)) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
        Err(_) => {
            eprintln!("frametide-helper: interner Fehler – Python-Fassung übernimmt");
            exec_python(&argv)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn package_names() {
        for ok in ["steam-installer", "libnvidia-gl-550:i386", "g++", "a1", "lib32z1.0+x-y"] {
            assert!(valid_package(ok), "{ok}");
        }
        let long = "a".repeat(82);
        for bad in ["", "a", "Steam", "-x", "x y", "x;rm", "foo:amd64", "x/../y", long.as_str(), "é"] {
            assert!(!valid_package(bad), "{bad}");
        }
        assert_eq!(packages(&[]).unwrap_err(), "Ungültige Paketnamen: (keine)");
        assert_eq!(packages(&args!["ok", "B", "c d"]).unwrap_err(), "Ungültige Paketnamen: B c d");
    }

    #[test]
    fn nvidia_driver_names() {
        assert_eq!(nvidia_driver("nvidia-driver-550"), Some("550"));
        assert_eq!(nvidia_driver("nvidia-driver-580-server-open"), Some("580"));
        for bad in ["nvidia-driver-", "nvidia-driver-550-beta", "nvidia-driver-x", "nvidia-driver-550 ", "foo"] {
            assert_eq!(nvidia_driver(bad), None, "{bad}");
        }
    }

    #[test]
    fn asset_names() {
        let lact = &GITHUB_DEBS[0].asset;
        assert!(lact.matches("lact-0.10.1-0.amd64.ubuntu-2604.deb"));
        assert!(!lact.matches("lact-headless-0.10.1-0.amd64.ubuntu-2604.deb"));
        assert!(!lact.matches("lact--0.amd64.ubuntu-2604.deb"));
        assert!(!lact.matches("lact-0.10.1-0.amd64.ubuntu-2404.deb"));
        assert!(GITHUB_TOOLS[0].asset.matches("net-merge-v1-linux-x86_64.tar.gz"));
    }

    #[test]
    fn translations() {
        ENGLISH.store(true, Ordering::Relaxed);
        assert_eq!(t("Fertig"), "Done");
        assert_eq!(t("unbekannt"), "unbekannt");
        ENGLISH.store(false, Ordering::Relaxed);
        assert_eq!(t("Fertig"), "Fertig");
    }
}
