//! Video Downloader Pro — Backend Engine & Process Safety.
//!
//! Provides multi-platform video & audio downloading using `yt-dlp` and `ffmpeg`.
//! Supports YouTube, TikTok (watermarkless), Facebook, Instagram, and X/Twitter.
//! Enforces `CREATE_NO_WINDOW` (0x08000000 | 0x00004000) on Windows across all child processes.

use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::sync::{LazyLock, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Emitter, Manager};

// ---------------------------------------------------------------------------
// Constants & Process Creation Flags
// ---------------------------------------------------------------------------

pub const WINDOWS_CREATE_NO_WINDOW: u32 = 0x08000000;
pub const WINDOWS_BELOW_NORMAL_PRIORITY_CLASS: u32 = 0x00004000;

// ---------------------------------------------------------------------------
// Data Models & Interface Contracts
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VideoDlEnvStatus {
    pub ytdlp_found: bool,
    pub ytdlp_path: Option<String>,
    pub ytdlp_version: Option<String>,
    pub ffmpeg_found: bool,
    pub ffmpeg_path: Option<String>,
    pub ffmpeg_version: Option<String>,
    // 30/11/2026 — iQIYI integration: yt-dlp's iq.com extractor runs signature
    // JavaScript through PhantomJS. Without it every iq.com download fails with
    // "PhantomJS not found" (the exact error Ken hit 30/11/2026).
    pub phantomjs_found: bool,
    pub phantomjs_path: Option<String>,
    pub phantomjs_version: Option<String>,
    // 06/12/2026 — 1.0.8.7: aria2c powers torrent/magnet downloads
    // (direct aria2c, no yt-dlp). Same external-program rule as the
    // others — resolved by find_aria2c(), never bundled (GPLv2).
    pub aria2c_found: bool,
    pub aria2c_path: Option<String>,
    pub aria2c_version: Option<String>,
    pub install_hint_windows: String,
    pub install_hint_macos: String,
    pub default_output_dir: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VideoDownloadRequest {
    pub url: String,
    pub quality: Option<String>,         // "best" | "720p" | "mp3" | "subtitles"
    pub target_dir: Option<String>,
    pub channel_limit: Option<u32>,      // None for single video or full channel, or Some(N)
    pub embed_subtitles: Option<bool>,   // default false
    pub custom_filename: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DownloadHistoryItem {
    pub id: String,
    pub title: String,
    pub url: String,
    pub platform: String,
    pub format: String,
    pub file_path: String,
    pub file_size_bytes: u64,
    pub thumbnail_url: Option<String>,
    pub status: String, // "completed" | "failed" | "cancelled" | "downloading"
    pub downloaded_at: String, // ISO 8601 UTC string
    pub error_message: Option<String>,
    pub file_size_display: Option<String>,
    pub duration_seconds: Option<f64>,
    pub channel_name: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VideoDownloadProgressEvent {
    pub task_id: String,
    pub url: String,
    pub status: String, // "downloading" | "extracting_audio" | "merging" | "completed" | "error"
    pub percent: f64,
    pub speed: String,
    pub eta: String,
    pub downloaded_bytes: u64,
    pub total_bytes: u64,
    pub title: String,
    pub stage: String,
}

// ---------------------------------------------------------------------------
// Task Tracking & Cancellation Registry
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ActiveDownloadSnapshot {
    pub task_id: String,
    pub url: String,
    pub title: String,
    pub format: String,
    pub percent: f64,
    pub speed: String,
    pub eta: String,
    pub stage: String,
    pub started_at: String,
}

static ACTIVE_TASKS: LazyLock<Mutex<HashMap<String, u32>>> =
    LazyLock::new(|| Mutex::new(HashMap::new()));
static ACTIVE_DOWNLOAD_SNAPSHOTS: LazyLock<Mutex<HashMap<String, ActiveDownloadSnapshot>>> =
    LazyLock::new(|| Mutex::new(HashMap::new()));
static CANCELLED_TASKS: LazyLock<Mutex<HashSet<String>>> =
    LazyLock::new(|| Mutex::new(HashSet::new()));
static PAUSED_TASKS: LazyLock<Mutex<HashSet<String>>> =
    LazyLock::new(|| Mutex::new(HashSet::new()));
pub static HISTORY_MUTEX: LazyLock<Mutex<()>> =
    LazyLock::new(|| Mutex::new(()));

pub fn upsert_active_download_snapshot(snap: ActiveDownloadSnapshot) {
    if let Ok(mut map) = ACTIVE_DOWNLOAD_SNAPSHOTS.lock() {
        map.insert(snap.task_id.clone(), snap);
    }
}

pub fn remove_active_download_snapshot(task_id: &str) {
    if let Ok(mut map) = ACTIVE_DOWNLOAD_SNAPSHOTS.lock() {
        map.remove(task_id);
    }
}

pub fn list_active_downloads() -> Vec<ActiveDownloadSnapshot> {
    if let Ok(map) = ACTIVE_DOWNLOAD_SNAPSHOTS.lock() {
        map.values().cloned().collect()
    } else {
        Vec::new()
    }
}

pub fn is_task_cancelled(task_id: &str) -> bool {
    if let Ok(cancelled) = CANCELLED_TASKS.lock() {
        cancelled.contains(task_id)
    } else {
        false
    }
}

pub fn is_task_paused(task_id: &str) -> bool {
    if let Ok(paused) = PAUSED_TASKS.lock() {
        paused.contains(task_id)
    } else {
        false
    }
}

pub fn unregister_paused_task(task_id: &str) {
    if let Ok(mut paused) = PAUSED_TASKS.lock() {
        paused.remove(task_id);
    }
}

pub fn video_dl_pause(app: &AppHandle, task_id: &str) -> bool {
    if let Ok(mut paused) = PAUSED_TASKS.lock() {
        paused.insert(task_id.to_string());
    }
    crate::task_queue::set_task_status(app, task_id, "paused");

    let pid = ACTIVE_TASKS.lock().ok().and_then(|tasks| tasks.get(task_id).copied());
    if let Some(p) = pid {
        kill_process_tree(p);
        unregister_task_pid(task_id);
        true
    } else {
        false
    }
}

pub fn register_task_pid(task_id: &str, pid: u32) {
    if let Ok(mut tasks) = ACTIVE_TASKS.lock() {
        tasks.insert(task_id.to_string(), pid);
    }
}

pub fn unregister_task_pid(task_id: &str) {
    if let Ok(mut tasks) = ACTIVE_TASKS.lock() {
        tasks.remove(task_id);
    }
    remove_active_download_snapshot(task_id);
}

pub fn unregister_cancelled_task(task_id: &str) {
    if let Ok(mut cancelled) = CANCELLED_TASKS.lock() {
        cancelled.remove(task_id);
    }
}

pub fn kill_process_tree(pid: u32) {
    #[cfg(windows)]
    {
        let mut kill_cmd = create_command("taskkill");
        kill_cmd.args(["/F", "/T", "/PID", &pid.to_string()]);
        let _ = kill_cmd.spawn();
    }
    #[cfg(not(windows))]
    {
        let _ = std::process::Command::new("pkill")
            .args(["-KILL", "-P", &pid.to_string()])
            .spawn();
        let _ = std::process::Command::new("kill")
            .args(["-9", &pid.to_string()])
            .spawn();
    }
}

// ---------------------------------------------------------------------------
// Process Safety: Creation Flags
// ---------------------------------------------------------------------------

/// Create a child process command configured for non-flashing execution.
/// On Windows: Sets CREATE_NO_WINDOW (0x08000000) and BELOW_NORMAL_PRIORITY_CLASS (0x00004000).
/// On macOS: Prepends standard Homebrew and local binary paths to PATH.
pub fn create_command<P: AsRef<std::ffi::OsStr>>(program: P) -> std::process::Command {
    let mut cmd = std::process::Command::new(program);
    // Ensure Python-based CLIs (yt-dlp) always write valid UTF-8 to redirected pipes
    // even when titles/errors contain Vietnamese diacritics or emojis.
    cmd.env("PYTHONUTF8", "1");
    cmd.env("PYTHONIOENCODING", "utf-8");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(WINDOWS_CREATE_NO_WINDOW | WINDOWS_BELOW_NORMAL_PRIORITY_CLASS);
    }
    #[cfg(target_os = "macos")]
    {
        let cur_path = std::env::var("PATH").unwrap_or_default();
        cmd.env("PATH", format!("/opt/homebrew/bin:/usr/local/bin:{cur_path}"));
    }
    cmd
}

// ---------------------------------------------------------------------------
// Binary Resolution: yt-dlp & ffmpeg
// ---------------------------------------------------------------------------

/// Locate the `yt-dlp` executable across standard system locations.
pub fn find_ytdlp() -> Option<PathBuf> {
    // 1. Explicit environment variable override
    if let Ok(p) = std::env::var("PIE_YTDLP") {
        let pb = PathBuf::from(&p);
        if pb.is_file() {
            return Some(pb);
        }
    }

    // 2. Application executable directory
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            for name in ["yt-dlp", "yt-dlp.exe"] {
                let p = dir.join(name);
                if p.is_file() {
                    return Some(p);
                }
            }
            if let Some(contents) = dir.parent() {
                let res = contents.join("Resources").join("yt-dlp");
                if res.is_file() {
                    return Some(res);
                }
            }
        }
    }

    // 3. Application Data bin directory
    if let Some(local_data) = dirs::data_local_dir() {
        for app_folder in ["NeelFlow.PizzaConverter", "Pizza-Converter", "pizza-converter"] {
            let p = local_data.join(app_folder).join("bin").join(if cfg!(windows) { "yt-dlp.exe" } else { "yt-dlp" });
            if p.is_file() {
                return Some(p);
            }
        }
    }

    // 4. Platform-specific locations
    #[cfg(windows)]
    {
        if let Ok(local) = std::env::var("LOCALAPPDATA") {
            let base = PathBuf::from(&local);
            // WinGet Links
            let winget_link = base.join(r"Microsoft\WinGet\Links\yt-dlp.exe");
            if winget_link.is_file() {
                return Some(winget_link);
            }

            // WinGet Packages directory
            let winget_pkgs = base.join(r"Microsoft\WinGet\Packages");
            if winget_pkgs.is_dir() {
                if let Ok(entries) = std::fs::read_dir(&winget_pkgs) {
                    for entry in entries.flatten() {
                        let cand = entry.path().join("yt-dlp.exe");
                        if cand.is_file() {
                            return Some(cand);
                        }
                    }
                }
            }

            // Python Programs Scripts directories
            let py_programs = base.join(r"Programs\Python");
            if py_programs.is_dir() {
                if let Ok(entries) = std::fs::read_dir(&py_programs) {
                    for entry in entries.flatten() {
                        let script_cand = entry.path().join("Scripts").join("yt-dlp.exe");
                        if script_cand.is_file() {
                            return Some(script_cand);
                        }
                    }
                }
            }
        }

        // Python AppData roaming scripts
        if let Ok(appdata) = std::env::var("APPDATA") {
            let py_appdata = PathBuf::from(&appdata).join("Python");
            if py_appdata.is_dir() {
                if let Ok(entries) = std::fs::read_dir(&py_appdata) {
                    for entry in entries.flatten() {
                        let script_cand = entry.path().join("Scripts").join("yt-dlp.exe");
                        if script_cand.is_file() {
                            return Some(script_cand);
                        }
                    }
                }
            }
        }

        // Scoop shims
        if let Some(user_home) = dirs::home_dir() {
            let scoop_shim = user_home.join(r"scoop\shims\yt-dlp.exe");
            if scoop_shim.is_file() {
                return Some(scoop_shim);
            }
        }

        // Chocolatey bin
        let choco = PathBuf::from(r"C:\ProgramData\chocolatey\bin\yt-dlp.exe");
        if choco.is_file() {
            return Some(choco);
        }
    }

    #[cfg(target_os = "macos")]
    {
        for p in [
            "/opt/homebrew/bin/yt-dlp",
            "/usr/local/bin/yt-dlp",
            "/opt/local/bin/yt-dlp",
        ] {
            let pb = PathBuf::from(p);
            if pb.is_file() {
                return Some(pb);
            }
        }
        if let Some(home) = dirs::home_dir() {
            let user_local = home.join(".local/bin/yt-dlp");
            if user_local.is_file() {
                return Some(user_local);
            }
            let py_bin = home.join("Library/Python");
            if py_bin.is_dir() {
                if let Ok(entries) = std::fs::read_dir(&py_bin) {
                    for entry in entries.flatten() {
                        let cand = entry.path().join("bin/yt-dlp");
                        if cand.is_file() {
                            return Some(cand);
                        }
                    }
                }
            }
        }
    }

    // 5. System PATH search
    if let Some(paths) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&paths) {
            for name in ["yt-dlp", "yt-dlp.exe"] {
                let cand = dir.join(name);
                if cand.is_file() {
                    return Some(cand);
                }
            }
        }
    }

    None
}

/// Locate the `ffmpeg` executable across standard system locations.
pub fn find_ffmpeg() -> Option<PathBuf> {
    // 1. Delegate to convertx-engine's existing discovery
    if let Some(p) = convertx_engine::av::find_ffmpeg() {
        if p.is_file() {
            return Some(p);
        }
    }

    // 2. Extra Windows WinGet/Scoop/Chocolatey locations
    #[cfg(windows)]
    {
        if let Ok(local) = std::env::var("LOCALAPPDATA") {
            let winget_link = PathBuf::from(local).join(r"Microsoft\WinGet\Links\ffmpeg.exe");
            if winget_link.is_file() {
                return Some(winget_link);
            }
        }
        if let Some(user_home) = dirs::home_dir() {
            let scoop_shim = user_home.join(r"scoop\shims\ffmpeg.exe");
            if scoop_shim.is_file() {
                return Some(scoop_shim);
            }
        }
        let choco = PathBuf::from(r"C:\ProgramData\chocolatey\bin\ffmpeg.exe");
        if choco.is_file() {
            return Some(choco);
        }
    }

    None
}

/// Locate `aria2c` for multi-connection HTTP/DASH acceleration (bypasses CDN per-stream throttling).
pub fn find_aria2c() -> Option<PathBuf> {
    if let Ok(p) = std::env::var("PIE_ARIA2C") {
        let pb = PathBuf::from(&p);
        if pb.is_file() {
            return Some(pb);
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            for name in ["aria2c", "aria2c.exe"] {
                let p = dir.join(name);
                if p.is_file() {
                    return Some(p);
                }
            }
        }
    }
    // 3. App-managed copy downloaded on first torrent use (06/12/2026 —
    // 1.0.8.12): the exact version the app verified, and it works for
    // every user with no manual install. Preferred over system installs.
    if let Some(managed) = aria2c_managed_bin_path() {
        if managed.is_file() {
            return Some(managed);
        }
    }
    #[cfg(windows)]
    {
        if let Ok(local) = std::env::var("LOCALAPPDATA") {
            let base = PathBuf::from(&local);
            let winget_link = base.join(r"Microsoft\WinGet\Links\aria2c.exe");
            if winget_link.is_file() {
                return Some(winget_link);
            }
            let winget_pkgs = base.join(r"Microsoft\WinGet\Packages");
            if winget_pkgs.is_dir() {
                if let Ok(entries) = std::fs::read_dir(&winget_pkgs) {
                    for entry in entries.flatten() {
                        let name = entry.file_name().to_string_lossy().to_ascii_lowercase();
                        if !name.contains("aria2") {
                            continue;
                        }
                        let direct = entry.path().join("aria2c.exe");
                        if direct.is_file() {
                            return Some(direct);
                        }
                        if let Ok(subs) = std::fs::read_dir(entry.path()) {
                            for sub in subs.flatten() {
                                let cand = sub.path().join("aria2c.exe");
                                if cand.is_file() {
                                    return Some(cand);
                                }
                            }
                        }
                    }
                }
            }
        }
        if let Some(user_home) = dirs::home_dir() {
            let scoop = user_home.join(r"scoop\shims\aria2c.exe");
            if scoop.is_file() {
                return Some(scoop);
            }
        }
        let choco = PathBuf::from(r"C:\ProgramData\chocolatey\bin\aria2c.exe");
        if choco.is_file() {
            return Some(choco);
        }
    }
    #[cfg(target_os = "macos")]
    {
        for p in ["/opt/homebrew/bin/aria2c", "/usr/local/bin/aria2c"] {
            let pb = PathBuf::from(p);
            if pb.is_file() {
                return Some(pb);
            }
        }
    }
    if let Some(paths) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&paths) {
            for name in ["aria2c", "aria2c.exe"] {
                let cand = dir.join(name);
                if cand.is_file() {
                    return Some(cand);
                }
            }
        }
    }
    None
}

// ---------------------------------------------------------------------------
// aria2c auto-download on first torrent use — 06/12/2026, 1.0.8.12
// (Ken order "tu tai khi dung lan dau").
// ---------------------------------------------------------------------------
// Why: aria2c is GPLv2, so it is NEVER bundled in the MSIX (Ken's license
// rule) — but a user who just downloaded the app should not have to
// install anything by hand either. On the first torrent/magnet download
// where find_aria2c() finds nothing, the app downloads the OFFICIAL aria2
// Windows 64-bit release zip from github.com/aria2/aria2 (HTTPS only,
// pinned version + pinned asset name, no mirrors), verifies it (zip size
// + layout + `aria2c.exe --version` reports exactly 1.37.0), extracts it
// with the inbox `tar.exe` (zip support ships with Windows 10 1803+;
// PowerShell Expand-Archive is the fallback) into the app-managed helper
// dir `%LOCALAPPDATA%\Pizza Converter\bin\` — the same dir the PhantomJS
// runtime copy lives in, because a child process CAN execute from there
// (it cannot execute from inside `C:\Program Files\WindowsApps\`,
// proven 30/11/2026) — and copies the GPLv2 COPYING text from the zip
// next to it. find_aria2c() prefers this managed copy over system
// installs (it is the exact version the app verified).
// If the GitHub download fails, the fallback is the existing winget
// install (`winget install --id aria2.aria2 -e`, same as Settings >
// Video Downloader > Install aria2c). If both fail, the torrent fails
// with a plain message naming the manual winget command — the job never
// hangs and the app never crashes. No admin rights needed: LOCALAPPDATA
// is per-user and winget installs per-user by default.
// macOS is NOT covered by the download (the zip is Windows-only): a
// missing aria2c on macOS reports the brew command instead.

/// aria2c version the app auto-downloads (pinned — never "latest").
pub const ARIA2C_VERSION: &str = "1.37.0";

/// Official aria2 GitHub release zip (Windows 64-bit). Verified live
/// 06/12/2026 via the GitHub API: asset `aria2-1.37.0-win-64bit-build1.zip`,
/// 2,475,379 bytes. The release publishes NO checksum file, so verification
/// is zip size + layout + `aria2c.exe --version` (see aria2c_version_ok()).
pub const ARIA2C_WIN64_ZIP_URL: &str =
    "https://github.com/aria2/aria2/releases/download/release-1.37.0/aria2-1.37.0-win-64bit-build1.zip";
pub const ARIA2C_WIN64_ZIP_NAME: &str = "aria2-1.37.0-win-64bit-build1.zip";
pub const ARIA2C_WIN64_ZIP_INNER_DIR: &str = "aria2-1.37.0-win-64bit-build1";

/// Expected first line of `aria2c.exe --version` for the pinned release.
pub fn aria2c_expected_version_line() -> String {
    format!("aria2 version {ARIA2C_VERSION}")
}

/// True when a `--version` first line belongs to the pinned release.
/// Pure helper — unit-tested.
pub fn aria2c_version_ok(first_line: &str) -> bool {
    first_line.trim() == aria2c_expected_version_line()
}

/// Path of `aria2c.exe` inside the extracted release zip, relative to the
/// extraction dir. Pure helper — unit-tested.
pub fn aria2c_zip_inner_exe_relpath() -> String {
    format!("{ARIA2C_WIN64_ZIP_INNER_DIR}/aria2c.exe")
}

/// App-managed helper binary dir: `%LOCALAPPDATA%\Pizza Converter\bin`
/// (same dir as the PhantomJS runtime copy). Takes an explicit base so
/// tests can point it at a temp dir without touching env vars.
pub fn aria2c_managed_bin_dir_in(localappdata: &Path) -> PathBuf {
    localappdata.join("Pizza Converter").join("bin")
}

/// The managed aria2c home, or None when LOCALAPPDATA is unavailable.
pub fn aria2c_managed_bin_dir() -> Option<PathBuf> {
    let local = dirs::data_local_dir()?;
    Some(aria2c_managed_bin_dir_in(&local))
}

/// Full path of the managed `aria2c.exe`, or None when LOCALAPPDATA is
/// unavailable. Windows only in practice (the download is win64); on
/// macOS the name is `aria2c`.
pub fn aria2c_managed_bin_path() -> Option<PathBuf> {
    let dir = aria2c_managed_bin_dir()?;
    Some(dir.join(if cfg!(windows) { "aria2c.exe" } else { "aria2c" }))
}

/// How aria2c was obtained for this run (reported by the diagnose flag
/// and written to convert.log so the first-use download is visible).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Aria2cSetupMethod {
    AlreadyInstalled,
    DownloadedGithub,
    InstalledWinget,
}

impl Aria2cSetupMethod {
    pub fn as_str(&self) -> &'static str {
        match self {
            Aria2cSetupMethod::AlreadyInstalled => "already-installed",
            Aria2cSetupMethod::DownloadedGithub => "downloaded-github",
            Aria2cSetupMethod::InstalledWinget => "installed-winget",
        }
    }
}

/// One-flight guard: two torrents starting at once must not download
/// aria2c twice (or extract over each other).
static ARIA2C_SETUP_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

/// Write one setup line to convert.log when an app handle is present
/// (headless callers like the diagnose flag get the lines back in the
/// return value instead).
fn aria2c_setup_log(app: Option<&AppHandle>, log: &[String]) {
    if let Some(a) = app {
        for line in log {
            append_dl_log(a, line);
        }
    }
}

/// Install aria2c via winget (Windows) — the same install the Settings >
/// Video Downloader > Install aria2c button runs. Synchronous; Err carries
/// winget's own stderr tail so the caller can name the cause.
#[cfg(windows)]
pub fn install_aria2c_via_winget() -> Result<(), String> {
    let mut cmd = create_command("winget");
    cmd.args([
        "install",
        "--id",
        "aria2.aria2",
        "-e",
        "--accept-package-agreements",
        "--accept-source-agreements",
    ]);
    cmd.stdout(std::process::Stdio::piped());
    cmd.stderr(std::process::Stdio::piped());
    let out = cmd
        .output()
        .map_err(|e| format!("Failed to spawn winget: {e}"))?;
    if out.status.success() {
        return Ok(());
    }
    let stderr = String::from_utf8_lossy(&out.stderr);
    let stdout = String::from_utf8_lossy(&out.stdout);
    let mut detail = aria2c_stderr_tail(&stderr, 3, 400);
    let out_tail = aria2c_stderr_tail(&stdout, 2, 200);
    if !out_tail.is_empty() {
        if !detail.is_empty() {
            detail.push_str(" | ");
        }
        detail.push_str(&out_tail);
    }
    Err(format!("winget install failed: {detail}"))
}

/// Download the official aria2 release zip with curl.exe, verify it and
/// install `aria2c.exe` (+ the GPLv2 COPYING text from the zip) into
/// `bin_dir`. Appends evidence lines (URL, bytes, verify result) to `log`.
/// Returns the installed exe path. Windows-only (win64 zip).
#[cfg(windows)]
fn download_aria2c_from_github(bin_dir: &Path, log: &mut Vec<String>) -> Result<PathBuf, String> {
    let _ = std::fs::create_dir_all(bin_dir);
    let tmp_dir = std::env::temp_dir().join(format!("pz_aria2c_dl_{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&tmp_dir);
    std::fs::create_dir_all(&tmp_dir)
        .map_err(|e| format!("Could not create temp dir {}: {e}", tmp_dir.to_string_lossy()))?;
    let zip_path = tmp_dir.join(ARIA2C_WIN64_ZIP_NAME);
    log.push(format!(
        "[ARIA2C-SETUP] downloading {ARIA2C_WIN64_ZIP_URL}"
    ));
    // curl.exe ships with Windows 10 1803+ (same binary the redirect
    // follower in this file already uses). --fail so an HTTP error fails
    // instead of writing an error page into the "zip".
    let mut cmd = create_command("curl.exe");
    cmd.args([
        "-s", "-L", "--fail",
        "--connect-timeout", "15",
        "--max-time", "300",
        "-o",
    ]);
    cmd.arg(&zip_path);
    cmd.args(["--", ARIA2C_WIN64_ZIP_URL]);
    cmd.stdout(std::process::Stdio::piped());
    cmd.stderr(std::process::Stdio::piped());
    let out = match cmd.output() {
        Ok(o) => o,
        Err(e) => {
            let _ = std::fs::remove_dir_all(&tmp_dir);
            return Err(format!("Failed to run curl.exe: {e}"));
        }
    };
    if !out.status.success() {
        let stderr = String::from_utf8_lossy(&out.stderr);
        let _ = std::fs::remove_dir_all(&tmp_dir);
        return Err(format!(
            "download from {ARIA2C_WIN64_ZIP_URL} failed (curl exit {}): {}",
            out.status.code().unwrap_or(-1),
            aria2c_stderr_tail(&stderr, 3, 400)
        ));
    }
    let zip_len = std::fs::metadata(&zip_path).map(|m| m.len()).unwrap_or(0);
    log.push(format!(
        "[ARIA2C-SETUP] downloaded {zip_len} bytes (expected ~2,475,379)"
    ));
    // Sanity: the real zip is 2,475,379 bytes; anything far smaller is an
    // error page / truncated download, not the release.
    if zip_len < 1_000_000 {
        let _ = std::fs::remove_dir_all(&tmp_dir);
        return Err(format!(
            "downloaded file is only {zip_len} bytes (expected ~2.5 MB) — the download looks truncated."
        ));
    }
    // Extract with the inbox tar.exe (zip support since Windows 10 1803);
    // PowerShell Expand-Archive is the fallback.
    let extract_dir = tmp_dir.join("extracted");
    let _ = std::fs::create_dir_all(&extract_dir);
    let mut extracted = false;
    {
        let mut tar = create_command("tar.exe");
        tar.args(["-xf"]);
        tar.arg(&zip_path);
        tar.args(["-C"]);
        tar.arg(&extract_dir);
        tar.stdout(std::process::Stdio::null());
        tar.stderr(std::process::Stdio::piped());
        if let Ok(o) = tar.output() {
            extracted = o.status.success();
        }
    }
    if !extracted {
        let mut ps = create_command("powershell");
        ps.args([
            "-NoProfile",
            "-Command",
            &format!(
                "Expand-Archive -LiteralPath '{}' -DestinationPath '{}' -Force",
                zip_path.to_string_lossy(),
                extract_dir.to_string_lossy()
            ),
        ]);
        ps.stdout(std::process::Stdio::null());
        ps.stderr(std::process::Stdio::piped());
        let ps_ok = matches!(ps.output(), Ok(o) if o.status.success());
        if !ps_ok {
            let _ = std::fs::remove_dir_all(&tmp_dir);
            return Err(
                "could not extract the aria2c zip (tar.exe and Expand-Archive both failed)."
                    .to_string(),
            );
        }
    }
    let inner_exe = extract_dir
        .join(ARIA2C_WIN64_ZIP_INNER_DIR)
        .join("aria2c.exe");
    if !inner_exe.is_file() {
        let _ = std::fs::remove_dir_all(&tmp_dir);
        return Err(format!(
            "the downloaded zip does not contain {} — refusing to install it.",
            aria2c_zip_inner_exe_relpath()
        ));
    }
    // Verify the binary really is the pinned release (also proves it runs).
    match get_binary_version(&inner_exe, "--version") {
        Some(first) if aria2c_version_ok(&first) => {
            log.push(format!(
                "[ARIA2C-SETUP] verified: {first} (zip layout + --version match)"
            ));
        }
        Some(first) => {
            let _ = std::fs::remove_dir_all(&tmp_dir);
            return Err(format!(
                "downloaded aria2c reports version '{first}' (expected '{}') — refusing to install it.",
                aria2c_expected_version_line()
            ));
        }
        None => {
            let _ = std::fs::remove_dir_all(&tmp_dir);
            return Err(
                "downloaded aria2c.exe did not run (`--version` produced no output) — refusing to install it."
                    .to_string(),
            );
        }
    }
    let dest = bin_dir.join("aria2c.exe");
    if let Err(e) = std::fs::copy(&inner_exe, &dest) {
        let _ = std::fs::remove_dir_all(&tmp_dir);
        return Err(format!(
            "could not copy aria2c.exe to {}: {e}",
            dest.to_string_lossy()
        ));
    }
    // Keep the GPLv2 license text next to the binary (it ships in the zip
    // as COPYING): the app distributes no GPL code, but the runtime copy
    // on the user's disk carries its license.
    let inner_copying = extract_dir
        .join(ARIA2C_WIN64_ZIP_INNER_DIR)
        .join("COPYING");
    if inner_copying.is_file() {
        let _ = std::fs::copy(&inner_copying, bin_dir.join("COPYING"));
    }
    let _ = std::fs::remove_dir_all(&tmp_dir);
    log.push(format!(
        "[ARIA2C-SETUP] installed {}",
        dest.to_string_lossy()
    ));
    if dest.is_file() {
        Ok(dest)
    } else {
        Err("aria2c.exe install did not land in the managed bin dir.".to_string())
    }
}

/// Resolve aria2c, downloading it on first use when missing.
/// 06/12/2026 — 1.0.8.12 (Ken order "tu tai khi dung lan dau"): the user
/// never installs anything by hand — the first torrent triggers this, then
/// the torrent runs. Returns (path, how it was obtained, setup log lines);
/// the real task path writes the log lines to convert.log, headless callers
/// (diagnose flag) keep them in the report instead.
pub fn ensure_aria2c_available(
    app: Option<&AppHandle>,
) -> Result<(PathBuf, Aria2cSetupMethod, Vec<String>), String> {
    if let Some(p) = find_aria2c() {
        return Ok((p, Aria2cSetupMethod::AlreadyInstalled, Vec::new()));
    }
    let _lock = ARIA2C_SETUP_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    // Another task may have installed it while we waited for the lock.
    if let Some(p) = find_aria2c() {
        return Ok((p, Aria2cSetupMethod::AlreadyInstalled, Vec::new()));
    }
    let mut log: Vec<String> = Vec::new();
    #[cfg(windows)]
    {
        if let Some(bin_dir) = aria2c_managed_bin_dir() {
            log.push(format!(
                "[ARIA2C-SETUP] aria2c not found — downloading official release {ARIA2C_VERSION}"
            ));
            match download_aria2c_from_github(&bin_dir, &mut log) {
                Ok(path) => {
                    aria2c_setup_log(app, &log);
                    return Ok((path, Aria2cSetupMethod::DownloadedGithub, log));
                }
                Err(gh_err) => {
                    log.push(format!(
                        "[ARIA2C-SETUP] GitHub download failed: {gh_err} — trying winget..."
                    ));
                }
            }
        }
        // Winget fallback (also the path when LOCALAPPDATA is unavailable).
        match install_aria2c_via_winget() {
            Ok(()) => {
                if let Some(p) = find_aria2c() {
                    log.push("[ARIA2C-SETUP] aria2c installed via winget.".to_string());
                    aria2c_setup_log(app, &log);
                    return Ok((p, Aria2cSetupMethod::InstalledWinget, log));
                }
                log.push(
                    "[ARIA2C-SETUP] winget reported success but aria2c is still not found."
                        .to_string(),
                );
            }
            Err(w_err) => {
                log.push(format!("[ARIA2C-SETUP] winget install failed: {w_err}"));
            }
        }
        aria2c_setup_log(app, &log);
        return Err(
            "aria2c is not installed and the automatic install failed. Install it by hand with: winget install --id aria2.aria2 -e (or Settings > Video Downloader > Install aria2c)."
                .to_string(),
        );
    }
    #[cfg(not(windows))]
    {
        let _ = &mut log;
        Err("aria2c is not installed. Install it with: brew install aria2".to_string())
    }
}

fn get_binary_version(path: &Path, arg: &str) -> Option<String> {
    let mut cmd = create_command(path);
    cmd.arg(arg);
    cmd.stdout(std::process::Stdio::piped());
    cmd.stderr(std::process::Stdio::null());
    let output = cmd.output().ok()?;
    if output.status.success() {
        let text = String::from_utf8_lossy(&output.stdout);
        let first_line = text.lines().next().unwrap_or("").trim().to_string();
        if !first_line.is_empty() {
            return Some(first_line);
        }
    }
    None
}

/// Check one directory for a PhantomJS binary (bundled layout: next to the
/// app executable). Pure helper — unit-testable without the real install.
/// 30/11/2026 — 1.0.8.2: extracted from `find_phantomjs` so the resolve rule
/// can be tested against a temp dir (the 1.0.8.1 bug was a resolve that
/// silently returned None at runtime although the file ships with the app).
pub fn find_phantomjs_in_dir(dir: &Path) -> Option<PathBuf> {
    for name in ["phantomjs.exe", "phantomjs"] {
        let p = dir.join(name);
        if p.is_file() {
            return Some(p);
        }
    }
    None
}

/// MSIX install-directory search (Windows only):
/// `C:\Program Files\WindowsApps\Neeflow.Pizza-Converter_<ver>_x64__<pub>`.
/// 30/11/2026 — 1.0.8.2: extra resolve source for the packaged app, in case
/// `current_exe()` ever reports a different location at runtime.
#[cfg(windows)]
fn find_phantomjs_in_windows_apps() -> Option<PathBuf> {
    let program_files = std::env::var("ProgramFiles")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from(r"C:\Program Files"));
    let root = program_files.join("WindowsApps");
    let entries = std::fs::read_dir(&root).ok()?;
    for entry in entries.flatten() {
        if entry
            .file_name()
            .to_string_lossy()
            .starts_with("Neeflow.Pizza-Converter_")
        {
            if let Some(p) = find_phantomjs_in_dir(&entry.path()) {
                return Some(p);
            }
        }
    }
    None
}

/// Short human-readable summary of where PhantomJS was searched, for error
/// messages. 30/11/2026 — 1.0.8.2: replaces the misleading "please update
/// to the latest version" (Ken hit the 1.0.8.1 error while ALREADY on the
/// latest version).
pub fn phantomjs_search_summary() -> String {
    let mut parts: Vec<String> = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            parts.push(format!("app folder {}", dir.display()));
        }
    }
    #[cfg(windows)]
    parts.push("WindowsApps package folders".to_string());
    if let Some(local_data) = dirs::data_local_dir() {
        parts.push(format!(
            "{}",
            local_data.join("Pizza Converter").join("bin").display()
        ));
    }
    parts.push("system PATH".to_string());
    parts.join("; ")
}

