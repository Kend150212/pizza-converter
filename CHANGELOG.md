# Changelog

All notable changes to Pizza Converter. Format: date, what changed, why (short).

## [1.0.8.6] - 2026-12-04

### Fixed
- AI SHORTS failed with "FileNotFoundError: [Errno 2] No such file or directory" on long video titles (Ken bug report 04/12/2026 10:53 ET - REPLAY Nvidia Jensen Huang video, failed twice at 10:44 + 10:52 ET). ROOT CAUSE: the highlight clip path was 284 chars - Windows caps paths at 260 and long paths are off on this PC (LongPathsEnabled=0), so ffmpeg (long-path aware) could WRITE the clip but Python could never open/stat it again (os.path.isfile -> False, then shutil.copyfile raised the FileNotFoundError). The clip name repeated the long video stem twice ("<stem>_AI_Highlights/<stem>_Highlight_NN_<tag>.mp4"). FIX (Ken order 04/12/2026 11:00 ET, "tu dong sua lai ten neu bi dai qua"): the app now shortens generated highlight paths automatically - every generated path is kept <= 240 chars. Short names are unchanged; a too-long clip drops the repeated video stem and keeps the AI summary title as the identifier ("<stem>_Highlight_01_No_One_Above_Law.mp4" -> "Highlight_01_No_One_Above_Law.mp4"), truncating the title only if still too long; a too-long highlights folder stem is cut the same way. The clip index is always kept so clips never collide, and every shortening is logged as [PATH-SHORTEN] (old name -> new name). The user's original video file is never renamed. The same 240-char guard now applies to the generated AI Studio output name in Rust (short_01 / summary_highlight / best_highlight / clean_speech). Re-running AI SHORTS on a video with over-long clips from an older version no longer crashes - the old files are never opened, the new clips use short names.

### Tests
- New `tests/test_ai_shorts_long_path.py` (11 tests, Tier 5): short names byte-identical to the old format, the exact Nvidia case (284-char old path -> all new paths <= 240), stem dropped / AI title + index kept, per-index uniqueness, very long tag truncation, deep output dir folder shortening, 120-char stem, determinism, and wiring checks for both the Python worker and the Rust guard. Full suite: Python 195/195, Rust src-tauri 74/74.

## [1.0.8.5] - 2026-12-01

### Fixed
- Studio Voice on the dub voice wheel (Ken report 01/12/2026 10:08 ET - "khi chon voice studio pro ma ko duoc chon voice"): tapping "Studio Voice" never opened a voice list - by design it IS a choice (use the Voice Studio active voice), but its tooltip said "Select voice or cloned timbre for video dubbing", which promised a picker that does not exist. The slice now reads "Studio Voice · <active voice name>" (e.g. "Studio Voice · Andrew"), the Step 2/3 center header adds a "Studio Voice: <name>" line, and the tooltip now says it uses the Voice Studio active voice and where to change it (Settings -> Voice Studio). The name resolves from cfg.vs_active_voice via the shared Edge Neural catalog (voices_catalog.js, now also loaded in index.html) or the user's cloned voices; an empty/unset active voice shows "Auto", matching the backend fallback in ai_studio.rs.

### Tests
- New `tests/test_radial_studio_voice.py` (5 tests, Tier 5): the real shipped helpers are extracted from src/radial.js and executed under node with stubs (name resolution incl. Auto fallback, unknown-id passthrough, clone lookup, short-name stripping) + wiring checks (label/tooltip/header, catalog script order, all three get_config -> aiCfg mappings). Full suite: Python 184/184, Rust src-tauri 72/72.

## [1.0.8.4] - 2026-12-01

### Added
- Dub SRT + JSON sidecars (Ken order 01/12/2026 10:08 ET, "Luu ca SRT + JSON"): after every successful dub the app saves `<stem>_dub_<lang>.srt` + `<stem>_dub_<lang>.json` next to the dubbed video, whether or not "Burn Subtitles" is on. The SRT is the target-language subtitles from the final (split/merged) segments, written by the same builder as the burn-in captions so both always agree. The JSON manifest (`schema_version: 1`) holds everything a re-dub needs: source language (Whisper detect), target language, translation engine actually used, one segment per cue (start/end/onset, original + translated text, gender, fitted dub_start/dub_end, trim/drop flags), the TTS voice used, app version and job time. A sidecar failure is logged and never fails the job.
- Reuse on re-dub: starting a dub for a video that already has sidecars for the target language asks "Reuse the saved translation (only the voice is re-synthesized)" vs "Translate from scratch" (new `check_dub_sidecar_cmd`, frontend `confirm()` before `convert_any_cmd`; the dub target gains a `:reuse` suffix). Reuse skips STT + translation entirely and only re-synthesizes the voice with the newly chosen voice, keeping the original timing (the existing time-fit/trim handles a different voice speed). SRT-only reuse works too (text + timings from the SRT, logged as source SRT). A corrupt/unreadable JSON falls back to the SRT, then to translating from scratch — never crashes the job. A manifest whose target language differs from the requested one is ignored entirely (its SRT is the same wrong-language translation).

