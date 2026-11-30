# Changelog

All notable changes to Pizza Converter. Format: date, what changed, why (short).

## [1.0.8.1] - 2026-11-30

### Added
- iQIYI (iq.com) downloads in Video Downloader (Ken order 30/11/2026): PhantomJS 2.1.1 now ships bundled with the app (`tools/phantomjs.exe` -> installed next to the exe) so yt-dlp's iq.com extractor can run the signature JavaScript — previously every iq.com download failed with "PhantomJS not found" (the PC had yt-dlp + aria2c but no PhantomJS). Paste an iq.com album link and the app lists every episode (28 for Key to the Phoenix Heart); free episodes download, VIP / preview-only episodes are labelled "VIP — login required" and skipped, never retried and never reported as a failure. Single-episode links download just that episode. Env check reports PhantomJS status so the UI says plainly when it is missing.
- Dubbing lip-sync fix (Ken order 30/11/2026): cues are now anchored to the DETECTED original speech onset instead of the subtitle start (subtitles lead the mouth by ~0.3s — measured median -0.34s on the Beats Studio Pro review), and time-fit is two-way — short TTS cues are slowed down to 0.85x min to fill their slot instead of ending early, long cues are sped up as before (caps 1.28x / 1.36x). Never double-fits a cue. (`tts_provider.py`: `_detect_orig_onset_48k`, `_fit_tempo_for_slot`)

### Tests
- Python suite: 110/110 pass (2026-11-30) — 91 existing + 4 Cloud-Only Dubbing + 11 new Dubbing Sync Fix (onset detection, two-way tempo, end-to-end mix placement) + 4 new iQIYI Downloader (bundled PhantomJS 2.1.1, real 28-episode album fixture, VIP-skipped classification, album URL detection). Live E2E with a real cloud key NOT run: no ElevenLabs / OpenAI / Gemini key exists in the OS Vault on this PC.
- Rust: cargo test --release (src-tauri package): 66/66 pass (lib 31 incl. 5 new iQIYI tests, hotkey 9, quick download 8, video downloader 18). Workspace-root run stops at crates/engine lib: 8 pre-existing failures — stale Pro-gating tests vs the current Free matrix on HEAD (output_requires_pro / input_requires_pro return false, IMAGE_TO_PDF_REQUIRES_PRO is false); engine code untouched by this change, fix needs a product decision on the Free/Pro matrix, out of scope here.

## [1.0.8.0] - 2026-11-29

### Added
- Cloud-Only Dubbing toggle (Settings > AI Studio > AI Video Dubbing): when ON, translation + voice use cloud AI only (your BYOK ElevenLabs / OpenAI / Gemini keys). If cloud fails or no key is configured, the job stops with a clear error — never silently falls back to local VieNeu / Edge-TTS / offline translation. Covers dubbing, subtitle translation, burn captions and audiogram captions. Default OFF; enabling with no cloud key warns immediately. (Ken order 29/11/2026 — local dubbing voices were too poor)
- Smart-cut: AI Script + Footage to Voiceover & CapCut Draft Director. (8185d52)
- aria2c anti-stall download engine + live Running Tasks monitor. (1daffe5)
- Persistent task queue with crash auto-resume and Stop / Cancel / Resume controls. (9c65d60)
- Full-page Running Tasks view; Running Tasks button moved to the visible left sidebar. (6cd4ed6, 717b8e1)

### Changed
- Apple-grade minimalist monochrome UI overhaul: monochrome aesthetic, high-contrast Light Mode (WCAG), Apple-style toggle switches, compact sidebar footer, Studio White solid theme for the radial wheel with live sync. (bd50d21, 3fbba60, 8f7a5ca, 833a29c, f55f321)
- Dubbing TTS / time-fit parallelized, GPU encode faster, live progress synced to the task queue; dubbing onset sync fixed. (c8590b9, 6cd4ed6)

### Tests
- Python suite: 95/95 pass on HEAD f55f321 + this change (2026-11-29) — 91/91 existing tiers + 4/4 new Cloud-Only Dubbing tests (no-key abort, mocked cloud failure abort with no local TTS call, mocked cloud success, flag-off fallback unchanged). Live E2E with a real cloud key NOT run: no ElevenLabs / OpenAI / Gemini key exists in the OS Vault on this PC.
- Rust: cargo test --release 61/61 pass (lib 26, hotkey 9, quick download 8, video downloader 18).