/// Append a PhantomJS resolution diagnostic block to
/// `%TEMP%\pizza-phantomjs-diag.log` (best-effort, never panics).
/// 30/11/2026 — 1.0.8.2 root-cause probe: 1.0.8.1 reported "PhantomJS not
/// found" at runtime although phantomjs.exe ships next to the app exe.
/// This log shows what the REAL installed process sees (current_exe, every
/// candidate, resolve result, `phantomjs --version`), so the next failure
/// can be diagnosed from the log instead of guessed at.
pub fn log_phantomjs_diagnostic(context: &str) {
    let mut out = String::new();
    out.push_str(&format!(
        "--- phantomjs diag [{context}] {} ---\n",
        current_iso_timestamp()
    ));
    match std::env::current_exe() {
        Ok(exe) => {
            out.push_str(&format!("current_exe={}\n", exe.display()));
            if let Some(dir) = exe.parent() {
                out.push_str(&format!(
                    "exe_dir={} phantomjs.exe is_file={}\n",
                    dir.display(),
                    dir.join("phantomjs.exe").is_file()
                ));
            }
        }
        Err(e) => out.push_str(&format!("current_exe ERR: {e}\n")),
    }
    #[cfg(windows)]
    {
        match find_phantomjs_in_windows_apps() {
            Some(p) => out.push_str(&format!("windowsapps={}\n", p.display())),
            None => out.push_str("windowsapps=NONE\n"),
        }
    }
    match find_phantomjs() {
        Some(p) => {
            out.push_str(&format!("resolved={}\n", p.display()));
            let ver = get_binary_version(&p, "--version").unwrap_or_default();
            out.push_str(&format!("version={ver}\n"));
        }
        None => out.push_str("resolved=NONE\n"),
    }
    // 30/11/2026 — 1.0.8.2: the path yt-dlp actually executes (runtime copy
    // outside WindowsApps). Calling this here also warms the copy at startup.
    match ensure_phantomjs_executable() {
        Some(p) => {
            out.push_str(&format!("effective={}\n", p.display()));
            let ver = get_binary_version(&p, "--version").unwrap_or_default();
            out.push_str(&format!("effective_version={ver}\n"));
        }
        None => out.push_str("effective=NONE\n"),
    }
    out.push_str(&format!("search={}\n", phantomjs_search_summary()));
    let log_path = std::env::temp_dir().join("pizza-phantomjs-diag.log");
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
    {
        use std::io::Write;
        let _ = f.write_all(out.as_bytes());
    }
}

/// Locate `phantomjs` (required by yt-dlp's iQIYI extractor to run the
/// signature JavaScript that turns an iq.com page into a real stream URL).
/// Mirrors `find_aria2c`. 30/11/2026: PhantomJS 2.1.1 ships bundled with the
/// app (`tools/phantomjs.exe` -> installed next to `pizza-converter.exe`).
/// 30/11/2026 — 1.0.8.2: 1.0.8.1 relied on the current_exe step alone and it
/// silently missed at runtime; resolution now tries every known location
/// (current_exe dir, MSIX WindowsApps glob, app-data bin, PATH) and every
/// call site logs to %TEMP%\pizza-phantomjs-diag.log for diagnosis.
pub fn find_phantomjs() -> Option<PathBuf> {
    // 1. Explicit environment variable override
    if let Ok(p) = std::env::var("PIE_PHANTOMJS") {
        let pb = PathBuf::from(&p);
        if pb.is_file() {
            return Some(pb);
        }
    }

    // 2. Application executable directory (bundled copy)
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            if let Some(p) = find_phantomjs_in_dir(dir) {
                return Some(p);
            }
            if let Some(contents) = dir.parent() {
                let res = contents.join("Resources").join("phantomjs");
                if res.is_file() {
                    return Some(res);
                }
            }
        }
    }

    // 3. MSIX install directory (WindowsApps glob) — packaged-app fallback.
    #[cfg(windows)]
    {
        if let Some(p) = find_phantomjs_in_windows_apps() {
            return Some(p);
        }
    }

    // 4. Application Data bin directory (app-managed helper binaries)
    if let Some(local_data) = dirs::data_local_dir() {
        for app_folder in ["NeelFlow.PizzaConverter", "Pizza-Converter", "pizza-converter", "Pizza Converter"] {
            let p = local_data.join(app_folder).join("bin").join(if cfg!(windows) { "phantomjs.exe" } else { "phantomjs" });
            if p.is_file() {
                return Some(p);
            }
        }
    }

    // 5. System PATH search
    if let Some(paths) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&paths) {
            for name in ["phantomjs", "phantomjs.exe"] {
                let cand = dir.join(name);
                if cand.is_file() {
                    return Some(cand);
                }
            }
        }
    }

    None
}

/// Copy of PhantomJS that yt-dlp (a plain child process) can execute.
/// 30/11/2026 — 1.0.8.2 ROOT CAUSE, proven by experiment on the PC:
/// a PhantomJS binary inside `C:\Program Files\WindowsApps\...` is
/// READABLE (metadata + bytes) but Windows denies EXECUTION to any process
/// that does not carry the package identity ("Access is denied"). yt-dlp
/// runs as a plain child of the app, so it can never run the packaged copy
/// — yt-dlp then reports "PhantomJS not found" and every iq.com download
/// fails even though the file ships with the app (the 1.0.8.1 bug Ken
/// reported 10:30 ET 30/11). Fix: copy the bundled binary once into the
/// app's own data dir (`%LOCALAPPDATA%\Pizza Converter\bin\phantomjs.exe`,
/// a normal folder child processes CAN execute from) and hand yt-dlp THAT
/// directory. The copy is reused when its size already matches the source.
#[cfg(windows)]
fn is_in_windows_apps(path: &Path) -> bool {
    path.components().any(|c| {
        c.as_os_str()
            .to_string_lossy()
            .eq_ignore_ascii_case("WindowsApps")
    })
}

/// Copy `src` to `dest_dir/phantomjs.exe` when missing or size-mismatched.
/// Pure file operation — unit-testable with temp dirs.
#[cfg(windows)]
pub fn copy_phantomjs_for_runtime(src: &Path, dest_dir: &Path) -> Option<PathBuf> {
    let dest = dest_dir.join("phantomjs.exe");
    let need_copy = match (std::fs::metadata(src), std::fs::metadata(&dest)) {
        (Ok(s), Ok(d)) => s.len() != d.len(),
        (Ok(_), Err(_)) => true,
        _ => false,
    };
    if need_copy {
        if std::fs::create_dir_all(dest_dir).is_err() {
            return None;
        }
        if std::fs::copy(src, &dest).is_err() {
            return None;
        }
    }
    if dest.is_file() {
        Some(dest)
    } else {
        None
    }
}

/// Resolve PhantomJS to a path yt-dlp can actually execute. Returns the
/// located binary unchanged when it already lives outside WindowsApps
/// (dev/repo layouts, PATH installs); when it lives inside WindowsApps,
/// returns the runtime copy in `%LOCALAPPDATA%\Pizza Converter\bin`.
/// Falls back to the located path itself when the copy is unavailable, so
/// behaviour is never worse than before.
pub fn ensure_phantomjs_executable() -> Option<PathBuf> {
    let resolved = find_phantomjs()?;
    #[cfg(windows)]
    {
        if is_in_windows_apps(&resolved) {
            if let Some(local_data) = dirs::data_local_dir() {
                let dest_dir = local_data.join("Pizza Converter").join("bin");
                if let Some(copied) = copy_phantomjs_for_runtime(&resolved, &dest_dir) {
                    return Some(copied);
                }
            }
        }
    }
    Some(resolved)
}

/// Compute the child-process PATH for a yt-dlp invocation: the current PATH
/// with `extra_dirs` prepended (yt-dlp finds PhantomJS/aria2c via PATH).
/// Pure helper — unit-testable. 30/11/2026 — 1.0.8.2.
pub fn child_path_with_dirs(extra_dirs: &[PathBuf]) -> std::ffi::OsString {
    let cur_path = std::env::var_os("PATH").unwrap_or_default();
    let mut joined = std::env::split_paths(&cur_path).collect::<Vec<_>>();
    for d in extra_dirs.iter().rev() {
        if !d.as_os_str().is_empty() && !joined.contains(d) {
            joined.insert(0, d.clone());
        }
    }
    std::env::join_paths(joined).unwrap_or(cur_path)
}

/// Prepend `dirs` to the child process PATH (yt-dlp finds PhantomJS via PATH;
/// aria2c is resolved the same way). 30/11/2026 — iQIYI integration.
pub fn prepend_dirs_to_child_path(cmd: &mut std::process::Command, dirs: &[PathBuf]) {
    cmd.env("PATH", child_path_with_dirs(dirs));
}

/// Build a yt-dlp command with the bundled PhantomJS discoverable on PATH.
/// Use for EVERY yt-dlp invocation so iq.com links work anywhere in the app.
/// 30/11/2026 — 1.0.8.2: the 1.0.8.1 download thread built its command by
/// hand (`create_command` + manual prepend) and missed PhantomJS at runtime;
/// every spawn site now goes through this one choke point. `extra_dirs`
/// (e.g. the aria2c dir) are prepended together with the PhantomJS dir in a
/// SINGLE PATH assignment — never prepend twice, a second call would
/// recompute from the process PATH and drop the first.
pub fn create_ytdlp_command_with_dirs(
    ytdlp_bin: &Path,
    extra_dirs: &[PathBuf],
) -> std::process::Command {
    let mut cmd = create_command(ytdlp_bin);
    let mut dirs: Vec<PathBuf> = Vec::new();
    // 30/11/2026 — 1.0.8.2: hand yt-dlp the EXECUTABLE copy (runtime copy
    // outside WindowsApps), never the packaged path yt-dlp cannot execute.
    let phantomjs_path = ensure_phantomjs_executable().or_else(find_phantomjs);
    if let Some(ph) = phantomjs_path {
        if let Some(parent) = ph.parent() {
            dirs.push(parent.to_path_buf());
        }
    }
    dirs.extend(extra_dirs.iter().cloned());
    if !dirs.is_empty() {
        prepend_dirs_to_child_path(&mut cmd, &dirs);
    }
    cmd
}

pub fn create_ytdlp_command(ytdlp_bin: &Path) -> std::process::Command {
    create_ytdlp_command_with_dirs(ytdlp_bin, &[])
}
// ---------------------------------------------------------------------------
// Login cookies for yt-dlp (14/12/2026 — 1.0.9.2, Ken order)
//
// Some posts are audience/login-gated (e.g. a sensitive Instagram reel
// fails anonymously with "This content isn't available to everyone").
// The user can lend yt-dlp their own logged-in session two ways:
//   mode "browser" -> --cookies-from-browser <chrome|edge|firefox|brave>
//   mode "file"    -> --cookies <path to Netscape cookies.txt>
//   mode "off"     -> nothing (default; behaviour identical to before)
//
// Scope guard: cookie args are ONLY added for hosts that commonly gate
// content behind a login. A locked Chrome cookie database must never
// break downloads from sites that need no login at all. iq.com is
// deliberately excluded — Pizza downloads free iQIYI episodes only.
// Cookie VALUES are never read, copied or logged by the app; only the
// cookies.txt path is stored in config.
// ---------------------------------------------------------------------------

pub fn normalize_cookies_mode(mode: &str) -> String {
    match mode.trim().to_ascii_lowercase().as_str() {
        "browser" => "browser".to_string(),
        "file" => "file".to_string(),
        _ => "off".to_string(),
    }
}

pub fn normalize_cookies_browser(browser: &str) -> String {
    match browser.trim().to_ascii_lowercase().as_str() {
        "edge" => "edge".to_string(),
        "firefox" => "firefox".to_string(),
        "brave" => "brave".to_string(),
        _ => "chrome".to_string(),
    }
}

/// Hosts where a logged-in session commonly decides whether yt-dlp can
/// see the media at all. Pure helper — unit-testable.
pub fn url_needs_login_cookies(url: &str) -> bool {
    let lower = url.to_ascii_lowercase();
    [
        "instagram.com",
        "instagr.am",
        "facebook.com",
        "fb.watch",
        "youtube.com",
        "youtu.be",
        "tiktok.com",
        "twitter.com",
        "x.com",
    ]
    .iter()
    .any(|host| lower.contains(host))
}

/// Build the yt-dlp cookie args for one URL. Empty when mode is off, the
/// host needs no login, or file mode has no file chosen yet.
pub fn cookies_args_for_url(mode: &str, browser: &str, cookies_file: &str, url: &str) -> Vec<String> {
    if !url_needs_login_cookies(url) {
        return Vec::new();
    }
    match normalize_cookies_mode(mode).as_str() {
        "browser" => vec![
            "--cookies-from-browser".to_string(),
            normalize_cookies_browser(browser),
        ],
        "file" => {
            let path = cookies_file.trim();
            if path.is_empty() {
                Vec::new()
            } else {
                vec!["--cookies".to_string(), path.to_string()]
            }
        }
        _ => Vec::new(),
    }
}

/// yt-dlp failed because the post needs a logged-in account that may see
/// it (audience gate, private, age/sign-in wall). Pure helper.
pub fn is_login_required_error(stderr_text: &str) -> bool {
    let lower = stderr_text.to_lowercase();
    lower.contains("isn't available to everyone")
        || lower.contains("not available to everyone")
        || lower.contains("login required")
        || lower.contains("sign in to confirm")
        || lower.contains("please log in")
        || lower.contains("use --cookies")
        || lower.contains("registered users")
}

/// yt-dlp could not extract cookies from the browser (Chrome/Edge lock
/// their cookie database while running — yt-dlp issue 7271 — or the
/// browser/profile does not exist). Pure helper.
pub fn is_cookie_extraction_error(stderr_text: &str) -> bool {
    let lower = stderr_text.to_lowercase();
    lower.contains("could not copy")
        && lower.contains("cookie")
        || lower.contains("could not find") && lower.contains("cookies database")
        || lower.contains("failed to decrypt") && lower.contains("cookie")
        || lower.contains("unsupported browser")
}

/// Actionable next step appended to a yt-dlp failure, based on the
/// cookies mode in use. None when no cookies advice applies. The
/// original yt-dlp error is always kept — this only adds a hint.
pub fn cookies_error_hint(stderr_text: &str, mode: &str, browser: &str) -> Option<String> {
    let mode = normalize_cookies_mode(mode);
    if is_cookie_extraction_error(stderr_text) {
        let browser = normalize_cookies_browser(browser);
        let name = match browser.as_str() {
            "edge" => "Edge",
            "firefox" => "Firefox",
            "brave" => "Brave",
            _ => "Chrome",
        };
        return Some(format!(
            "Tip: {name} locks its cookie database while it is running. Close {name} completely and try again, or switch Video Downloader cookies to a cookies.txt file in Settings."
        ));
    }
    if is_login_required_error(stderr_text) {
        return Some(match mode.as_str() {
            "off" => "Tip: this post needs a logged-in account. Turn on login cookies in Settings > Video Downloader (browser cookies or a cookies.txt file), then try again.".to_string(),
            "browser" => "Tip: the browser account still cannot see this post, or it is not logged in there. Log in to the site in that browser first, or try a cookies.txt file in Settings > Video Downloader.".to_string(),
            _ => "Tip: the cookies.txt session still cannot see this post, or it has expired. Export a fresh cookies.txt while logged in, then try again.".to_string(),
        });
    }
    None
}

/// Headless cookies self-test for the `--pizza-diagnose-cookies` flag
/// (14/12/2026 — 1.0.9.2). Runs the REAL cookies-args builder + yt-dlp
/// simulate path, classifies the result with the cookies hint, and
/// reports. The cookies file is reported by name only, never contents.
pub fn diagnose_cookies_blocking(url: &str, mode: &str, browser: &str, cookies_file: &str) -> serde_json::Value {
    let mode = normalize_cookies_mode(mode);
    let browser = normalize_cookies_browser(browser);
    let cookie_args = cookies_args_for_url(&mode, &browser, cookies_file, url);
    // Report arg names + browser only; never echo a full cookies path.
    let applied: Vec<String> = cookie_args
        .iter()
        .map(|a| {
            if a.starts_with("--") || ["chrome", "edge", "firefox", "brave"].contains(&a.as_str()) {
                a.clone()
            } else {
                Path::new(a)
                    .file_name()
                    .map(|n| n.to_string_lossy().to_string())
                    .unwrap_or_else(|| "<cookies-file>".to_string())
            }
        })
        .collect();
    let mut report = serde_json::json!({
        "ok": false,
        "url": url,
        "mode": mode,
        "browser": browser,
        "cookies_args_applied": applied,
        "exit_code": null,
        "error_category": null,
        "error_message": null,
        "stderr_tail": "",
    });
    let ytdlp_bin = match find_ytdlp() {
        Some(p) => p,
        None => {
            report["error_message"] = serde_json::json!("yt-dlp not found");
            return report;
        }
    };
    let mut cmd = create_ytdlp_command(&ytdlp_bin);
    cmd.args(["--no-warnings", "--no-playlist", "--simulate", "--socket-timeout", "30"]);
    cmd.args(&cookie_args);
    cmd.args(["--", url]);
    cmd.stdout(std::process::Stdio::piped());
    cmd.stderr(std::process::Stdio::piped());
    match cmd.output() {
        Ok(out) => {
            let code = out.status.code().unwrap_or(-1);
            let stderr = String::from_utf8_lossy(&out.stderr).to_string();
            let tail: String = stderr.chars().rev().take(600).collect::<String>().chars().rev().collect();
            report["exit_code"] = serde_json::json!(code);
            report["stderr_tail"] = serde_json::json!(tail.trim());
            if out.status.success() {
                report["ok"] = serde_json::json!(true);
            } else {
                let (cat, msg) = classify_yt_dlp_error_with_cookies(&stderr, code, &mode, &browser);
                report["error_category"] = serde_json::json!(cat);
                report["error_message"] = serde_json::json!(msg);
            }
        }
        Err(e) => {
            report["error_message"] = serde_json::json!(format!("failed to run yt-dlp: {e}"));
        }
    }
    report
}


// ---------------------------------------------------------------------------
// Environment Check & Tool Installation Commands
// ---------------------------------------------------------------------------

#[tauri::command]
pub async fn video_dl_check_env(app: AppHandle) -> Result<VideoDlEnvStatus, String> {
    let ytdlp_path = find_ytdlp();
    let ytdlp_version = ytdlp_path.as_deref().and_then(|p| get_binary_version(p, "--version"));

    let ffmpeg_path = find_ffmpeg();
    let ffmpeg_version = ffmpeg_path.as_deref().and_then(|p| get_binary_version(p, "-version"));

    // 30/11/2026 — iQIYI integration: report PhantomJS so the UI can say
    // plainly "PhantomJS missing — iQIYI downloads need it" instead of
    // surfacing yt-dlp's cryptic "PhantomJS not found" error.
    let phantomjs_path = find_phantomjs();
    let phantomjs_version = phantomjs_path.as_deref().and_then(|p| get_binary_version(p, "--version"));
    // 30/11/2026 — 1.0.8.2: log the resolve the Settings UI shows, so the
    // pill state can be verified from %TEMP%\pizza-phantomjs-diag.log.
    log_phantomjs_diagnostic("env-check");

    // 06/12/2026 — 1.0.8.7: report aria2c too — it powers torrent/magnet
    // downloads (direct aria2c, no yt-dlp). Version line is
    // "aria2 version 1.37.0", so the prefix is stripped for the pill.
    let aria2c_path = find_aria2c();
    let aria2c_version = aria2c_path.as_deref().and_then(|p| {
        get_binary_version(p, "--version").map(|v| {
            v.strip_prefix("aria2 version ")
                .unwrap_or(&v)
                .trim()
                .to_string()
        })
    });

    let cfg = crate::config::load(&app);
    let default_dir = if !cfg.video_dl_output_dir.trim().is_empty() {
        PathBuf::from(cfg.video_dl_output_dir.trim())
    } else {
        default_download_dir()
    };
    let _ = std::fs::create_dir_all(&default_dir);
    let default_output_dir = Some(default_dir.to_string_lossy().to_string());

    Ok(VideoDlEnvStatus {
        ytdlp_found: ytdlp_path.is_some(),
        ytdlp_path: ytdlp_path.map(|p| p.to_string_lossy().to_string()),
        ytdlp_version,
        ffmpeg_found: ffmpeg_path.is_some(),
        ffmpeg_path: ffmpeg_path.map(|p| p.to_string_lossy().to_string()),
        ffmpeg_version,
        phantomjs_found: phantomjs_path.is_some(),
        phantomjs_path: phantomjs_path.map(|p| p.to_string_lossy().to_string()),
        phantomjs_version,
        aria2c_found: aria2c_path.is_some(),
        aria2c_path: aria2c_path.map(|p| p.to_string_lossy().to_string()),
        aria2c_version,
        install_hint_windows: "winget install --id yt-dlp.yt-dlp -e --accept-package-agreements --accept-source-agreements\nwinget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements\nwinget install --id aria2.aria2 -e --accept-package-agreements --accept-source-agreements".to_string(),
        install_hint_macos: "brew install yt-dlp ffmpeg aria2".to_string(),
        default_output_dir,
    })
}

#[tauri::command]
pub async fn video_dl_install_tool(tool: String) -> Result<String, String> {
    let tool_lower = tool.to_lowercase();
    #[cfg(windows)]
    {
        let mut commands_to_run = Vec::new();
        if tool_lower == "yt-dlp" || tool_lower == "ytdlp" || tool_lower == "all" {
            commands_to_run.push(("yt-dlp", vec!["install", "--id", "yt-dlp.yt-dlp", "-e", "--accept-package-agreements", "--accept-source-agreements"]));
        }
        if tool_lower == "ffmpeg" || tool_lower == "all" {
            commands_to_run.push(("ffmpeg", vec!["install", "--id", "Gyan.FFmpeg", "-e", "--accept-package-agreements", "--accept-source-agreements"]));
        }
        // 06/12/2026 — 1.0.8.7: aria2c install — needed for torrent/magnet
        // downloads (direct aria2c, no yt-dlp). Binary stays
        // user-installed (GPLv2), same winget pattern as the others.
        if tool_lower == "aria2c" || tool_lower == "all" {
            commands_to_run.push(("aria2c", vec!["install", "--id", "aria2.aria2", "-e", "--accept-package-agreements", "--accept-source-agreements"]));
        }
        if commands_to_run.is_empty() {
            return Err(format!("Unknown tool requested: {}", tool));
        }

        let mut out_messages = Vec::new();
        for (name, args) in commands_to_run {
            let mut cmd = create_command("winget");
            cmd.args(&args);
            cmd.stdout(std::process::Stdio::piped());
            cmd.stderr(std::process::Stdio::piped());
            let res = cmd.output().map_err(|e| format!("Failed to spawn winget for {name}: {e}"))?;
            if !res.status.success() {
                let stderr = String::from_utf8_lossy(&res.stderr);
                let stdout = String::from_utf8_lossy(&res.stdout);
                return Err(format!("Winget install for {name} failed: {stderr}\n{stdout}"));
            }
            out_messages.push(format!("Successfully installed {name} via winget."));
        }
        Ok(out_messages.join("\n"))
    }
    #[cfg(target_os = "macos")]
    {
        let mut pkgs = Vec::new();
        if tool_lower == "yt-dlp" || tool_lower == "ytdlp" || tool_lower == "all" {
            pkgs.push("yt-dlp");
        }
        if tool_lower == "ffmpeg" || tool_lower == "all" {
            pkgs.push("ffmpeg");
        }
        // 06/12/2026 — 1.0.8.7: aria2c (torrent/magnet).
        if tool_lower == "aria2c" || tool_lower == "all" {
            pkgs.push("aria2");
        }
        if pkgs.is_empty() {
            return Err(format!("Unknown tool requested: {}", tool));
        }
        let mut cmd = create_command("brew");
        cmd.arg("install");
        cmd.args(&pkgs);
        cmd.stdout(std::process::Stdio::piped());
        cmd.stderr(std::process::Stdio::piped());
        let res = cmd.output().map_err(|e| format!("Failed to execute brew: {e}"))?;
        if !res.status.success() {
            let err = String::from_utf8_lossy(&res.stderr);
            return Err(format!("Brew install failed: {err}"));
        }
        Ok(format!("Successfully installed {}", pkgs.join(", ")))
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        Err("Automated tool installation is not supported on this platform. Please install yt-dlp and ffmpeg manually.".to_string())
    }
}

// ---------------------------------------------------------------------------
// Cancellation Command
// ---------------------------------------------------------------------------

#[tauri::command]
pub async fn video_dl_cancel(task_id: String) -> Result<bool, String> {
    if let Ok(mut cancelled) = CANCELLED_TASKS.lock() {
        cancelled.insert(task_id.clone());
    }

    let pid = {
        if let Ok(tasks) = ACTIVE_TASKS.lock() {
            tasks.get(&task_id).copied()
        } else {
            None
        }
    };

    if let Some(pid) = pid {
        kill_process_tree(pid);
        unregister_task_pid(&task_id);
        Ok(true)
    } else {
        Ok(false)
    }
}

// ---------------------------------------------------------------------------
// URL Classification, Redirect Resolution & Canonicalization
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ResolvedVideoUrl {
    pub original_url: String,
    pub resolved_url: String,
    pub changed: bool,
    pub platform: String,
    pub is_valid: bool,
}

