/* Pizza Converter — Quick Video Download Script
 * 100% English UI per User Rule #5.
 */

(function () {
  'use strict';

  const PLATFORM_PATTERNS = {
    youtube: [
      /^https?:\/\/(?:www\.|m\.|music\.)?youtube\.com\/.+/i,
      /^https?:\/\/youtu\.be\/([a-zA-Z0-9_-]+)/i,
    ],
    tiktok: [
      /^https?:\/\/(?:www\.|vm\.|vt\.|m\.)?tiktok\.com\/.+/i,
    ],
    facebook: [
      /^https?:\/\/(?:www\.|web\.|m\.|mbasic\.|touch\.|l\.|lm\.)?facebook\.com\/.+/i,
      /^https?:\/\/fb\.(?:watch|gg)\/.+/i,
    ],
    instagram: [
      /^https?:\/\/(?:www\.)?(?:instagram\.com|instagr\.am)\/.+/i,
    ],
    twitter: [
      /^https?:\/\/(?:www\.|mobile\.)?(?:twitter\.com|x\.com)\/.+/i,
      /^https?:\/\/t\.co\/[a-zA-Z0-9]+/i,
    ],
    // 30/11/2026 — iQIYI integration: iq.com album + episode links.
    iqiyi: [
      /^https?:\/\/(?:www\.)?iq\.com\/.+/i,
      /^https?:\/\/(?:www\.)?iqiyi\.com\/.+/i,
    ],
    shortener: [
      /^https?:\/\/(?:bit\.ly|tinyurl\.com|is\.gd|ow\.ly|buff\.ly|rb\.gy|cutt\.ly|shorturl\.at)\/.+/i,
    ],
  };

  function extractFirstHttpUrl(raw) {
    if (!raw || typeof raw !== 'string') return '';
    const m = raw.trim().match(/https?:\/\/[^\s"'<>]+/i);
    if (!m) return raw.trim();
    return m[0].replace(/[)\]},;.]+$/, '');
  }

  function needsRedirectResolve(url) {
    if (!url || typeof url !== 'string') return false;
    const lower = url.trim().toLowerCase();
    return (
      lower.includes('facebook.com/share/') ||
      lower.includes('facebook.com/l.php') ||
      lower.includes('fb.watch/') ||
      lower.includes('fb.gg/') ||
      lower.includes('vt.tiktok.com/') ||
      lower.includes('vm.tiktok.com/') ||
      lower.includes('tiktok.com/t/') ||
      lower.includes('m.tiktok.com/v/') ||
      lower.includes('instagram.com/share/') ||
      lower.includes('instagr.am/') ||
      lower.includes('://t.co/') ||
      lower.includes('rdid=') ||
      lower.includes('share_url=') ||
      /^https?:\/\/(?:bit\.ly|tinyurl\.com|is\.gd|ow\.ly|buff\.ly|rb\.gy|cutt\.ly|shorturl\.at)\//i.test(lower)
    );
  }

  // 06/12/2026 — 1.0.8.7: torrent/magnet inputs. Mirrors the Rust
  // classify_torrent_input(): magnet needs `xt=urn:btih:` + a hash;
  // .torrent needs an http(s) URL or a real local file path (a bare
  // word ending in .torrent is not a download). Checked BEFORE any
  // http(s) handling so magnet links pass through untouched.
  function isTorrentInput(raw) {
    if (!raw || typeof raw !== 'string') return false;
    const trimmed = raw.trim();
    if (!trimmed) return false;
    const lower = trimmed.toLowerCase();
    if (lower.startsWith('magnet:?')) {
      const idx = lower.indexOf('xt=urn:btih:');
      if (idx === -1) return false;
      const rest = lower.slice(idx + 'xt=urn:btih:'.length);
      return /^[a-z0-9]+/i.test(rest);
    }
    const pathPart = trimmed.split(/[?#]/)[0];
    if (!/\.torrent$/i.test(pathPart)) return false;
    if (/^https?:\/\//i.test(lower)) return true;
    // Windows absolute path (C:\... or \\server\...) to a real .torrent file.
    return /^[a-z]:\\|^\\\\/i.test(trimmed);
  }

  function classifyPlatform(url) {
    if (!url || typeof url !== 'string') return null;
    // 06/12/2026 — 1.0.8.7: torrent first, before http(s) patterns.
    if (isTorrentInput(url)) return 'torrent';
    const trimmed = extractFirstHttpUrl(url);
    for (const [platform, patterns] of Object.entries(PLATFORM_PATTERNS)) {
      for (const pat of patterns) {
        if (pat.test(trimmed)) return platform;
      }
    }
    return null;
  }

  function isValidVideoUrl(url) {
    if (!url || typeof url !== 'string') return false;
    // 06/12/2026 — 1.0.8.7: magnet links and .torrent files/URLs are valid
    // download inputs even though they are not http(s) video URLs.
    if (isTorrentInput(url)) return true;
    const trimmed = extractFirstHttpUrl(url);
    if (!trimmed.startsWith('http://') && !trimmed.startsWith('https://')) return false;
    return classifyPlatform(trimmed) !== null;
  }

  function getPlatformBadge(url) {
    const platform = classifyPlatform(url);
    const badges = {
      youtube: { label: 'YouTube', badgeClass: 'badge-youtube' },
      tiktok: { label: 'TikTok', badgeClass: 'badge-tiktok' },
      facebook: { label: 'Facebook', badgeClass: 'badge-facebook' },
      instagram: { label: 'Instagram', badgeClass: 'badge-instagram' },
      twitter: { label: 'X / Twitter', badgeClass: 'badge-twitter' },
      iqiyi: { label: 'iQIYI', badgeClass: 'badge-iqiyi' },
      shortener: { label: 'Short Link', badgeClass: 'badge-generic' },
      // 06/12/2026 — 1.0.8.7: torrent/magnet downloads via aria2c.
      torrent: { label: 'Torrent', badgeClass: 'badge-generic' },
    };
    return badges[platform] || { label: 'Ready', badgeClass: 'badge-generic' };
  }

  // DOM Elements
  const urlInput = document.getElementById('url-input');
  const platformBadge = document.getElementById('platform-badge');
  const btnClose = document.getElementById('btn-close');
  const btnPaste = document.getElementById('btn-paste');
  const btnDownload = document.getElementById('btn-download');
  const btnDownloadText = document.getElementById('btn-download-text');
  const qualityButtons = document.querySelectorAll('.quality-btn');
  const statusToast = document.getElementById('status-toast');
  const statusIcon = document.getElementById('status-icon');
  const statusText = document.getElementById('status-text');

  let selectedQuality = 'best';
  let isDownloading = false;

  // iQIYI episode picker state (30/11/2026 — 1.0.8.2)
  let qdIqiyiEpisodes = [];
  let qdIqiyiTimer = null;
  let qdIqiyiSeq = 0;

  // IPC helpers via Tauri bridge
  function invoke(cmd, args) {
    if (window.__TAURI__ && window.__TAURI__.core && typeof window.__TAURI__.core.invoke === 'function') {
      return window.__TAURI__.core.invoke(cmd, args);
    }
    return Promise.reject(new Error('Tauri IPC core not available'));
  }

  function updateBadge(url) {
    if (!platformBadge) return;
    const badge = getPlatformBadge(url);
    platformBadge.textContent = badge.label;
    platformBadge.className = 'platform-badge ' + badge.badgeClass;
  }

  function showStatus(message, type = 'success') {
    if (!statusToast) return;
    statusText.textContent = message;
    if (type === 'error') {
      statusIcon.textContent = '✕';
      statusToast.className = 'status-toast error';
    } else {
      statusIcon.textContent = '✓';
      statusToast.className = 'status-toast';
    }
    statusToast.classList.remove('hidden');
  }

  function hideStatus() {
    if (statusToast) {
      statusToast.classList.add('hidden');
    }
  }

  async function hideDialog() {
    try {
      await invoke('hide_quick_download_cmd');
    } catch (_) {}
  }

  // --- iQIYI episode picker (30/11/2026 — 1.0.8.2) ---
  function isIqiyiAlbumUrl(url) {
    if (!url || typeof url !== 'string') return false;
    const lower = url.trim().toLowerCase();
    return (lower.includes('iq.com') || lower.includes('iqiyi.com')) && lower.includes('/album/');
  }

  function setQdWindowTall(tall) {
    // Grow the dialog when the episode list shows, shrink it back after.
    // The window is 540x220 by default; the list needs ~500px height.
    try {
      const win = window.__TAURI__ && window.__TAURI__.window;
      if (win && typeof win.getCurrentWindow === 'function' && win.LogicalSize) {
        const cur = win.getCurrentWindow();
        if (cur && typeof cur.setSize === 'function') {
          cur.setSize(new win.LogicalSize(540, tall ? 500 : 220)).catch(() => {});
        }
      }
    } catch (_) {}
  }

  function clearQdIqiyiList() {
    qdIqiyiEpisodes = [];
    const section = document.getElementById('iqiyi-section');
    if (section) section.classList.add('hidden');
    const list = document.getElementById('iqiyi-list');
    if (list) list.innerHTML = '';
    setQdWindowTall(false);
  }

  function scheduleQdIqiyiList(url) {
    if (qdIqiyiTimer) clearTimeout(qdIqiyiTimer);
    if (!isIqiyiAlbumUrl(url)) {
      clearQdIqiyiList();
      return;
    }
    qdIqiyiTimer = setTimeout(() => listQdIqiyiEpisodes(url), 700);
  }

  async function listQdIqiyiEpisodes(url) {
    const seq = ++qdIqiyiSeq;
    const section = document.getElementById('iqiyi-section');
    const summary = document.getElementById('iqiyi-summary');
    const list = document.getElementById('iqiyi-list');
    if (section) section.classList.remove('hidden');
    if (summary) summary.textContent = 'Listing episodes (this can take up to a minute)...';
    if (list) list.innerHTML = '';
    setQdWindowTall(true);
    try {
      const episodes = await invoke('video_dl_list_iqiyi_episodes', { url });
      if (seq !== qdIqiyiSeq || !Array.isArray(episodes)) return;
      qdIqiyiEpisodes = episodes;
      const free = episodes.filter(e => !e.vip).length;
      const vip = episodes.length - free;
      if (summary) summary.textContent = `${episodes.length} episodes — ${free} free, ${vip} VIP (login required, skipped)`;
      if (list) {
        list.innerHTML = episodes.map(e => {
          const tag = e.vip
            ? '<span class="iqiyi-tag vip">VIP</span>'
            : '<span class="iqiyi-tag free">Free</span>';
          const title = String(e.title || ('Episode ' + e.index)).replace(/</g, '&lt;');
          const safeUrl = String(e.url || '').replace(/"/g, '&quot;');
          const check = e.vip
            ? '<input type="checkbox" disabled title="VIP — login required">'
            : `<input type="checkbox" class="qd-iqiyi-check" data-url="${safeUrl}" checked>`;
          return `<div class="iqiyi-row">${check}<span class="iqiyi-idx">${e.index}</span><span class="iqiyi-title">${title}</span>${tag}</div>`;
        }).join('');
      }
    } catch (err) {
      if (seq !== qdIqiyiSeq) return;
      if (summary) summary.textContent = 'Could not list episodes: ' + err;
    }
  }

  function qdCheckedIqiyiUrls() {
    return Array.from(document.querySelectorAll('.qd-iqiyi-check:checked'))
      .map(cb => cb.getAttribute('data-url'))
      .filter(Boolean);
  }

  async function startQdIqiyiBatch(urls) {
    if (!urls || urls.length === 0) {
      showStatus('Select at least one free episode first.', 'error');
      return false;
    }
    try {
      const taskIds = await invoke('video_dl_start_iqiyi_episodes', {
        episodeUrls: urls,
        quality: selectedQuality,
        target_dir: null,
        embed_subtitles: false
      });
      showStatus(`Started ${taskIds.length} episode download(s) in background...`, 'success');
      return true;
    } catch (err) {
      showStatus('Error starting episode downloads: ' + err, 'error');
      return false;
    }
  }

  function dismissQdAfterStart() {
    setTimeout(async () => {
      await hideDialog();
      urlInput.value = '';
      clearQdIqiyiList();
      btnDownload.disabled = false;
      btnDownloadText.textContent = 'Download';
      isDownloading = false;
      hideStatus();
    }, 400);
  }

  let resolveDebounceTimer = null;
  let resolveSeq = 0;

  async function resolveInputUrlIfNeeded(rawInput, immediate = false) {
    const extracted = extractFirstHttpUrl(rawInput);
    if (!extracted || !isValidVideoUrl(extracted)) return;
    if (extracted !== rawInput.trim() && urlInput.value === rawInput) {
      urlInput.value = extracted;
      updateBadge(extracted);
    }
    if (!needsRedirectResolve(extracted)) return;

    const mySeq = ++resolveSeq;
    const doResolve = async () => {
      if (mySeq !== resolveSeq || isDownloading) return;
      try {
        const res = await invoke('video_dl_resolve_url', { url: extracted });
        if (mySeq !== resolveSeq || isDownloading) return;
        if (res && res.resolved_url && res.changed && isValidVideoUrl(res.resolved_url)) {
          const currentCleaned = extractFirstHttpUrl(urlInput.value);
          if (currentCleaned === extracted) {
            urlInput.value = res.resolved_url;
            updateBadge(res.resolved_url);
          }
        }
      } catch (_) {}
    };

    if (resolveDebounceTimer) clearTimeout(resolveDebounceTimer);
    if (immediate) {
      await doResolve();
    } else {
      resolveDebounceTimer = setTimeout(doResolve, 220);
    }
  }

  async function autoDetectClipboard() {
    let candidate = '';
    try {
      const res = await invoke('get_clipboard_url_cmd');
      if (res && typeof res === 'string' && isValidVideoUrl(res)) {
        candidate = extractFirstHttpUrl(res);
      }
    } catch (_) {}

    if (!candidate && navigator.clipboard && navigator.clipboard.readText) {
      try {
        const text = await navigator.clipboard.readText();
        if (text && isValidVideoUrl(text)) {
          candidate = extractFirstHttpUrl(text);
        }
      } catch (_) {}
    }

    if (candidate) {
      urlInput.value = candidate;
      updateBadge(candidate);
      urlInput.focus();
      urlInput.select();
      resolveInputUrlIfNeeded(candidate, true);
      scheduleQdIqiyiList(candidate);
    } else {
      updateBadge('');
      urlInput.focus();
    }
  }

  async function triggerDownload() {
    if (isDownloading) return;
    const url = extractFirstHttpUrl(urlInput.value);

    if (!isValidVideoUrl(url)) {
      showStatus('Please enter a valid video URL (YouTube, TikTok, Facebook, Instagram, X, iQIYI) or a magnet link / .torrent file', 'error');
      urlInput.focus();
      return;
    }

    // 30/11/2026 — 1.0.8.2: an iQIYI album list showing means "download the
    // checked episodes" instead of the raw album URL.
    if (qdIqiyiEpisodes.length > 0) {
      isDownloading = true;
      btnDownload.disabled = true;
      btnDownloadText.textContent = 'Starting...';
      const ok = await startQdIqiyiBatch(qdCheckedIqiyiUrls());
      if (!ok) {
        btnDownload.disabled = false;
        btnDownloadText.textContent = 'Download';
        isDownloading = false;
        return;
      }
      dismissQdAfterStart();
      return;
    }

    isDownloading = true;
    showStatus('Download started in background...', 'success');
    btnDownload.disabled = true;
    btnDownloadText.textContent = 'Starting...';

    try {
      await invoke('video_dl_start', {
        request: {
          url: url,
          quality: selectedQuality,
          target_dir: null,
          channel_limit: null,
          embed_subtitles: false,
          custom_filename: null,
        }
      });
    } catch (err) {
      console.error('video_dl_start error:', err);
      showStatus('Error starting download: ' + err, 'error');
      btnDownload.disabled = false;
      btnDownloadText.textContent = 'Download';
      isDownloading = false;
      return;
    }

    // Auto dismiss after 400ms without stealing permanent focus
    setTimeout(async () => {
      await hideDialog();
      urlInput.value = '';
      btnDownload.disabled = false;
      btnDownloadText.textContent = 'Download';
      isDownloading = false;
      hideStatus();
    }, 400);
  }

  // Quality presets selection
  qualityButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      qualityButtons.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      selectedQuality = btn.dataset.quality || 'best';
    });
  });

  // URL input events
  urlInput.addEventListener('input', () => {
    hideStatus();
    updateBadge(urlInput.value);
    resolveInputUrlIfNeeded(urlInput.value, false);
    scheduleQdIqiyiList(urlInput.value);
  });

  urlInput.addEventListener('paste', () => {
    hideStatus();
    setTimeout(() => {
      updateBadge(urlInput.value);
      resolveInputUrlIfNeeded(urlInput.value, true);
      scheduleQdIqiyiList(urlInput.value);
    }, 20);
  });

  // Paste button
  btnPaste.addEventListener('click', async () => {
    hideStatus();
    let text = '';
    try {
      const res = await invoke('get_clipboard_url_cmd');
      if (res && typeof res === 'string') text = res.trim();
    } catch (_) {}

    if (!text && navigator.clipboard && navigator.clipboard.readText) {
      try {
        text = (await navigator.clipboard.readText() || '').trim();
      } catch (_) {}
    }

    if (text) {
      const cleaned = extractFirstHttpUrl(text);
      urlInput.value = cleaned;
      updateBadge(cleaned);
      urlInput.focus();
      resolveInputUrlIfNeeded(cleaned, true);
      scheduleQdIqiyiList(cleaned);
    }
  });

  // iQIYI episode picker buttons (30/11/2026 — 1.0.8.2)
  const btnIqiyiAllFree = document.getElementById('btn-iqiyi-all-free');
  if (btnIqiyiAllFree) {
    btnIqiyiAllFree.addEventListener('click', async () => {
      document.querySelectorAll('.qd-iqiyi-check').forEach(cb => { cb.checked = true; });
      isDownloading = true;
      const ok = await startQdIqiyiBatch(qdIqiyiEpisodes.filter(e => !e.vip).map(e => e.url));
      if (ok) dismissQdAfterStart();
      else isDownloading = false;
    });
  }
  const btnIqiyiSelected = document.getElementById('btn-iqiyi-selected');
  if (btnIqiyiSelected) {
    btnIqiyiSelected.addEventListener('click', async () => {
      isDownloading = true;
      const ok = await startQdIqiyiBatch(qdCheckedIqiyiUrls());
      if (ok) dismissQdAfterStart();
      else isDownloading = false;
    });
  }
  const btnIqiyiRelist = document.getElementById('btn-iqiyi-relist');
  if (btnIqiyiRelist) {
    btnIqiyiRelist.addEventListener('click', async () => {
      const url = extractFirstHttpUrl(urlInput.value);
      if (isIqiyiAlbumUrl(url)) await listQdIqiyiEpisodes(url);
    });
  }

  // Download button
  btnDownload.addEventListener('click', () => {
    triggerDownload();
  });

  // Close button
  btnClose.addEventListener('click', () => {
    hideDialog();
  });

  // Keyboard navigation: Enter to download, Escape to dismiss
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      hideDialog();
    } else if (e.key === 'Enter') {
      e.preventDefault();
      triggerDownload();
    }
  });

  // Tauri event listener for modal open
  if (window.__TAURI__ && window.__TAURI__.event && typeof window.__TAURI__.event.listen === 'function') {
    window.__TAURI__.event.listen('quick-download-opened', () => {
      hideStatus();
      clearQdIqiyiList();
      autoDetectClipboard();
    });
  }

  // Initial load
  window.addEventListener('DOMContentLoaded', () => {
    autoDetectClipboard();
  });
})();
