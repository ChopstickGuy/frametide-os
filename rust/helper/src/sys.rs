//! Systemzugriffe des Helfers: Programme starten, Dateien, Downloads (curl), Temp-Ordner.
//!
//! Mit dem Cargo-Feature „sandbox“ (nur für Tests, nie im Paket) lenkt FT_SANDBOX alle festen
//! Pfade und Programme in einen Testordner um – so lässt sich der Helfer ohne root prüfen.

use frametide_common::json::{self, Value};
use std::ffi::OsString;
use std::fs::{self, DirBuilder};
use std::io::{Read, Write};
use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
use std::os::unix::process::ExitStatusExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

pub type R<T = ()> = Result<T, String>;

/// Umgebung aller gestarteten Programme (wie ENV in der Python-Fassung)
const ENV: [(&str, &str); 3] =
    [("PATH", "/usr/sbin:/usr/bin:/sbin:/bin"), ("DEBIAN_FRONTEND", "noninteractive"), ("LANG", "C.UTF-8")];

#[cfg(feature = "sandbox")]
pub fn sandbox() -> Option<PathBuf> {
    std::env::var_os("FT_SANDBOX").map(PathBuf::from)
}

#[cfg(not(feature = "sandbox"))]
pub fn sandbox() -> Option<PathBuf> {
    None
}

/// Fester Systempfad (im Test unterhalb von FT_SANDBOX)
pub fn path(p: &str) -> PathBuf {
    match sandbox() {
        Some(root) => root.join(p.trim_start_matches('/')),
        None => PathBuf::from(p),
    }
}

/// Argumentliste aus Zeichenketten bauen: args!["apt-get", "install", &name]
#[macro_export]
macro_rules! args {
    ($($a:expr),* $(,)?) => { [$(String::from($a)),*] };
}

fn command(argv: &[String]) -> Command {
    let mut program = OsString::from(&argv[0]);
    if let Some(root) = sandbox() {
        let name = Path::new(&argv[0]).file_name().unwrap_or_default();
        let fake = root.join("bin").join(name);
        if fake.exists() {
            program = fake.into_os_string();
        }
    }
    let mut cmd = Command::new(program);
    cmd.args(&argv[1..]).env_clear().envs(ENV);
    cmd
}

fn code(status: std::process::ExitStatus) -> i32 {
    status.code().unwrap_or_else(|| -status.signal().unwrap_or(0))
}

/// Programm starten (Ausgabe läuft durch); mit `check` ist ein Fehlercode ein Fehler.
pub fn run(argv: &[String], check: bool) -> R<i32> {
    let status = command(argv).status().map_err(|e| format!("{}: {e}", argv[0]))?;
    let rc = code(status);
    if check && rc != 0 {
        return Err(format!("Fehlgeschlagen ({rc}): {}", argv.join(" ")));
    }
    Ok(rc)
}

/// Programm starten und seine Ausgabe lesen (Fehlerausgabe wird verworfen)
pub fn capture(argv: &[String]) -> R<(i32, String)> {
    let out = command(argv).stderr(Stdio::null()).output().map_err(|e| format!("{}: {e}", argv[0]))?;
    Ok((code(out.status), String::from_utf8_lossy(&out.stdout).into_owned()))
}

pub fn read(p: &Path) -> Option<String> {
    fs::read_to_string(p).ok()
}

pub fn write(p: &Path, content: &str) -> R {
    fs::write(p, content).map_err(|e| format!("{}: {e}", p.display()))
}

pub fn remove_if_exists(p: &Path) -> R {
    match fs::remove_file(p) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => Err(format!("{}: {e}", p.display())),
        _ => Ok(()),
    }
}

pub fn mkdirs(p: &Path) -> R {
    fs::create_dir_all(p).map_err(|e| format!("{}: {e}", p.display()))
}

// ------------------------------------------------------------------ Temp-Ordner

/// Privater Temp-Ordner (0700), wird beim Verlassen samt Inhalt gelöscht.
pub struct TempDir(PathBuf);

impl TempDir {
    pub fn new() -> R<TempDir> {
        let base = path("/tmp");
        for _ in 0..16 {
            let mut random = [0u8; 8];
            fs::File::open("/dev/urandom").and_then(|mut f| f.read_exact(&mut random)).map_err(|e| e.to_string())?;
            let name: String = random.iter().map(|b| format!("{b:02x}")).collect();
            let dir = base.join(format!("frametide-helper-{name}"));
            // mkdir folgt keinen Symlinks und scheitert, wenn es den Namen schon gibt
            match DirBuilder::new().mode(0o700).create(&dir) {
                Ok(()) => return Ok(TempDir(dir)),
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(e) => return Err(format!("{}: {e}", dir.display())),
            }
        }
        Err("Kein Temp-Ordner möglich".into())
    }