pub fn classify_platform(url: &str) -> String {
    let lower = url.to_lowercase();
    if lower.contains("youtube.com") || lower.contains("youtu.be") {
        "youtube".to_string()
    } else if lower.contains("tiktok.com") {
        "tiktok".to_string()
    } else if lower.contains("facebook.com") || lower.contains("fb.watch") || lower.contains("fb.gg") {
        "facebook".to_string()
    } else if lower.contains("instagram.com") || lower.contains("instagr.am") {
        "instagram".to_string()
    } else if lower.contains("twitter.com") || lower.contains("x.com") || lower.contains("://t.co/") {
        "twitter".to_string()
    } else if lower.contains("iq.com") || lower.contains("iqiyi.com") {
        // 30/11/2026 — iQIYI integration (Ken order): iq.com URLs are valid
        // download targets; previously they fell through to "other" and were
        // rejected as invalid URLs.
        "iqiyi".to_string()
    } else if lower.starts_with("magnet:")
        || lower.split(['?', '#']).next().unwrap_or("").ends_with(".torrent")
    {
        // 06/12/2026 — 1.0.8.7: torrent/magnet downloads (aria2c).
        "torrent".to_string()
    } else {
        "other".to_string()
    }
}

pub fn is_shortener_url(url: &str) -> bool {
    let lower = url.to_lowercase();
    [
        "://bit.ly/",
        "://tinyurl.com/",
        "://is.gd/",
        "://ow.ly/",
        "://buff.ly/",
        "://rb.gy/",
        "://cutt.ly/",
        "://shorturl.at/",
        "://t.co/",
    ]
    .iter()
    .any(|pat| lower.contains(pat))
}

pub fn is_valid_video_url(url: &str) -> bool {
    let trimmed = url.trim();
    if !trimmed.starts_with("http://") && !trimmed.starts_with("https://") {
        return false;
    }
    classify_platform(trimmed) != "other" || is_shortener_url(trimmed)
}

// ---------------------------------------------------------------------------
// Torrent / Magnet downloads via aria2c (06/12/2026 — 1.0.8.7, Ken order
// "Them torrent/magnet qua aria2c").
// aria2c is GPLv2, so it is NEVER bundled: the app only calls the
// user-installed binary found by find_aria2c() (WinGet/scoop/choco/PATH),
// exactly like the existing aria2c use as yt-dlp's external downloader.
// Ghost Downloader 3 was NOT integrated (GPL-3.0); only the torrent/magnet
// idea was borrowed.
// ---------------------------------------------------------------------------

/// Torrent input kinds recognized by the downloader.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TorrentKind {
    /// `magnet:?xt=urn:btih:<infohash>[&dn=...][&tr=...]`
    Magnet,
    /// Local `.torrent` file path or http(s) URL to a `.torrent` file.
    TorrentFile,
}

/// Recognize torrent/magnet input on the RAW pasted text, before any yt-dlp
/// step or URL cleaning. Returns None for ordinary video URLs and plain text.
/// Magnet links must NOT go through `resolve_and_clean_video_url` (it extracts
/// the first http(s) URL and would mangle the magnet query string), so this
/// check runs first in `spawn_video_download_task`.
pub fn classify_torrent_input(raw: &str) -> Option<TorrentKind> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }
    let lower = trimmed.to_ascii_lowercase();
    if lower.starts_with("magnet:?") {
        if let Some(idx) = lower.find("xt=urn:btih:") {
            let rest = &lower[idx + "xt=urn:btih:".len()..];
            let hash: String = rest.chars().take_while(|c| c.is_ascii_alphanumeric()).collect();
            if !hash.is_empty() {
                return Some(TorrentKind::Magnet);
            }
        }
        return None;
    }
    // Strip query string / fragment before checking the extension so
    // `https://example.com/x.torrent?token=abc` still matches.
    let path_part = trimmed.split(['?', '#']).next().unwrap_or(trimmed);
    if path_part.to_ascii_lowercase().ends_with(".torrent") {
        // Accept an http(s) URL, or a local file that really exists. A bare
        // word ending in .torrent with no scheme and no file is not a download.
        if lower.starts_with("http://") || lower.starts_with("https://") {
            return Some(TorrentKind::TorrentFile);
        }
        if Path::new(trimmed).is_file() {
            return Some(TorrentKind::TorrentFile);
        }
    }
    None
}

/// Display title for a torrent task: magnet `dn=` name, else short info-hash,
/// else the `.torrent` file stem. Capped so task-list rows stay readable.
pub fn torrent_display_name(source: &str) -> String {
    let trimmed = source.trim();
    let lower = trimmed.to_ascii_lowercase();
    if lower.starts_with("magnet:?") {
        if let Some((_, q)) = trimmed.split_once('?') {
            for pair in q.split('&') {
                if let Some((k, v)) = pair.split_once('=') {
                    if k.eq_ignore_ascii_case("dn") {
                        let name = percent_decode_str(v);
                        let name = name.trim();
                        if !name.is_empty() {
                            return name.chars().take(80).collect();
                        }
                    }
                }
            }
        }
        // Fall back to a short info-hash: `magnet btih:<first 10 hex>`.
        if let Some(idx) = lower.find("xt=urn:btih:") {
            let hash = &trimmed[idx + "xt=urn:btih:".len()..];
            let hash: String = hash.chars().take_while(|c| c.is_ascii_alphanumeric()).collect();
            if !hash.is_empty() {
                let short: String = hash.chars().take(10).collect();
                return format!("magnet btih:{short}");
            }
        }
        return "magnet link".to_string();
    }
    let path_part = trimmed.split(['?', '#']).next().unwrap_or(trimmed);
    let stem = Path::new(path_part)
        .file_stem()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "torrent".to_string());
    stem.chars().take(80).collect()
}

/// Parse an aria2c size token (`147MiB`, `2.3GiB`, `512KiB`, `123`) into bytes.
/// aria2c prints binary units (KiB/MiB/GiB, 1024-based). Returns None on garbage.
pub fn parse_aria2c_size(token: &str) -> Option<u64> {
    let t = token.trim();
    if t.is_empty() {
        return None;
    }
    let (num_part, mult) = if let Some(n) = t.strip_suffix("TiB") {
        (n, 1024u64.pow(4))
    } else if let Some(n) = t.strip_suffix("GiB") {
        (n, 1024u64.pow(3))
    } else if let Some(n) = t.strip_suffix("MiB") {
        (n, 1024u64.pow(2))
    } else if let Some(n) = t.strip_suffix("KiB") {
        (n, 1024u64)
    } else if let Some(n) = t.strip_suffix('B') {
        (n, 1u64)
    } else {
        (t, 1u64)
    };
    let value: f64 = num_part.trim().parse().ok()?;
    if !value.is_finite() || value < 0.0 {
        return None;
    }
    Some((value * mult as f64) as u64)
}

/// Read the next aria2c console segment from a byte stream, splitting on
/// `\r` OR `\n`. aria2c's live status lines are `\r`-terminated (they
/// overwrite the same terminal line), so a `\n`-only reader
/// (read_lossy_line) sees NOTHING until the download ends — the UI would
/// sit at 0% for the whole torrent and the diagnose tool would report
/// zero lines. `pending` holds bytes not yet returned; on EOF the
/// remainder is returned once, then None.
/// 06/12/2026 — 1.0.8.9: the 1.0.8.8 E2E (120s, 0 lines) had TWO causes —
/// the \r separator AND the wrong stream: aria2c 1.37.0 (mingw Windows
/// build) writes its live `[#...]` status to STDOUT, not stderr (FG
/// probe on the 24.04.4 torrent: 16,732 bytes on stdout with `[#...]`
/// lines, 0 bytes on stderr). This reader is stream-agnostic; the
/// CALLERS must point it at stdout for progress, stderr only for errors.
fn read_aria2c_segment<R: std::io::Read>(
    reader: &mut R,
    pending: &mut Vec<u8>,
) -> Option<String> {
    loop {
        if let Some(pos) = pending.iter().position(|&b| b == b'\r' || b == b'\n') {
            let segment: Vec<u8> = pending.drain(..=pos).collect();
            let text = String::from_utf8_lossy(&segment);
            let text = text.trim_matches(|c| c == '\r' || c == '\n');
            if text.is_empty() {
                continue;
            }
            return Some(text.to_string());
        }
        let mut chunk = [0u8; 4096];
        match reader.read(&mut chunk) {
            Ok(0) => {
                if pending.is_empty() {
                    return None;
                }
                // Own the text BEFORE clearing: the Cow borrows `pending`,
                // so clearing first would be a borrow error (E0502).
                let text = String::from_utf8_lossy(pending)
                    .trim_matches(|c| c == '\r' || c == '\n')
                    .to_string();
                pending.clear();
                if text.is_empty() {
                    return None;
                }
                return Some(text);
            }
            Ok(n) => pending.extend_from_slice(&chunk[..n]),
            Err(_) => return None,
        }
    }
}

/// Parse one aria2c console status line:
/// `[#b2bf9c 147MiB/154MiB(95%) CN:13 DL:7.2MiB ETA:1s]`
/// Returns (percent, speed, eta, downloaded_bytes, total_bytes).
/// Pure helper — unit-testable.
/// 06/12/2026 — 1.0.8.7: extracted from the yt-dlp stdout loop so the
/// direct-aria2c torrent task reuses the exact same parsing.
pub fn parse_aria2c_progress_line(line: &str) -> Option<(f64, String, String, u64, u64)> {
    let trimmed = line.trim();
    if !(trimmed.starts_with("[#") && trimmed.contains("%)") && trimmed.contains("DL:")) {
        return None;
    }
    let pct = trimmed
        .split("%)")
        .next()
        .and_then(|left| left.rsplit('(').next())
        .and_then(|n| n.trim().parse::<f64>().ok())
        .unwrap_or(0.0);
    let dl_speed = trimmed
        .split("DL:")
        .nth(1)
        .and_then(|s| s.split_whitespace().next())
        .map(|s| format!("{s}/s"))
        .unwrap_or_else(|| "0 KiB/s".to_string());
    let eta = trimmed
        .split("ETA:")
        .nth(1)
        .and_then(|s| s.split(|c: char| c.is_whitespace() || c == ']').next())
        .unwrap_or("--:--")
        .to_string();
    // Size token is the 2nd whitespace field: `147MiB/154MiB(95%)`.
    let (downloaded, total) = trimmed
        .split_whitespace()
        .nth(1)
        .and_then(|tok| {
            let (down, tot) = tok.split_once('/')?;
            let tot = tot.split('(').next().unwrap_or(tot);
            Some((
                parse_aria2c_size(down).unwrap_or(0),
                parse_aria2c_size(tot).unwrap_or(0),
            ))
        })
        .unwrap_or((0, 0));
    Some((pct, dl_speed, eta, downloaded, total))
}

/// Build the aria2c command line for a torrent/magnet download.
/// Pure helper — unit-testable. The download goes into `stage_dir`; the
/// caller moves finished files to the real target dir (same staging pattern
/// as the yt-dlp path, so pause/resume and MAX_PATH staging stay uniform).
/// 06/12/2026 — 1.0.8.7:
/// - `--seed-time=0`: stop seeding as soon as the download completes
///   (Pizza Converter is a downloader, not a seeder).
/// - `--summary-interval=1`: status lines every second so the UI progress
///   (same `[#...]` parser as the yt-dlp path) stays live.
/// - `--file-allocation=none`: no slow pre-allocation on Windows.
/// - `--bt-max-peers=55`: aria2c default, stated explicitly.
/// - `--allow-overwrite=true`: a re-run over finished files resumes from
///   the `.aria2` control files instead of failing "file already exists".
/// - `--disable-ipv6`: PROVEN NECESSARY 06/12/2026 on this PC — it has no
///   IPv6 default route, and aria2c tries IPv6 first for a dual-stack host
///   (releases.ubuntu.com) and aborts with "A socket operation was
///   attempted to an unreachable network" instead of falling back to
///   IPv4. With this flag the same Ubuntu torrent resolves metadata and
///   downloads. Public torrent swarms are overwhelmingly IPv4, so the
///   loss on IPv6-capable machines is negligible.
/// Default public trackers appended to a bare magnet link (one with no
/// `tr=` param). 06/12/2026 — 1.0.8.11: a bare magnet has NO way to find
/// peers except DHT, and DHT on this PC never bootstraps on its own (120s
/// of "0 dht messages" in the E2E log) — the Ubuntu E2E magnet sat at
/// [MEMORY][METADATA] for 120s with 0 bytes even though the tracker
/// answered and a peer connected (that single peer does not support
/// ut_metadata, reserved=0000000000000000, so metadata could only come
/// from DHT or another peer). Appending trackers gives the magnet a
/// second metadata path; magnets that already carry `tr=` are untouched.
pub const DEFAULT_MAGNET_TRACKERS: &[&str] = &[
    "udp://tracker.opentrackr.org:1337/announce",
    "https://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
];

/// Append `DEFAULT_MAGNET_TRACKERS` to a magnet link that carries no
/// tracker of its own. Non-magnet inputs and magnets that already have
/// at least one `tr=` param pass through unchanged. Pure helper —
/// unit-testable.
pub fn magnet_with_default_trackers(source: &str) -> String {
    let trimmed = source.trim();
    if !trimmed.to_ascii_lowercase().starts_with("magnet:?") {
        return trimmed.to_string();
    }
    if let Some((_, q)) = trimmed.split_once('?') {
        for pair in q.split('&') {
            if let Some((k, _)) = pair.split_once('=') {
                if k.eq_ignore_ascii_case("tr") {
                    return trimmed.to_string();
                }
            }
        }
    }
    let mut out = trimmed.to_string();
    for tr in DEFAULT_MAGNET_TRACKERS {
        out.push_str("&tr=");
        out.push_str(tr);
    }
    out
}

pub fn build_aria2c_torrent_args(source: &str, stage_dir: &Path) -> Vec<String> {
    // Bare magnets get default trackers (see magnet_with_default_trackers);
    // .torrent URLs/files pass through unchanged.
    let effective_source = magnet_with_default_trackers(source);
    vec![
        format!("--dir={}", stage_dir.to_string_lossy()),
        "--summary-interval=1".to_string(),
        "--seed-time=0".to_string(),
        "--file-allocation=none".to_string(),
        "--bt-max-peers=55".to_string(),
        "--allow-overwrite=true".to_string(),
        // 06/12/2026 — 1.0.8.7: see the doc comment above (no IPv6 route
        // on this PC; aria2c aborts instead of falling back to IPv4).
        "--disable-ipv6".to_string(),
        // 06/12/2026 — 1.0.8.11: without an explicit entry point aria2c
        // never bootstraps DHT on this PC (E2E log: 0 DHT messages in
        // 120s), so magnet metadata resolution has no peer source at all.
        // With it, the bootstrap ping/pong completes in <1s (UDP works;
        // RTT 15ms to router.bittorrent.com:6881).
        "--dht-entry-point=router.bittorrent.com:6881".to_string(),
        effective_source,
    ]
}

/// Last non-empty lines of aria2c stderr, joined and truncated — the detail
/// appended to user-facing torrent errors so the log stays debuggable.
fn aria2c_stderr_tail(stderr_text: &str, max_lines: usize, max_chars: usize) -> String {
    let lines: Vec<&str> = stderr_text
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty())
        .collect();
    let tail: Vec<&str> = lines.iter().rev().take(max_lines).rev().cloned().collect();
    let joined = tail.join(" | ");
    if joined.len() > max_chars {
        format!("{}...", &joined[..max_chars])
    } else {
        joined
    }
}

/// Classify a direct-aria2c (torrent/magnet) failure into (category, message).
/// 06/12/2026 — 1.0.8.7. Messages name the cause plainly; the raw aria2c
/// stderr tail is appended (truncated) so the log stays debuggable.
pub fn classify_aria2c_error(stderr_text: &str, return_code: i32) -> (String, String) {
    let lower = stderr_text.to_lowercase();
    let tail = aria2c_stderr_tail(stderr_text, 3, 500);
    if lower.contains("no such file or directory") {
        (
            "TorrentNotFound".to_string(),
            "The .torrent file was not found. Check the file path or the link and try again.".to_string(),
        )
    } else if lower.contains("unrecognized uri")
        || lower.contains("unsupported uri")
        || lower.contains("unknown uri")
        || lower.contains("invalid uri")
    {
        (
            "InvalidTorrent".to_string(),
            "aria2c did not recognize this magnet link or .torrent file. Check the link and try again.".to_string(),
        )
    } else if lower.contains("timed out")
        || lower.contains("timeout")
        || lower.contains("connection timed out")
    {
        (
            "NetworkTimeout".to_string(),
            format!("aria2c timed out waiting for peers/trackers. The torrent may have no seeders right now — try again later. {tail}"),
        )
    } else if lower.contains("name resolution")
        || lower.contains("getaddrinfo failed")
        || lower.contains("temporary failure in name resolution")
    {
        (
            "NetworkError".to_string(),
            "Network connection failed or DNS lookup was unsuccessful. Check your internet connection.".to_string(),
        )
    } else if lower.contains("permission denied") || lower.contains("cannot open") {
        (
            "WriteError".to_string(),
            format!("aria2c could not write to the download folder (permission denied). Pick another destination folder. {tail}"),
        )
    } else {
        let detail = if tail.is_empty() {
            format!("aria2c exited with code {return_code} (no error detail).")
        } else {
            format!("aria2c exited with code {return_code}: {tail}")
        };
        ("DownloadFailed".to_string(), detail)
    }
}

/// Recursively collect finished download files under `dir`, skipping
/// aria2c/yt-dlp control + partial files (`.aria2`, `.part`, `.ytdl`, `.temp`).
/// 06/12/2026 — 1.0.8.7: torrents keep their internal folder layout, so
/// the walk is recursive (the yt-dlp path only looks one level deep).
pub fn collect_finished_files(dir: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    collect_finished_files_into(dir, &mut out);
    out
}

fn collect_finished_files_into(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            collect_finished_files_into(&path, out);
        } else if path.is_file() {
            let n = path
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or("")
                .to_ascii_lowercase();
            if n.ends_with(".aria2") || n.ends_with(".part") || n.ends_with(".ytdl") || n.ends_with(".temp") {
                continue;
            }
            out.push(path);
        }
    }
}

/// Append one line to the same convert.log the convert flow writes
/// (`%APPDATA%\NeelFlow.PizzaConverter\convert.log`, `[unix_ts] ...`).
/// Local mirror of `convert_cmd::append_convert_log` (private there) so the
/// downloader can log the exact aria2c command and the finished file list.
fn append_dl_log(app: &AppHandle, line: &str) {
    let Some(dir) = app.path().app_data_dir().ok() else {
        return;
    };
    let _ = std::fs::create_dir_all(&dir);
    let path = dir.join("convert.log");
    let ts = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(f, "[{ts}] {line}");
    }
}

/// Extract the first `http://` or `https://` URL from arbitrary text (e.g. mobile share captions).
pub fn extract_first_http_url(text: &str) -> Option<String> {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return None;
    }
    let start = trimmed
        .find("https://")
        .or_else(|| trimmed.find("http://"))?;
    let rest = &trimmed[start..];
    let token: String = rest
        .chars()
        .take_while(|c| !c.is_whitespace() && !matches!(c, '"' | '\'' | '<' | '>'))
        .collect();
    let cleaned = token
        .trim_end_matches(|c: char| matches!(c, ')' | ']' | '}' | ',' | ';' | '.'))
        .to_string();
    if cleaned.starts_with("http://") || cleaned.starts_with("https://") {
        Some(cleaned)
    } else {
        None
    }
}

fn percent_decode_str(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out: Vec<u8> = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            let hi = (bytes[i + 1] as char).to_digit(16);
            let lo = (bytes[i + 2] as char).to_digit(16);
            if let (Some(h), Some(l)) = (hi, lo) {
                out.push(((h << 4) | l) as u8);
                i += 3;
                continue;
            }
        } else if bytes[i] == b'+' {
            out.push(b' ');
            i += 1;
            continue;
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

/// Unwrap redirector wrappers such as `l.facebook.com/l.php?u=...`, Facebook `/login/?next=...`,
/// or `youtube.com/redirect?q=...` without requiring a network round-trip.
pub fn unwrap_redirector_query(url: &str) -> String {
    let mut cur = url.trim().to_string();
    for _ in 0..3 {
        let lower = cur.to_lowercase();
        let is_fb_link_shim = lower.contains("facebook.com/l.php?")
            || lower.contains("facebook.com/flx/warn/")
            || lower.contains("facebook.com/login/?next=")
            || lower.contains("facebook.com/login.php?next=");
        let is_yt_redir = lower.contains("youtube.com/redirect?");

        if !is_fb_link_shim && !is_yt_redir {
            break;
        }

        let mut unwrapped: Option<String> = None;
        if let Some(q_idx) = cur.find('?') {
            let query = &cur[q_idx + 1..];
            let query_no_frag = query.split('#').next().unwrap_or(query);
            for pair in query_no_frag.split('&') {
                if let Some((k, v)) = pair.split_once('=') {
                    let k_low = k.to_ascii_lowercase();
                    if matches!(k_low.as_str(), "u" | "next" | "q" | "url") {
                        let decoded = percent_decode_str(v);
                        if decoded.starts_with("http://") || decoded.starts_with("https://") {
                            unwrapped = Some(decoded);
                            break;
                        }
                    }
                }
            }
        }
        if let Some(next_url) = unwrapped {
            if next_url != cur {
                cur = next_url;
                continue;
            }
        }
        break;
    }
    cur
}

/// Detect whether a URL is a share/short/redirect link that should be resolved via HTTP redirect.
pub fn needs_redirect_resolution(url: &str) -> bool {
    let lower = url.trim().to_lowercase();
    lower.contains("facebook.com/share/")
        || lower.contains("fb.watch/")
        || lower.contains("fb.gg/")
        || lower.contains("vt.tiktok.com/")
        || lower.contains("vm.tiktok.com/")
        || lower.contains("tiktok.com/t/")
        || lower.contains("m.tiktok.com/v/")
        || lower.contains("instagram.com/share/")
        || lower.contains("instagr.am/")
        || is_shortener_url(&lower)
}

fn run_curl_effective_url(url: &str, head_only: bool, facebook_crawler_ua: bool) -> Option<String> {
    let curl_bin = if cfg!(windows) { "curl.exe" } else { "curl" };
    let null_sink = if cfg!(windows) { "NUL" } else { "/dev/null" };
    let mut cmd = create_command(curl_bin);
    cmd.args([
        "-s",
        "-L",
        "--max-redirs",
        "8",
        "--connect-timeout",
        "5",
        "--max-time",
        "8",
    ]);
    if head_only {
        cmd.arg("-I");
    } else {
        cmd.args(["--range", "0-1023"]);
    }
    if facebook_crawler_ua {
        cmd.args(["-A", "facebookexternalhit/1.1"]);
    } else {
        cmd.args([
            "-H",
            "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "-H",
            "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "-H",
            "Accept-Language: en-US,en;q=0.9",
            "-H",
            "Sec-Fetch-Mode: navigate",
        ]);
    }
    cmd.args(["-o", null_sink, "-w", "%{url_effective}", "--", url]);
    cmd.stdout(std::process::Stdio::piped());
    cmd.stderr(std::process::Stdio::null());

    let out = cmd.output().ok()?;
    let eff = String::from_utf8_lossy(&out.stdout).trim().to_string();
    if eff.starts_with("http://") || eff.starts_with("https://") {
        Some(eff)
    } else {
        None
    }
}

/// Follow HTTP 301/302/307/308 redirects (and t.co meta-refresh) for share/short URLs.
pub fn follow_http_redirect(url: &str) -> Option<String> {
    let lower = url.to_lowercase();
    let is_fb = lower.contains("facebook.com") || lower.contains("fb.watch") || lower.contains("fb.gg");

    if is_fb {
        // `facebookexternalhit/1.1` gets an immediate 302 Location to `/reel/<id>` or `/watch/?v=<id>`
        // without triggering login-wall checkpoints or downloading heavy 500KB HTML bundles.
        if let Some(eff) = run_curl_effective_url(url, true, true) {
            let unwrapped = unwrap_redirector_query(&eff);
            if !unwrapped.eq_ignore_ascii_case(url) && !unwrapped.to_lowercase().contains("/share/") {
                return Some(unwrapped);
            }
        }
        if let Some(eff) = run_curl_effective_url(url, false, false) {
            let unwrapped = unwrap_redirector_query(&eff);
            if !unwrapped.eq_ignore_ascii_case(url) {
                return Some(unwrapped);
            }
        }
        return None;
    }

    // Standard platforms & shorteners: try HEAD first, then 1KB ranged GET if server ignores HEAD
    if let Some(eff) = run_curl_effective_url(url, true, false) {
        let unwrapped = unwrap_redirector_query(&eff);
        if !unwrapped.eq_ignore_ascii_case(url) {
            return Some(unwrapped);
        }
    }
    if let Some(eff) = run_curl_effective_url(url, false, false) {
        let unwrapped = unwrap_redirector_query(&eff);
        if !unwrapped.eq_ignore_ascii_case(url) {
            return Some(unwrapped);
        }
    }

    // Special fallback for `t.co` which sometimes returns HTTP 200 HTML `<title>https://...</title>`
    if lower.contains("://t.co/") {
        let curl_bin = if cfg!(windows) { "curl.exe" } else { "curl" };
        let mut cmd = create_command(curl_bin);
        cmd.args(["-s", "-L", "--max-time", "6", "--", url]);
        cmd.stdout(std::process::Stdio::piped());
        cmd.stderr(std::process::Stdio::null());
        if let Ok(out) = cmd.output() {
            let html = String::from_utf8_lossy(&out.stdout);
            if let Some(t_start) = html.find("<title>") {
                let after = &html[t_start + 7..];
                if let Some(t_end) = after.find("</title>") {
                    let cand = after[..t_end].trim();
                    if cand.starts_with("http://") || cand.starts_with("https://") {
                        return Some(cand.to_string());
                    }
                }
            }
        }
    }

    None
}

/// Strip noisy tracking query parameters and normalize host/trailing slashes into a clean canonical URL.
/// Example:
/// `https://www.facebook.com/reel/1373704878013317/?rdid=abc&share_url=...`
/// -> `https://www.facebook.com/reel/1373704878013317`
pub fn canonicalize_video_url(raw: &str) -> String {
    let unwrapped = unwrap_redirector_query(raw.trim());
    let without_frag = unwrapped.split('#').next().unwrap_or(&unwrapped).trim();

    let (scheme, after_scheme) = if let Some(rest) = without_frag.strip_prefix("https://") {
        ("https://", rest)
    } else if let Some(rest) = without_frag.strip_prefix("http://") {
        ("http://", rest)
    } else {
        return without_frag.to_string();
    };

    let (base_part, query_opt) = match after_scheme.split_once('?') {
        Some((b, q)) => (b, Some(q)),
        None => (after_scheme, None),
    };

    let (host_raw, path_raw) = match base_part.split_once('/') {
        Some((h, p)) => (h, format!("/{p}")),
        None => (base_part, String::new()),
    };

    let host_lower = host_raw.to_ascii_lowercase();
    let normalized_host = match host_lower.as_str() {
        "m.facebook.com" | "web.facebook.com" | "mbasic.facebook.com" | "touch.facebook.com" => {
            "www.facebook.com".to_string()
        }
        "m.youtube.com" => "www.youtube.com".to_string(),
        _ => host_raw.to_string(),
    };

    // Filter out social tracking parameters while preserving media identity parameters
    let is_tracking_param = |key: &str| -> bool {
        let k = key.to_ascii_lowercase();
        k.starts_with("utm_")
            || matches!(
                k.as_str(),
                "rdid"
                    | "share_url"
                    | "mibextid"
                    | "fbclid"
                    | "_rdr"
                    | "idorvanity"
                    | "ref"
                    | "refsrc"
                    | "__cft__[0]"
                    | "__tn__"
                    | "igsh"
                    | "igshid"
                    | "_t"
                    | "_r"
                    | "checksum"
                    | "is_from_webapp"
                    | "sender_device"
                    | "share_app_id"
                    | "share_item_id"
                    | "share_link_id"
                    | "ug_btm"
                    | "sec_user_id"
                    | "si"
                    | "feature"
                    | "pp"
                    | "s"
            )
    };

    let mut kept_params: Vec<&str> = Vec::new();
    if let Some(q) = query_opt {
        for pair in q.split('&') {
            if pair.is_empty() {
                continue;
            }
            let key = pair.split('=').next().unwrap_or("");
            if !key.is_empty() && !is_tracking_param(key) {
                kept_params.push(pair);
            }
        }
    }

    let mut clean_path = path_raw;
    let path_lower = clean_path.to_ascii_lowercase();
    // Clean trailing slash on direct video/reel/post endpoints (e.g. `/reel/1373704878013317/` -> `/reel/1373704878013317`)
    if kept_params.is_empty()
        && clean_path.len() > 1
        && clean_path.ends_with('/')
        && (path_lower.starts_with("/reel/")
            || path_lower.starts_with("/reels/")
            || path_lower.starts_with("/shorts/")
            || path_lower.contains("/videos/")
            || path_lower.contains("/video/")
            || path_lower.contains("/status/"))
    {
        clean_path = clean_path.trim_end_matches('/').to_string();
    }

    let rebuilt = if kept_params.is_empty() {
        format!("{scheme}{normalized_host}{clean_path}")
    } else {
        format!("{scheme}{normalized_host}{clean_path}?{}", kept_params.join("&"))
    };

    normalize_channel_url(&rebuilt)
}

/// End-to-end URL collector: extracts URL from raw input, unwraps shims, follows HTTP redirects
/// on share/short links (e.g. `facebook.com/share/v/...` -> `facebook.com/reel/...`), and cleans tracking params.
pub fn resolve_and_clean_video_url(raw_input: &str) -> String {
    let extracted = extract_first_http_url(raw_input).unwrap_or_else(|| raw_input.trim().to_string());
    if extracted.is_empty() {
        return String::new();
    }
    let unwrapped = unwrap_redirector_query(&extracted);
    let resolved = if needs_redirect_resolution(&unwrapped) {
        follow_http_redirect(&unwrapped).unwrap_or(unwrapped)
    } else {
        unwrapped
    };
    canonicalize_video_url(&resolved)
}

#[tauri::command]
pub async fn video_dl_resolve_url(url: String) -> Result<ResolvedVideoUrl, String> {
    let orig = url.trim().to_string();
    if orig.is_empty() {
        return Ok(ResolvedVideoUrl {
            original_url: orig,
            resolved_url: String::new(),
            changed: false,
            platform: "other".to_string(),
            is_valid: false,
        });
    }
    let orig_clone = orig.clone();
    let resolved = tauri::async_runtime::spawn_blocking(move || resolve_and_clean_video_url(&orig_clone))
        .await
        .map_err(|e| format!("URL resolver task failed: {e}"))?;
    let changed = !resolved.is_empty() && resolved != orig;
    let platform = classify_platform(&resolved);
    let is_valid = is_valid_video_url(&resolved);
    Ok(ResolvedVideoUrl {
        original_url: orig,
        resolved_url: resolved,
        changed,
        platform,
        is_valid,
    })
}

pub fn is_channel_or_playlist_url(url: &str) -> bool {
    let lower = url.to_lowercase();
    lower.contains("list=")
        || lower.contains("/@")
        || lower.contains("/channel/")
        || lower.contains("/c/")
        || lower.contains("/user/")
        // 30/11/2026 — iQIYI integration: an iq.com album page is a playlist
        // (28 episodes for Key to the Phoenix Heart); a single /play/ episode is not.
        || ((lower.contains("iq.com") || lower.contains("iqiyi.com")) && lower.contains("/album/"))
}

/// iQIYI (iq.com) album / episode support — 30/11/2026, Ken order.
/// Paste an iq.com album link -> list every episode; free episodes download,
/// VIP / preview-only episodes are labelled "VIP — login required" and skipped,
/// never retried and never reported as a download failure.
/// Verified 30/11/2026 on Key to the Phoenix Heart (28 episodes): EP1-EP5 free
/// full episodes (44-46 min, up to 720P), EP6+ VIP ("No video formats found").
/// yt-dlp's iq.com extractor needs PhantomJS to run the signature JavaScript.
/// NOTE: `yt-dlp --flat-playlist -J` entries carry NO VIP flag, so availability
/// is probed per episode (see `probe_iqiyi_episode_free`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct IqiyiEpisode {
    pub index: usize,
    pub id: String,
    pub title: String,
    pub url: String,
    pub vip: bool,
}

