#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    std::panic::set_hook(Box::new(|info| {
        let log_p = dirs::cache_dir().unwrap_or_else(|| std::path::PathBuf::from(".")).join("pizza_panic.log");
        let _ = std::fs::write(&log_p, format!("PANIC: {:?}\n", info));
    }));

    // 30/11/2026 — 1.0.8.2: hidden self-test flag. Runs the REAL iQIYI list
    // code path (flat-playlist + per-episode probes) with no window, writes
    // the JSON report to %TEMP%\pizza-diagnose-iqiyi.json and exits.
    // 1.0.8.1's E2E used a repo copy instead of the real app path and missed
    // the runtime resolve bug — this flag proves the real binary end to end.
    // Usage: pizza-converter.exe --pizza-diagnose-iqiyi [album-url]
    let args: Vec<String> = std::env::args().collect();
    if args.iter().any(|a| a == "--pizza-diagnose-iqiyi") {
        let album = args
            .iter()
            .skip_while(|a| a.as_str() != "--pizza-diagnose-iqiyi")
            .nth(1)
            .cloned()
            .unwrap_or_else(|| {
                "https://www.iq.com/album/key-to-the-phoenix-heart-2026-25lwyc1zim1".to_string()
            });
        let report = convertx_lib::video_downloader::diagnose_iqiyi_blocking(&album);
        let out_path = std::env::temp_dir().join("pizza-diagnose-iqiyi.json");
        let _ = std::fs::write(&out_path, &report);
        let ok = report.contains("\"ok\":true");
        std::process::exit(if ok { 0 } else { 1 });
    }

    // 06/12/2026 — 1.0.8.7: hidden self-test flag. Runs the REAL torrent
    // code path (find_aria2c + build args + parse progress) with no window,
    // writes the JSON report to %TEMP%\pizza-diagnose-torrent.json and exits.
    // The stage dir is KEPT so the downloaded files can be inspected.
    // Usage: pizza-converter.exe --pizza-diagnose-torrent [source] [seconds]
    if args.iter().any(|a| a == "--pizza-diagnose-torrent") {
        let after: Vec<String> = args
            .iter()
            .skip_while(|a| a.as_str() != "--pizza-diagnose-torrent")
            .skip(1)
            .cloned()
            .collect();
        let source = after
            .first()
            .cloned()
            .unwrap_or_else(|| {
                "https://releases.ubuntu.com/24.04/ubuntu-24.04.3-desktop-amd64.iso.torrent".to_string()
            });
        let max_secs: u64 = after.get(1).and_then(|s| s.parse().ok()).unwrap_or(90);
        let report = convertx_lib::video_downloader::diagnose_torrent_blocking(&source, max_secs);
        let out_path = std::env::temp_dir().join("pizza-diagnose-torrent.json");
        let _ = std::fs::write(
            &out_path,
            serde_json::to_string_pretty(&report).unwrap_or_default(),
        );
        eprintln!("diagnose-torrent report written to {}", out_path.display());
        std::process::exit(if report["ok"].as_bool().unwrap_or(false) { 0 } else { 1 });
    }

    // 14/12/2026 — 1.0.9.2: hidden self-test flag for login cookies.
    // Runs the REAL cookies-args + yt-dlp simulate path with no window,
    // writes %TEMP%\pizza-diagnose-cookies.json and exits.
    // Usage: pizza-converter.exe --pizza-diagnose-cookies [url] [off|browser|file] [browser] [cookies-file]
    if args.iter().any(|a| a == "--pizza-diagnose-cookies") {
        let after: Vec<String> = args
            .iter()
            .skip_while(|a| a.as_str() != "--pizza-diagnose-cookies")
            .skip(1)
            .cloned()
            .collect();
        let url = after
            .first()
            .cloned()
            .unwrap_or_else(|| "https://www.instagram.com/reel/DHkLtV5u3oC/".to_string());
        let mode = after.get(1).cloned().unwrap_or_else(|| "off".to_string());
        let browser = after.get(2).cloned().unwrap_or_else(|| "chrome".to_string());
        let file = after.get(3).cloned().unwrap_or_default();
        let report = convertx_lib::video_downloader::diagnose_cookies_blocking(&url, &mode, &browser, &file);
        let out_path = std::env::temp_dir().join("pizza-diagnose-cookies.json");
        let _ = std::fs::write(
            &out_path,
            serde_json::to_string_pretty(&report).unwrap_or_default(),
        );
        eprintln!("diagnose-cookies report written to {}", out_path.display());
        std::process::exit(if report["ok"].as_bool().unwrap_or(false) { 0 } else { 1 });
    }

    convertx_lib::run();
}