### Fixed
- `build_dub_srt_text` no longer falls back to the untranslated source text for a segment without a translation (that would subtitle dubbed audio in the wrong language); such segments are skipped. SRT entries now end with a blank line, byte-identical to the old burn-in writer.
- The cloud translation branch now preserves `orig_text` (the cloud bridge may return fresh dicts), so the saved manifest always records the original dialogue.

### Tests
- New `tests/test_dub_sidecar.py` (26 tests, Tier 5): SRT format + round-trip, JSON save/load round-trip, path naming, SRT-only reuse, corrupt-JSON fallback, future schema rejection, target-language mismatch, and wiring checks for the dub script / Rust command / frontend. Full suite: Python 179/179, Rust src-tauri 72/72.

## [1.0.8.3] - 2026-11-30

### Fixed
- iQIYI dubbing still out of sync (Ken bug report 30/11/2026 19:25 ET — the EP1 dub made with 1.0.8.1, AFTER the sync fix, "khong khop voi voice gi ca"). ROOT CAUSE, proven by the 30/11/2026 investigation (REPORT-iqiyi-dub-sync-2026-11-30.md): NOT timing — the app translated Chinese dialogue with VinAI en2vi (an ENGLISH->Vietnamese model), so the Vietnamese voice read garbage ("ten khoi" in almost every line, "banh tau", "pickup", a stray Han character) far longer than its slot; the overflow then pushed every later cue late through the cursor. Mid/end of the film was actually in sync (median lag ~0s, no cumulative drift). All five fixes from the investigation, Ken order 30/11/2026 22:30 ET ("sua het ca 5 muc luon"):
  1. Translation routing: VinAI en2vi is only ever used for English source (Whisper's detected language, else a script heuristic); ZH->VI and every other non-English source go to Google Translate (sl=auto). A VinAI result that still looks like garbage (stray CJK characters, untranslated passthrough, one token repeated in >=35% of words, runaway length, or one junk bigram in >=50% of the batch with unrelated sources) is re-translated with Google per line. VinAI max_decoding_length capped 128 -> 64 so a garbage decode cannot run away. The same CJK guard was added to the subtitle and burn-captions translators, which had the identical VinAI-first bug.
  2. Silence-split: Whisper segments are split at inter-word silences >0.8s and capped at ~8s per cue (two speakers are never merged back: the merge step only joins same-gender segments with a gap <=0.35s); 1-word "phantom" segments spanning music (>6s) are dropped.
  3. Slot-overflow guard: a cue starting >1.0s late, or still overflowing its window after the max time-fit, is trimmed to its window (or dropped when the window is <0.5s) instead of cascading the delay into every later cue; every trim/drop is logged and flagged on the segment. ZH->VI time-fit ceiling raised to 1.6x (Vietnamese is normally much longer than the Chinese original).
  4. Onset anchor: the first Whisper word timestamp is now the anchor — the raw energy threshold misfires on music/Foley in film audio (EP1 jitter +/-1-3s per cue). Silero VAD is used only when a local `silero_vad.jit` model file exists (torch is not bundled, no model is downloaded at runtime); otherwise the legacy energy detector remains the fallback for segments without word timestamps.
  5. Post-dub QC gate: after the mix, the finished audio is sample-checked (3 windows x 90s, 1 window for short audio) against the original dialogue — coverage + median |lag| — and a `[DUB_QC]` line plus a warning is logged when coverage < 0.70 or median |lag| > 0.5s. The gate never fails the job.

### Tests
- Python suite: 153/153 pass (2026-11-30) — 114 existing + 39 new (translation routing, garbage detection incl. the "ten khoi" batch rule, silence-split, word-anchored onset, ZH->VI 1.6x ceiling, QC scoring, slot-overflow end-to-end mix, dub-script wiring guards).
- Rust: cargo test --release (src-tauri package): 72/72 pass (unchanged — this change is Python-side; the embedded script still parses and the crate compiles). Workspace-root run stops at crates/engine lib: 8 pre-existing failures — stale Pro-gating tests vs the current Free matrix on HEAD; engine code untouched by this change, fix needs a product decision on the Free/Pro matrix, out of scope here.
- Live verification on the installed 1.0.8.3 binary (2026-11-30, 23:03-23:04 ET): a 60s clip cut from the EP1 original (the exact opening where the 1.0.8.1 dub failed worst) was dubbed through the real embedded script with the PC's own Python (3.12.10) and the staged module path — exit 0, output `iqiyi-ep1-clip60_dub_vi.mp4` (8.1 MB). Whisper detected source language **zh**; silence-split 9 -> 12 segments; 6 dialogue segments translated -> VI; the overflow guard trimmed cue 4 (2.64s vs 1.66s window) and logged the warning; the post-dub QC gate ran and reported **[DUB_QC] coverage 83%, median |lag| 0.2s, status OK** (6 checked, 5 matched). Independent re-transcription of the dubbed audio (faster-whisper base, language vi): 7/7 cues present, Vietnamese is meaningful and matches the Chinese sense ("Dac ten cho toi di" <-> "gei wo yi ge ming zi"; "Do thuc su khong phai la anh ay" <-> "bu shi ta"; "hay tha toi" <-> "da ren rao ming"), **no garbage tokens at all** — no "ten khoi", no "banh tau", no stray Han characters (the 1.0.8.1 failure signature is gone). Onset check vs the same independent transcription: 4/7 cues within +/-0.6s; the first 3 cues read ~1.5s early against that second Whisper pass, but the same report's own measurement put the original's first word at ~25s (the dub's first cue starts 25.3s) and the QC gate's matched-pair measurement is median |lag| 0.2s — the gap is Whisper onset jitter between two independent transcriptions, not a dub error. All 6 new 1.0.8.3 function names were also found inside the installed 1.0.8.3 executable (string check), proving the installed binary carries the new code.