pub fn is_iqiyi_url(url: &str) -> bool {
    let lower = url.to_lowercase();
    lower.contains("iq.com") || lower.contains("iqiyi.com")
}

pub fn is_iqiyi_album_url(url: &str) -> bool {
    is_iqiyi_url(url) && url.to_lowercase().contains("/album/")
}

/// Parse `yt-dlp --flat-playlist -J` JSON into episode entries.
/// Accepts both the playlist shape (`{ entries: [...] }`) and the single-video
/// shape (`{ id, title, webpage_url }`) yt-dlp returns for one /play/ link.
pub fn parse_iqiyi_flat_playlist_json(text: &str) -> Result<Vec<IqiyiEpisode>, String> {
    let v: serde_json::Value =
        serde_json::from_str(text).map_err(|e| format!("Invalid playlist JSON: {e}"))?;
    let mut eps: Vec<IqiyiEpisode> = Vec::new();
    if let Some(entries) = v.get("entries").and_then(|e| e.as_array()) {
        for (i, e) in entries.iter().enumerate() {
            let id = e.get("id").and_then(|x| x.as_str()).unwrap_or("").to_string();
            if id.is_empty() {
                continue;
            }
            let title = e.get("title").and_then(|x| x.as_str()).unwrap_or("").to_string();
            let url = e
                .get("url")
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string();
            let url = if url.is_empty() {
                format!("https://www.iq.com/play/{id}")
            } else {
                url
            };
            eps.push(IqiyiEpisode { index: i + 1, id, title, url, vip: false });
        }
    } else if let Some(id) = v.get("id").and_then(|x| x.as_str()) {
        let title = v.get("title").and_then(|x| x.as_str()).unwrap_or("").to_string();
        let url = v
            .get("webpage_url")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .to_string();
        let url = if url.is_empty() {
            format!("https://www.iq.com/play/{id}")
        } else {
            url
        };
        eps.push(IqiyiEpisode { index: 1, id: id.to_string(), title, url, vip: false });
    }
    if eps.is_empty() {
        return Err("Playlist JSON contained no episodes".to_string());
    }
    Ok(eps)
}

/// True when yt-dlp reports no downloadable stream for an iQIYI episode
/// (VIP-only / preview-only without a VIP login).
pub fn is_iqiyi_vip_error(stderr_text: &str) -> bool {
    let lower = stderr_text.to_lowercase();
    lower.contains("no video formats found") && lower.contains("[iq.com]")
}

/// Extract the episode ids yt-dlp failed on with "No video formats found".
/// e.g. "ERROR: [iq.com] 25z5h9gluqc: No video formats found!" -> ["25z5h9gluqc"].
pub fn iqiyi_vip_skipped_ids(stderr_text: &str) -> Vec<String> {
    let mut ids: Vec<String> = Vec::new();
    for line in stderr_text.lines() {
        if !is_iqiyi_vip_error(line) {
            continue;
        }
        if let Some(rest) = line.split("[iq.com]").nth(1) {
            let id = rest
                .trim()
                .trim_start_matches(':')
                .trim()
                .split([':', ' '])
                .next()
                .unwrap_or("")
                .trim()
                .to_string();
            if !id.is_empty() && !ids.iter().any(|x| x == &id) {
                ids.push(id);
            }
        }
    }
    ids
}

/// Probe one iQIYI episode for a downloadable free stream.
/// Returns true when yt-dlp lists formats (free episode).
fn probe_iqiyi_episode_free(ytdlp_bin: &Path, episode_url: &str) -> bool {
    let mut cmd = create_ytdlp_command(ytdlp_bin);
    cmd.args([
        "--no-warnings",
        "--simulate",
        "--no-download",
        "--socket-timeout",
        "15",
        "-F",
        episode_url,
    ]);
    cmd.stdout(std::process::Stdio::null());
    cmd.stderr(std::process::Stdio::piped());
    match cmd.output() {
        Ok(out) => {
            let err = String::from_utf8_lossy(&out.stderr);
            out.status.success() && !is_iqiyi_vip_error(&err)
        }
        Err(_) => false,
    }
}

/// List every episode of an iQIYI album (or a single episode) with its VIP flag.
/// Free episodes have a downloadable stream; VIP episodes have none without a
/// VIP login and are returned with `vip: true` so the UI can label + skip them.
#[tauri::command]
pub async fn video_dl_list_iqiyi_episodes(url: String) -> Result<Vec<IqiyiEpisode>, String> {
    let url = url.trim().to_string();
    if !is_iqiyi_url(&url) {
        return Err("URL is not an iQIYI (iq.com) link".to_string());
    }
    let ytdlp_bin = find_ytdlp().ok_or_else(|| {
        "yt-dlp executable was not found. Please install it using winget (Windows) or brew (macOS).".to_string()
    })?;
    // 30/11/2026 — 1.0.8.2: never blame the user's version — 1.0.8.1 shipped
    // PhantomJS yet still hit this at runtime. Name the checked locations.
    log_phantomjs_diagnostic("list-iqiyi");
    if find_phantomjs().is_none() {
        return Err(format!(
            "PhantomJS is required to list iQIYI episodes (yt-dlp needs it to read iq.com). Not found in: {}. Reinstall Pizza Converter 1.0.8.2 or later, or place phantomjs.exe next to pizza-converter.exe.",
            phantomjs_search_summary()
        ));
    }
    let ytdlp_for_list = ytdlp_bin.clone();
    let url_for_list = url.clone();
    let list_out = tauri::async_runtime::spawn_blocking(move || {
        let mut cmd = create_ytdlp_command(&ytdlp_for_list);
        cmd.args([
            "--no-warnings",
            "--flat-playlist",
            "-J",
            "--socket-timeout",
            "15",
            &url_for_list,
        ]);
        cmd.stdout(std::process::Stdio::piped());
        cmd.stderr(std::process::Stdio::piped());
        cmd.output().map_err(|e| format!("Failed to run yt-dlp: {e}"))
    })
    .await
    .map_err(|e| e.to_string())??;
    if !list_out.status.success() {
        let err = String::from_utf8_lossy(&list_out.stderr);
        return Err(format!("Could not list iQIYI episodes: {}", err.trim()));
    }
    let text = String::from_utf8_lossy(&list_out.stdout);
    let mut episodes = parse_iqiyi_flat_playlist_json(&text)?;
    // Probe availability concurrently (6 at a time): each probe runs the
    // PhantomJS signature (~5-20s), so a 28-episode album takes ~1 min.
    let ytdlp_for_probe = ytdlp_bin.clone();
    std::thread::scope(|scope| {
        for chunk in episodes.chunks_mut(6) {
            let mut handles = Vec::new();
            for ep in chunk.iter() {
                let bin = ytdlp_for_probe.clone();
                let ep_url = ep.url.clone();
                handles.push(scope.spawn(move || probe_iqiyi_episode_free(&bin, &ep_url)));
            }
            for (ep, h) in chunk.iter_mut().zip(handles) {
                let free = h.join().unwrap_or(false);
                ep.vip = !free;
            }
        }
    });
    Ok(episodes)
}

/// Keep only downloadable iQIYI single-episode URLs from a picker selection:
/// iq.com /play/ links only (album links, other platforms and blanks are
/// dropped), capped at 64. Pure helper — unit-testable. 30/11/2026 — 1.0.8.2.
pub fn filter_iqiyi_episode_urls(urls: Vec<String>) -> Vec<String> {
    urls.into_iter()
        .map(|u| u.trim().to_string())
        .filter(|u| is_iqiyi_url(u) && u.to_lowercase().contains("/play/"))
        .take(64)
        .collect()
}

/// Start one download task per iQIYI episode URL (batch download from the
/// episode picker in Quick Download / Settings). VIP URLs are NOT rejected
/// here: a VIP episode simply ends as IqiyiVip-skipped (never a failure) —
/// the UI disables VIP checkboxes, this is the backstop.
/// Returns the task ids in the same order as the input URLs.
/// 30/11/2026 — 1.0.8.2 (Ken order: episode picker in the main flows).
#[tauri::command]
pub async fn video_dl_start_iqiyi_episodes(
    app: AppHandle,
    episode_urls: Vec<String>,
    quality: Option<String>,
    target_dir: Option<String>,
    embed_subtitles: Option<bool>,
) -> Result<Vec<String>, String> {
    let urls = filter_iqiyi_episode_urls(episode_urls);
    if urls.is_empty() {
        return Err("No valid iQIYI episode URLs were selected.".to_string());
    }
    let mut task_ids = Vec::new();
    for url in urls {
        let req = VideoDownloadRequest {
            url,
            quality: quality.clone(),
            target_dir: target_dir.clone(),
            channel_limit: None,
            embed_subtitles,
            custom_filename: None,
        };
        let id = spawn_video_download_task(app.clone(), req, None, None).await?;
        task_ids.push(id);
    }
    Ok(task_ids)
}

/// Synchronous iQIYI self-test for the hidden `--pizza-diagnose-iqiyi` CLI
/// flag (see main.rs). Runs the REAL list code path (flat-playlist +
/// per-episode probes, capped at 8 probes) and returns a JSON report.
/// No window is created; the caller writes the JSON to
/// `%TEMP%\pizza-diagnose-iqiyi.json` and exits.
/// 30/11/2026 — 1.0.8.2: 1.0.8.1's E2E used a repo copy instead of the real
/// app path and missed the runtime resolve bug — this flag proves the real
/// binary's code path end to end.
pub fn diagnose_iqiyi_blocking(album_url: &str) -> String {
    log_phantomjs_diagnostic("diagnose-flag");
    let ytdlp = find_ytdlp();
    // 30/11/2026 — 1.0.8.2: report the EXECUTABLE path yt-dlp really uses
    // (runtime copy outside WindowsApps), not just the located one.
    let phantomjs = ensure_phantomjs_executable();
    let mut report = serde_json::json!({
        "ok": false,
        "album_url": album_url,
        "current_exe": std::env::current_exe().map(|p| p.to_string_lossy().to_string()).unwrap_or_else(|e| format!("ERR: {e}")),
        "phantomjs": {
            "found": phantomjs.is_some(),
            "path": phantomjs.as_ref().map(|p| p.to_string_lossy().to_string()),
            "version": phantomjs.as_ref().and_then(|p| get_binary_version(p, "--version")),
        },
        "ytdlp": {
            "found": ytdlp.is_some(),
            "path": ytdlp.as_ref().map(|p| p.to_string_lossy().to_string()),
            "version": ytdlp.as_ref().and_then(|p| get_binary_version(p, "--version")),
        },
        "episodes_total": 0,
        "probed": 0,
        "free": 0,
        "vip": 0,
        "episodes": [],
        "error": null,
    });
    let ytdlp_bin = match ytdlp {
        Some(p) => p,
        None => {
            report["error"] = serde_json::json!("yt-dlp not found");
            return report.to_string();
        }
    };
    if phantomjs.is_none() {
        report["error"] = serde_json::json!("PhantomJS not found");
        return report.to_string();
    }
    let list_out = {
        let mut cmd = create_ytdlp_command(&ytdlp_bin);
        cmd.args([
            "--no-warnings",
            "--flat-playlist",
            "-J",
            "--socket-timeout",
            "15",
            album_url,
        ]);
        cmd.stdout(std::process::Stdio::piped());
        cmd.stderr(std::process::Stdio::piped());
        cmd.output()
    };
    let list_out = match list_out {
        Ok(o) if o.status.success() => o,
        Ok(o) => {
            report["error"] = serde_json::json!(format!(
                "flat-playlist failed: {}",
                String::from_utf8_lossy(&o.stderr).trim()
            ));
            return report.to_string();
        }
        Err(e) => {
            report["error"] = serde_json::json!(format!("failed to run yt-dlp: {e}"));
            return report.to_string();
        }
    };
    let text = String::from_utf8_lossy(&list_out.stdout);
    let mut episodes = match parse_iqiyi_flat_playlist_json(&text) {
        Ok(eps) => eps,
        Err(e) => {
            report["error"] = serde_json::json!(e);
            return report.to_string();
        }
    };
    // Probe in order until at least one FREE and one VIP episode are seen
    // (the Key to the Phoenix Heart boundary is EP5 free / EP6 VIP), max 8.
    let mut seen_free = false;
    let mut seen_vip = false;
    let mut probed = 0usize;
    for ep in episodes.iter_mut() {
        if probed >= 8 || (seen_free && seen_vip) {
            break;
        }
        let free = probe_iqiyi_episode_free(&ytdlp_bin, &ep.url);
        probed += 1;
        ep.vip = !free;
        if free {
            seen_free = true;
        } else {
            seen_vip = true;
        }
    }
    // free/vip count ONLY the probed episodes: unprobed entries keep the
    // default vip=false and must not be counted as free.
    let probed_eps = &episodes[..probed.min(episodes.len())];
    let free = probed_eps.iter().filter(|e| !e.vip).count();
    let vip = probed_eps.iter().filter(|e| e.vip).count();
    report["episodes_total"] = serde_json::json!(episodes.len());
    report["probed"] = serde_json::json!(probed);
    report["free"] = serde_json::json!(free);
    report["vip"] = serde_json::json!(vip);
    report["classified"] = serde_json::json!(probed);
    report["episodes"] = serde_json::json!(episodes);
    report["ok"] = serde_json::json!(probed > 0 && seen_free);
    report.to_string()
}

/// Headless torrent/magnet self-test for the `--pizza-diagnose-torrent` flag
/// (06/12/2026 — 1.0.8.7). Runs the REAL torrent code path — find_aria2c,
/// build_aria2c_torrent_args, parse_aria2c_progress_line — against `source`
/// for at most `max_secs` seconds, then kills aria2c and reports.
/// Returns a JSON Value (main.rs writes it to %TEMP%\pizza-diagnose-torrent.json).
/// The stage dir is KEPT so the (partial) download can be inspected; the
/// caller decides when to delete it. `ok` is true when aria2c resolved the
/// torrent metadata and made measurable progress (percent > 0 or bytes > 0).
pub fn diagnose_torrent_blocking(source: &str, max_secs: u64) -> serde_json::Value {
    let kind = classify_torrent_input(source);
    let mut report = serde_json::json!({
        "ok": false,
        "source": source,
        "kind": match kind {
            Some(TorrentKind::Magnet) => "magnet",
            Some(TorrentKind::TorrentFile) => "torrent",
            None => "not-torrent",
        },
        "display_name": torrent_display_name(source),
        "aria2c": null,
        "args": [],
        "max_percent": 0.0,
        "bytes_downloaded": 0u64,
        "total_bytes": 0u64,
        "files": [],
        "exit_code": null,
        "stage_dir": null,
        "error": null,
    });
    let Some(kind) = kind else {
        report["error"] = serde_json::json!("Input is not a magnet link or .torrent file/URL");
        return report;
    };
    let _ = kind;
    // 06/12/2026 — 1.0.8.12: the diagnose flag runs the same first-use
    // path as the real task — a missing aria2c is downloaded (official
    // GitHub release, then winget), not an instant error. The setup
    // method is reported so E2E can prove the download happened.
    let (aria2c, setup_method, setup_log) = match ensure_aria2c_available(None) {
        Ok(v) => v,
        Err(e) => {
            report["error"] = serde_json::json!(e);
            return report;
        }
    };
    report["aria2c"] = serde_json::json!(aria2c.to_string_lossy().to_string());
    report["aria2c_setup"] = serde_json::json!(setup_method.as_str());
    report["aria2c_setup_log"] = serde_json::json!(setup_log);

    let stage_dir = std::env::temp_dir()
        .join("pz_dl")
        .join(format!("diag-torrent-{}", std::process::id()));
    let _ = std::fs::create_dir_all(&stage_dir);
    report["stage_dir"] = serde_json::json!(stage_dir.to_string_lossy().to_string());

    let mut args = build_aria2c_torrent_args(source, &stage_dir);
    // 06/12/2026 — 1.0.8.8: aria2c --log captures tracker/peer messages.
    // The E2E showed 0 ISO bytes in 120s with no stderr at all — the log
    // is the only way to see WHY no peer sends data (it revealed the
    // tracker refusing the old 24.04.3 torrent). Note the log does NOT
    // contain the [#...] progress lines (grep: 0) — progress is only on
    // the stdout pipe. Diagnose-only; the real task parses the same
    // stdout pipe instead.
    let log_path = std::env::temp_dir().join("pizza-diagnose-torrent.log");
    let _ = std::fs::remove_file(&log_path);
    args.push(format!("--log={}", log_path.to_string_lossy()));
    report["aria2c_log"] = serde_json::json!(log_path.to_string_lossy().to_string());
    report["args"] = serde_json::json!(args);

    let mut cmd = create_command(&aria2c);
    cmd.args(&args);
    cmd.stdout(std::process::Stdio::piped());
    cmd.stderr(std::process::Stdio::piped());
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            report["error"] = serde_json::json!(format!("Failed to spawn aria2c: {e}"));
            return report;
        }
    };

    // 06/12/2026 — 1.0.8.9: progress comes from STDOUT (aria2c 1.37.0
    // mingw writes its live [#...] status there; stderr stayed 0 bytes
    // in both E2E runs). stderr is drained on its own thread only for
    // error diagnostics (bad URI etc. do go to stderr).
    let stdout = child.stdout.take();
    let stderr = child.stderr.take();
    let (tx_out, rx_out) = std::sync::mpsc::channel::<String>();
    let (tx_err, rx_err) = std::sync::mpsc::channel::<String>();
    let stdout_reader = std::thread::spawn(move || {
        if let Some(mut pipe) = stdout {
            let mut pending: Vec<u8> = Vec::with_capacity(4096);
            while let Some(line) = read_aria2c_segment(&mut pipe, &mut pending) {
                if tx_out.send(line).is_err() {
                    break;
                }
            }
        }
    });
    let stderr_reader = std::thread::spawn(move || {
        if let Some(mut pipe) = stderr {
            let mut pending: Vec<u8> = Vec::with_capacity(4096);
            while let Some(line) = read_aria2c_segment(&mut pipe, &mut pending) {
                if tx_err.send(line).is_err() {
                    break;
                }
            }
        }
    });

    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(max_secs.max(1));
    let mut stdout_text = String::new();
    let mut stderr_text = String::new();
    let mut max_percent: f64 = 0.0;
    let mut bytes_downloaded: u64 = 0;
    let mut total_bytes: u64 = 0;
    loop {
        let remaining = deadline.saturating_duration_since(std::time::Instant::now());
        if remaining.is_zero() {
            break;
        }
        match rx_out.recv_timeout(remaining.min(std::time::Duration::from_millis(500))) {
            Ok(line) => {
                let trimmed = line.trim();
                if trimmed.is_empty() {
                    continue;
                }
                stdout_text.push_str(trimmed);
                stdout_text.push('\n');
                if let Some((pct, _, _, dl, tot)) = parse_aria2c_progress_line(trimmed) {
                    if pct > max_percent {
                        max_percent = pct;
                    }
                    bytes_downloaded = dl;
                    total_bytes = tot;
                }
            }
            Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {}
            Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => break,
        }
        // Drain stderr (diagnostics) without blocking the progress loop.
        loop {
            match rx_err.try_recv() {
                Ok(line) => {
                    let trimmed = line.trim();
                    if !trimmed.is_empty() {
                        stderr_text.push_str(trimmed);
                        stderr_text.push('\n');
                    }
                }
                Err(std::sync::mpsc::TryRecvError::Empty) => break,
                Err(std::sync::mpsc::TryRecvError::Disconnected) => break,
            }
        }
    }
    // Deadline reached or aria2c's stdout closed: stop the process.
    let _ = child.kill();
    let status = child.wait();
    let _ = stdout_reader.join();
    let _ = stderr_reader.join();
    // The stderr reader may still hold lines sent just before the kill;
    // drain whatever is left so error classification sees them.
    while let Ok(line) = rx_err.try_recv() {
        let trimmed = line.trim();
        if !trimmed.is_empty() {
            stderr_text.push_str(trimmed);
            stderr_text.push('\n');
        }
    }

    report["max_percent"] = serde_json::json!(max_percent);
    report["bytes_downloaded"] = serde_json::json!(bytes_downloaded);
    report["total_bytes"] = serde_json::json!(total_bytes);
    let exit_code_i32 = match status {
        Ok(s) => s.code().unwrap_or(-1),
        Err(_) => -1,
    };
    report["exit_code"] = serde_json::json!(exit_code_i32);
    // 06/12/2026: keep the raw stderr tail in the report — the first
    // diagnose run came back with an empty stderr ("no error detail")
    // while a foreground run of the same command showed the real
    // "unreachable network" error, so the capture itself needs evidence.
    // Progress lives on stdout (see 1.0.8.9 note above), so report its
    // line count + tail separately.
    let stdout_lines: Vec<&str> = stdout_text.lines().collect();
    report["stdout_lines"] = serde_json::json!(stdout_lines.len());
    report["stdout_tail"] = serde_json::json!(aria2c_stderr_tail(&stdout_text, 3, 1000));
    let stderr_lines: Vec<&str> = stderr_text.lines().collect();
    report["stderr_lines"] = serde_json::json!(stderr_lines.len());
    report["stderr_tail"] = serde_json::json!(aria2c_stderr_tail(&stderr_text, 5, 1000));
    let files = collect_finished_files(&stage_dir);
    report["files"] = serde_json::json!(files
        .iter()
        .map(|p| p.to_string_lossy().to_string())
        .collect::<Vec<_>>());
    // Last lines of the aria2c log (tracker/peer diagnostics).
    if let Ok(log_text) = std::fs::read_to_string(&log_path) {
        let tail: Vec<&str> = log_text.lines().rev().take(15).collect();
        let tail: Vec<&str> = tail.into_iter().rev().collect();
        report["log_tail"] = serde_json::json!(tail.join("\n"));
    }
    // Progress > 0 proves aria2c resolved the metadata and the swarm
    // serves data; files alone (0-byte placeholders) do not count.
    let ok = max_percent > 0.0 || bytes_downloaded > 0;
    report["ok"] = serde_json::json!(ok);
    if !ok {
        // 06/12/2026 — 1.0.8.11: a magnet stuck at [MEMORY][METADATA] has
        // a specific, common cause — no peer would hand over the torrent
        // metadata (DHT found no peers / tracker peers do not support
        // ut_metadata). Say so plainly instead of the generic
        // "aria2c exited with code 1 (no error detail)".
        let stuck_at_metadata =
            matches!(kind, TorrentKind::Magnet) && stdout_text.contains("[MEMORY][METADATA]");
        if stuck_at_metadata {
            report["error"] = serde_json::json!(
                "Could not fetch the torrent metadata from any peer (DHT found no peers and the tracker peers do not support metadata exchange). The magnet link itself is fine — try the .torrent file link instead, or try again later when more peers are online."
            );
        } else {
            let (_, msg) = classify_aria2c_error(&stderr_text, exit_code_i32);
            report["error"] = serde_json::json!(msg);
        }
    }
    report
}

/// Normalize YouTube channel URLs so that the entire `/videos` catalogue is extracted
/// instead of stopping at the Home / Featured shelf (which only has ~14 items).
pub fn normalize_channel_url(url: &str) -> String {
    let trimmed = url.trim();
    let lower = trimmed.to_lowercase();
    if (lower.contains("youtube.com/@") || lower.contains("youtube.com/channel/") || lower.contains("youtube.com/c/"))
        && !lower.contains("/videos")
        && !lower.contains("/shorts")
        && !lower.contains("/streams")
        && !lower.contains("/podcasts")
        && !lower.contains("/playlists")
        && !lower.contains("/featured")
        && !lower.contains("watch?")
        && !lower.contains("list=")
    {
        let base = trimmed.trim_end_matches('/');
        return format!("{base}/videos");
    }
    trimmed.to_string()
}

/// Extract YouTube thumbnail URL if video ID can be parsed from URL.
pub fn extract_thumbnail_url(url: &str) -> Option<String> {
    let platform = classify_platform(url);
    if platform == "youtube" {
        if let Some(idx) = url.find("v=") {
            let after = &url[idx + 2..];
            let id: String = after.chars().take_while(|c| c.is_alphanumeric() || *c == '_' || *c == '-').collect();
            if !id.is_empty() {
                return Some(format!("https://img.youtube.com/vi/{id}/hqdefault.jpg"));
            }
        } else if url.contains("youtu.be/") {
            if let Some(pos) = url.find("youtu.be/") {
                let after = &url[pos + 9..];
                let id: String = after.chars().take_while(|c| c.is_alphanumeric() || *c == '_' || *c == '-').collect();
                if !id.is_empty() {
                    return Some(format!("https://img.youtube.com/vi/{id}/hqdefault.jpg"));
                }
            }
        } else if url.contains("/shorts/") {
            if let Some(pos) = url.find("/shorts/") {
                let after = &url[pos + 8..];
                let id: String = after.chars().take_while(|c| c.is_alphanumeric() || *c == '_' || *c == '-').collect();
                if !id.is_empty() {
                    return Some(format!("https://img.youtube.com/vi/{id}/hqdefault.jpg"));
                }
            }
        }
    }
    None
}

/// Converts an SRT or VTT subtitle file into a clean, human-readable plain text transcript.
/// Strips timecodes, counters, markup tags, and deduplicates rolling caption artifacts.
pub fn convert_subtitles_to_clean_txt(sub_path: &Path) -> Result<PathBuf, String> {
    let content = std::fs::read_to_string(sub_path).map_err(|e| e.to_string())?;
    let mut lines = Vec::new();
    let mut last_line = String::new();

    for raw_line in content.lines() {
        let trimmed = raw_line.trim();
        if trimmed.is_empty() {
            continue;
        }
        // Skip WEBVTT headers
        if trimmed.starts_with("WEBVTT") || trimmed.starts_with("Kind:") || trimmed.starts_with("Language:") || trimmed.starts_with("NOTE") {
            continue;
        }
        // Skip purely numeric subtitle counters
        if trimmed.chars().all(|c| c.is_ascii_digit()) {
            continue;
        }
        // Skip timing lines (00:00:01,000 --> 00:00:04,000 or with dots)
        if trimmed.contains("-->") {
            continue;
        }
        // Strip XML/HTML tags: <font color="...">, <c>, </c>, <00:00:01.000>
        let mut clean = String::new();
        let mut in_tag = false;
        for ch in trimmed.chars() {
            if ch == '<' {
                in_tag = true;
            } else if ch == '>' {
                in_tag = false;
            } else if !in_tag {
                clean.push(ch);
            }
        }
        let clean = clean.trim();
        if clean.is_empty() {
            continue;
        }
        // Deduplicate consecutive identical lines (common in rolling auto-captions)
        if clean.eq_ignore_ascii_case(&last_line) {
            continue;
        }
        last_line = clean.to_string();
        lines.push(clean.to_string());
    }

    if lines.is_empty() {
        return Err("No text lines found in subtitle file".to_string());
    }

    // Join into natural readable paragraphs (break on sentence terminators or every 3-4 sentences)
    let mut paragraphs = Vec::new();
    let mut current_para = Vec::new();
    for l in lines {
        let ends_sentence = l.ends_with('.') || l.ends_with('?') || l.ends_with('!') || l.ends_with('…') || l.ends_with(".\"") || l.ends_with("!\"");
        current_para.push(l);
        if (ends_sentence && current_para.len() >= 2) || current_para.len() >= 5 {
            paragraphs.push(current_para.join(" "));
            current_para.clear();
        }
    }
    if !current_para.is_empty() {
        paragraphs.push(current_para.join(" "));
    }

    let txt_path = sub_path.with_extension("txt");
    let full_text = paragraphs.join("\n\n");
    std::fs::write(&txt_path, full_text).map_err(|e| e.to_string())?;
    Ok(txt_path)
}

// ---------------------------------------------------------------------------
// CLI Argument Construction
// ---------------------------------------------------------------------------

pub fn sanitize_custom_filename_stem(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }
    // Strip common media extensions if user typed `my_video.mp4`
    let stem = trimmed
        .strip_suffix(".mp4")
        .or_else(|| trimmed.strip_suffix(".MP4"))
        .or_else(|| trimmed.strip_suffix(".mp3"))
        .or_else(|| trimmed.strip_suffix(".MP3"))
        .or_else(|| trimmed.strip_suffix(".srt"))
        .or_else(|| trimmed.strip_suffix(".txt"))
        .unwrap_or(trimmed);
    let safe: String = stem
        .chars()
        .map(|c| {
            if matches!(c, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*') || c.is_control() {
                '_'
            } else {
                c
            }
        })
        .take(100)
        .collect::<String>()
        .trim()
        .trim_end_matches('.')
        .to_string();
    if safe.is_empty() {
        None
    } else {
        Some(safe)
    }
}