    pub fn path(&self) -> &Path {
        &self.0
    }

    /// Lesbar machen, damit apt (Benutzer _apt) heruntergeladene Pakete öffnen kann
    pub fn open_for_apt(&self) -> R {
        fs::set_permissions(&self.0, fs::Permissions::from_mode(0o755)).map_err(|e| e.to_string())
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

// ------------------------------------------------------------------- Netzwerk

/// GitHub-API-Antwort (JSON) laden
pub fn fetch_json(url: &str) -> R<Value> {
    let (rc, body) = capture(&args![
        "curl", "-fsSL", "--retry", "2", "--max-time", "60", "-H", "Accept: application/vnd.github+json", url
    ])?;
    if rc != 0 {
        return Err(format!("Abruf fehlgeschlagen ({rc}): {url}"));
    }
    json::parse(&body).ok_or_else(|| format!("Ungültige Antwort von {url}"))
}

/// Datei laden. Mit `label` wird der Fortschritt als „dlstatus:<label>:<Prozent>:download“
/// gemeldet (alle 5 %), wie es Store und Center erwarten.
pub fn download(url: &str, dest: &Path, label: Option<&str>) -> R {
    let mut argv = args!["curl", "-fL", "--retry", "2", "--connect-timeout", "30", "-o"].to_vec();
    argv.push(dest.to_string_lossy().into_owned());
    argv.push(url.to_string());
    let Some(label) = label else {
        argv.insert(1, "-sS".into());
        let rc = run(&argv, false)?;
        return if rc == 0 { Ok(()) } else { Err(format!("Download fehlgeschlagen ({rc}): {url}")) };
    };
    argv.insert(1, "--progress-bar".into());
    let mut child = command(&argv).stderr(Stdio::piped()).spawn().map_err(|e| format!("curl: {e}"))?;
    let mut stderr = child.stderr.take().unwrap();
    let mut last: i64 = -1;
    let report = |last: &mut i64, pct: i64| {
        if pct >= *last + 5 {
            *last = pct;
            println!("dlstatus:{label}:{pct}:download");
            let _ = std::io::stdout().flush();
        }
    };
    report(&mut last, 0);
    // curl zeichnet den Balken mit \r neu: „######     42.5%“
    let (mut buf, mut chunk, mut errors) = (Vec::new(), [0u8; 4096], String::new());
    loop {
        let n = stderr.read(&mut chunk).unwrap_or(0);
        if n == 0 {
            break;
        }
        buf.extend_from_slice(&chunk[..n]);
        while let Some(pos) = buf.iter().position(|&b| b == b'\r' || b == b'\n') {
            let line = String::from_utf8_lossy(&buf[..pos]).into_owned();
            buf.drain(..=pos);
            match percent(&line) {
                Some(pct) => report(&mut last, pct.min(100)),
                None if line.contains("curl:") => errors = line,
                None => {}
            }
        }
    }
    let rc = code(child.wait().map_err(|e| e.to_string())?);
    if rc != 0 {
        return Err(format!("Download fehlgeschlagen ({rc}): {url} {errors}").trim_end().to_string());
    }
    if last > 0 {
        report(&mut last, 100);
    }
    Ok(())
}

/// „#####   42.5%“ → 42
fn percent(line: &str) -> Option<i64> {
    let before = line.trim_end().strip_suffix('%')?;
    let number = before.rsplit(' ').next()?;
    number.parse::<f64>().ok().map(|v| v as i64)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn progress_lines() {
        assert_eq!(percent("######################                     42.5%"), Some(42));
        assert_eq!(percent("#################################################### 100.0%"), Some(100));
        assert_eq!(percent("#=#=#"), None);
        assert_eq!(percent("curl: (22) The requested URL returned error: 404"), None);
    }

    #[test]
    fn temp_dir_is_private_and_removed() {
        let dir = TempDir::new().unwrap();
        let p = dir.path().to_path_buf();
        assert_eq!(fs::metadata(&p).unwrap().permissions().mode() & 0o777, 0o700);
        fs::write(p.join("x"), "1").unwrap();
        drop(dir);
        assert!(!p.exists());
    }
}