## [1.0.8.2] - 2026-11-30

### Fixed
- iQIYI "PhantomJS is required" at runtime (Ken bug report 30/11/2026 10:30 ET — 1.0.8.1 failed every iq.com download although phantomjs.exe ships with the app). ROOT CAUSE, proven by experiment on the PC: a binary inside `C:\Program Files\WindowsApps\...` is READABLE but Windows denies EXECUTION to any process that does not carry the package identity ("Access is denied"). yt-dlp runs as a plain child of the app, so it could never run the packaged PhantomJS — yt-dlp reported "PhantomJS not found" and the download failed (reproduced: yt-dlp with the WindowsApps dir on PATH fails with "PhantomJS not found", with the repo `tools/` dir on PATH it lists formats 240P–720P). Fix: the app now copies the bundled PhantomJS once into `%LOCALAPPDATA%\Pizza Converter\bin\phantomjs.exe` (a normal folder child processes CAN execute from) and hands yt-dlp THAT directory; the copy is reused when its size already matches. Resolution is also multi-source now (env override, current_exe dir, WindowsApps package glob, app-data bin, PATH) and every yt-dlp spawn goes through the single choke point `create_ytdlp_command` (no bare spawn remains — guarded by a test). The misleading "please update to the latest version" error now names the directories actually checked and the real remedy. A startup + per-call diagnostic log (`%TEMP%\pizza-phantomjs-diag.log`) records current_exe, resolved path, effective (executable) path and `phantomjs --version`.
- iQIYI episode picker was Settings-only (Ken couldn't find where to pick episodes). The picker is now in the main flow too: pasting an iq.com album link in Quick Download (Ctrl+Shift+V) or the main downloader auto-lists all episodes (count + title + FREE/VIP tag) with a checkbox per free episode, "Download all free episodes" and "Download selected" buttons; a single-episode (/play/) link downloads that episode directly. VIP episodes are labelled "VIP — login required", their checkboxes are disabled, and they are skipped on batch download — never retried, never shown as an error.

### Added
- Hidden self-test flag `--pizza-diagnose-iqiyi [album-url]`: runs the real iQIYI list code path (flat-playlist + per-episode probes) with no window and writes `%TEMP%\pizza-diagnose-iqiyi.json` — proves the installed binary end to end (1.0.8.1's E2E used a repo copy and missed the runtime bug).

### Tests
- Python suite: 114/114 pass (2026-11-30) — 110 existing + 4 new iQIYI (batch selection rules, no-bare-yt-dlp-spawn guard, phantomjs-in-dir mirror, runtime-copy rule).
- Rust: cargo test --release (src-tauri package): 72/72 pass (lib 37 incl. 6 new iQIYI tests, hotkey 9, quick download 8, video downloader 18). Workspace-root run stops at crates/engine lib: 8 pre-existing failures — stale Pro-gating tests vs the current Free matrix on HEAD; engine code untouched by this change, fix needs a product decision on the Free/Pro matrix, out of scope here.
- Live verification on the installed 1.0.8.2 binary (2026-11-30 ~11:35 ET): app installed (Get-AppxPackage 1.0.8.2, Status Ok, new process PID 80048); the installed app's startup diagnostic log shows resolved `...\WindowsApps\...\phantomjs.exe` version 2.1.1 and effective `%LOCALAPPDATA%\Pizza Converter\bin\phantomjs.exe` version 2.1.1 (runtime copy 18,587,648 bytes); `--pizza-diagnose-iqiyi` on the installed binary exits 0 with ok:true, 28 episodes, probed 6, free 5, vip 1 — EP1–EP5 FREE, EP6 VIP, the verified boundary; yt-dlp with only the runtime-copy dir on PATH lists EP1 formats 240P–720P (exit 0).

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