pub fn build_ytdlp_args_with_filename(
    url: &str,
    quality: &str,
    target_dir: &str,
    channel_limit: Option<u32>,
    embed_subtitles: bool,
    ffmpeg_location: Option<&Path>,
    custom_filename: Option<&str>,
) -> Vec<String> {
    build_ytdlp_args_full(
        url,
        quality,
        target_dir,
        channel_limit,
        embed_subtitles,
        ffmpeg_location,
        custom_filename,
        None,
        &[],
    )
}

pub fn build_ytdlp_args_full(
    url: &str,
    quality: &str,
    target_dir: &str,
    channel_limit: Option<u32>,
    embed_subtitles: bool,
    ffmpeg_location: Option<&Path>,
    custom_filename: Option<&str>,
    aria2c_location: Option<&Path>,
    cookies_args: &[String],
) -> Vec<String> {
    let mut args: Vec<String> = vec![
        "--no-warnings".to_string(),
        "--newline".to_string(),
        "--no-colors".to_string(),
        "--ignore-errors".to_string(),
        "--no-abort-on-error".to_string(),
        // Cap total generated filename length so long Facebook/TikTok/Instagram captions
        // (often 500-2,000 UTF-8 bytes) NEVER exceed Windows 260-char MAX_PATH or NTFS 255-char limits.
        "--trim-filenames".to_string(),
        "140".to_string(),
    ];

    #[cfg(windows)]
    {
        args.push("--windows-filenames".to_string());
    }

    if let Some(ff) = ffmpeg_location {
        args.push("--ffmpeg-location".to_string());
        args.push(ff.to_string_lossy().to_string());
    }

    // Platform-specific extractor optimizations
    if url.contains("tiktok.com") {
        args.push("--impersonate".to_string());
        args.push("chrome".to_string());
        if url.contains("/video/") {
            args.push("--extractor-args".to_string());
            args.push("tiktok:api_hostname=api22-normal-c-useast2a.tiktokv.com".to_string());
        }
    }

    let is_sub_only = matches!(quality, "srt" | "subtitles" | "txt" | "transcript");
    if !is_sub_only {
        // Prevent silent socket stalls & per-stream CDN throttling:
        // - `--socket-timeout 15` & `--throttled-rate 100K` auto-abort stalled/throttled sockets.
        // - `--force-ipv4` avoids IPv6 blackholes on googlevideo.com / aria2c.
        // - `-N 12` parallelizes HLS/m3u8 fragments.
        args.extend([
            "--force-ipv4".to_string(),
            "--socket-timeout".to_string(),
            "15".to_string(),
            "--throttled-rate".to_string(),
            "100K".to_string(),
            "--concurrent-fragments".to_string(),
            "12".to_string(),
            "--buffer-size".to_string(),
            "64K".to_string(),
            "--retries".to_string(),
            "10".to_string(),
            "--fragment-retries".to_string(),
            "10".to_string(),
        ]);

        if aria2c_location.is_some() {
            // Route direct HTTPS/HTTP DASH streams through aria2c (16 parallel connections)
            // while keeping m3u8/HLS on yt-dlp native `-N 12`.
            args.extend([
                "--downloader".to_string(),
                "https:aria2c".to_string(),
                "--downloader".to_string(),
                "http:aria2c".to_string(),
                "--downloader-args".to_string(),
                "aria2c:-x 16 -s 16 -k 1M --disable-ipv6=true --max-tries=10 --retry-wait=3 --connect-timeout=15 --timeout=20 --summary-interval=1".to_string(),
            ]);
        } else {
            args.extend([
                "--http-chunk-size".to_string(),
                "10M".to_string(),
            ]);
        }
    }

    // Quality presets
    match quality {
        "720p" => {
            args.push("-f".to_string());
            args.push("bestvideo[height<=720]+bestaudio/best[height<=720]".to_string());
            args.push("--merge-output-format".to_string());
            args.push("mp4".to_string());
        }
        "mp3" => {
            args.push("-x".to_string());
            args.push("--audio-format".to_string());
            args.push("mp3".to_string());
            args.push("--audio-quality".to_string());
            args.push("0".to_string());
        }
        "srt" | "subtitles" | "txt" | "transcript" => {
            args.push("--skip-download".to_string());
            args.push("--write-subs".to_string());
            args.push("--write-auto-subs".to_string());
            args.push("--sub-langs".to_string());
            args.push("en-orig,vi-orig,default,.*-orig".to_string());
            args.push("--convert-subs".to_string());
            args.push("srt".to_string());
            args.push("--no-abort-on-error".to_string());
        }
        _ => {
            // "best" or default
            args.push("-f".to_string());
            args.push("bestvideo+bestaudio/best".to_string());
            args.push("--merge-output-format".to_string());
            args.push("mp4".to_string());
        }
    }

    // Subtitles (skipped for audio-only mp3 and standalone subtitle/transcript requests)
    if embed_subtitles && quality != "mp3" && quality != "srt" && quality != "txt" && quality != "subtitles" && quality != "transcript" {
        args.push("--write-subs".to_string());
        args.push("--write-auto-subs".to_string());
        args.push("--sub-lang".to_string());
        args.push("en.*,vi.*".to_string());
        args.push("--embed-subs".to_string());
    }

    // Channel / Playlist options
    if let Some(limit) = channel_limit {
        if limit > 0 {
            args.push("--playlist-end".to_string());
            args.push(limit.to_string());
        }
    } else if !is_channel_or_playlist_url(url) {
        args.push("--no-playlist".to_string());
    }

    // Progress template for deterministic machine parsing
    args.push("--progress-template".to_string());
    args.push("download-progress:%(progress.downloaded_bytes)s\t%(progress.total_bytes)s\t%(progress.total_bytes_estimate)s\t%(progress._percent_str)s\t%(progress._speed_str)s\t%(progress._eta_str)s".to_string());

    // Output template: use `.85B` UTF-8 byte-boundary truncation on `%(title)` so `[%(id)s]`
    // is always preserved and `.fXXX.mp4.part` temp streams never overflow Windows MAX_PATH.
    let dir = target_dir.trim_end_matches(['/', '\\']);
    let is_channel_or_playlist = is_channel_or_playlist_url(url);
    let custom_stem = custom_filename.and_then(sanitize_custom_filename_stem);
    let leaf_tpl = match (&custom_stem, is_channel_or_playlist) {
        (Some(stem), false) => format!("{stem}.%(ext)s"),
        _ => "%(title).85B [%(id)s].%(ext)s".to_string(),
    };

    if !dir.is_empty() {
        if is_channel_or_playlist {
            // Group channel/playlist videos into dedicated subfolder for easy management
            args.push("-o".to_string());
            args.push(format!("{dir}/%(uploader,channel,playlist_title,playlist).50B/{leaf_tpl}"));
        } else {
            args.push("-o".to_string());
            args.push(format!("{dir}/{leaf_tpl}"));
        }
    } else if is_channel_or_playlist {
        args.push("-o".to_string());
        args.push(format!("%(uploader,channel,playlist_title,playlist).50B/{leaf_tpl}"));
    } else {
        args.push("-o".to_string());
        args.push(leaf_tpl);
    }

    // 14/12/2026 — 1.0.9.2: login cookies (browser or cookies.txt) for
    // audience/login-gated posts; empty when mode is off or host-scoped out.
    args.extend(cookies_args.iter().cloned());

    args.push("--".to_string());
    args.push(url.to_string());
    args
}

pub fn build_ytdlp_args(
    url: &str,
    quality: &str,
    target_dir: &str,
    channel_limit: Option<u32>,
    embed_subtitles: bool,
    ffmpeg_location: Option<&Path>,
) -> Vec<String> {
    build_ytdlp_args_with_filename(
        url,
        quality,
        target_dir,
        channel_limit,
        embed_subtitles,
        ffmpeg_location,
        None,
    )
}

// ---------------------------------------------------------------------------
// Error Classification
// ---------------------------------------------------------------------------

pub fn classify_yt_dlp_error(stderr_text: &str, return_code: i32) -> (String, String) {
    let lower = stderr_text.to_lowercase();
    if lower.contains("ffprobe and ffmpeg not found") || lower.contains("ffmpeg not found") {
        (
            "MissingFfmpeg".to_string(),
            "FFmpeg is required for format merging or MP3 conversion. Install via 'winget install Gyan.FFmpeg' or 'brew install ffmpeg'.".to_string(),
        )
    } else if lower.contains("video unavailable")
        || lower.contains("this video is private")
        || (lower.contains("[facebook]") && lower.contains("cannot parse data"))
        || lower.contains("login required")
        || lower.contains("registered users")
        // 14/12/2026 — 1.0.9.2: audience/sensitive-content gate (the IG
        // reel Ken reported) and YouTube sign-in wall are login problems,
        // not generic download failures. Keep yt-dlp's own words too.
        || lower.contains("isn't available to everyone")
        || lower.contains("sign in to confirm")
    {
        let detail = stderr_text
            .lines()
            .map(str::trim)
            .find(|l| l.to_lowercase().contains("error"))
            .unwrap_or("")
            .trim_start_matches("ERROR:")
            .trim();
        let base = "The video/reel is private, deleted, region-restricted, or requires account login.";
        let msg = if detail.is_empty() {
            base.to_string()
        } else {
            format!("{base} ({detail})")
        };
        ("VideoUnavailable".to_string(), msg)
    } else if lower.contains("unable to open for writing")
        || lower.contains("filename or extension is too long")
        || lower.contains("file name too long")
    {
        (
            "PathTooLong".to_string(),
            "Output file path exceeded the operating system path limit. Try choosing a shorter destination folder.".to_string(),
        )
    } else if lower.contains("errno 11001")
        || lower.contains("getaddrinfo failed")
        || lower.contains("temporary failure in name resolution")
    {
        (
            "NetworkError".to_string(),
            "Network connection failed or DNS lookup was unsuccessful. Check your internet connection.".to_string(),
        )
    } else if lower.contains("unsupported url") {
        (
            "UnsupportedUrl".to_string(),
            "The provided URL is not supported by the video extractor engine.".to_string(),
        )
    } else if lower.contains("no video formats found") && lower.contains("[iq.com]") {
        // 30/11/2026 — iQIYI integration: VIP / preview-only episodes have no
        // free stream. This is NOT a download failure — the episode is skipped.
        (
            "IqiyiVip".to_string(),
            "This iQIYI episode is VIP-only (or preview-only) and has no free stream. Pizza Converter downloads free episodes only; watch VIP episodes in a browser with a VIP account.".to_string(),
        )
    } else if lower.contains("phantomjs not found") {
        // 30/11/2026 — 1.0.8.2: never blame the user's version — 1.0.8.1
        // shipped PhantomJS yet Ken still hit this at runtime while already
        // on the latest version. Name the checked locations instead.
        (
            "MissingPhantomJS".to_string(),
            format!(
                "PhantomJS was not found where Pizza Converter looked ({}). iQIYI downloads need the bundled PhantomJS — reinstall Pizza Converter, or place phantomjs.exe next to pizza-converter.exe.",
                phantomjs_search_summary()
            ),
        )
    } else if lower.contains("interrupted by user") || return_code == -15 || return_code == 1 {
        if lower.contains("cancel") {
            (
                "Cancelled".to_string(),
                "Download was cancelled by the user.".to_string(),
            )
        } else {
            let detail = stderr_text.trim();
            let msg = if detail.is_empty() {
                format!("Download exited with code {return_code} (no media stream returned).")
            } else {
                format!("Download exited with code {return_code}: {detail}")
            };
            ("DownloadFailed".to_string(), msg)
        }
    } else {
        (
            "DownloadFailed".to_string(),
            format!("Download exited with code {return_code}: {}", stderr_text.trim()),
        )
    }
}

/// classify_yt_dlp_error + the cookies next-step hint for the mode in
/// use (14/12/2026 — 1.0.9.2). Original error text is never swallowed.
pub fn classify_yt_dlp_error_with_cookies(
    stderr_text: &str,
    return_code: i32,
    mode: &str,
    browser: &str,
) -> (String, String) {
    let (cat, msg) = classify_yt_dlp_error(stderr_text, return_code);
    match cookies_error_hint(stderr_text, mode, browser) {
        Some(hint) => (cat, format!("{msg} {hint}")),
        None => (cat, msg),
    }
}

// ---------------------------------------------------------------------------
// Formatting Helpers
// ---------------------------------------------------------------------------

pub fn current_iso_timestamp() -> String {
    let now = SystemTime::now();
    let duration = now.duration_since(UNIX_EPOCH).unwrap_or_default();
    let secs = duration.as_secs();
    let sec_per_day = 86400;
    let days = (secs / sec_per_day) as i64;
    let rem_secs = (secs % sec_per_day) as u32;
    let hour = rem_secs / 3600;
    let minute = (rem_secs % 3600) / 60;
    let second = rem_secs % 60;

    let mut year = 1970;
    let mut d = days;
    loop {
        let leap = if year % 4 == 0 && (year % 100 != 0 || year % 400 == 0) { 1 } else { 0 };
        let days_in_year = 365 + leap;
        if d < days_in_year {
            break;
        }
        d -= days_in_year;
        year += 1;
    }
    let leap = if year % 4 == 0 && (year % 100 != 0 || year % 400 == 0) { 1 } else { 0 };
    let days_in_months = [31, 28 + leap, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    let mut month = 1;
    for &dim in days_in_months.iter() {
        if d < dim {
            break;
        }
        d -= dim;
        month += 1;
    }
    let day = d + 1;
    format!("{year:04}-{month:02}-{day:02}T{hour:02}:{minute:02}:{second:02}Z")
}

pub fn format_size_display(bytes: u64) -> String {
    if bytes >= 1024 * 1024 * 1024 {
        format!("{:.2} GB", bytes as f64 / (1024.0 * 1024.0 * 1024.0))
    } else if bytes >= 1024 * 1024 {
        format!("{:.1} MB", bytes as f64 / (1024.0 * 1024.0))
    } else if bytes >= 1024 {
        format!("{:.0} KB", bytes as f64 / 1024.0)
    } else {
        format!("{bytes} B")
    }
}

pub fn default_download_dir() -> PathBuf {
    dirs::download_dir()
        .map(|d| d.join("Pizza-Converter"))
        .or_else(|| dirs::video_dir().map(|d| d.join("Pizza-Converter")))
        .unwrap_or_else(|| PathBuf::from("./Pizza-Converter"))
}

// ---------------------------------------------------------------------------
// History Persistence (`downloads_history.json`)
// ---------------------------------------------------------------------------

pub fn history_file_path(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_data_dir().ok().map(|d| d.join("downloads_history.json"))
}

fn load_history_unlocked(path: &Path) -> Vec<DownloadHistoryItem> {
    if !path.exists() {
        return Vec::new();
    }
    match std::fs::read_to_string(path) {
        Ok(content) => {
            let trimmed = content.trim();
            if trimmed.is_empty() {
                return Vec::new();
            }
            match serde_json::from_str::<Vec<DownloadHistoryItem>>(trimmed) {
                Ok(items) => items,
                Err(_) => {
                    let corrupt_bak = path.with_extension("json.corrupt.bak");
                    let _ = std::fs::copy(path, corrupt_bak);
                    Vec::new()
                }
            }
        }
        Err(_) => Vec::new(),
    }
}

fn save_history_unlocked(path: &Path, items: &[DownloadHistoryItem]) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let parent = path.parent().unwrap_or_else(|| Path::new("."));
    let tmp_path = parent.join(format!(
        "downloads_history_{}_{}.tmp",
        std::process::id(),
        SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_nanos()
    ));

    let json_bytes = serde_json::to_string_pretty(items).map_err(|e| e.to_string())?;
    {
        let mut file = std::fs::File::create(&tmp_path).map_err(|e| e.to_string())?;
        file.write_all(json_bytes.as_bytes()).map_err(|e| e.to_string())?;
        file.sync_all().map_err(|e| e.to_string())?;
    }

    // Windows atomic replace retry loop
    for _ in 0..10 {
        if std::fs::rename(&tmp_path, path).is_ok() {
            return Ok(());
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
    }

    // Fallback: direct write if rename fails
    let _ = std::fs::write(path, json_bytes);
    let _ = std::fs::remove_file(&tmp_path);
    Ok(())
}

pub fn load_history_from_path(path: &Path) -> Vec<DownloadHistoryItem> {
    let _guard = HISTORY_MUTEX.lock().unwrap_or_else(|e| e.into_inner());
    load_history_unlocked(path)
}

pub fn save_history_to_path(path: &Path, items: &[DownloadHistoryItem]) -> Result<(), String> {
    let _guard = HISTORY_MUTEX.lock().unwrap_or_else(|e| e.into_inner());
    save_history_unlocked(path, items)
}

pub fn add_history_item_to_path(path: &Path, item: DownloadHistoryItem) -> Result<(), String> {
    let _guard = HISTORY_MUTEX.lock().unwrap_or_else(|e| e.into_inner());
    let mut items = load_history_unlocked(path);
    items.retain(|i| i.id != item.id);
    items.insert(0, item);
    save_history_unlocked(path, &items)
}

pub fn delete_history_item_from_path(path: &Path, id: &str, delete_disk_file: bool) -> Result<bool, String> {
    let _guard = HISTORY_MUTEX.lock().unwrap_or_else(|e| e.into_inner());
    let mut items = load_history_unlocked(path);
    let target = items.iter().find(|i| i.id == id).cloned();
    if let Some(item) = target {
        if delete_disk_file && item.status == "completed" && !item.file_path.is_empty() {
            let p = Path::new(&item.file_path);
            if p.is_file() {
                let _ = std::fs::remove_file(p);
            }
        }
        items.retain(|i| i.id != id);
        save_history_unlocked(path, &items)?;
        Ok(true)
    } else {
        Ok(false)
    }
}

pub fn clear_history_from_path(path: &Path) -> Result<(), String> {
    let _guard = HISTORY_MUTEX.lock().unwrap_or_else(|e| e.into_inner());
    save_history_unlocked(path, &[])
}

#[tauri::command]
pub async fn video_dl_get_history(app: AppHandle) -> Result<Vec<DownloadHistoryItem>, String> {
    let path = history_file_path(&app).ok_or("Failed to resolve app data directory")?;
    let active_ids: HashSet<String> = ACTIVE_TASKS
        .lock()
        .map(|m| m.keys().cloned().collect())
        .unwrap_or_default();

    let _guard = HISTORY_MUTEX.lock().unwrap_or_else(|e| e.into_inner());
    let mut items = load_history_unlocked(&path);
    let mut dirty = false;
    for item in items.iter_mut() {
        if item.status == "downloading" && !active_ids.contains(&item.id) {
            item.status = "failed".to_string();
            if item.error_message.is_none() {
                item.error_message = Some("Interrupted: App closed before download completed.".to_string());
            }
            dirty = true;
        }
    }
    if dirty {
        let _ = save_history_unlocked(&path, &items);
    }
    Ok(items)
}

#[tauri::command]
pub async fn video_dl_delete_history(app: AppHandle, id: String, delete_file: bool) -> Result<bool, String> {
    let path = history_file_path(&app).ok_or("Failed to resolve app data directory")?;
    delete_history_item_from_path(&path, &id, delete_file)
}

#[tauri::command]
pub async fn video_dl_clear_history(app: AppHandle) -> Result<bool, String> {
    let path = history_file_path(&app).ok_or("Failed to resolve app data directory")?;
    clear_history_from_path(&path)?;
    Ok(true)
}

// ---------------------------------------------------------------------------
// Clipboard URL Command
// ---------------------------------------------------------------------------

pub fn read_system_clipboard_text() -> Option<String> {
    #[cfg(windows)]
    {
        use windows::Win32::Foundation::HWND;
        use windows::Win32::System::DataExchange::{CloseClipboard, GetClipboardData, OpenClipboard};

        extern "system" {
            fn GlobalLock(hMem: *mut std::ffi::c_void) -> *mut std::ffi::c_void;
            fn GlobalUnlock(hMem: *mut std::ffi::c_void) -> i32;
        }

        unsafe {
            if OpenClipboard(HWND(std::ptr::null_mut())).is_ok() {
                const CF_UNICODETEXT: u32 = 13;
                if let Ok(handle) = GetClipboardData(CF_UNICODETEXT) {
                    if !handle.0.is_null() {
                        let ptr = GlobalLock(handle.0);
                        if !ptr.is_null() {
                            let mut len = 0;
                            let wide_ptr = ptr as *const u16;
                            while *wide_ptr.add(len) != 0 {
                                len += 1;
                            }
                            let slice = std::slice::from_raw_parts(wide_ptr, len);
                            let text = String::from_utf16_lossy(slice);
                            GlobalUnlock(handle.0);
                            let _ = CloseClipboard();
                            return Some(text);
                        }
                    }
                }
                let _ = CloseClipboard();
            }
        }

        // Fallback via powershell with CREATE_NO_WINDOW
        let mut cmd = create_command("powershell");
        cmd.args(["-NoProfile", "-Command", "Get-Clipboard"]);
        cmd.stdout(std::process::Stdio::piped());
        cmd.stderr(std::process::Stdio::null());
        if let Ok(output) = cmd.output() {
            if output.status.success() {
                let s = String::from_utf8_lossy(&output.stdout).trim().to_string();
                if !s.is_empty() {
                    return Some(s);
                }
            }
        }
    }

    #[cfg(target_os = "macos")]
    {
        if let Ok(output) = std::process::Command::new("pbpaste").output() {
            if output.status.success() {
                let s = String::from_utf8_lossy(&output.stdout).trim().to_string();
                if !s.is_empty() {
                    return Some(s);
                }
            }
        }
    }

    #[cfg(target_os = "linux")]
    {
        if let Ok(output) = std::process::Command::new("xclip").args(["-selection", "clipboard", "-o"]).output() {
            if output.status.success() {
                let s = String::from_utf8_lossy(&output.stdout).trim().to_string();
                if !s.is_empty() {
                    return Some(s);
                }
            }
        }
    }

    None
}

#[tauri::command]
pub async fn get_clipboard_url_cmd() -> Result<String, String> {
    let raw = read_system_clipboard_text().unwrap_or_default();
    let Some(extracted) = extract_first_http_url(&raw) else {
        return Ok(String::new());
    };
    if !is_valid_video_url(&extracted) {
        return Ok(String::new());
    }
    let resolved = tauri::async_runtime::spawn_blocking(move || resolve_and_clean_video_url(&extracted))
        .await
        .unwrap_or_default();
    if is_valid_video_url(&resolved) {
        Ok(resolved)
    } else {
        Ok(String::new())
    }
}

/// Lossy UTF-8 line reader so non-ASCII bytes on Windows pipes NEVER get silently dropped by `.lines().flatten()`.
fn read_lossy_line<R: BufRead>(reader: &mut R, buf: &mut Vec<u8>) -> Option<String> {
    buf.clear();
    match reader.read_until(b'\n', buf) {
        Ok(0) | Err(_) => None,
        Ok(_) => {
            if buf.ends_with(b"\n") {
                buf.pop();
                if buf.ends_with(b"\r") {
                    buf.pop();
                }
            }
            Some(String::from_utf8_lossy(buf).into_owned())
        }
    }
}

// ---------------------------------------------------------------------------
// Download Execution Core (`video_dl_start`)
// ---------------------------------------------------------------------------

#[tauri::command]
pub async fn video_dl_start(
    app: AppHandle,
    request: VideoDownloadRequest,
) -> Result<String, String> {
    spawn_video_download_task(app, request, None, None).await
}

pub async fn resume_video_download(
    app: AppHandle,
    task: crate::task_queue::PersistedTask,
) -> Result<(), String> {
    let req = VideoDownloadRequest {
        url: task.url,
        quality: Some(task.target),
        target_dir: task.target_dir,
        channel_limit: task.channel_limit,
        embed_subtitles: Some(task.embed_subtitles),
        custom_filename: task.custom_filename,
    };
    spawn_video_download_task(app, req, Some(task.task_id), task.stage_id).await?;
    Ok(())
}

// ---------------------------------------------------------------------------
// Torrent / Magnet download task (06/12/2026 — 1.0.8.7)
// ---------------------------------------------------------------------------

/// Record a cancelled torrent task in history and emit the error event.
/// Same shape as the video path's inline cancelled blocks.
fn record_torrent_cancelled(app: &AppHandle, task_id: &str, url: &str, title: &str) {
    crate::task_queue::remove_task(app, task_id);
    if let Some(hist_path) = history_file_path(app) {
        let cancelled_item = DownloadHistoryItem {
            id: task_id.to_string(),
            title: title.to_string(),
            url: url.to_string(),
            platform: "torrent".to_string(),
            format: "torrent".to_string(),
            file_path: String::new(),
            file_size_bytes: 0,
            thumbnail_url: extract_thumbnail_url(url),
            status: "cancelled".to_string(),
            downloaded_at: current_iso_timestamp(),
            error_message: Some("Download was cancelled by the user.".to_string()),
            file_size_display: Some("0 B".to_string()),
            duration_seconds: None,
            channel_name: None,
        };
        let _ = add_history_item_to_path(&hist_path, cancelled_item);
    }
    unregister_cancelled_task(task_id);
    let _ = app.emit("video-download-error", serde_json::json!({
        "task_id": task_id,
        "error": "Download was cancelled by the user."
    }));
}

/// Download a torrent/magnet via aria2c directly (no yt-dlp). Mirrors the
/// structure of `spawn_video_download_task` — same task queue, same stage
/// dir, same progress/history/cancel/pause plumbing — so the UI treats a
/// torrent exactly like any other download. V1 downloads ALL files in the
/// torrent (no per-file picker); the finished file list is logged and
/// returned in the `video-download-complete` event.
async fn spawn_torrent_download_task(
    app: AppHandle,
    request: VideoDownloadRequest,
    existing_task_id: Option<String>,
    existing_stage_id: Option<String>,
    kind: TorrentKind,
) -> Result<String, String> {
    let raw_source = request.url.trim().to_string();

    let mut cfg = crate::config::load(&app);
    let target_dir = match request.target_dir.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
        Some(custom_dir) => {
            if cfg.video_dl_output_dir != custom_dir {
                cfg.video_dl_output_dir = custom_dir.to_string();
                let _ = crate::config::save(&app, &cfg);
            }
            PathBuf::from(custom_dir)
        }
        None if !cfg.video_dl_output_dir.trim().is_empty() => {
            PathBuf::from(cfg.video_dl_output_dir.trim())
        }
        None => default_download_dir(),
    };

    let _ = std::fs::create_dir_all(&target_dir);

    let now_ms = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis();
    let task_id = existing_task_id.unwrap_or_else(|| format!("dl_{now_ms}"));
    unregister_cancelled_task(&task_id);
    unregister_paused_task(&task_id);

    // Same isolated per-task staging folder as the video path
    // (`pz_dl/<short_id>`) so resume works off the `.aria2` control
    // files and Windows MAX_PATH budget stays maximal.
    let short_stage_id = existing_stage_id.unwrap_or_else(|| format!("{:x}", now_ms));
    let stage_dir = std::env::temp_dir()
        .join("pz_dl")
        .join(&short_stage_id);
    let _ = std::fs::create_dir_all(&stage_dir);

    let display_name = torrent_display_name(&raw_source);
    let kind_label = match kind {
        TorrentKind::Magnet => "magnet",
        TorrentKind::TorrentFile => "torrent",
    };

    crate::task_queue::upsert_task(&app, crate::task_queue::PersistedTask {
        task_id: task_id.clone(),
        kind: "video_dl".to_string(),
        status: "running".to_string(),
        title: display_name.clone(),
        target: "torrent".to_string(),
        url: raw_source.clone(),
        target_dir: Some(target_dir.to_string_lossy().to_string()),
        channel_limit: None,
        embed_subtitles: false,
        custom_filename: None,
        stage_id: Some(short_stage_id.clone()),
        inputs: Vec::new(),
        percent: 0.0,
        speed: "0 KiB/s".to_string(),
        eta: "--:--".to_string(),
        stage: "downloading".to_string(),
        updated_at: current_iso_timestamp(),
    });

    // 06/12/2026 — 1.0.8.12: torrents bypass yt-dlp entirely; aria2c is
    // the only engine. It is NOT bundled (GPLv2) — but the user never
    // installs it by hand either: on first use the app downloads the
    // official release into the managed bin dir (ensure_aria2c_available),
    // falling back to winget. The task row already exists above, so the
    // download shows as a stage on it instead of a bare error.
    let aria2c_bin = match find_aria2c() {
        Some(p) => p,
        None => {
            crate::task_queue::update_task_progress(
                &app,
                &task_id,
                &display_name,
                0.0,
                "0 KiB/s",
                "--:--",
                "Đang tải aria2c (lần đầu dùng)…",
            );
            let _ = app.emit(
                "video-download-progress",
                VideoDownloadProgressEvent {
                    task_id: task_id.clone(),
                    url: raw_source.clone(),
                    status: "downloading".to_string(),
                    percent: 0.0,
                    speed: "0 KiB/s".to_string(),
                    eta: "--:--".to_string(),
                    downloaded_bytes: 0,
                    total_bytes: 0,
                    title: display_name.clone(),
                    stage: "Đang tải aria2c (lần đầu dùng)…".to_string(),
                },
            );
            match ensure_aria2c_available(Some(&app)) {
                Ok((p, _method, _log)) => p,
                Err(msg) => {
                    crate::task_queue::set_task_status(&app, &task_id, "failed");
                    let _ = app.emit(
                        "video-download-error",
                        serde_json::json!({
                            "task_id": task_id,
                            "error": msg
                        }),
                    );
                    return Err(msg);
                }
            }
        }
    };

    let cli_args = build_aria2c_torrent_args(&raw_source, &stage_dir);
    // Log the exact command so a failed torrent can be re-run by hand from
    // the log line (same reason the PhantomJS resolve is logged).
    append_dl_log(
        &app,
        &format!(
            "TORRENT kind={kind_label} aria2c=\"{}\" args={cli_args:?} stage=\"{}\"",
            aria2c_bin.to_string_lossy(),
            stage_dir.to_string_lossy()
        ),
    );

    let app_clone = app.clone();
    let task_id_clone = task_id.clone();
    let source_clone = raw_source.clone();
    let display_clone = display_name.clone();
    let target_dir_buf = target_dir.clone();
    let stage_dir_buf = stage_dir.clone();

    std::thread::spawn(move || {
        struct StageDirGuard {
            dir: PathBuf,
            task_id: String,
        }
        impl Drop for StageDirGuard {
            fn drop(&mut self) {
                // Keep partial `.aria2` control files when paused so Resume
                // continues at exact byte offset!
                if !is_task_paused(&self.task_id) {
                    let _ = std::fs::remove_dir_all(&self.dir);
                }
            }
        }
        let _stage_guard = StageDirGuard {
            dir: stage_dir_buf.clone(),
            task_id: task_id_clone.clone(),
        };

        // Move one finished file from the stage dir to the target dir,
        // preserving the torrent's internal folder layout.
        let move_staged_to_target = |staged_file: &Path| -> Result<PathBuf, String> {
            let rel = staged_file
                .strip_prefix(&stage_dir_buf)
                .ok()
                .map(PathBuf::from)
                .or_else(|| staged_file.file_name().map(PathBuf::from))
                .ok_or_else(|| "Invalid staged file path".to_string())?;
            let dest = target_dir_buf.join(rel);
            if let Some(parent) = dest.parent() {
                let _ = std::fs::create_dir_all(parent);
            }
            if std::fs::rename(staged_file, &dest).is_err() {
                std::fs::copy(staged_file, &dest).map_err(|e| e.to_string())?;
                let _ = std::fs::remove_file(staged_file);
            }
            Ok(dest)
        };

        // Pre-spawn cancellation check
        if is_task_paused(&task_id_clone) {
            crate::task_queue::set_task_status(&app_clone, &task_id_clone, "paused");
            let _ = app_clone.emit("video-download-paused", serde_json::json!({
                "task_id": task_id_clone
            }));
            return;
        }
        if is_task_cancelled(&task_id_clone) {
            record_torrent_cancelled(&app_clone, &task_id_clone, &source_clone, &display_clone);
            return;
        }

        let mut cmd = create_command(&aria2c_bin);
        cmd.args(&cli_args);
        cmd.stdout(std::process::Stdio::piped());
        cmd.stderr(std::process::Stdio::piped());

        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                let err_msg = format!("Failed to spawn aria2c: {e}");
                let _ = app_clone.emit("video-download-error", serde_json::json!({
                    "task_id": task_id_clone,
                    "error": err_msg
                }));
                return;
            }
        };

        let pid = child.id();
        register_task_pid(&task_id_clone, pid);

        // Immediate post-spawn cancellation check
        if is_task_paused(&task_id_clone) {
            crate::task_queue::set_task_status(&app_clone, &task_id_clone, "paused");
            let _ = app_clone.emit("video-download-paused", serde_json::json!({
                "task_id": task_id_clone
            }));
            return;
        }
        if is_task_cancelled(&task_id_clone) {
            kill_process_tree(pid);
            let _ = child.kill();
            let _ = child.wait();
            unregister_task_pid(&task_id_clone);
            record_torrent_cancelled(&app_clone, &task_id_clone, &source_clone, &display_clone);
            return;
        }

        let started_at_iso = current_iso_timestamp();
        let mut final_title = display_clone.clone();
        let thumb_url = extract_thumbnail_url(&source_clone);

        upsert_active_download_snapshot(ActiveDownloadSnapshot {
            task_id: task_id_clone.clone(),
            url: source_clone.clone(),
            title: final_title.clone(),
            format: "torrent".to_string(),
            percent: 0.0,
            speed: "0 KiB/s".to_string(),
            eta: "--:--".to_string(),
            stage: "initializing".to_string(),
            started_at: started_at_iso.clone(),
        });

        let last_persisted_pct = std::cell::Cell::new(-5.0_f64);
        let emit_dl_progress = |pct: f64, speed: &str, eta: &str, dl_bytes: u64, tot_bytes: u64, title: &str, stage: &str, status_s: &str| {
            upsert_active_download_snapshot(ActiveDownloadSnapshot {
                task_id: task_id_clone.clone(),
                url: source_clone.clone(),
                title: title.to_string(),
                format: "torrent".to_string(),
                percent: pct,
                speed: speed.to_string(),
                eta: eta.to_string(),
                stage: stage.to_string(),
                started_at: started_at_iso.clone(),
            });
            if (pct - last_persisted_pct.get()).abs() >= 2.0 || pct >= 98.0 {
                last_persisted_pct.set(pct);
                crate::task_queue::update_task_progress(&app_clone, &task_id_clone, title, pct, speed, eta, stage);
            }
            let _ = app_clone.emit("video-download-progress", VideoDownloadProgressEvent {
                task_id: task_id_clone.clone(),
                url: source_clone.clone(),
                status: status_s.to_string(),
                percent: pct,
                speed: speed.to_string(),
                eta: eta.to_string(),
                downloaded_bytes: dl_bytes,
                total_bytes: tot_bytes,
                title: title.to_string(),
                stage: stage.to_string(),
            });
        };

        if let Some(hist_path) = history_file_path(&app_clone) {
            let initial_item = DownloadHistoryItem {
                id: task_id_clone.clone(),
                title: final_title.clone(),
                url: source_clone.clone(),
                platform: "torrent".to_string(),
                format: "torrent".to_string(),
                file_path: String::new(),
                file_size_bytes: 0,
                thumbnail_url: thumb_url.clone(),
                status: "downloading".to_string(),
                downloaded_at: current_iso_timestamp(),
                error_message: None,
                file_size_display: Some("0 B".to_string()),
                duration_seconds: None,
                channel_name: None,
            };
            let _ = add_history_item_to_path(&hist_path, initial_item);
        }

        // 06/12/2026 — 1.0.8.9: aria2c 1.37.0 (mingw Windows build) writes
        // its live [#...] progress to STDOUT, not stderr — FG probe on the
        // Ubuntu 24.04.4 torrent: 16,732 bytes on stdout with [#...] lines,
        // 0 bytes on stderr in 40s of downloading. Errors (bad URI etc.)
        // DO go to stderr. So: progress is parsed from the stdout channel,
        // stderr is drained on its own thread only for error diagnostics.
        // (1.0.8.7/1.0.8.8 parsed stderr and the UI sat at 0% forever.)
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();
        let (tx_out, rx_out) = std::sync::mpsc::channel::<String>();
        let (tx_err, rx_err) = std::sync::mpsc::channel::<String>();
        let stdout_handle = std::thread::spawn(move || {
            if let Some(mut pipe) = stdout {
                let mut pending: Vec<u8> = Vec::with_capacity(4096);
                while let Some(line) = read_aria2c_segment(&mut pipe, &mut pending) {
                    if tx_out.send(line).is_err() {
                        break;
                    }
                }
            }
        });
        let stderr_handle = std::thread::spawn(move || {
            if let Some(mut pipe) = stderr {
                let mut pending: Vec<u8> = Vec::with_capacity(4096);
                while let Some(line) = read_aria2c_segment(&mut pipe, &mut pending) {
                    if tx_err.send(line).is_err() {
                        break;
                    }
                }
            }
        });

        let mut stderr_output = String::new();
        let mut out_open = true;
        let mut err_open = true;
        while out_open || err_open {
            if is_task_cancelled(&task_id_clone) || is_task_paused(&task_id_clone) {
                kill_process_tree(pid);
                let _ = child.kill();
                break;
            }
            // Drain stdout (progress) with a short timeout so cancel/pause
            // is still checked regularly even while aria2c is quiet.
            match rx_out.recv_timeout(std::time::Duration::from_millis(200)) {
                Ok(line) => {
                    let trimmed = line.trim();
                    if !trimmed.is_empty() {
                        if let Some((pct, dl_speed, eta, dl_bytes, tot_bytes)) =
                            parse_aria2c_progress_line(trimmed)
                        {
                            emit_dl_progress(pct, &dl_speed, &eta, dl_bytes, tot_bytes, &final_title, "downloading", "downloading");
                        }
                    }
                }
                Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {}
                Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => out_open = false,
            }
            // Drain stderr (errors/diagnostics) without blocking.
            loop {
                match rx_err.try_recv() {
                    Ok(line) => {
                        let trimmed = line.trim();
                        if !trimmed.is_empty() {
                            stderr_output.push_str(trimmed);
                            stderr_output.push('\n');
                        }
                    }
                    Err(std::sync::mpsc::TryRecvError::Empty) => break,
                    Err(std::sync::mpsc::TryRecvError::Disconnected) => {
                        err_open = false;
                        break;
                    }
                }
            }
        }
        let _ = stdout_handle.join();
        let _ = stderr_handle.join();

        let status = child.wait();
        unregister_task_pid(&task_id_clone);

        if is_task_paused(&task_id_clone) {
            crate::task_queue::set_task_status(&app_clone, &task_id_clone, "paused");
            let _ = app_clone.emit("video-download-paused", serde_json::json!({
                "task_id": task_id_clone
            }));
            return;
        }

        if is_task_cancelled(&task_id_clone) {
            record_torrent_cancelled(&app_clone, &task_id_clone, &source_clone, &final_title);
            return;
        }

        let exit_code = status.map(|s| s.code().unwrap_or(0)).unwrap_or(-1);

        // Collect finished files recursively (torrents keep their internal
        // folder layout). Control/partial files mean "not done" and stay out.
        let finished = collect_finished_files(&stage_dir_buf);
        let mut moved: Vec<PathBuf> = Vec::new();
        for f in &finished {
            if let Ok(dest) = move_staged_to_target(f) {
                moved.push(dest);
            }
        }

        // Primary file = largest (single-file torrents: the only file).
        let mut primary: Option<PathBuf> = None;
        let mut primary_size: u64 = 0;
        for p in &moved {
            let s = std::fs::metadata(p).map(|m| m.len()).unwrap_or(0);
            if primary.is_none() || s > primary_size {
                primary_size = s;
                primary = Some(p.clone());
            }
        }

        let is_success = exit_code == 0 && !moved.is_empty() && primary.is_some();
        if is_success {
            let primary_path = primary.unwrap();
            let final_file_path = primary_path.to_string_lossy().to_string();
            if let Some(name) = primary_path.file_stem() {
                final_title = name.to_string_lossy().to_string();
            }
            let file_names: Vec<String> = moved
                .iter()
                .map(|p| {
                    p.strip_prefix(&target_dir_buf)
                        .unwrap_or(p)
                        .to_string_lossy()
                        .to_string()
                })
                .collect();
            append_dl_log(
                &app_clone,
                &format!(
                    "TORRENT DONE input={source_clone:?} files={} primary={final_file_path:?} list={file_names:?}",
                    moved.len()
                ),
            );

            let completed_item = DownloadHistoryItem {
                id: task_id_clone.clone(),
                title: final_title.clone(),
                url: source_clone.clone(),
                platform: "torrent".to_string(),
                format: "torrent".to_string(),
                file_path: final_file_path.clone(),
                file_size_bytes: primary_size,
                thumbnail_url: thumb_url,
                status: "completed".to_string(),
                downloaded_at: current_iso_timestamp(),
                error_message: None,
                file_size_display: Some(format_size_display(primary_size)),
                duration_seconds: None,
                channel_name: None,
            };

            if let Some(hist_path) = history_file_path(&app_clone) {
                let _ = add_history_item_to_path(&hist_path, completed_item.clone());
            }

            let _ = app_clone.emit("video-download-complete", serde_json::json!({
                "task_id": task_id_clone,
                "item": completed_item,
                "files": file_names,
                "file_count": moved.len()
            }));
            crate::task_queue::remove_task(&app_clone, &task_id_clone);
        } else {
            crate::task_queue::remove_task(&app_clone, &task_id_clone);
            let (err_cat, err_msg) = if exit_code == 0 && moved.is_empty() {
                (
                    "DownloadFailed".to_string(),
                    "aria2c finished but no files were found in the download folder.".to_string(),
                )
            } else {
                classify_aria2c_error(&stderr_output, exit_code)
            };
            let failed_item = DownloadHistoryItem {
                id: task_id_clone.clone(),
                title: final_title,
                url: source_clone.clone(),
                platform: "torrent".to_string(),
                format: "torrent".to_string(),
                file_path: String::new(),
                file_size_bytes: 0,
                thumbnail_url: thumb_url,
                status: "failed".to_string(),
                downloaded_at: current_iso_timestamp(),
                error_message: Some(format!("{err_cat}: {err_msg}")),
                file_size_display: Some("0 B".to_string()),
                duration_seconds: None,
                channel_name: None,
            };

            if let Some(hist_path) = history_file_path(&app_clone) {
                let _ = add_history_item_to_path(&hist_path, failed_item);
            }

            let _ = app_clone.emit("video-download-error", serde_json::json!({
                "task_id": task_id_clone,
                "error": err_msg
            }));
        }
    });

    Ok(task_id)
}

