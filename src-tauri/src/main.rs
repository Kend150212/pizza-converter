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

    convertx_lib::run();
}