## [1.0.7.0] - 2026-11-17

### Added
- Cloud AI (BYOK) Studio: use your own API keys for cloud AI voices and features. The core stays local-first and fully offline; cloud is opt-in with your own key. New `cloud_ai.rs`, `cloud_ai_bridge.py`, `tts_provider.py`; master switch in Settings. (bb0ee7b)
- High-Speed Video Downloader: download videos from YouTube, TikTok (no watermark), Facebook, Instagram and X; playlists and channels (latest N or full channel with confirmation); presets Best / 720p / MP3 / subtitles; live speed, progress and ETA; history with thumbnails and Open File / Show in Folder / Re-download / Delete. New `video_downloader.rs` (yt-dlp + ffmpeg). (bb0ee7b)
- Quick Download: press Ctrl+Shift+V anywhere to open a small download dialog; the URL is auto-filled from the clipboard and Enter starts the download. New `src/quick-download.*`; shortcut configurable in Settings. (bb0ee7b)
- Smart Redirect: share and short links are resolved to the real video before downloading — unwraps `l.facebook.com`, `youtube.com/redirect` and `t.co` wrappers and follows HTTP 301/302/307/308 redirects. (bb0ee7b)
- 48kHz Voice Studio: the dubbing mix now renders at 48kHz stereo (multi-engine neural synthesis, accompaniment separation, EBU R128 mastering) for clearer dubbed and cloned voices. (bb0ee7b)
- macOS radial menu hotkey fix: global hotkeys now use CoreGraphics event-flag state instead of the panicking `device_query` call; Accessibility permission is requested via `AXIsProcessTrustedWithOptions`, with `NSAppleEventsUsageDescription` in Info.plist. (bb0ee7b)
- Settings gained a dedicated Video Downloader tab (active download cards, history table, folder and quality controls). (bb0ee7b)
- Rust integration tests for hotkey, quick download and video downloader (`src-tauri/tests/*_empirical_tests.rs`). (bb0ee7b)

### Changed
- AI Studio heavily reworked (`ai_studio.rs` rewritten, new `montage_worker.py`, reworked `ai_studio_worker.py` / `voice_studio_worker.py`). (bb0ee7b)
- Cloud upload and QR-to-phone flow reworked (`cloud_drop.rs`). (bb0ee7b)
- Settings UI reworked; interface strings updated in all 9 languages. (bb0ee7b)
- Legal pages updated for BYOK AI/TTS providers: About, Privacy Policy, Terms of Service. (49615d3)
- Store auto-update check banner added. (d47ffbf)

### Removed
- AI Agent Hub (MCP Server) shipped in v1.0.5.0 is REMOVED in this release: `src-tauri/src/mcp_hub.rs` (1,060 lines) was deleted in bb0ee7b. The MCP SSE endpoint and 1-Click Claude / Cursor setup are NOT in 1.0.7.0.

### Fixed
- Dubbing engine execution fixes. (d47ffbf)
- Voice Studio HUD notifications no longer appear for in-app operations; finished tasks auto-dismiss. (6a08ecf)
- All Windows child processes (conversions, downloads) spawn with CREATE_NO_WINDOW — no flashing console windows. (bb0ee7b)

### Tests
- Python 4-tier suite: 91/91 pass on HEAD 49615d3 (2026-11-18).

## [1.0.6.0] - 2026-11-06

- 100% offline neural AI Voice Studio: zero-shot voice cloning, SRT dubbing, radial wheel integration. (fd21914)

## [1.0.5.0] - 2026-11-05

- AI Agent Hub (MCP Server), 1-Click Claude & Cursor integration, QR Code pairing. (edd8792) NOTE: removed again in 1.0.7.0 — see above.
- 1-Click Copy Agent Setup Prompt with live SSE URL and tool specifications. (cf9f2c4)

## [1.0.4.0] - 2026-11-05

- AI video review duration auto-scaling, Brand Logo & Watermark compositor, Real-Time Video Preview. (5eab5ca)