async fn spawn_video_download_task(
    app: AppHandle,
    request: VideoDownloadRequest,
    existing_task_id: Option<String>,
    existing_stage_id: Option<String>,
) -> Result<String, String> {
    let raw_url = request.url.trim().to_string();
    if raw_url.is_empty() {
        return Err("Download URL cannot be empty".to_string());
    }
    // 06/12/2026 — 1.0.8.7: torrent/magnet inputs bypass yt-dlp entirely
    // (and bypass resolve_and_clean_video_url, which would mangle magnet
    // query strings). Detected on the raw input, before any URL cleaning.
    if let Some(kind) = classify_torrent_input(&raw_url) {
        return spawn_torrent_download_task(app, request, existing_task_id, existing_stage_id, kind).await;
    }
    let raw_for_resolve = raw_url.clone();
    let url = tauri::async_runtime::spawn_blocking(move || resolve_and_clean_video_url(&raw_for_resolve))
        .await
        .unwrap_or_else(|_| normalize_channel_url(&raw_url));

    let ytdlp_bin = find_ytdlp().ok_or_else(|| {
        "yt-dlp executable was not found. Please install it using winget (Windows) or brew (macOS).".to_string()
    })?;

    let ffmpeg_bin = find_ffmpeg();
    let aria2c_bin = find_aria2c();
    let quality = request.quality.clone().unwrap_or_else(|| "best".to_string());
    let embed_subtitles = request.embed_subtitles.unwrap_or(false);
    let channel_limit = request.channel_limit;
    let custom_filename = request.custom_filename.clone();

    let mut cfg = crate::config::load(&app);
    let target_dir = match request.target_dir.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
        Some(custom_dir) => {
            if cfg.video_dl_output_dir != custom_dir {
                cfg.video_dl_output_dir = custom_dir.to_string();
                let _ = crate::config::save(&app, &cfg);
            }
            PathBuf::from(custom_dir)
        }
        None if !cfg.video_dl_output_dir.trim().is_empty() => {
            PathBuf::from(cfg.video_dl_output_dir.trim())
        }
        None => default_download_dir(),
    };

    let _ = std::fs::create_dir_all(&target_dir);

    let now_ms = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis();
    let task_id = existing_task_id.unwrap_or_else(|| format!("dl_{now_ms}"));
    unregister_cancelled_task(&task_id);
    unregister_paused_task(&task_id);

    // Short isolated per-task staging folder (`pz_dl/<short_id>`) so Windows MAX_PATH budget
    // stays maximal and `.part` / `.aria2` partial files can be resumed across Stop/Resume or crashes.
    let short_stage_id = existing_stage_id.unwrap_or_else(|| format!("{:x}", now_ms));
    let stage_dir = std::env::temp_dir()
        .join("pz_dl")
        .join(&short_stage_id);
    let _ = std::fs::create_dir_all(&stage_dir);

    crate::task_queue::upsert_task(&app, crate::task_queue::PersistedTask {
        task_id: task_id.clone(),
        kind: "video_dl".to_string(),
        status: "running".to_string(),
        title: custom_filename.clone().unwrap_or_else(|| format!("Downloading {}", classify_platform(&url))),
        target: quality.clone(),
        url: url.clone(),
        target_dir: Some(target_dir.to_string_lossy().to_string()),
        channel_limit,
        embed_subtitles,
        custom_filename: custom_filename.clone(),
        stage_id: Some(short_stage_id.clone()),
        inputs: Vec::new(),
        percent: 0.0,
        speed: "0 KiB/s".to_string(),
        eta: "--:--".to_string(),
        stage: "downloading".to_string(),
        updated_at: current_iso_timestamp(),
    });

    // 14/12/2026 — 1.0.9.2: login cookies per Settings (off by default).
    let cookies_mode = normalize_cookies_mode(&cfg.video_dl_cookies_mode);
    let cookies_browser = normalize_cookies_browser(&cfg.video_dl_cookies_browser);
    let cookies_file = cfg.video_dl_cookies_file.clone();
    let cookies_args = cookies_args_for_url(&cookies_mode, &cookies_browser, &cookies_file, &url);
    let cli_args = build_ytdlp_args_full(
        &url,
        &quality,
        &stage_dir.to_string_lossy(),
        channel_limit,
        embed_subtitles,
        ffmpeg_bin.as_deref(),
        custom_filename.as_deref(),
        aria2c_bin.as_deref(),
        &cookies_args,
    );

    let app_clone = app.clone();
    let task_id_clone = task_id.clone();
    let url_clone = url.clone();
    let quality_clone = quality.clone();
    let target_dir_buf = target_dir.clone();
    let stage_dir_buf = stage_dir.clone();
    let aria2c_dir_opt = aria2c_bin.as_ref().and_then(|p| p.parent().map(PathBuf::from));
    let cookies_mode_thread = cookies_mode.clone();
    let cookies_browser_thread = cookies_browser.clone();
    let cookies_file_thread = cookies_file.clone();

    std::thread::spawn(move || {
        struct StageDirGuard {
            dir: PathBuf,
            task_id: String,
        }
        impl Drop for StageDirGuard {
            fn drop(&mut self) {
                // Keep partial `.part` / `.aria2` files when paused so Resume continues at exact byte offset!
                if !is_task_paused(&self.task_id) {
                    let _ = std::fs::remove_dir_all(&self.dir);
                }
            }
        }
        let _stage_guard = StageDirGuard {
            dir: stage_dir_buf.clone(),
            task_id: task_id_clone.clone(),
        };

        let move_staged_to_target = |staged_file: &Path| -> Result<PathBuf, String> {
            let rel = staged_file
                .strip_prefix(&stage_dir_buf)
                .ok()
                .map(PathBuf::from)
                .or_else(|| staged_file.file_name().map(PathBuf::from))
                .ok_or_else(|| "Invalid staged file path".to_string())?;
            let dest = target_dir_buf.join(rel);
            if let Some(parent) = dest.parent() {
                let _ = std::fs::create_dir_all(parent);
            }
            if std::fs::rename(staged_file, &dest).is_err() {
                std::fs::copy(staged_file, &dest).map_err(|e| e.to_string())?;
                let _ = std::fs::remove_file(staged_file);
            }
            Ok(dest)
        };

        // 30/11/2026 — 1.0.8.2: EVERY yt-dlp spawn goes through
        // `create_ytdlp_command_with_dirs` (PhantomJS on PATH, aria2c dir
        // layered on top in the same PATH assignment). The 1.0.8.1 thread
        // built its command by hand and missed PhantomJS at runtime.
        log_phantomjs_diagnostic("download-start");
        let mut cmd = create_ytdlp_command_with_dirs(&ytdlp_bin, aria2c_dir_opt.as_slice());
        cmd.args(&cli_args);
        cmd.stdout(std::process::Stdio::piped());
        cmd.stderr(std::process::Stdio::piped());

        // Pre-spawn cancellation check
        if is_task_paused(&task_id_clone) {
            crate::task_queue::set_task_status(&app_clone, &task_id_clone, "paused");
            let _ = app_clone.emit("video-download-paused", serde_json::json!({
                "task_id": task_id_clone
            }));
            return;
        }

        if is_task_cancelled(&task_id_clone) {
            crate::task_queue::remove_task(&app_clone, &task_id_clone);
            let initial_title = format!("Downloading {}", classify_platform(&url_clone));
            let thumb_url = extract_thumbnail_url(&url_clone);
            if let Some(hist_path) = history_file_path(&app_clone) {
                let cancelled_item = DownloadHistoryItem {
                    id: task_id_clone.clone(),
                    title: initial_title,
                    url: url_clone,
                    platform: classify_platform(&request.url),
                    format: quality_clone,
                    file_path: String::new(),
                    file_size_bytes: 0,
                    thumbnail_url: thumb_url,
                    status: "cancelled".to_string(),
                    downloaded_at: current_iso_timestamp(),
                    error_message: Some("Download was cancelled by the user.".to_string()),
                    file_size_display: Some("0 B".to_string()),
                    duration_seconds: None,
                    channel_name: None,
                };
                let _ = add_history_item_to_path(&hist_path, cancelled_item);
            }
            unregister_cancelled_task(&task_id_clone);
            let _ = app_clone.emit("video-download-error", serde_json::json!({
                "task_id": task_id_clone,
                "error": "Download was cancelled by the user."
            }));
            return;
        }

        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                let err_msg = format!("Failed to spawn yt-dlp: {e}");
                let _ = app_clone.emit("video-download-error", serde_json::json!({
                    "task_id": task_id_clone,
                    "error": err_msg
                }));
                return;
            }
        };

        let pid = child.id();
        register_task_pid(&task_id_clone, pid);

        // Immediate post-spawn cancellation check
        if is_task_paused(&task_id_clone) {
            crate::task_queue::set_task_status(&app_clone, &task_id_clone, "paused");
            let _ = app_clone.emit("video-download-paused", serde_json::json!({
                "task_id": task_id_clone
            }));
            return;
        }

        if is_task_cancelled(&task_id_clone) {
            crate::task_queue::remove_task(&app_clone, &task_id_clone);
            kill_process_tree(pid);
            let _ = child.kill();
            let _ = child.wait();
            unregister_task_pid(&task_id_clone);

            let initial_title = format!("Downloading {}", classify_platform(&url_clone));
            let thumb_url = extract_thumbnail_url(&url_clone);
            if let Some(hist_path) = history_file_path(&app_clone) {
                let cancelled_item = DownloadHistoryItem {
                    id: task_id_clone.clone(),
                    title: initial_title,
                    url: url_clone,
                    platform: classify_platform(&request.url),
                    format: quality_clone,
                    file_path: String::new(),
                    file_size_bytes: 0,
                    thumbnail_url: thumb_url,
                    status: "cancelled".to_string(),
                    downloaded_at: current_iso_timestamp(),
                    error_message: Some("Download was cancelled by the user.".to_string()),
                    file_size_display: Some("0 B".to_string()),
                    duration_seconds: None,
                    channel_name: None,
                };
                let _ = add_history_item_to_path(&hist_path, cancelled_item);
            }
            unregister_cancelled_task(&task_id_clone);
            let _ = app_clone.emit("video-download-error", serde_json::json!({
                "task_id": task_id_clone,
                "error": "Download was cancelled by the user."
            }));
            return;
        }

        // Pre-create initial downloading entry in history & live task snapshot
        let started_at_iso = current_iso_timestamp();
        let initial_title = format!("Downloading {}", classify_platform(&url_clone));
        let thumb_url = extract_thumbnail_url(&url_clone);
        let mut final_file_path = String::new();
        let mut final_title = initial_title.clone();

        upsert_active_download_snapshot(ActiveDownloadSnapshot {
            task_id: task_id_clone.clone(),
            url: url_clone.clone(),
            title: final_title.clone(),
            format: quality_clone.clone(),
            percent: 0.0,
            speed: "0 KiB/s".to_string(),
            eta: "--:--".to_string(),
            stage: "initializing".to_string(),
            started_at: started_at_iso.clone(),
        });

        let last_persisted_pct = std::cell::Cell::new(-5.0_f64);
        let emit_dl_progress = |pct: f64, speed: &str, eta: &str, dl_bytes: u64, tot_bytes: u64, title: &str, stage: &str, status_s: &str| {
            upsert_active_download_snapshot(ActiveDownloadSnapshot {
                task_id: task_id_clone.clone(),
                url: url_clone.clone(),
                title: title.to_string(),
                format: quality_clone.clone(),
                percent: pct,
                speed: speed.to_string(),
                eta: eta.to_string(),
                stage: stage.to_string(),
                started_at: started_at_iso.clone(),
            });
            if (pct - last_persisted_pct.get()).abs() >= 2.0 || pct >= 98.0 {
                last_persisted_pct.set(pct);
                crate::task_queue::update_task_progress(&app_clone, &task_id_clone, title, pct, speed, eta, stage);
            }
            let _ = app_clone.emit("video-download-progress", VideoDownloadProgressEvent {
                task_id: task_id_clone.clone(),
                url: url_clone.clone(),
                status: status_s.to_string(),
                percent: pct,
                speed: speed.to_string(),
                eta: eta.to_string(),
                downloaded_bytes: dl_bytes,
                total_bytes: tot_bytes,
                title: title.to_string(),
                stage: stage.to_string(),
            });
        };

        if let Some(hist_path) = history_file_path(&app_clone) {
            let initial_item = DownloadHistoryItem {
                id: task_id_clone.clone(),
                title: initial_title,
                url: url_clone.clone(),
                platform: classify_platform(&url_clone),
                format: quality_clone.clone(),
                file_path: String::new(),
                file_size_bytes: 0,
                thumbnail_url: thumb_url.clone(),
                status: "downloading".to_string(),
                downloaded_at: current_iso_timestamp(),
                error_message: None,
                file_size_display: Some("0 B".to_string()),
                duration_seconds: None,
                channel_name: None,
            };
            let _ = add_history_item_to_path(&hist_path, initial_item);
        }

        // Read stdout & stderr with lossy UTF-8 decoding so non-ASCII error lines are NEVER dropped
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();

        // Stderr collector thread
        let stderr_handle = std::thread::spawn(move || {
            let mut err_str = String::new();
            if let Some(err_pipe) = stderr {
                let mut reader = BufReader::new(err_pipe);
                let mut raw_buf = Vec::with_capacity(512);
                while let Some(line) = read_lossy_line(&mut reader, &mut raw_buf) {
                    err_str.push_str(&line);
                    err_str.push('\n');
                }
            }
            err_str
        });

        let mut stdout_error_lines = String::new();
        if let Some(out_pipe) = stdout {
            let mut reader = BufReader::new(out_pipe);
            let mut raw_buf = Vec::with_capacity(512);
            while let Some(line) = read_lossy_line(&mut reader, &mut raw_buf) {
                if is_task_cancelled(&task_id_clone) || is_task_paused(&task_id_clone) {
                    kill_process_tree(pid);
                    let _ = child.kill();
                    break;
                }

                let trimmed = line.trim();
                if trimmed.is_empty() {
                    continue;
                }
                if trimmed.starts_with("ERROR:") || trimmed.starts_with("[error]") {
                    stdout_error_lines.push_str(trimmed);
                    stdout_error_lines.push('\n');
                }

                // Parse progress template: download-progress:downloaded\ttotal\testimate\tpercent\tspeed\teta
                if let Some(rest) = trimmed.strip_prefix("download-progress:") {
                    let parts: Vec<&str> = rest.split('\t').collect();
                    if parts.len() >= 6 {
                        let downloaded: u64 = parts[0].parse().unwrap_or(0);
                        let total: u64 = parts[1].parse().unwrap_or_else(|_| parts[2].parse().unwrap_or(0));
                        let percent_raw = parts[3].trim().trim_end_matches('%');
                        let percent: f64 = percent_raw.parse().unwrap_or(0.0);
                        let speed = parts[4].trim().to_string();
                        let eta = parts[5].trim().to_string();
                        emit_dl_progress(percent, &speed, &eta, downloaded, total, &final_title, "downloading", "downloading");
                    }
                } else if let Some((pct, dl_speed, eta, dl_bytes, tot_bytes)) =
                    parse_aria2c_progress_line(trimmed)
                {
                    // aria2c live progress line (relayed by yt-dlp):
                    // `[#b2bf9c 147MiB/154MiB(95%) CN:13 DL:7.2MiB ETA:1s]`
                    // 06/12/2026 — 1.0.8.7: parsing lives in
                    // parse_aria2c_progress_line() so the torrent task reuses it.
                    emit_dl_progress(pct, &dl_speed, &eta, dl_bytes, tot_bytes, &final_title, "downloading (16x)", "downloading");
                } else if trimmed.starts_with("[download] Destination:") {
                    let dest = trimmed.trim_start_matches("[download] Destination:").trim();
                    final_file_path = dest.to_string();
                    if let Some(name) = Path::new(dest).file_stem() {
                        final_title = name.to_string_lossy().to_string();
                    }
                    emit_dl_progress(0.0, "0 KiB/s", "--:--", 0, 0, &final_title, "preparing", "downloading");
                } else if trimmed.starts_with("[info] Writing video subtitles to:") {
                    let dest = trimmed.trim_start_matches("[info] Writing video subtitles to:").trim();
                    final_file_path = dest.to_string();
                    if let Some(name) = Path::new(dest).file_stem() {
                        final_title = name.to_string_lossy().to_string();
                    }
                    emit_dl_progress(85.0, "0 KiB/s", "00:01", 0, 0, &final_title, "extracting_transcript", "downloading");
                } else if trimmed.starts_with("[ExtractAudio] Destination:") {
                    let dest = trimmed.trim_start_matches("[ExtractAudio] Destination:").trim();
                    final_file_path = dest.to_string();
                    if let Some(name) = Path::new(dest).file_stem() {
                        final_title = name.to_string_lossy().to_string();
                    }
                    emit_dl_progress(95.0, "0 KiB/s", "00:01", 0, 0, &final_title, "extracting_audio", "extracting_audio");
                } else if trimmed.contains("Merging formats into") {
                    let clean = trimmed.replace('\"', "");
                    if let Some(idx) = clean.find("Merging formats into ") {
                        let dest = clean[idx + 21..].trim();
                        final_file_path = dest.to_string();
                        if let Some(name) = Path::new(dest).file_stem() {
                            final_title = name.to_string_lossy().to_string();
                        }
                    }
                    emit_dl_progress(98.0, "0 KiB/s", "00:01", 0, 0, &final_title, "merging", "merging");
                } else if trimmed.starts_with("[download]") && trimmed.contains('%') {
                    // Fallback regex/simple token parsing for standard [download] lines
                    let tokens: Vec<&str> = trimmed.split_whitespace().collect();
                    if tokens.len() >= 2 {
                        if let Ok(p) = tokens[1].trim_end_matches('%').parse::<f64>() {
                            emit_dl_progress(
                                p,
                                tokens.get(6).unwrap_or(&"0 KiB/s"),
                                tokens.get(8).unwrap_or(&"--:--"),
                                0,
                                0,
                                &final_title,
                                "downloading",
                                "downloading",
                            );
                        }
                    }
                }
            }
        }

        let status = child.wait();
        unregister_task_pid(&task_id_clone);
        let mut stderr_output = stderr_handle.join().unwrap_or_default();
        if stderr_output.trim().is_empty() && !stdout_error_lines.trim().is_empty() {
            stderr_output = stdout_error_lines;
        }

        if is_task_paused(&task_id_clone) {
            crate::task_queue::set_task_status(&app_clone, &task_id_clone, "paused");
            let _ = app_clone.emit("video-download-paused", serde_json::json!({
                "task_id": task_id_clone
            }));
            return;
        }

        if is_task_cancelled(&task_id_clone) {
            crate::task_queue::remove_task(&app_clone, &task_id_clone);
            if let Some(hist_path) = history_file_path(&app_clone) {
                let cancelled_item = DownloadHistoryItem {
                    id: task_id_clone.clone(),
                    title: final_title,
                    url: url_clone,
                    platform: classify_platform(&request.url),
                    format: quality_clone,
                    file_path: String::new(),
                    file_size_bytes: 0,
                    thumbnail_url: thumb_url,
                    status: "cancelled".to_string(),
                    downloaded_at: current_iso_timestamp(),
                    error_message: Some("Download was cancelled by the user.".to_string()),
                    file_size_display: Some("0 B".to_string()),
                    duration_seconds: None,
                    channel_name: None,
                };
                let _ = add_history_item_to_path(&hist_path, cancelled_item);
            }
            unregister_cancelled_task(&task_id_clone);
            let _ = app_clone.emit("video-download-error", serde_json::json!({
                "task_id": task_id_clone,
                "error": "Download was cancelled by the user."
            }));
            return;
        }

        let exit_code = status.map(|s| s.code().unwrap_or(0)).unwrap_or(-1);
        let is_transcript_req = matches!(quality_clone.as_str(), "srt" | "txt" | "subtitles" | "transcript");
        let mut has_sub_file = false;

        // 1. For transcript/subtitle requests: collect and select best original language subtitle strictly inside `stage_dir_buf`
        if is_transcript_req {
            let mut sub_candidates: Vec<PathBuf> = Vec::new();
            if let Ok(entries) = std::fs::read_dir(&stage_dir_buf) {
                for entry in entries.flatten() {
                    let path = entry.path();
                    if path.is_file() {
                        let ext = path.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
                        if ext == "srt" || ext == "vtt" {
                            sub_candidates.push(path);
                        }
                    } else if path.is_dir() {
                        if let Ok(sub_entries) = std::fs::read_dir(&path) {
                            for sub_entry in sub_entries.flatten() {
                                let sub_path = sub_entry.path();
                                if sub_path.is_file() {
                                    let ext = sub_path.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
                                    if ext == "srt" || ext == "vtt" {
                                        sub_candidates.push(sub_path);
                                    }
                                }
                            }
                        }
                    }
                }
            }

            sub_candidates.sort_by_key(|cand| {
                let name = cand.file_name().and_then(|n| n.to_str()).unwrap_or("").to_ascii_lowercase();
                let ext = cand.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
                let mut score: i64 = 0;
                if name.contains("vi-orig") || name.contains(".vi.") {
                    score += 1000;
                } else if name.contains("en-orig") || name.contains(".en.") {
                    score += 900;
                } else if name.contains("-orig") {
                    score += 800;
                } else if ext == "srt" {
                    score += 500;
                } else if ext == "vtt" {
                    score += 300;
                }
                if let Ok(meta) = cand.metadata() {
                    if let Ok(m) = meta.modified() {
                        if let Ok(dur) = m.duration_since(UNIX_EPOCH) {
                            score += (dur.as_secs() % 100) as i64;
                        }
                    }
                }
                std::cmp::Reverse(score)
            });

            if let Some(best_sub) = sub_candidates.first().cloned() {
                for other in &sub_candidates[1..] {
                    let _ = std::fs::remove_file(other);
                }

                let mut current_sub = best_sub;
                let ext = current_sub.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
                if ext == "vtt" {
                    let srt_p = current_sub.with_extension("srt");
                    if let Some(ff) = &ffmpeg_bin {
                        let mut cmd = create_command(ff);
                        cmd.args(&[
                            "-y", "-hide_banner", "-loglevel", "error",
                            "-i", &current_sub.to_string_lossy(),
                            &srt_p.to_string_lossy(),
                        ]);
                        if let Ok(st) = cmd.status() {
                            if st.success() && srt_p.exists() {
                                let _ = std::fs::remove_file(&current_sub);
                                current_sub = srt_p;
                            }
                        }
                    }
                }

                if quality_clone == "txt" || quality_clone == "transcript" {
                    if let Ok(clean_txt) = convert_subtitles_to_clean_txt(&current_sub) {
                        let _ = std::fs::remove_file(&current_sub);
                        current_sub = clean_txt;
                    }
                } else {
                    let current_name = current_sub.file_name().and_then(|n| n.to_str()).unwrap_or("").to_string();
                    if current_name.contains("-orig.srt") || current_name.matches('.').count() >= 2 {
                        let stem_raw = current_name.trim_end_matches(".srt");
                        let clean_stem = if let Some(dot_idx) = stem_raw.rfind('.') {
                            let lang_tag = &stem_raw[dot_idx + 1..];
                            if lang_tag.len() <= 12 && lang_tag.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_') {
                                &stem_raw[..dot_idx]
                            } else {
                                stem_raw
                            }
                        } else {
                            stem_raw
                        };
                        let renamed_path = current_sub.with_file_name(format!("{clean_stem}.srt"));
                        if renamed_path != current_sub && std::fs::rename(&current_sub, &renamed_path).is_ok() {
                            current_sub = renamed_path;
                        }
                    }
                }

                if let Ok(moved_dest) = move_staged_to_target(&current_sub) {
                    final_file_path = moved_dest.to_string_lossy().to_string();
                    if let Some(stem) = moved_dest.file_stem() {
                        final_title = stem.to_string_lossy().to_string();
                    }
                    has_sub_file = true;
                }
            }
        }

        // 2. Move all completed media artifacts from isolated `stage_dir_buf` into `target_dir_buf`
        if !is_transcript_req {
            let mut staged_files: Vec<(PathBuf, SystemTime)> = Vec::new();
            let is_temp_part = |p: &Path| -> bool {
                let n = p.file_name().and_then(|s| s.to_str()).unwrap_or("").to_ascii_lowercase();
                n.ends_with(".part") || n.ends_with(".ytdl") || n.ends_with(".temp")
            };
            if let Ok(entries) = std::fs::read_dir(&stage_dir_buf) {
                for entry in entries.flatten() {
                    let path = entry.path();
                    if path.is_file() && !is_temp_part(&path) {
                        let m = path.metadata().and_then(|md| md.modified()).unwrap_or(UNIX_EPOCH);
                        staged_files.push((path, m));
                    } else if path.is_dir() {
                        if let Ok(sub_entries) = std::fs::read_dir(&path) {
                            for sub_entry in sub_entries.flatten() {
                                let sub_path = sub_entry.path();
                                if sub_path.is_file() && !is_temp_part(&sub_path) {
                                    let m = sub_path.metadata().and_then(|md| md.modified()).unwrap_or(UNIX_EPOCH);
                                    staged_files.push((sub_path, m));
                                }
                            }
                        }
                    }
                }
            }
            staged_files.sort_by_key(|(_, m)| *m);
            let mut latest_moved: Option<PathBuf> = None;
            for (sf, _) in staged_files {
                if let Ok(dest) = move_staged_to_target(&sf) {
                    latest_moved = Some(dest);
                }
            }
            if let Some(best_dest) = latest_moved {
                final_file_path = best_dest.to_string_lossy().to_string();
                if let Some(name) = best_dest.file_stem() {
                    final_title = name.to_string_lossy().to_string();
                }
            } else {
                final_file_path.clear();
            }
        }

        // 3. If transcript was requested but NO cloud subtitle file was found:
        // Run Whisper AI fallback using the actual video title (never `temp_audio.srt`)!
        if is_transcript_req && !has_sub_file {
            let _ = app_clone.emit("video-download-progress", VideoDownloadProgressEvent {
                task_id: task_id_clone.clone(),
                url: url_clone.clone(),
                status: "transcribing".to_string(),
                percent: 50.0,
                speed: "--".to_string(),
                eta: "--:--".to_string(),
                downloaded_bytes: 0,
                total_bytes: 0,
                title: final_title.clone(),
                stage: "Transcribing with Whisper AI...".to_string(),
            });

            let mut probe_cmd = create_ytdlp_command(&ytdlp_bin);
            probe_cmd.args([
                "--no-warnings",
                "--no-playlist",
                "--print",
                "%(title).85B [%(id)s]",
            ]);
            probe_cmd.args(cookies_args_for_url(
                &cookies_mode_thread,
                &cookies_browser_thread,
                &cookies_file_thread,
                &url_clone,
            ));
            probe_cmd.args(["--", &url_clone]);
            let probed_stem = probe_cmd
                .output()
                .ok()
                .filter(|o| o.status.success())
                .map(|o| String::from_utf8_lossy(&o.stdout).lines().next().unwrap_or("").trim().to_string())
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| {
                    if !final_title.starts_with("Downloading ") && !final_title.trim().is_empty() {
                        final_title.clone()
                    } else {
                        format!("transcript_{}", &task_id_clone)
                    }
                });
            let safe_stem: String = probed_stem
                .chars()
                .map(|c| if matches!(c, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*') || c.is_control() { '_' } else { c })
                .take(95)
                .collect::<String>()
                .trim()
                .trim_end_matches('.')
                .to_string();
            let safe_stem = if safe_stem.is_empty() {
                format!("transcript_{}", &task_id_clone)
            } else {
                safe_stem
            };

            let tmp_dir = stage_dir_buf.join("whisper_fallback");
            let _ = std::fs::create_dir_all(&tmp_dir);
            let tmp_audio_tpl = tmp_dir.join(format!("{safe_stem}.%(ext)s"));
            let mut audio_cmd = create_ytdlp_command(&ytdlp_bin);
            audio_cmd.args(&[
                "--no-warnings",
                "--no-playlist",
                "--newline",
                "-x",
                "--audio-format", "mp3",
                "--audio-quality", "9",
                "-o", &tmp_audio_tpl.to_string_lossy(),
            ]);
            audio_cmd.args(cookies_args_for_url(
                &cookies_mode_thread,
                &cookies_browser_thread,
                &cookies_file_thread,
                &url_clone,
            ));
            audio_cmd.args(["--", &url_clone]);
            let _ = audio_cmd.output();

            let mut downloaded_mp3 = tmp_dir.join(format!("{safe_stem}.mp3"));
            if !downloaded_mp3.exists() {
                if let Ok(entries) = std::fs::read_dir(&tmp_dir) {
                    for e in entries.flatten() {
                        let p = e.path();
                        if p.is_file() {
                            downloaded_mp3 = p;
                            break;
                        }
                    }
                }
            }

            if downloaded_mp3.exists() {
                let sub_target = if quality_clone == "txt" || quality_clone == "transcript" { "to_transcript" } else { "to_srt" };
                if let Ok(generated_path_str) = crate::ai_studio::run_ai_subtitle_task(&app_clone, &downloaded_mp3, sub_target) {
                    let gen_path = PathBuf::from(&generated_path_str);
                    if gen_path.exists() {
                        let out_ext = if quality_clone == "txt" || quality_clone == "transcript" { "txt" } else { "srt" };
                        let target_dest = target_dir_buf.join(format!("{safe_stem}.{out_ext}"));
                        if std::fs::rename(&gen_path, &target_dest).is_err() {
                            let _ = std::fs::copy(&gen_path, &target_dest);
                            let _ = std::fs::remove_file(&gen_path);
                        }
                        if target_dest.exists() {
                            final_file_path = target_dest.to_string_lossy().to_string();
                            final_title = safe_stem;
                            has_sub_file = true;
                        }
                    }
                }
            }
            let _ = std::fs::remove_dir_all(&tmp_dir);
        }

        // 4. Final plain-text (.txt) / VTT->SRT check on the moved destination file
        if is_transcript_req && has_sub_file && !final_file_path.is_empty() {
            let p = Path::new(&final_file_path);
            let ext = p.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();

            if quality_clone == "txt" || quality_clone == "transcript" {
                if ext == "srt" || ext == "vtt" {
                    if let Ok(clean_txt) = convert_subtitles_to_clean_txt(p) {
                        let _ = std::fs::remove_file(p);
                        final_file_path = clean_txt.to_string_lossy().to_string();
                        if let Some(name) = clean_txt.file_stem() {
                            final_title = name.to_string_lossy().to_string();
                        }
                    }
                }
            } else if quality_clone == "srt" || quality_clone == "subtitles" {
                if ext == "vtt" {
                    let srt_p = p.with_extension("srt");
                    if let Some(ff) = &ffmpeg_bin {
                        let mut cmd = create_command(ff);
                        cmd.args(&[
                            "-y", "-hide_banner", "-loglevel", "error",
                            "-i", &final_file_path,
                            &srt_p.to_string_lossy(),
                        ]);
                        if let Ok(st) = cmd.status() {
                            if st.success() && srt_p.exists() {
                                let _ = std::fs::remove_file(&final_file_path);
                                final_file_path = srt_p.to_string_lossy().to_string();
                                if let Some(name) = srt_p.file_stem() {
                                    final_title = name.to_string_lossy().to_string();
                                }
                            }
                        }
                    }
                }
            }
        }

        // 30/11/2026 — iQIYI integration: episodes yt-dlp skipped with
        // "No video formats found" are VIP-only, NOT failures. A playlist
        // where some episodes downloaded and the rest are VIP is a success
        // with skips (yt-dlp --ignore-errors already keeps going).
        let vip_skipped_ids = iqiyi_vip_skipped_ids(&stderr_output);
        let playlist_partial_ok = !is_transcript_req
            && !final_file_path.is_empty()
            && Path::new(&final_file_path).exists()
            && is_channel_or_playlist_url(&url_clone)
            && !vip_skipped_ids.is_empty();
        let is_success = (!is_transcript_req && exit_code == 0 && !final_file_path.is_empty() && Path::new(&final_file_path).exists())
            || (is_transcript_req && has_sub_file && !final_file_path.is_empty() && Path::new(&final_file_path).exists())
            || playlist_partial_ok;

        if is_success {
            let file_size_bytes = if !final_file_path.is_empty() {
                std::fs::metadata(&final_file_path).map(|m| m.len()).unwrap_or(0)
            } else {
                0
            };

            let completed_item = DownloadHistoryItem {
                id: task_id_clone.clone(),
                title: final_title.clone(),
                url: url_clone.clone(),
                platform: classify_platform(&url_clone),
                format: quality_clone,
                file_path: final_file_path.clone(),
                file_size_bytes,
                thumbnail_url: thumb_url,
                status: "completed".to_string(),
                downloaded_at: current_iso_timestamp(),
                error_message: None,
                file_size_display: Some(format_size_display(file_size_bytes)),
                duration_seconds: None,
                channel_name: None,
            };

            if let Some(hist_path) = history_file_path(&app_clone) {
                let _ = add_history_item_to_path(&hist_path, completed_item.clone());
            }

            let _ = app_clone.emit("video-download-complete", serde_json::json!({
                "task_id": task_id_clone,
                "item": completed_item,
                // 30/11/2026 — iQIYI: VIP episodes skipped (not failures).
                "vip_skipped": vip_skipped_ids.len(),
                "vip_skipped_ids": vip_skipped_ids
            }));
            crate::task_queue::remove_task(&app_clone, &task_id_clone);
        } else {
            crate::task_queue::remove_task(&app_clone, &task_id_clone);
            let (err_cat, err_msg) = classify_yt_dlp_error_with_cookies(
                &stderr_output,
                exit_code,
                &cookies_mode_thread,
                &cookies_browser_thread,
            );
            let failed_item = DownloadHistoryItem {
                id: task_id_clone.clone(),
                title: final_title,
                url: url_clone,
                platform: classify_platform(&request.url),
                format: quality_clone,
                file_path: String::new(),
                file_size_bytes: 0,
                thumbnail_url: thumb_url,
                status: "failed".to_string(),
                downloaded_at: current_iso_timestamp(),
                error_message: Some(format!("{err_cat}: {err_msg}")),
                file_size_display: Some("0 B".to_string()),
                duration_seconds: None,
                channel_name: None,
            };

            if let Some(hist_path) = history_file_path(&app_clone) {
                let _ = add_history_item_to_path(&hist_path, failed_item);
            }

            let _ = app_clone.emit("video-download-error", serde_json::json!({
                "task_id": task_id_clone,
                "error": err_msg
            }));
        }
    });

    Ok(task_id)
}

// ---------------------------------------------------------------------------
// Unit Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_platform_classification() {
        assert_eq!(classify_platform("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), "youtube");
        assert_eq!(classify_platform("https://youtu.be/dQw4w9WgXcQ"), "youtube");
        assert_eq!(classify_platform("https://www.youtube.com/shorts/abcd1234efg"), "youtube");
        assert_eq!(classify_platform("https://www.tiktok.com/@user/video/71234567890"), "tiktok");
        assert_eq!(classify_platform("https://www.facebook.com/watch/?v=123456789"), "facebook");
        assert_eq!(classify_platform("https://fb.watch/abcd/"), "facebook");
        assert_eq!(classify_platform("https://www.instagram.com/reel/C-xyz123abc/"), "instagram");
        assert_eq!(classify_platform("https://twitter.com/user/status/123456789"), "twitter");
        assert_eq!(classify_platform("https://x.com/user/status/123456789"), "twitter");
        assert_eq!(classify_platform("https://example.com/other"), "other");
    }

    #[test]
    fn test_url_validity() {
        assert!(is_valid_video_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"));
        assert!(is_valid_video_url("https://www.tiktok.com/@user/video/12345"));
        assert!(!is_valid_video_url("not a url"));
        assert!(!is_valid_video_url("ftp://example.com/video.mp4"));
        assert!(!is_valid_video_url("https://github.com/rust-lang/rust"));
    }

    #[test]
    fn test_channel_playlist_detection() {
        assert!(is_channel_or_playlist_url("https://www.youtube.com/playlist?list=PLrAXtmErZgOdP"));
        assert!(is_channel_or_playlist_url("https://www.youtube.com/@mkbhd"));
        assert!(is_channel_or_playlist_url("https://www.youtube.com/channel/UCBJycsmduvYEL83R_U4JriQ"));
        assert!(!is_channel_or_playlist_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"));
    }

    #[test]
    fn test_build_ytdlp_args_best() {
        let args = build_ytdlp_args(
            "https://youtu.be/dQw4w9WgXcQ",
            "best",
            "C:/Downloads",
            None,
            false,
            Some(Path::new("C:/Tools/ffmpeg.exe")),
        );
        assert!(args.contains(&"-f".to_string()));
        assert!(args.contains(&"bestvideo+bestaudio/best".to_string()));
        assert!(args.contains(&"--merge-output-format".to_string()));
        assert!(args.contains(&"mp4".to_string()));
        assert!(args.contains(&"--ffmpeg-location".to_string()));
        assert!(args.contains(&"C:/Tools/ffmpeg.exe".to_string()));
        assert!(args.contains(&"--no-playlist".to_string()));
        assert!(args.contains(&"--".to_string()));
        assert_eq!(args.last().unwrap(), "https://youtu.be/dQw4w9WgXcQ");
        assert_eq!(args[args.len() - 2], "--");
    }

    #[test]
    fn test_build_ytdlp_args_720p() {
        let args = build_ytdlp_args(
            "https://youtu.be/dQw4w9WgXcQ",
            "720p",
            "C:/Downloads",
            None,
            false,
            None,
        );
        assert!(args.contains(&"bestvideo[height<=720]+bestaudio/best[height<=720]".to_string()));
    }

    #[test]
    fn test_build_ytdlp_args_mp3() {
        let args = build_ytdlp_args(
            "https://youtu.be/dQw4w9WgXcQ",
            "mp3",
            "C:/Downloads",
            None,
            true, // embed_subtitles should be skipped for mp3
            None,
        );
        assert!(args.contains(&"-x".to_string()));
        assert!(args.contains(&"--audio-format".to_string()));
        assert!(args.contains(&"mp3".to_string()));
        assert!(!args.contains(&"--embed-subs".to_string()));
    }

    #[test]
    fn test_build_ytdlp_args_srt() {
        let args = build_ytdlp_args(
            "https://youtu.be/dQw4w9WgXcQ",
            "srt",
            "C:/Downloads",
            None,
            false,
            None,
        );
        assert!(args.contains(&"--skip-download".to_string()));
        assert!(args.contains(&"--write-subs".to_string()));
        assert!(args.contains(&"--write-auto-subs".to_string()));
        assert!(args.contains(&"--convert-subs".to_string()));
        assert!(args.contains(&"srt".to_string()));
        assert!(args.contains(&"--no-abort-on-error".to_string()));
        assert!(!args.contains(&"--compat-options".to_string()));
    }

    #[test]
    fn test_build_ytdlp_args_txt() {
        let args = build_ytdlp_args(
            "https://youtu.be/dQw4w9WgXcQ",
            "txt",
            "C:/Downloads",
            None,
            false,
            None,
        );
        assert!(args.contains(&"--skip-download".to_string()));
        assert!(args.contains(&"--write-subs".to_string()));
        assert!(args.contains(&"--write-auto-subs".to_string()));
        assert!(args.contains(&"--convert-subs".to_string()));
        assert!(args.contains(&"--no-abort-on-error".to_string()));
    }

    #[test]
    fn test_build_ytdlp_args_channel_limit() {
        let args = build_ytdlp_args(
            "https://www.youtube.com/@mkbhd",
            "best",
            "C:/Downloads",
            Some(10),
            false,
            None,
        );
        assert!(args.contains(&"--playlist-end".to_string()));
        assert!(args.contains(&"10".to_string()));
    }

    #[test]
    fn test_tiktok_watermarkless_arg() {
        let args = build_ytdlp_args(
            "https://www.tiktok.com/@user/video/71234567890",
            "best",
            "C:/Downloads",
            None,
            false,
            None,
        );
        assert!(args.contains(&"--impersonate".to_string()));
        assert!(args.contains(&"chrome".to_string()));
        assert!(args.contains(&"--extractor-args".to_string()));
        assert!(args.contains(&"tiktok:api_hostname=api22-normal-c-useast2a.tiktokv.com".to_string()));
        assert!(args.contains(&"--ignore-errors".to_string()));
    }

    #[test]
    fn test_tiktok_channel_args_no_restrictive_api_hostname() {
        let args = build_ytdlp_args(
            "https://www.tiktok.com/@creator",
            "best",
            "C:/Downloads",
            None,
            false,
            None,
        );
        assert!(args.contains(&"--impersonate".to_string()));
        assert!(args.contains(&"chrome".to_string()));
        assert!(!args.contains(&"--extractor-args".to_string()));
    }

    #[test]
    fn test_normalize_channel_url() {
        assert_eq!(
            normalize_channel_url("https://www.youtube.com/@mkbhd"),
            "https://www.youtube.com/@mkbhd/videos"
        );
        assert_eq!(
            normalize_channel_url("https://www.youtube.com/@mkbhd/"),
            "https://www.youtube.com/@mkbhd/videos"
        );
        assert_eq!(
            normalize_channel_url("https://www.youtube.com/@mkbhd/shorts"),
            "https://www.youtube.com/@mkbhd/shorts"
        );
        assert_eq!(
            normalize_channel_url("https://www.youtube.com/watch?v=123"),
            "https://www.youtube.com/watch?v=123"
        );
    }

    #[test]
    fn test_error_classification() {
        let (cat, msg) = classify_yt_dlp_error("ERROR: ffprobe and ffmpeg not found", 1);
        assert_eq!(cat, "MissingFfmpeg");
        assert!(msg.contains("FFmpeg is required"));

        let (cat, msg) = classify_yt_dlp_error("ERROR: Video unavailable. This video is private", 1);
        assert_eq!(cat, "VideoUnavailable");
        assert!(msg.contains("private"));
    }

    #[test]
    fn test_format_size_display() {
        assert_eq!(format_size_display(500), "500 B");
        assert_eq!(format_size_display(1024), "1 KB");
        assert_eq!(format_size_display(10 * 1024 * 1024), "10.0 MB");
        assert_eq!(format_size_display(2 * 1024 * 1024 * 1024), "2.00 GB");
    }

    #[test]
    fn test_iso_timestamp_format() {
        let ts = current_iso_timestamp();
        assert_eq!(ts.len(), 20); // "YYYY-MM-DDTHH:MM:SSZ"
        assert!(ts.ends_with('Z'));
        assert_eq!(&ts[10..11], "T");
    }

    #[test]
    fn test_history_atomic_crud() {
        let temp_dir = std::env::temp_dir().join(format!("pizza_test_hist_{}", std::process::id()));
        let _ = std::fs::create_dir_all(&temp_dir);
        let hist_path = temp_dir.join("downloads_history.json");

        let item1 = DownloadHistoryItem {
            id: "dl_1".to_string(),
            title: "Test Video 1".to_string(),
            url: "https://youtu.be/abc".to_string(),
            platform: "youtube".to_string(),
            format: "best".to_string(),
            file_path: temp_dir.join("video1.mp4").to_string_lossy().to_string(),
            file_size_bytes: 1024,
            thumbnail_url: None,
            status: "completed".to_string(),
            downloaded_at: current_iso_timestamp(),
            error_message: None,
            file_size_display: Some("1 KB".to_string()),
            duration_seconds: None,
            channel_name: None,
        };

        // Add item
        assert!(add_history_item_to_path(&hist_path, item1.clone()).is_ok());
        let loaded = load_history_from_path(&hist_path);
        assert_eq!(loaded.len(), 1);
        assert_eq!(loaded[0].id, "dl_1");

        // Add second item (must be prepended)
        let mut item2 = item1.clone();
        item2.id = "dl_2".to_string();
        item2.title = "Test Video 2".to_string();
        assert!(add_history_item_to_path(&hist_path, item2).is_ok());

        let loaded2 = load_history_from_path(&hist_path);
        assert_eq!(loaded2.len(), 2);
        assert_eq!(loaded2[0].id, "dl_2"); // Most recent first!

        // Delete item
        assert_eq!(delete_history_item_from_path(&hist_path, "dl_1", false), Ok(true));
        let loaded3 = load_history_from_path(&hist_path);
        assert_eq!(loaded3.len(), 1);
        assert_eq!(loaded3[0].id, "dl_2");

        // Clear history
        assert!(clear_history_from_path(&hist_path).is_ok());
        assert_eq!(load_history_from_path(&hist_path).len(), 0);

        let _ = std::fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_corrupt_history_backup_preserved() {
        let temp_dir = std::env::temp_dir().join(format!("pizza_test_corrupt_{}", std::process::id()));
        let _ = std::fs::create_dir_all(&temp_dir);
        let hist_path = temp_dir.join("downloads_history.json");
        let corrupt_bak_path = hist_path.with_extension("json.corrupt.bak");

        std::fs::write(&hist_path, "not valid json content").unwrap();
        let loaded = load_history_from_path(&hist_path);
        assert_eq!(loaded.len(), 0);
        assert!(corrupt_bak_path.exists(), "Corrupt backup file must be created on invalid JSON");
        let bak_content = std::fs::read_to_string(&corrupt_bak_path).unwrap();
        assert_eq!(bak_content, "not valid json content");

        let _ = std::fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_cancelled_tasks_registry() {
        let task_id = "test_cancel_cleanup";
        if let Ok(mut set) = CANCELLED_TASKS.lock() {
            set.insert(task_id.to_string());
        }
        assert!(is_task_cancelled(task_id));
        unregister_cancelled_task(task_id);
        assert!(!is_task_cancelled(task_id));
    }

    #[test]
    fn test_canonicalize_and_redirect_detection() {
        assert!(is_valid_video_url("https://www.facebook.com/share/v/1E6KTeKEji/"));
        assert!(needs_redirect_resolution("https://www.facebook.com/share/v/1E6KTeKEji/"));
        assert!(needs_redirect_resolution("https://fb.watch/abcd123/"));
        assert!(needs_redirect_resolution("https://vt.tiktok.com/ZSjX123/"));
        assert!(!needs_redirect_resolution("https://www.facebook.com/reel/1373704878013317"));

        assert_eq!(
            canonicalize_video_url("https://www.facebook.com/reel/1373704878013317/?rdid=bcgHkZcsK5ks67Rf&share_url=https%3A%2F%2Fwww.facebook.com%2Fshare%2Fv%2F1E6KTeKEji%2F"),
            "https://www.facebook.com/reel/1373704878013317"
        );
        assert_eq!(
            canonicalize_video_url("https://m.facebook.com/watch/?v=1373704878013317&_rdr"),
            "https://www.facebook.com/watch/?v=1373704878013317"
        );
        assert_eq!(
            canonicalize_video_url("https://www.facebook.com/login/?next=https%3A%2F%2Fwww.facebook.com%2Freel%2F1373704878013317%2F%3Frdid%3Dxyz"),
            "https://www.facebook.com/reel/1373704878013317"
        );
        assert_eq!(
            extract_first_http_url("Xem video này nhé https://www.facebook.com/share/v/1E6KTeKEji/ hay lắm!").as_deref(),
            Some("https://www.facebook.com/share/v/1E6KTeKEji/")
        );
    }

    #[test]
    fn test_filename_trim_in_ytdlp_args() {
        let args = build_ytdlp_args(
            "https://www.facebook.com/reel/1373704878013317",
            "best",
            "C:/Downloads",
            None,
            false,
            None,
        );
        assert!(args.contains(&"--trim-filenames".to_string()));
        assert!(args.contains(&"140".to_string()));
        assert!(args.contains(&"C:/Downloads/%(title).85B [%(id)s].%(ext)s".to_string()));
    }

    #[test]
    fn test_live_facebook_share_redirect_resolution() {
        let resolved = resolve_and_clean_video_url("https://www.facebook.com/share/v/1E6KTeKEji/");
        assert_eq!(resolved, "https://www.facebook.com/reel/1373704878013317");
    }

    #[test]
    fn test_high_speed_concurrency_args() {
        let video_args = build_ytdlp_args("https://youtu.be/dQw4w9WgXcQ", "best", "C:/Downloads", None, false, None);
        assert!(video_args.contains(&"--concurrent-fragments".to_string()));
        assert!(video_args.contains(&"12".to_string()));
        assert!(video_args.contains(&"--http-chunk-size".to_string()));
        assert!(video_args.contains(&"10M".to_string()));

        let srt_args = build_ytdlp_args("https://youtu.be/dQw4w9WgXcQ", "srt", "C:/Downloads", None, false, None);
        assert!(!srt_args.contains(&"--concurrent-fragments".to_string()));
    }

    // --- iQIYI (iq.com) integration — 30/11/2026, Ken order ---

    #[test]
    fn test_iqiyi_platform_classification() {
        assert_eq!(
            classify_platform("https://www.iq.com/play/key-to-the-phoenix-heart-episode-1-1fkwu7785kk"),
            "iqiyi"
        );
        assert_eq!(
            classify_platform("https://www.iq.com/album/key-to-the-phoenix-heart-2026-25lwyc1zim1"),
            "iqiyi"
        );
        assert!(is_valid_video_url("https://www.iq.com/play/key-to-the-phoenix-heart-episode-1-1fkwu7785kk"));
        assert!(is_iqiyi_url("https://www.iq.com/play/abc123"));
        assert!(is_iqiyi_album_url("https://www.iq.com/album/key-to-the-phoenix-heart-2026-25lwyc1zim1"));
        assert!(!is_iqiyi_album_url("https://www.iq.com/play/abc123"));
    }

    #[test]
    fn test_iqiyi_album_is_playlist_single_episode_is_not() {
        assert!(is_channel_or_playlist_url(
            "https://www.iq.com/album/key-to-the-phoenix-heart-2026-25lwyc1zim1"
        ));
        assert!(!is_channel_or_playlist_url(
            "https://www.iq.com/play/key-to-the-phoenix-heart-episode-1-1fkwu7785kk"
        ));
        // Album downloads must NOT get --no-playlist; single episodes must.
        let album_args = build_ytdlp_args(
            "https://www.iq.com/album/key-to-the-phoenix-heart-2026-25lwyc1zim1",
            "best",
            "C:/Downloads",
            None,
            false,
            None,
        );
        assert!(!album_args.contains(&"--no-playlist".to_string()));
        let ep_args = build_ytdlp_args(
            "https://www.iq.com/play/key-to-the-phoenix-heart-episode-1-1fkwu7785kk",
            "best",
            "C:/Downloads",
            None,
            false,
            None,
        );
        assert!(ep_args.contains(&"--no-playlist".to_string()));
    }

    #[test]
    fn test_parse_iqiyi_flat_playlist_json() {
        let fixture = r#"{"id": "25lwyc1zim1", "title": "Key to the Phoenix Heart",
            "entries": [
                {"id": "1fkwu7785kk", "title": "第1集", "url": "https://www.iq.com/play/key-to-the-phoenix-heart-episode-1-1fkwu7785kk?lang=en_us"},
                {"id": "1qvi110na9o", "title": "第6集", "url": "https://www.iq.com/play/key-to-the-phoenix-heart-episode-6-1qvi110na9o?lang=en_us"},
                {"id": "25z5h9gluqc", "title": "第7集", "url": "https://www.iq.com/play/key-to-the-phoenix-heart-episode-7-25z5h9gluqc?lang=en_us"}
            ]}"#;
        let eps = parse_iqiyi_flat_playlist_json(fixture).expect("fixture must parse");
        assert_eq!(eps.len(), 3);
        assert_eq!(eps[0].index, 1);
        assert_eq!(eps[0].id, "1fkwu7785kk");
        assert_eq!(eps[1].id, "1qvi110na9o");
        assert_eq!(eps[2].index, 3);
        assert!(eps.iter().all(|e| !e.vip), "flat-playlist carries no VIP flag; probing sets it");
        // Single-video shape (one /play/ link) parses to a 1-episode list.
        let single = r#"{"id": "1fkwu7785kk", "title": "第1集", "webpage_url": "https://www.iq.com/play/abc"}"#;
        let one = parse_iqiyi_flat_playlist_json(single).expect("single must parse");
        assert_eq!(one.len(), 1);
        assert_eq!(one[0].id, "1fkwu7785kk");
        assert!(parse_iqiyi_flat_playlist_json("{}").is_err());
    }

    #[test]
    fn test_iqiyi_vip_error_classification() {
        // VIP / preview-only episode: labelled IqiyiVip, NOT a generic failure.
        let (cat, msg) = classify_yt_dlp_error(
            "ERROR: [iq.com] 25z5h9gluqc: No video formats found!",
            1,
        );
        assert_eq!(cat, "IqiyiVip");
        assert!(msg.contains("VIP"));
        // Same text without the iq.com marker is not an iQIYI VIP case.
        let (cat2, _) = classify_yt_dlp_error("ERROR: No video formats found!", 1);
        assert_ne!(cat2, "IqiyiVip");
        // Missing PhantomJS gets its own clear category (Ken's exact error 30/11).
        let (cat3, msg3) = classify_yt_dlp_error(
            "ERROR: [iq.com] 1fkwu7785kk: PhantomJS not found, Please download it",
            1,
        );
        assert_eq!(cat3, "MissingPhantomJS");
        assert!(msg3.contains("PhantomJS"));
    }

    #[test]
    fn test_iqiyi_vip_skipped_ids() {
        let stderr = "ERROR: [iq.com] 1fkwu7785kk: Downloading webpage\n\
                      [download] Downloading video 1 of 28\n\
                      ERROR: [iq.com] 1qvi110na9o: No video formats found!\n\
                      ERROR: [iq.com] 25z5h9gluqc: No video formats found!\n\
                      ERROR: [iq.com] 1qvi110na9o: No video formats found!";
        let ids = iqiyi_vip_skipped_ids(stderr);
        assert_eq!(ids, vec!["1qvi110na9o".to_string(), "25z5h9gluqc".to_string()]);
        assert!(iqiyi_vip_skipped_ids("all good, no errors").is_empty());
    }

    // --- 1.0.8.2 (30/11/2026): PhantomJS resolve + choke-point regression ---

    #[test]
    fn test_find_phantomjs_in_dir() {
        // The 1.0.8.1 bug: resolve silently returned None at runtime although
        // phantomjs.exe ships next to the app exe. The rule itself (a file
        // next to the exe resolves) must hold against a temp dir.
        let base = std::env::temp_dir().join(format!("pizza-phantomjs-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(&base).unwrap();
        assert!(find_phantomjs_in_dir(&base).is_none());
        std::fs::write(base.join("phantomjs.exe"), b"MZ fake").unwrap();
        let found = find_phantomjs_in_dir(&base).expect("bundled exe must resolve");
        assert_eq!(found, base.join("phantomjs.exe"));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn test_child_path_with_dirs_prepends() {
        // The child PATH for a yt-dlp spawn must start with the PhantomJS
        // dir — this is the mechanism iq.com downloads depend on.
        let dir = PathBuf::from(if cfg!(windows) {
            r"C:\Tools\PhantomJS"
        } else {
            "/opt/pizza/phantomjs"
        });
        let joined = child_path_with_dirs(std::slice::from_ref(&dir));
        let joined_str = joined.to_string_lossy().to_string();
        assert!(
            joined_str
                .to_lowercase()
                .starts_with(&dir.to_string_lossy().to_lowercase()),
            "phantomjs dir must be first on child PATH: {joined_str}"
        );
        // Empty extra dirs leave PATH untouched.
        let unchanged = child_path_with_dirs(&[]);
        assert_eq!(unchanged, std::env::var_os("PATH").unwrap_or_default());
    }

    #[test]
    fn test_missing_phantomjs_message_names_checked_dirs() {
        // Ken's 1.0.8.1 toast blamed the app version while he was already on
        // the latest version. The message must name what was checked instead.
        let (cat, msg) = classify_yt_dlp_error(
            "ERROR: [iq.com] 1fkwu7785kk: PhantomJS not found, Please download it",
            1,
        );
        assert_eq!(cat, "MissingPhantomJS");
        assert!(msg.contains("PhantomJS"));
        assert!(
            !msg.to_lowercase().contains("update to the latest version"),
            "message must not blame the version: {msg}"
        );
        assert!(
            msg.contains("app folder") || msg.contains("PATH"),
            "message must name checked locations: {msg}"
        );
    }

    #[test]
    fn test_filter_iqiyi_episode_urls() {
        // Picker selection: only iq.com /play/ episode links survive; album
        // links, other platforms and blanks are dropped; capped at 64.
        let urls = vec![
            "https://www.iq.com/play/key-to-the-phoenix-heart-episode-1-1fkwu7785kk".to_string(),
            "https://www.iq.com/album/key-to-the-phoenix-heart-2026-25lwyc1zim1".to_string(),
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ".to_string(),
            "   ".to_string(),
            "https://www.iq.com/play/abc123".to_string(),
        ];
        let kept = filter_iqiyi_episode_urls(urls);
        assert_eq!(kept.len(), 2);
        assert!(kept[0].contains("1fkwu7785kk"));
        assert!(kept[1].contains("abc123"));
        let many: Vec<String> = (0..100)
            .map(|i| format!("https://www.iq.com/play/ep{i}"))
            .collect();
        assert_eq!(filter_iqiyi_episode_urls(many).len(), 64);
    }

    #[test]
    #[cfg(windows)]
    fn test_is_in_windows_apps() {
        // 30/11/2026 — 1.0.8.2 root cause: packaged copies are not executable
        // by unpackaged children, so the path test must spot them exactly.
        assert!(is_in_windows_apps(Path::new(
            r"C:\Program Files\WindowsApps\Neeflow.Pizza-Converter_1.0.8.1_x64__x\phantomjs.exe"
        )));
        assert!(is_in_windows_apps(Path::new(
            r"C:\Program Files (x86)\WindowsApps\foo\phantomjs.exe"
        )));
        assert!(!is_in_windows_apps(Path::new(
            r"C:\Users\Ken Dao\AppData\Local\Pizza Converter\bin\phantomjs.exe"
        )));
        assert!(!is_in_windows_apps(Path::new(
            r"C:\Users\Ken Dao\Desktop\Antigravity Project\Pizza-Converter\tools\phantomjs.exe"
        )));
        assert!(!is_in_windows_apps(Path::new("/usr/local/bin/phantomjs")));
    }

    #[test]
    #[cfg(windows)]
    fn test_copy_phantomjs_for_runtime() {
        // First call copies; second call reuses the copy (same size).
        let src_dir = std::env::temp_dir().join("pizza_test_ph_src");
        let dst_dir = std::env::temp_dir().join("pizza_test_ph_dst");
        let _ = std::fs::remove_dir_all(&src_dir);
        let _ = std::fs::remove_dir_all(&dst_dir);
        std::fs::create_dir_all(&src_dir).unwrap();
        let src = src_dir.join("phantomjs.exe");
        std::fs::write(&src, b"MZ fake phantomjs").unwrap();
        let copied = copy_phantomjs_for_runtime(&src, &dst_dir).expect("copy works");
        assert_eq!(copied, dst_dir.join("phantomjs.exe"));
        assert_eq!(std::fs::read(&copied).unwrap(), b"MZ fake phantomjs");
        let copied2 = copy_phantomjs_for_runtime(&src, &dst_dir).expect("reuse works");
        assert_eq!(copied2, copied);
        let _ = std::fs::remove_dir_all(&src_dir);
        let _ = std::fs::remove_dir_all(&dst_dir);
    }

    // ------------------------------------------------------------------
    // Torrent / Magnet via aria2c — 06/12/2026, 1.0.8.7 (Ken order)
    // ------------------------------------------------------------------

    #[test]
    fn test_classify_torrent_input_magnet() {
        assert_eq!(
            classify_torrent_input("magnet:?xt=urn:btih:ABCDEF1234567890ABCDEF1234567890ABCDEF12&dn=Ubuntu"),
            Some(TorrentKind::Magnet)
        );
        // Uppercase scheme / param still matches.
        assert_eq!(
            classify_torrent_input("MAGNET:?XT=URN:BTIH:abcdef1234567890"),
            Some(TorrentKind::Magnet)
        );
        // Magnet without an info-hash is not a torrent.
        assert_eq!(classify_torrent_input("magnet:?dn=NoHash"), None);
        assert_eq!(classify_torrent_input("magnet:?"), None);
    }

    #[test]
    fn test_classify_torrent_input_torrent_file() {
        assert_eq!(
            classify_torrent_input("https://releases.ubuntu.com/24.04/ubuntu-24.04.3-desktop-amd64.iso.torrent"),
            Some(TorrentKind::TorrentFile)
        );
        // Query string after .torrent still matches.
        assert_eq!(
            classify_torrent_input("https://example.com/x.torrent?token=abc&dl=1"),
            Some(TorrentKind::TorrentFile)
        );
        // Real local .torrent file.
        let dir = std::env::temp_dir().join("pizza_test_torrent_cls");
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let f = dir.join("movie.torrent");
        std::fs::write(&f, b"d8:announce0e").unwrap();
        assert_eq!(
            classify_torrent_input(f.to_str().unwrap()),
            Some(TorrentKind::TorrentFile)
        );
        let _ = std::fs::remove_dir_all(&dir);
        // Bare word ending in .torrent with no scheme and no file: not a download.
        assert_eq!(classify_torrent_input("something.torrent"), None);
    }

    #[test]
    fn test_classify_torrent_input_negative() {
        // Ordinary video URLs must NOT route to aria2c.
        assert_eq!(
            classify_torrent_input("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            None
        );
        assert_eq!(
            classify_torrent_input("https://www.iq.com/play/1fkwu7785kk"),
            None
        );
        assert_eq!(classify_torrent_input("hello world"), None);
        assert_eq!(classify_torrent_input(""), None);
        assert_eq!(classify_torrent_input("   "), None);
    }

    #[test]
    fn test_torrent_display_name() {
        assert_eq!(
            torrent_display_name("magnet:?xt=urn:btih:ABCDEF1234567890&dn=Ubuntu%2024.04%20Desktop&tr=udp%3A%2F%2Ftracker"),
            "Ubuntu 24.04 Desktop"
        );
        assert_eq!(
            torrent_display_name("magnet:?xt=urn:btih:ABCDEF1234567890ABCDEF12"),
            "magnet btih:ABCDEF1234"
        );
        assert_eq!(
            torrent_display_name("https://example.com/ubuntu-24.04.3-desktop-amd64.iso.torrent"),
            "ubuntu-24.04.3-desktop-amd64.iso"
        );
        assert_eq!(
            torrent_display_name("https://example.com/x.torrent?token=1"),
            "x"
        );
    }

    #[test]
    fn test_parse_aria2c_size() {
        assert_eq!(parse_aria2c_size("147MiB"), Some(147 * 1024 * 1024));
        assert_eq!(parse_aria2c_size("2.3GiB"), Some((2.3 * 1024.0 * 1024.0 * 1024.0) as u64));
        assert_eq!(parse_aria2c_size("512KiB"), Some(512 * 1024));
        assert_eq!(parse_aria2c_size("123"), Some(123));
        assert_eq!(parse_aria2c_size("1.5TiB"), Some((1.5 * 1024.0f64.powi(4)) as u64));
        assert_eq!(parse_aria2c_size(""), None);
        assert_eq!(parse_aria2c_size("abc"), None);
    }

    #[test]
    fn test_parse_aria2c_progress_line() {
        let (pct, speed, eta, dl, tot) =
            parse_aria2c_progress_line("[#b2bf9c 147MiB/154MiB(95%) CN:13 DL:7.2MiB ETA:1s]")
                .expect("parses");
        assert!((pct - 95.0).abs() < f64::EPSILON);
        assert_eq!(speed, "7.2MiB/s");
        assert_eq!(eta, "1s");
        assert_eq!(dl, 147 * 1024 * 1024);
        assert_eq!(tot, 154 * 1024 * 1024);
        // Non-progress lines return None.
        assert!(parse_aria2c_progress_line("[#b2bf9c 0B/154MiB CN:0]").is_none());
        assert!(parse_aria2c_progress_line("Download Results:").is_none());
        assert!(parse_aria2c_progress_line("").is_none());
    }

    #[test]
    fn test_build_aria2c_torrent_args() {
        let stage = Path::new(r"C:\Users\Ken Dao\AppData\Local\Temp\pz_dl\abc123");
        let args = build_aria2c_torrent_args(
            "magnet:?xt=urn:btih:ABCDEF1234567890",
            stage,
        );
        assert!(args.iter().any(|a| a == "--seed-time=0"), "no seeding after download");
        assert!(args.iter().any(|a| a == "--summary-interval=1"));
        assert!(args.iter().any(|a| a == "--file-allocation=none"));
        assert!(args.iter().any(|a| a == "--bt-max-peers=55"));
        assert!(args.iter().any(|a| a == "--allow-overwrite=true"));
        // 06/12/2026: PC has no IPv6 default route; without this flag
        // aria2c aborts with "unreachable network" instead of using IPv4.
        assert!(args.iter().any(|a| a == "--disable-ipv6"));
        assert!(args.iter().any(|a| a.starts_with("--dir=")));
        // 06/12/2026 — 1.0.8.11: DHT entry point (bootstrap never fires
        // without it on this PC) + default trackers on the bare magnet.
        assert!(args
            .iter()
            .any(|a| a == "--dht-entry-point=router.bittorrent.com:6881"));
        let last = args.last().unwrap();
        assert!(last.starts_with("magnet:?xt=urn:btih:ABCDEF1234567890"));
        assert!(last.contains("&tr=udp://tracker.opentrackr.org:1337/announce"));
    }

    #[test]
    fn test_magnet_with_default_trackers() {
        // 06/12/2026 — 1.0.8.11: bare magnet gains default trackers; a
        // magnet that already has tr= is untouched, as are .torrent URLs.
        let bare = "magnet:?xt=urn:btih:ABCDEF1234567890&dn=Test";
        let with_tr = format!("{bare}&tr=https://torrent.ubuntu.com/announce");
        assert_eq!(magnet_with_default_trackers(&with_tr), with_tr);
        assert_eq!(
            magnet_with_default_trackers("https://example.com/x.torrent"),
            "https://example.com/x.torrent"
        );
        let out = magnet_with_default_trackers(bare);
        assert!(out.starts_with(bare));
        for tr in DEFAULT_MAGNET_TRACKERS {
            assert!(out.contains(&format!("&tr={tr}")), "missing tracker {tr}");
        }
        // A dn= value containing "tr=" must not count as a tracker param.
        let tricky = "magnet:?xt=urn:btih:ABCDEF1234567890&dn=tr=x";
        assert!(magnet_with_default_trackers(tricky).contains("&tr=udp://"));
    }

    #[test]
    fn test_classify_aria2c_error() {
        let (cat, _) = classify_aria2c_error("Exception: No such file or directory", 1);
        assert_eq!(cat, "TorrentNotFound");
        let (cat, _) = classify_aria2c_error("Exception: Unrecognized URI or unsupported protocol", 1);
        assert_eq!(cat, "InvalidTorrent");
        let (cat, msg) = classify_aria2c_error("Exception: Connection timed out", 1);
        assert_eq!(cat, "NetworkTimeout");
        assert!(msg.contains("no seeders"));
        let (cat, _) = classify_aria2c_error("Exception: Name resolution failed", 1);
        assert_eq!(cat, "NetworkError");
        let (cat, _) = classify_aria2c_error("Exception: Permission denied", 1);
        assert_eq!(cat, "WriteError");
        let (cat, msg) = classify_aria2c_error("", 7);
        assert_eq!(cat, "DownloadFailed");
        assert!(msg.contains('7'));
    }

    #[test]
    fn test_collect_finished_files() {
        let dir = std::env::temp_dir().join("pizza_test_torrent_collect");
        let _ = std::fs::remove_dir_all(&dir);
        let sub = dir.join("Ubuntu 24.04");
        std::fs::create_dir_all(&sub).unwrap();
        std::fs::write(sub.join("ubuntu.iso"), b"iso").unwrap();
        std::fs::write(sub.join("ubuntu.iso.aria2"), b"ctl").unwrap();
        std::fs::write(dir.join("readme.txt"), b"r").unwrap();
        std::fs::write(dir.join("half.part"), b"p").unwrap();
        let mut found = collect_finished_files(&dir);
        // Sort by FILE NAME, not full path: the torrent subdir
        // ("Ubuntu 24.04/...") sorts before the root file by path, but
        // the assertion is about which files are collected, not order.
        let mut names: Vec<String> = found
            .drain(..)
            .map(|p| p.file_name().unwrap().to_string_lossy().to_string())
            .collect();
        names.sort();
        assert_eq!(names, vec!["readme.txt", "ubuntu.iso"]);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_read_aria2c_segment_splits_on_cr_and_lf() {
        // 06/12/2026 — 1.0.8.8: aria2c live status is \r-separated; a
        // \n-only reader captured 0 lines in 120s of E2E downloading.
        use std::io::Cursor;
        let data = b"[#aaaa 0B/5.9GiB(0%) CN:0 DL:0B]\r[#aaaa 10MiB/5.9GiB(0%) CN:5 DL:2.0MiB]\rDone.\nLast line no newline";
        let mut cursor = Cursor::new(data.to_vec());
        let mut pending = Vec::new();
        assert_eq!(
            read_aria2c_segment(&mut cursor, &mut pending).as_deref(),
            Some("[#aaaa 0B/5.9GiB(0%) CN:0 DL:0B]")
        );
        assert_eq!(
            read_aria2c_segment(&mut cursor, &mut pending).as_deref(),
            Some("[#aaaa 10MiB/5.9GiB(0%) CN:5 DL:2.0MiB]")
        );
        assert_eq!(
            read_aria2c_segment(&mut cursor, &mut pending).as_deref(),
            Some("Done.")
        );
        // EOF remainder without a terminator is still returned once.
        assert_eq!(
            read_aria2c_segment(&mut cursor, &mut pending).as_deref(),
            Some("Last line no newline")
        );
        assert_eq!(read_aria2c_segment(&mut cursor, &mut pending), None);
        // Empty input -> None immediately.
        let mut empty = Cursor::new(Vec::<u8>::new());
        let mut pending2 = Vec::new();
        assert_eq!(read_aria2c_segment(&mut empty, &mut pending2), None);
    }

    #[test]
    fn test_classify_platform_torrent() {
        assert_eq!(
            classify_platform("magnet:?xt=urn:btih:ABCDEF1234567890"),
            "torrent"
        );
        assert_eq!(
            classify_platform("https://example.com/x.torrent"),
            "torrent"
        );
        // Ordinary URLs unchanged.
        assert_eq!(
            classify_platform("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            "youtube"
        );
    }

    // ------------------------------------------------------------------
    // aria2c auto-download on first torrent use — 06/12/2026, 1.0.8.12
    // ------------------------------------------------------------------

    #[test]
    fn test_aria2c_github_release_constants() {
        // Pinned official release — never "latest", never a mirror.
        assert_eq!(ARIA2C_VERSION, "1.37.0");
        assert!(ARIA2C_WIN64_ZIP_URL.starts_with(
            "https://github.com/aria2/aria2/releases/download/release-1.37.0/"
        ));
        assert_eq!(ARIA2C_WIN64_ZIP_NAME, "aria2-1.37.0-win-64bit-build1.zip");
        assert!(ARIA2C_WIN64_ZIP_URL.ends_with(ARIA2C_WIN64_ZIP_NAME));
        assert_eq!(
            ARIA2C_WIN64_ZIP_INNER_DIR,
            "aria2-1.37.0-win-64bit-build1"
        );
        assert_eq!(
            aria2c_zip_inner_exe_relpath(),
            "aria2-1.37.0-win-64bit-build1/aria2c.exe"
        );
        assert_eq!(aria2c_expected_version_line(), "aria2 version 1.37.0");
    }

    #[test]
    fn test_aria2c_version_ok() {
        assert!(aria2c_version_ok("aria2 version 1.37.0"));
        assert!(aria2c_version_ok("aria2 version 1.37.0\n"));
        assert!(!aria2c_version_ok("aria2 version 1.36.0"));
        assert!(!aria2c_version_ok("aria2 version 1.37.0 (extra)"));
        assert!(!aria2c_version_ok(""));
    }

    #[test]
    fn test_aria2c_managed_bin_dir_in() {
        // Same dir as the PhantomJS runtime copy:
        // %LOCALAPPDATA%\Pizza Converter\bin.
        let base = std::env::temp_dir().join("pizza_test_aria2c_managed");
        assert_eq!(
            aria2c_managed_bin_dir_in(&base),
            base.join("Pizza Converter").join("bin")
        );
    }

    #[test]
    #[cfg(windows)]
    fn test_aria2c_managed_bin_path() {
        let real = aria2c_managed_bin_path().expect("LOCALAPPDATA exists on Windows");
        assert!(real.ends_with(Path::new(r"Pizza Converter\bin\aria2c.exe")));
    }

    #[test]
    fn test_aria2c_setup_method_labels() {
        assert_eq!(
            Aria2cSetupMethod::AlreadyInstalled.as_str(),
            "already-installed"
        );
        assert_eq!(
            Aria2cSetupMethod::DownloadedGithub.as_str(),
            "downloaded-github"
        );
        assert_eq!(
            Aria2cSetupMethod::InstalledWinget.as_str(),
            "installed-winget"
        );
    }

    // 14/12/2026 — 1.0.9.2: login cookies (browser + cookies.txt).
    #[test]
    fn test_cookies_args_three_modes() {
        let ig = "https://www.instagram.com/c.p.villalta/reel/Dg0lKaARvw_/";
        assert!(cookies_args_for_url("off", "chrome", "C:/x/cookies.txt", ig).is_empty());
        assert!(cookies_args_for_url("", "chrome", "", ig).is_empty());
        assert_eq!(
            cookies_args_for_url("browser", "edge", "", ig),
            vec!["--cookies-from-browser".to_string(), "edge".to_string()]
        );
        assert_eq!(
            cookies_args_for_url("browser", "netscape", "", ig),
            vec!["--cookies-from-browser".to_string(), "chrome".to_string()],
            "unknown browser falls back to chrome, never an arbitrary flag"
        );
        assert_eq!(
            cookies_args_for_url("file", "chrome", "C:/x/cookies.txt", ig),
            vec!["--cookies".to_string(), "C:/x/cookies.txt".to_string()]
        );
        assert!(cookies_args_for_url("file", "chrome", "  ", ig).is_empty());
    }

    #[test]
    fn test_cookies_args_host_scoped() {
        // A locked Chrome DB must not break sites that need no login;
        // iq.com stays cookie-free (free episodes only).
        for url in [
            "https://example.com/video.mp4",
            "https://www.iq.com/play/abc123",
            "https://vimeo.com/12345",
        ] {
            assert!(cookies_args_for_url("browser", "chrome", "", url).is_empty(), "{url}");
            assert!(cookies_args_for_url("file", "chrome", "C:/x/cookies.txt", url).is_empty(), "{url}");
        }
        for url in [
            "https://www.facebook.com/watch/?v=1",
            "https://www.youtube.com/watch?v=abc",
            "https://www.tiktok.com/@u/video/1",
            "https://x.com/u/status/1",
        ] {
            assert_eq!(cookies_args_for_url("browser", "firefox", "", url).len(), 2, "{url}");
        }
    }

    #[test]
    fn test_cookies_args_in_download_args_before_url() {
        let cookie_args = cookies_args_for_url(
            "file",
            "chrome",
            "C:/x/cookies.txt",
            "https://www.instagram.com/reel/abc/",
        );
        let args = build_ytdlp_args_full(
            "https://www.instagram.com/reel/abc/",
            "best",
            "C:/Downloads",
            None,
            false,
            None,
            None,
            None,
            &cookie_args,
        );
        let pos = args.iter().position(|a| a == "--cookies").unwrap();
        assert_eq!(args[pos + 1], "C:/x/cookies.txt");
        assert_eq!(args[args.len() - 2], "--");
        assert_eq!(args.last().unwrap(), "https://www.instagram.com/reel/abc/");
        // Off mode: no cookie flags at all (old behaviour).
        let plain = build_ytdlp_args("https://www.instagram.com/reel/abc/", "best", "C:/Downloads", None, false, None);
        assert!(!plain.iter().any(|a| a.contains("cookies")));
    }

    #[test]
    fn test_login_error_hint_by_mode() {
        let err = "ERROR: [Instagram] Dg0lKaARvw_: This content isn't available to everyone: It can't be seen by certain audiences.";
        assert!(is_login_required_error(err));
        let (cat, msg) = classify_yt_dlp_error_with_cookies(err, 1, "off", "chrome");
        assert_eq!(cat, "VideoUnavailable");
        assert!(msg.contains("isn't available to everyone"), "original error kept: {msg}");
        assert!(msg.contains("Turn on login cookies"), "{msg}");
        let (_, msg_b) = classify_yt_dlp_error_with_cookies(err, 1, "browser", "chrome");
        assert!(msg_b.contains("not logged in"), "{msg_b}");
        let (_, msg_f) = classify_yt_dlp_error_with_cookies(err, 1, "file", "chrome");
        assert!(msg_f.contains("expired"), "{msg_f}");
        // Unrelated errors get no cookies advice.
        assert!(cookies_error_hint("ERROR: Unsupported URL", "off", "chrome").is_none());
    }

    #[test]
    fn test_cookie_extraction_error_hint() {
        let err = "ERROR: Could not copy Chrome cookie database. See https://github.com/yt-dlp/yt-dlp/issues/7271";
        assert!(is_cookie_extraction_error(err));
        let hint = cookies_error_hint(err, "browser", "chrome").unwrap();
        assert!(hint.contains("Close Chrome completely"), "{hint}");
        assert!(hint.contains("cookies.txt"), "{hint}");
        let hint_edge = cookies_error_hint(err, "browser", "edge").unwrap();
        assert!(hint_edge.contains("Close Edge completely"), "{hint_edge}");
    }
}
