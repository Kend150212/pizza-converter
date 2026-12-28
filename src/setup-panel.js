/* =========================================================================
   Pizza Converter — Unified AI Quick Setup Panel (Apple Studio Style)
   Single clean popover for ALL complex multi-option features:
     - ai_studio         (AI Highlight: Smart Clips / Full Parts / Summary / Clean)
     - ai_dubbing        (AI Dubbing: Language / Voice / Clone / Tone / Visual Sub Styles)
     - ai_review         (AI Review: Language / Voice / Length / Aspect / Logo / Sub Style)
     - ai_burn_captions  (Burn Captions: Visual 6-Style Grid / Language / Size / Pos / Emoji)
     - ai_subtitles      (AI Subtitles: SRT/VTT/ASS/TXT + Full 28+ AI Language Dropdown)
     - ai_audiogram      (Audiogram: Exact 14 Settings Templates w/ AI photos / Aspect / Subs)
     - barcode_studio    (Barcode & Label Studio: Format / Layout / Brand / Price / Custom SKU)
   Simple 1-click actions remain directly on the radial wheel.
   100% English UI by default (User Rule #5).
   ========================================================================= */

(function () {
  const WORLD_LANGS = [
    { code: 'orig', name: 'Original (Auto-Detect Video Language)', target: '' },
    { code: 'en', name: 'English', target: 'sub_en' },
    { code: 'vi', name: 'Vietnamese', target: 'sub_vi' },
    { code: 'zh-CN', name: 'Chinese — Simplified', target: 'sub_zh' },
    { code: 'zh-TW', name: 'Chinese — Traditional', target: 'sub_custom' },
    { code: 'ja', name: 'Japanese', target: 'sub_ja' },
    { code: 'ko', name: 'Korean', target: 'sub_ko' },
    { code: 'es', name: 'Spanish', target: 'sub_es' },
    { code: 'fr', name: 'French', target: 'sub_fr' },
    { code: 'de', name: 'German', target: 'sub_custom' },
    { code: 'pt', name: 'Portuguese', target: 'sub_custom' },
    { code: 'it', name: 'Italian', target: 'sub_custom' },
    { code: 'ru', name: 'Russian', target: 'sub_custom' },
    { code: 'th', name: 'Thai', target: 'sub_custom' },
    { code: 'id', name: 'Indonesian', target: 'sub_custom' },
    { code: 'ms', name: 'Malay', target: 'sub_custom' },
    { code: 'tl', name: 'Filipino / Tagalog', target: 'sub_custom' },
    { code: 'hi', name: 'Hindi', target: 'sub_custom' },
    { code: 'ar', name: 'Arabic', target: 'sub_custom' },
    { code: 'tr', name: 'Turkish', target: 'sub_custom' },
    { code: 'nl', name: 'Dutch', target: 'sub_custom' },
    { code: 'pl', name: 'Polish', target: 'sub_custom' },
    { code: 'sv', name: 'Swedish', target: 'sub_custom' },
    { code: 'uk', name: 'Ukrainian', target: 'sub_custom' },
    { code: 'cs', name: 'Czech', target: 'sub_custom' },
    { code: 'el', name: 'Greek', target: 'sub_custom' },
    { code: 'he', name: 'Hebrew', target: 'sub_custom' },
    { code: 'ro', name: 'Romanian', target: 'sub_custom' },
    { code: 'hu', name: 'Hungarian', target: 'sub_custom' },
  ];

  const DUB_LANGS = [
    { target: 'dub_vi', code: 'vi', label: 'Vietnamese' },
    { target: 'dub_en', code: 'en', label: 'English' },
    { target: 'dub_zh', code: 'zh', label: 'Chinese' },
    { target: 'dub_ja', code: 'ja', label: 'Japanese' },
    { target: 'dub_ko', code: 'ko', label: 'Korean' },
    { target: 'dub_es', code: 'es', label: 'Spanish' },
    { target: 'dub_fr', code: 'fr', label: 'French' },
  ];

  const VOICES_BY_LANG = {
    vi: [
      { id: 'auto', label: 'Auto (VieNeu 48kHz Neural)' },
      { id: 'male', label: 'Male — Hai Dang (North Natural)' },
      { id: 'female', label: 'Female — Truc Ly (North Natural)' },
      { id: 'vi_hai_dang', label: 'Hai Dang (North · Natural Male)' },
      { id: 'vi_thien_minh', label: 'Thien Minh (North · Story Male)' },
      { id: 'vi_adam_bua', label: 'Adam (North · Playful Casual)' },
      { id: 'vi_thai_son', label: 'Thai Son (South · Story Male)' },
      { id: 'vi_duc_tri', label: 'Duc Tri (South · Narrative Male)' },
      { id: 'vi_quang_son', label: 'Quang Son (Central · Natural Male)' },
      { id: 'vi_truc_ly', label: 'Truc Ly (North · Natural Female)' },
      { id: 'vi_ngoc_huyen', label: 'Ngoc Huyen (North · Warm Female)' },
      { id: 'vi_thuc_doan', label: 'Thuc Doan (South · Story Female)' },
      { id: 'vi_my_duyen', label: 'My Duyen (South · Narrative Female)' },
      { id: 'vi_ngoc_tran', label: 'Ngoc Tran (Central · Natural Female)' },
    ],
    en: [
      { id: 'auto', label: 'Auto (Recommended)' },
      { id: 'male', label: 'Male (Default)' },
      { id: 'female', label: 'Female (Default)' },
      { id: 'andrew', label: 'Andrew (Recap Male)' },
      { id: 'ava', label: 'Ava (Studio Female)' },
      { id: 'brian', label: 'Brian (Deep Cinema)' },
      { id: 'emma', label: 'Emma (Warm Story)' },
    ],
    default: [
      { id: 'auto', label: 'Auto (Recommended)' },
      { id: 'male', label: 'Male (Default)' },
      { id: 'female', label: 'Female (Default)' },
    ],
  };

  const CAP_ANIMS = [
    { id: 'auto', label: 'Auto' },
    { id: 'pop', label: 'Pop Bounce' },
    { id: 'slide_up', label: 'Slide Up' },
    { id: 'slam', label: 'Zoom Slam' },
    { id: 'wave', label: 'Bounce Wave' },
    { id: 'typewriter', label: 'Typewriter' },
    { id: 'karaoke', label: 'Karaoke Fill' },
    { id: 'shake', label: 'Pulse Glow' },
    { id: 'fade', label: 'Smooth Fade' },
  ];

  const CAP_FONTS = [
    { id: 'auto', label: 'Auto (Style Default)' },
    { id: 'Impact', label: 'Impact — Bold Viral' },
    { id: 'Arial Black', label: 'Arial Black — Hormozi' },
    { id: 'Segoe UI Black', label: 'Segoe UI Black — Modern' },
    { id: 'Segoe UI Bold', label: 'Segoe UI Bold — Clean' },
    { id: 'Bahnschrift', label: 'Bahnschrift — Geometric' },
    { id: 'Franklin Gothic Medium', label: 'Franklin Gothic — Doc' },
    { id: 'Trebuchet MS', label: 'Trebuchet MS — Editorial' },
    { id: 'Verdana', label: 'Verdana — Wide Clear' },
    { id: 'Tahoma', label: 'Tahoma — Compact' },
    { id: 'Georgia', label: 'Georgia — Serif Story' },
    { id: 'Comic Sans MS', label: 'Comic Sans — Playful' },
    { id: 'Consolas', label: 'Consolas — Tech Mono' },
  ];

  const CAP_STYLES = [
    { id: 'beasty', label: 'Beasty', html: `<span>GO</span><span class="sp-hi-beasty">VIRAL</span>` },
    { id: 'hormozi', label: 'Hormozi', html: `<span>WIN</span><span class="sp-hi-hormozi">BIG</span>` },
    { id: 'karaoke', label: 'Karaoke', html: `<span class="sp-hi-karaoke">SING NOW</span>` },
    { id: 'marker', label: 'Marker', html: `<span>BIG</span><span class="sp-hi-marker">IDEA</span>` },
    { id: 'roleplay', label: 'Roleplay', html: `<span>WAIT</span><span class="sp-hi-role">NOW</span>` },
    { id: 'popline', label: 'Popline', html: `<span class="sp-base-popline">SO</span><span class="sp-hi-popline">CLEAN</span>` },
    { id: 'deep_diver', label: 'Deep Diver', html: `<span class="sp-box-diver"><span>Stay</span><span class="sp-hi-diver">Focus</span></span>` },
    { id: 'one_punch', label: 'One Punch', html: `<span class="sp-hi-punch">BOOM!</span>` },
    { id: 'glow', label: 'Glow', html: `<span class="sp-base-glow">Pure</span><span class="sp-hi-glow">Glow</span>` },
    { id: 'neon_pink', label: 'Neon Pink', html: `<span class="sp-base-neonpink">GO</span><span class="sp-hi-neonpink">LIVE</span>` },
    { id: 'gold_luxury', label: 'Gold', html: `<span>True</span><span class="sp-hi-gold">Gold</span>` },
    { id: 'minimal_box', label: 'Cinema', html: `<span class="sp-box-cinema">Clean story.</span>` },
    { id: 'electric_blue', label: 'Electric', html: `<span>GO</span><span class="sp-hi-electric">FAST</span>` },
    { id: 'comic_fire', label: 'Fire', html: `<span>HOT</span><span class="sp-hi-fire">TAKE</span>` },
  ];

  const AG_WAVE_STYLES = [
    { id: 'radial', label: 'Radial Ring' },
    { id: 'bars', label: 'Equalizer' },
    { id: 'mirror_bars', label: 'Bold Mirror' },
    { id: 'wave_line', label: 'Fluid Wave' },
    { id: 'dots', label: 'Dot Matrix' },
    { id: 'spectrum', label: 'Spectrum' },
    { id: 'progress_wave', label: 'Progress' },
    { id: 'vinyl_spin', label: 'Vinyl Spin' },
  ];

  // All 14 Audiogram templates — ALL 14 now ship with real AI studio photography!
  const AG_TEMPLATES = [
    { id: 'daily_cafe', label: 'Daily Cafe', icon: '☕', photo: true },
    { id: 'vinyl_vibes', label: 'Vinyl Vibes', icon: '💿', photo: true },
    { id: 'after_dark', label: 'After Dark', icon: '🌙', photo: true },
    { id: 'studio_pulse', label: 'Studio Pulse', icon: '🎙️', photo: true },
    { id: 'sunset_drive', label: 'Sunset Drive', icon: '🌇', photo: true },
    { id: 'neon_city', label: 'Neon City', icon: '⚡', photo: true },
    { id: 'forest_calm', label: 'Forest Calm', icon: '🌿', photo: true },
    { id: 'ocean_wave', label: 'Ocean Wave', icon: '🌊', photo: true },
    { id: 'golden_hour', label: 'Golden Hour', icon: '✨', photo: true },
    { id: 'retro_radio', label: 'Retro Radio', icon: '📻', photo: true },
    { id: 'stage_live', label: 'Stage Live', icon: '🎤', photo: true },
    { id: 'news_desk', label: 'News Desk', icon: '📺', photo: true },
    { id: 'storybook_kids', label: 'Storybook Kids', icon: '🌈', photo: true },
    { id: 'chefs_table', label: "Chef's Table", icon: '👨‍🍳', photo: true },
  ];

  const agPhotoCache = {};
  let agPhotosLoading = false;

  const AUDIO_EXTS = ['mp3', 'wav', 'flac', 'ogg', 'm4a', 'aac', 'wma'];
  const IMAGE_EXTS = ['png', 'jpg', 'jpeg', 'webp', 'bmp', 'avif', 'heic', 'heif', 'tiff', 'gif'];
  const ALL_MODES = ['ai_studio', 'ai_dubbing', 'ai_review', 'ai_burn_captions', 'ai_subtitles', 'ai_audiogram', 'barcode_studio'];

  const state = {
    mode: 'ai_studio',
    remember: true,

    hlMode: 'ai_shorts',
    clipCount: 'auto',
    clipDur: 'mix',
    summaryDur: 'auto',
    aspect: '9:16',
    captions: true,
    cleanFillers: true,
    capStyle: 'beasty',

    dubTarget: 'dub_vi',
    dubVoice: 'auto',
    dubContext: 'auto',
    dubCapStyle: 'beasty',
    dubReuseSidecar: false,
    dubSidecarInfo: null,

    revTarget: 'rev_pin_1',
    revVoice: 'auto',
    revLength: 'auto_scale',
    revGenre: 'auto',
    revAspect: '16:9',
    revCaptions: true,
    revCapStyle: 'beasty',
    revLogo: true,

    bcStyle: 'beasty',
    bcLang: 'orig',
    bcSize: 'medium',
    bcPos: 'bottom',
    bcEmoji: true,
    capAnim: 'auto',
    capFont: 'auto',

    subFormat: 'srt',       // srt | vtt | ass | txt
    subLangCode: 'orig',    // orig | en | vi | zh-CN | ...
    subBilingual: false,

    agTemplate: 'daily_cafe',
    agAspect: '1:1',
    agWaveStyle: 'radial',
    agCaptions: true,
    agCapStyle: 'beasty',

    bcdFormat: 'code128',   // code128 | ean13 | upca | code39 | ean8 | qr
    bcdLayout: 'bc_with_photo', // bc_only_png | bc_with_photo | bc_stamp_photo | bc_sheet_a4
    bcdBrand: '',
    bcdPrice: '',
    bcdCustomCode: '',
    bcdShowBrand: true,
    bcdShowPrice: true,
  };

  function panelEl() {
    return document.getElementById('setup-panel');
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function getFileExt() {
    return (getFileBaseName().split('.').pop() || '').toLowerCase();
  }

  function isAudioFile() {
    return AUDIO_EXTS.includes(getFileExt());
  }

  function isImageFile() {
    return IMAGE_EXTS.includes(getFileExt());
  }

  function autoClipEstimate(durSec) {
    if (durSec >= 600) return Math.max(6, Math.min(30, Math.round(durSec / 210)));
    if (durSec >= 240) return 5;
    return 3;
  }

  function partLengthSecs(durKey) {
    if (durKey === 'long_3m') return 180;
    if (durKey === 'med_90') return 90;
    if (durKey === 'short_60') return 60;
    return 120;
  }

  function autoSummaryMin(durSec) {
    if (!durSec || durSec <= 0) return 5;
    let sec;
    if (durSec < 600) sec = Math.max(60, Math.min(240, durSec * 0.32));
    else if (durSec < 1800) sec = Math.max(180, durSec * 0.22);
    else sec = Math.min(1800, Math.max(360, durSec * 0.20));
    sec = Math.min(durSec * 0.85, sec);
    return Math.max(1, Math.round(sec / 60));
  }

  function parseSummaryMins(val, durSec) {
    const s = String(val || 'auto').trim().toLowerCase().replace(/^custom_/, '');
    if (s.endsWith('%')) {
      const pct = Math.max(5, Math.min(85, parseFloat(s.slice(0, -1)) || 20));
      const sec = durSec > 0 ? durSec * (pct / 100) : pct * 6;
      return Math.max(1, Math.round(sec / 60));
    }
    if (s.endsWith('m') || /^\d+$/.test(s)) {
      const m = Math.max(1, Math.min(180, parseInt(s, 10) || 1));
      if (durSec > 0) return Math.max(1, Math.min(Math.floor((durSec * 0.85) / 60) || 1, m));
      return m;
    }
    return autoSummaryMin(durSec);
  }

  function autoReviewMin(durSec) {
    if (!durSec || durSec <= 0) return 3;
    const sec = durSec >= 300 ? Math.max(180, Math.min(1200, durSec * 0.30)) : Math.max(60, Math.min(durSec * 0.65, 165));
    return Math.max(1, Math.round(sec / 60));
  }

  function parseReviewCustomMin(val) {
    const s = String(val || '').trim().toLowerCase().replace(/^custom_/, '');
    if (/^\d+m?$/.test(s)) return Math.max(1, Math.min(180, parseInt(s, 10) || 1));
    return null;
  }

  function getFileBaseName() {
    const f = (typeof files !== 'undefined' && files && files[0]) ? files[0] : '';
    const norm = f.replace(/\\/g, '/');
    return norm.split('/').pop() || 'Media';
  }

  function loadStateFromCfg() {
    if (typeof aiCfg === 'undefined' || !aiCfg) return;
    state.clipCount = String(aiCfg.clip_count || 'auto');
    state.clipDur = aiCfg.clip_duration || 'mix';
    state.summaryDur = aiCfg.summary_duration || 'auto';
    state.aspect = aiCfg.aspect || '9:16';
    state.captions = aiCfg.captions !== false;
    state.cleanFillers = aiCfg.clean_fillers !== false;
    state.capStyle = aiCfg.cap_style || 'beasty';

    state.dubContext = aiCfg.dub_context || 'auto';
    state.dubVoice = aiCfg.dub_voice || 'auto';
    state.dubCapStyle = aiCfg.dub_burn_sub === false ? 'none' : (aiCfg.dub_cap_style || 'beasty');

    state.revLength = aiCfg.review_length || 'auto_scale';
    state.revGenre = aiCfg.review_genre || 'auto';
    state.revAspect = aiCfg.review_aspect || '16:9';
    state.revCaptions = aiCfg.review_captions !== false;
    state.revCapStyle = aiCfg.review_cap_style || 'beasty';
    state.revLogo = aiCfg.review_logo_enabled !== false;

    state.bcStyle = aiCfg.cap_style || 'beasty';
    state.bcLang = aiCfg.cap_lang || 'orig';
    state.bcSize = aiCfg.cap_size || 'medium';
    state.bcPos = aiCfg.cap_pos || 'bottom';
    state.bcEmoji = aiCfg.cap_emoji !== false;
    state.capAnim = aiCfg.cap_anim || 'auto';
    state.capFont = aiCfg.cap_font || 'auto';

    state.agTemplate = aiCfg.ag_template || 'daily_cafe';
    state.agAspect = aiCfg.ag_aspect || '1:1';
    state.agWaveStyle = aiCfg.ag_wave_style || 'radial';
    state.agCaptions = aiCfg.ag_captions !== false;
    state.agCapStyle = aiCfg.ag_cap_style || aiCfg.cap_style || 'beasty';

    state.subBilingual = !!aiCfg.sub_bilingual;

    state.bcdFormat = aiCfg.bc_format || 'code128';
    const rawBcLayout = String(aiCfg.bc_layout || 'with_photo').replace(/^bc_/, '');
    state.bcdLayout = ['only_png', 'with_photo', 'stamp_photo', 'sheet_a4'].includes(rawBcLayout)
      ? `bc_${rawBcLayout}`
      : 'bc_with_photo';
    state.bcdBrand = aiCfg.bc_brand_text || '';
    state.bcdPrice = aiCfg.bc_price_text || '';
    state.bcdCustomCode = aiCfg.bc_custom_code || '';
    state.bcdShowBrand = aiCfg.bc_show_brand !== false;
    state.bcdShowPrice = aiCfg.bc_show_price !== false;
  }

  function voiceOptionsForLang(code) {
    const list = (VOICES_BY_LANG[code] || VOICES_BY_LANG.default).slice();
    if (typeof userClonedVoices !== 'undefined' && Array.isArray(userClonedVoices)) {
      userClonedVoices.forEach(c => {
        if (c && c.id) {
          list.push({ id: c.id, label: `Cloned: ${c.name || c.id}` });
        }
      });
    }
    return list;
  }

  function renderCapStyleGrid(stateKey, activeVal, includeOff) {
    const cards = [];
    if (includeOff) {
      cards.push(`
        <button type="button" class="sp-cap-card ${activeVal === 'none' ? 'active' : ''}" data-sp-set="${stateKey}" data-val="none">
          <div class="sp-cap-off-btn">No Subs</div>
          <span class="sp-cap-name">Off</span>
        </button>
      `);
    }
    const fontCss = (state.capFont && state.capFont !== 'auto') ? ` style="font-family:'${esc(state.capFont)}',sans-serif;"` : '';
    CAP_STYLES.forEach(s => {
      cards.push(`
        <button type="button" class="sp-cap-card ${activeVal === s.id ? 'active' : ''}" data-sp-set="${stateKey}" data-val="${s.id}">
          <div class="sp-cap-preview"${fontCss}>${s.html}</div>
          <span class="sp-cap-name">${s.label}</span>
        </button>
      `);
    });
    return `<div class="sp-cap-grid">${cards.join('')}</div>`;
  }

  function renderAnimFontControls() {
    return `
      <div class="sp-field">
        <div class="sp-label">Motion Animation</div>
        <div class="sp-seg">
          ${CAP_ANIMS.map(a => `<button type="button" class="sp-pill ${state.capAnim === a.id ? 'active' : ''}" data-sp-set="capAnim" data-val="${a.id}">${a.label}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field-row">
        <span class="sp-label">Font Family</span>
        <select class="sp-select" id="sp-cap-font">
          ${CAP_FONTS.map(f => `<option value="${esc(f.id)}" ${f.id === state.capFont ? 'selected' : ''}${f.id !== 'auto' ? ` style="font-family:'${esc(f.id)}',sans-serif;"` : ''}>${esc(f.label)}</option>`).join('')}
        </select>
      </div>
    `;
  }

  function computeEstimate() {
    const dur = (typeof videoDurationSec === 'number' && videoDurationSec > 0) ? videoDurationSec : 0;
    const baseName = getFileBaseName();
    if (state.mode === 'ai_studio') {
      if (state.hlMode === 'ai_full_parts') {
        const plen = partLengthSecs(state.clipDur);
        const estP = dur > 0 ? Math.max(1, Math.round(dur / plen)) : '?';
        return `Est: <b>${estP} sequential parts</b> (~${Math.round(plen / 60 * 10) / 10}m each · 100% coverage) · ${esc(state.aspect)}`;
      }
      if (state.hlMode === 'ai_summary') {
        const estMin = parseSummaryMins(state.summaryDur, dur);
        const estChapters = dur > 0 ? Math.min(24, Math.max(5, Math.floor(dur / 180) + 1)) : 8;
        const pctTxt = dur > 0 ? ` (${Math.round(Math.min(85, (estMin * 60 / dur) * 100))}% of video)` : '';
        return `Est: <b>~${estMin}m summary</b>${pctTxt} · ${estChapters} chapters · ${esc(state.aspect)} · Captions ${state.captions ? state.capStyle : 'OFF'}`;
      }
      if (state.hlMode === 'ai_clean_um') {
        return `Est: <b>1 cleaned video</b> (fillers &amp; pauses cut) · ${esc(state.aspect)}`;
      }
      const n = state.clipCount === 'auto' ? `~${autoClipEstimate(dur)}` : state.clipCount;
      return `Est: <b>${n} clips</b> · Full-episode scan · ${esc(state.aspect)} · Captions ${state.captions ? state.capStyle : 'OFF'}`;
    }
    if (state.mode === 'ai_dubbing') {
      const langObj = DUB_LANGS.find(x => x.target === state.dubTarget) || DUB_LANGS[0];
      const capTxt = state.dubCapStyle === 'none' ? 'No subs' : `Style: ${state.dubCapStyle}`;
      const reuseTxt = (state.dubSidecarInfo && state.dubSidecarInfo.exists && state.dubReuseSidecar) ? ' · Reusing translation' : '';
      return `Out: <b>${langObj.label} dub</b> · ${capTxt}${reuseTxt}`;
    }
    if (state.mode === 'ai_review') {
      let lenTxt = 'Auto (~30%)';
      const customMin = parseReviewCustomMin(state.revLength);
      if (customMin !== null) {
        const capped = dur > 0 ? Math.min(Math.max(1, Math.round((dur * 0.85) / 60)), customMin) : customMin;
        lenTxt = `~${capped}m (custom)`;
      } else if (dur > 60 && state.revLength === 'auto_scale') {
        const s = Math.round(dur >= 300 ? Math.max(180, Math.min(1200, dur * 0.30)) : Math.max(60, Math.min(dur * 0.65, 165)));
        lenTxt = `~${Math.floor(s / 60)}m ${s % 60}s`;
      } else {
        lenTxt = { short_90s: '~90s', std_3m: '~3m', deep_5m: '~5m', full_10m: '~10m' }[state.revLength] || lenTxt;
      }
      return `Est: <b>${lenTxt} recap</b> · ${esc(state.revAspect)} · Captions ${state.revCaptions ? state.revCapStyle : 'OFF'}`;
    }
    if (state.mode === 'ai_audiogram') {
      const tplObj = AG_TEMPLATES.find(x => x.id === state.agTemplate) || AG_TEMPLATES[0];
      const wsObj = AG_WAVE_STYLES.find(x => x.id === state.agWaveStyle) || AG_WAVE_STYLES[0];
      return `Out: <b>${esc(tplObj.label)}</b> · ${esc(wsObj.label)} · ${esc(state.agAspect)} · Captions ${state.agCaptions ? esc(state.agCapStyle) : 'OFF'}`;
    }
    if (state.mode === 'ai_subtitles') {
      const langObj = WORLD_LANGS.find(x => x.code === state.subLangCode) || WORLD_LANGS[0];
      const isTrans = state.subLangCode !== 'orig';
      return `Out: <b>${state.subFormat.toUpperCase()}</b> · ${isTrans ? `AI Translate → ${esc(langObj.name)}` : 'Original audio language'}${isTrans && state.subBilingual ? ' (2-Line)' : ''}`;
    }
    if (state.mode === 'barcode_studio') {
      const layNames = { bc_only_png: 'Barcode PNG', bc_with_photo: 'Photo + Tag Card', bc_stamp_photo: 'Stamped Photo', bc_sheet_a4: 'A4 Sheet PDF' };
      return `Out: <b>${esc(state.bcdFormat.toUpperCase())}</b> · ${layNames[state.bcdLayout] || 'Label'}${state.bcdCustomCode ? ` · Code: ${esc(state.bcdCustomCode)}` : ''}`;
    }
    return `Out: <b>${esc(baseName.replace(/\.[^.]+$/, ''))}_captioned.mp4</b> · Style: ${esc(state.bcStyle)} · ${esc(state.bcPos)}`;
  }

  function renderHighlightBody() {
    const dur = (typeof videoDurationSec === 'number' && videoDurationSec > 0) ? videoDurationSec : 0;
    const estAuto = autoClipEstimate(dur);
    const isShorts = state.hlMode === 'ai_shorts';
    const isParts = state.hlMode === 'ai_full_parts';
    const isSummary = state.hlMode === 'ai_summary';
    const showLen = isShorts || isParts;
    const estSumAuto = autoSummaryMin(dur);
    const curSumMin = parseSummaryMins(state.summaryDur, dur);
    const maxSumMin = dur > 0 ? Math.max(1, Math.floor((dur * 0.85) / 60)) : 180;

    return `
      <div class="sp-field">
        <div class="sp-label">Mode</div>
        <div class="sp-seg">
          <button type="button" class="sp-pill ${state.hlMode === 'ai_shorts' ? 'active' : ''}" data-sp-set="hlMode" data-val="ai_shorts">Smart Clips</button>
          <button type="button" class="sp-pill ${state.hlMode === 'ai_full_parts' ? 'active' : ''}" data-sp-set="hlMode" data-val="ai_full_parts">Full Parts</button>
          <button type="button" class="sp-pill ${state.hlMode === 'ai_summary' ? 'active' : ''}" data-sp-set="hlMode" data-val="ai_summary">Summary</button>
          <button type="button" class="sp-pill ${state.hlMode === 'ai_clean_um' ? 'active' : ''}" data-sp-set="hlMode" data-val="ai_clean_um">Clean Speech</button>
        </div>
      </div>

      ${isShorts ? `
      <div class="sp-field">
        <div class="sp-label-line">
          <span class="sp-label">Clip Count</span>
          <span class="sp-hint">Auto ≈ ${estAuto} · Custom (1–40): <input type="number" class="sp-num-input" id="sp-clip-num" min="1" max="40" value="${state.clipCount === 'auto' ? estAuto : esc(state.clipCount)}" /></span>
        </div>
        <div class="sp-seg">
          ${['auto', '5', '10', '15', '20', '30', '40'].map(v => {
            const lbl = v === 'auto' ? `Auto (~${estAuto})` : v;
            return `<button type="button" class="sp-pill ${state.clipCount === v ? 'active' : ''}" data-sp-set="clipCount" data-val="${v}">${lbl}</button>`;
          }).join('')}
        </div>
      </div>` : ''}

      ${isSummary ? `
      <div class="sp-field">
        <div class="sp-label-line">
          <span class="sp-label">Summary Length</span>
          <span class="sp-hint">Auto ≈ ${estSumAuto}m · Custom (1–${maxSumMin}m): <input type="number" class="sp-num-input" id="sp-summary-min" min="1" max="${maxSumMin}" value="${curSumMin}" /></span>
        </div>
        <div class="sp-seg">
          ${[['auto', `Auto (~${estSumAuto}m)`], ['5m', '5m'], ['10m', '10m'], ['15m', '15m'], ['20m', '20m'], ['30m', '30m']]
            .map(([v, l]) => `<button type="button" class="sp-pill ${state.summaryDur === v ? 'active' : ''}" data-sp-set="summaryDur" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>` : ''}

      ${showLen ? `
      <div class="sp-field">
        <div class="sp-label">${isParts ? 'Part Length' : 'Clip Length'}</div>
        <div class="sp-seg">
          ${(isParts
            ? [['short_60', '60s'], ['med_90', '90s'], ['long_2m', '2m'], ['long_3m', '3m']]
            : [['mix', 'Mix 1–3m'], ['short_60', '30–60s'], ['med_90', '60–90s'], ['long_2m', '~2m'], ['long_3m', '~3m']]
          ).map(([v, l]) => `<button type="button" class="sp-pill ${state.clipDur === v ? 'active' : ''}" data-sp-set="clipDur" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>` : ''}

      <div class="sp-field">
        <div class="sp-label">Aspect Ratio</div>
        <div class="sp-seg">
          ${[['9:16', '9:16 Auto'], ['9:16_fit', '9:16 Fit'], ['9:16_crop', '9:16 Crop'], ['16:9', '16:9 Orig']]
            .map(([v, l]) => `<button type="button" class="sp-pill ${state.aspect === v ? 'active' : ''}" data-sp-set="aspect" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field-row">
        <div>
          <div class="sp-label">Burn Captions</div>
          <div class="sp-hint">Pick visual subtitle style below</div>
        </div>
        <button type="button" class="sp-toggle" data-sp-toggle="captions" aria-pressed="${state.captions ? 'true' : 'false'}"><span class="sp-knob"></span></button>
      </div>

      ${state.captions ? renderCapStyleGrid('capStyle', state.capStyle, false) + renderAnimFontControls() : ''}

      <div class="sp-field-row">
        <div>
          <div class="sp-label">Remove Fillers</div>
          <div class="sp-hint">Cut "um, uh, ah" and dead air pauses</div>
        </div>
        <button type="button" class="sp-toggle" data-sp-toggle="cleanFillers" aria-pressed="${state.cleanFillers ? 'true' : 'false'}"><span class="sp-knob"></span></button>
      </div>
    `;
  }

  function renderDubbingBody() {
    const langObj = DUB_LANGS.find(x => x.target === state.dubTarget) || DUB_LANGS[0];
    const voices = voiceOptionsForLang(langObj.code);
    const hasClone = (typeof userClonedVoices !== 'undefined' && Array.isArray(userClonedVoices) && userClonedVoices.length > 0);
    const sc = state.dubSidecarInfo;

    return `
      <div class="sp-field-row no-border">
        <span class="sp-label">Target Language</span>
        <select class="sp-select" id="sp-dub-lang">
          ${DUB_LANGS.map(l => `<option value="${l.target}" ${l.target === state.dubTarget ? 'selected' : ''}>${l.label}</option>`).join('')}
        </select>
      </div>

      <div class="sp-field-row">
        <div>
          <div class="sp-label">Voice</div>
          ${!hasClone ? `<button type="button" class="sp-link-btn" id="sp-open-voicestudio">+ Clone a voice</button>` : ''}
        </div>
        <select class="sp-select" id="sp-dub-voice">
          ${voices.map(v => `<option value="${esc(v.id)}" ${v.id === state.dubVoice ? 'selected' : ''}>${esc(v.label)}</option>`).join('')}
        </select>
      </div>

      <div class="sp-field">
        <div class="sp-label-line">
          <span class="sp-label">Genre &amp; Pronoun Register</span>
          <span class="sp-hint">Locks character pronouns</span>
        </div>
        <div class="sp-seg">
          ${[
            ['auto', 'Auto'],
            ['us_movie', 'US Movie'],
            ['cn_modern', 'CN Modern'],
            ['cn_historical', 'CN Historical'],
            ['cinema', 'Cinema'],
            ['vlog', 'Vlog'],
            ['documentary', 'Documentary'],
            ['news', 'News'],
          ].map(([v, l]) => `<button type="button" class="sp-pill ${state.dubContext === v ? 'active' : ''}" data-sp-set="dubContext" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field">
        <div class="sp-label">Subtitle Style Preview</div>
        ${renderCapStyleGrid('dubCapStyle', state.dubCapStyle, true)}
      </div>

      ${state.dubCapStyle !== 'none' ? renderAnimFontControls() : ''}

      ${sc && sc.exists ? `
      <div class="sp-sidecar-row">
        <span>Saved ${esc((sc.target_lang || '').toUpperCase())} translation found (${sc.segments || 0} lines)</span>
        <button type="button" class="sp-toggle" data-sp-toggle="dubReuseSidecar" aria-pressed="${state.dubReuseSidecar ? 'true' : 'false'}"><span class="sp-knob"></span></button>
      </div>` : ''}
    `;
  }

  function renderReviewBody() {
    const pins = (typeof aiCfg !== 'undefined' && Array.isArray(aiCfg.review_pins) && aiCfg.review_pins.length)
      ? aiCfg.review_pins
      : [{ slot: 1, lang_code: 'en', lang_name: 'English' }];
    const activePin = pins.find(p => `rev_pin_${p.slot}` === state.revTarget) || pins[0];
    const voices = voiceOptionsForLang(activePin.lang_code || 'en');

    return `
      <div class="sp-field-row no-border">
        <span class="sp-label">Output Language</span>
        <select class="sp-select" id="sp-rev-target">
          ${pins.map(p => `<option value="rev_pin_${p.slot}" ${`rev_pin_${p.slot}` === state.revTarget ? 'selected' : ''}>${esc(p.lang_name || p.lang_code)}</option>`).join('')}
          <option value="rev_custom" ${state.revTarget === 'rev_custom' ? 'selected' : ''}>Custom (${esc((aiCfg && aiCfg.review_custom_lang_name) || 'Other')})</option>
        </select>
      </div>

      <div class="sp-field-row">
        <span class="sp-label">Narrator Voice</span>
        <select class="sp-select" id="sp-rev-voice">
          ${voices.map(v => `<option value="${esc(v.id)}" ${v.id === state.revVoice ? 'selected' : ''}>${esc(v.label)}</option>`).join('')}
        </select>
      </div>

      <div class="sp-field">
        <div class="sp-label-line">
          <span class="sp-label">Recap Length</span>
          <span class="sp-hint">Auto ≈ ${autoReviewMin(typeof videoDurationSec === 'number' ? videoDurationSec : 0)}m · Custom (m): <input type="number" class="sp-num-input" id="sp-rev-min" min="1" max="120" value="${parseReviewCustomMin(state.revLength) || autoReviewMin(typeof videoDurationSec === 'number' ? videoDurationSec : 0)}" /></span>
        </div>
        <div class="sp-seg">
          ${[['auto_scale', 'Auto 30%'], ['short_90s', '~90s'], ['std_3m', '~3m'], ['deep_5m', '~5m'], ['full_10m', '~10m'], ['15m', '~15m']]
            .map(([v, l]) => `<button type="button" class="sp-pill ${state.revLength === v ? 'active' : ''}" data-sp-set="revLength" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field-row">
        <span class="sp-label">Aspect Ratio</span>
        <div class="sp-seg">
          ${[['16:9', '16:9 Orig'], ['9:16', '9:16 Auto']]
            .map(([v, l]) => `<button type="button" class="sp-pill ${state.revAspect === v ? 'active' : ''}" data-sp-set="revAspect" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field-row">
        <span class="sp-label">Burn Captions</span>
        <button type="button" class="sp-toggle" data-sp-toggle="revCaptions" aria-pressed="${state.revCaptions ? 'true' : 'false'}"><span class="sp-knob"></span></button>
      </div>

      ${state.revCaptions ? renderCapStyleGrid('revCapStyle', state.revCapStyle, false) + renderAnimFontControls() : ''}

      <div class="sp-field-row">
        <span class="sp-label">Brand Logo Overlay</span>
        <button type="button" class="sp-toggle" data-sp-toggle="revLogo" aria-pressed="${state.revLogo ? 'true' : 'false'}"><span class="sp-knob"></span></button>
      </div>
    `;
  }

  function renderCaptionsBody() {
    return `
      <div class="sp-field">
        <div class="sp-label">Caption Style Preview (14 CapCut-Grade Styles)</div>
        ${renderCapStyleGrid('bcStyle', state.bcStyle, false)}
      </div>

      ${renderAnimFontControls()}

      <div class="sp-field-row">
        <span class="sp-label">Language</span>
        <select class="sp-select" id="sp-bc-lang">
          ${WORLD_LANGS.map(l => `<option value="${esc(l.code)}" ${l.code === state.bcLang ? 'selected' : ''}>${esc(l.name)}</option>`).join('')}
        </select>
      </div>

      <div class="sp-field-row">
        <span class="sp-label">Font Size</span>
        <div class="sp-seg">
          ${[['small', 'S'], ['medium', 'M'], ['large', 'L']]
            .map(([v, l]) => `<button type="button" class="sp-pill ${state.bcSize === v ? 'active' : ''}" data-sp-set="bcSize" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field-row">
        <span class="sp-label">Position</span>
        <div class="sp-seg">
          ${[['bottom', 'Bottom'], ['middle', 'Middle']]
            .map(([v, l]) => `<button type="button" class="sp-pill ${state.bcPos === v ? 'active' : ''}" data-sp-set="bcPos" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field-row">
        <span class="sp-label">Smart Emoji Overlay</span>
        <button type="button" class="sp-toggle" data-sp-toggle="bcEmoji" aria-pressed="${state.bcEmoji ? 'true' : 'false'}"><span class="sp-knob"></span></button>
      </div>
    `;
  }

  function renderSubtitlesBody() {
    const isTrans = state.subLangCode !== 'orig';
    return `
      <div class="sp-field-row no-border">
        <div>
          <div class="sp-label">Source Language</div>
          <div class="sp-hint">Original spoken language inside this file</div>
        </div>
        <span class="sp-hint" style="font-weight:600;">Auto-detected by AI</span>
      </div>

      <div class="sp-field">
        <div class="sp-label">Export Format</div>
        <div class="sp-seg">
          ${[['srt', 'SRT'], ['vtt', 'VTT'], ['ass', 'ASS'], ['txt', 'TXT (Transcript)']]
            .map(([v, l]) => `<button type="button" class="sp-pill ${state.subFormat === v ? 'active' : ''}" data-sp-set="subFormat" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field-row">
        <div>
          <div class="sp-label">Output Language</div>
          <div class="sp-hint">Original or AI-translate to any language</div>
        </div>
        <select class="sp-select" id="sp-sub-lang">
          ${WORLD_LANGS.map(l => `<option value="${esc(l.code)}" ${l.code === state.subLangCode ? 'selected' : ''}>${esc(l.name)}</option>`).join('')}
        </select>
      </div>

      ${isTrans ? `
      <div class="sp-field-row">
        <div>
          <div class="sp-label">Bilingual (2-Line)</div>
          <div class="sp-hint">Show original speech above translation</div>
        </div>
        <button type="button" class="sp-toggle" data-sp-toggle="subBilingual" aria-pressed="${state.subBilingual ? 'true' : 'false'}"><span class="sp-knob"></span></button>
      </div>` : ''}
    `;
  }

  const AG_PALETTES = {
    daily_cafe: ['#f5c682', '#d98a46'],
    vinyl_vibes: ['#ff6b4a', '#ffc456'],
    after_dark: ['#fbcf6e', '#93c5fd'],
    studio_pulse: ['#2dd4bf', '#38bdf8'],
    sunset_drive: ['#ff7e5f', '#feb47b'],
    neon_city: ['#ff4fd8', '#38bdf8'],
    forest_calm: ['#4ade80', '#a7f3d0'],
    ocean_wave: ['#38bdf8', '#7dd3fc'],
    golden_hour: ['#f5c542', '#fde68a'],
    retro_radio: ['#f5a648', '#d97706'],
    stage_live: ['#fbbf24', '#f43f5e'],
    news_desk: ['#38bdf8', '#ef4444'],
    storybook_kids: ['#f472b6', '#facc15'],
    chefs_table: ['#fb923c', '#fde047'],
  };

  let spAgRaf = 0;

  function stopSpAgLiveLoop() {
    if (spAgRaf) {
      cancelAnimationFrame(spAgRaf);
      spAgRaf = 0;
    }
  }

  function startSpAgLiveLoop() {
    if (spAgRaf) return;
    const tick = (ms) => {
      if (!window._setupPanelOpen || state.mode !== 'ai_audiogram') {
        spAgRaf = 0;
        return;
      }
      spAgRaf = requestAnimationFrame(tick);
      const cv = document.getElementById('sp-ag-live-canvas');
      if (!cv) return;
      const rect = cv.getBoundingClientRect();
      const w = Math.max(80, Math.round(rect.width));
      const h = Math.max(60, Math.round(rect.height));
      if (cv.width !== w || cv.height !== h) {
        cv.width = w;
        cv.height = h;
      }
      const ctx = cv.getContext('2d');
      if (!ctx) return;
      ctx.clearRect(0, 0, w, h);

      // Subtle vignette scrim so waveform & title always pop over any photo
      const vg = ctx.createRadialGradient(w / 2, h * 0.48, Math.min(w, h) * 0.08, w / 2, h / 2, Math.max(w, h) * 0.72);
      vg.addColorStop(0, 'rgba(6,10,18,0.18)');
      vg.addColorStop(1, 'rgba(6,10,18,0.62)');
      ctx.fillStyle = vg;
      ctx.fillRect(0, 0, w, h);

      const [c1, c2] = AG_PALETTES[state.agTemplate] || ['#2dd4bf', '#38bdf8'];
      const t = ms * 0.001;
      const cx = w / 2, cy = h * 0.48;
      const spanW = w * 0.78, x0 = (w - spanW) / 2;
      const maxAmp = Math.min(w, h) * 0.175;
      const ws = state.agWaveStyle || 'radial';
      const prog = (t * 0.14) % 1.0;

      // Top title pill
      const tplObj = AG_TEMPLATES.find(x => x.id === state.agTemplate) || AG_TEMPLATES[0];
      const titleTxt = tplObj.label.toUpperCase();
      const tFs = Math.max(8, Math.round(Math.min(w, h) * 0.062));
      ctx.font = `700 ${tFs}px -apple-system, Segoe UI, sans-serif`;
      const tw = ctx.measureText(titleTxt).width;
      const pPadX = 8, pH = tFs + 8;
      const px0 = (w - (tw + pPadX * 2 + 8)) / 2;
      const py0 = Math.max(7, h * 0.07);
      ctx.fillStyle = 'rgba(10,14,24,0.66)';
      ctx.strokeStyle = c1 + 'aa';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(px0, py0, tw + pPadX * 2 + 8, pH, pH / 2);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = c1;
      ctx.beginPath();
      ctx.arc(px0 + pPadX + 1, py0 + pH / 2, Math.max(2, tFs * 0.25), 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = '#ffffff';
      ctx.textBaseline = 'middle';
      ctx.fillText(titleTxt, px0 + pPadX + 7, py0 + pH / 2 + 0.5);

      // Playback progress bar (shifted above TikTok/Reels/Shorts bottom UI on 9:16)
      const isVert = state.agAspect === '9:16';
      const pbY = isVert ? h * 0.795 : h * 0.90;
      ctx.fillStyle = 'rgba(255,255,255,0.24)';
      ctx.beginPath();
      ctx.roundRect(x0, pbY, spanW, 3, 2);
      ctx.fill();
      ctx.fillStyle = c1;
      ctx.beginPath();
      ctx.roundRect(x0, pbY, Math.max(4, spanW * prog), 3, 2);
      ctx.fill();

      // Caption preview mirroring caption_styles.py 1:1 in platform-safe bottom zone
      if (state.agCaptions) {
        const capSpecs = {
          beasty:        { w1: 'GO ',     w2: 'VIRAL',  base: '#FFFFFF', act: '#FFD600', out: '#000000', outW: 3.2, box: null, glow: null, fs: 0.062, font: 'Impact, Arial Black, sans-serif' },
          hormozi:       { w1: 'WIN ',    w2: 'BIG',    base: '#FFFFFF', act: '#22FF66', out: '#05080D', outW: 3.2, box: null, glow: null, fs: 0.062, font: 'Arial Black, sans-serif' },
          karaoke:       { w1: 'SING ',   w2: 'NOW',    base: '#E8ECEF', act: '#FFC800', out: '#121822', outW: 2.8, box: null, glow: null, fs: 0.060, font: 'Segoe UI Black, Arial Black, sans-serif', swap: true },
          marker:        { w1: 'BIG ',    w2: 'IDEA',   base: '#FFFFFF', act: '#111418', out: '#0A0D12', outW: 2.6, box: 'active', boxCol: '#FFE100', fs: 0.058, font: 'Segoe UI Black, Arial Black, sans-serif' },
          roleplay:      { w1: 'WAIT ',   w2: 'NOW',    base: '#FFFFFF', act: '#FFFFFF', out: '#000000', outW: 2.6, box: 'active', boxCol: '#E62828', fs: 0.060, font: 'Impact, Arial Black, sans-serif' },
          popline:       { w1: 'SO ',     w2: 'CLEAN',  base: '#FFFFFF', act: '#FF9EC8', out: '#FF2E88', outW: 3.6, box: null, glow: '#480D2B', fs: 0.060, font: 'Segoe UI Black, Arial Black, sans-serif' },
          deep_diver:    { w1: 'Stay ',   w2: 'Focus',  base: '#F8FAFC', act: '#38BDF8', out: '#1E293B', outW: 1.0, box: 'phrase', boxCol: 'rgba(15,29,43,0.78)', border: 'rgba(56,189,248,0.45)', fs: 0.054, font: 'Segoe UI, sans-serif' },
          one_punch:     { w1: '',        w2: 'BOOM!',  base: '#FFE600', act: '#FFE600', out: '#000000', outW: 3.6, box: null, glow: null, fs: 0.082, font: 'Impact, Arial Black, sans-serif' },
          glow:          { w1: 'Pure ',   w2: 'Glow',   base: '#FFFFFF', act: '#5ED8FF', out: '#104E5E', outW: 1.6, box: null, glow: '#2DD4BF', fs: 0.058, font: 'Segoe UI, sans-serif' },
          neon_pink:     { w1: 'GO ',     w2: 'LIVE',   base: '#FFFFFF', act: '#FF9DE8', out: '#381048', outW: 1.8, box: null, glow: '#FF4FD8', fs: 0.058, font: 'Segoe UI Black, Arial Black, sans-serif' },
          gold_luxury:   { w1: 'True ',   w2: 'Gold',   base: '#FAF5E4', act: '#F5C542', out: '#2E1F08', outW: 2.0, box: null, glow: null, fs: 0.056, font: 'Trebuchet MS, Georgia, serif' },
          minimal_box:   { w1: 'Clean ',  w2: 'story.', base: '#FFFFFF', act: '#FFFFFF', out: '#000000', outW: 0.0, box: 'phrase', boxCol: 'rgba(0,0,0,0.74)', fs: 0.050, font: 'Segoe UI, sans-serif' },
          electric_blue: { w1: 'NEXT ',   w2: 'LEVEL',  base: '#FFFFFF', act: '#00C8FF', out: '#0A1628', outW: 3.0, box: null, glow: '#00C8FF', fs: 0.060, font: 'Impact, Arial Black, sans-serif' },
          comic_fire:    { w1: 'SO ',     w2: 'HOT!',   base: '#FFF4C2', act: '#FF5500', out: '#1A0800', outW: 3.4, box: null, glow: null, fs: 0.062, font: 'Impact, Arial Black, sans-serif' },
        };
        const sp = capSpecs[state.agCapStyle] || capSpecs.beasty;
        const cFs = Math.max(9, Math.round(Math.min(w, h) * sp.fs));
        const fam = (state.capFont && state.capFont !== 'auto') ? `'${state.capFont}', ${sp.font}` : sp.font;
        ctx.save();
        ctx.font = `900 ${cFs}px ${fam}`;
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.lineJoin = 'round';
        ctx.miterLimit = 2;

        const w1 = sp.w1;
        const w2 = sp.w2;
        const cw1 = w1 ? ctx.measureText(w1).width : 0;
        const cw2 = ctx.measureText(w2).width;
        const totalW = cw1 + cw2;
        const sx = (w - totalW) / 2;
        const cY = isVert ? h * 0.725 : (state.agAspect === '16:9' ? h * 0.825 : h * 0.805);

        // Phrase box (Deep Diver / Cinema)
        if (sp.box === 'phrase') {
          ctx.fillStyle = sp.boxCol;
          ctx.beginPath();
          ctx.roundRect(sx - 8, cY - cFs * 0.76, totalW + 16, cFs * 1.52, 5);
          ctx.fill();
          if (sp.border) {
            ctx.strokeStyle = sp.border;
            ctx.lineWidth = 1;
            ctx.stroke();
          }
        }
        // Active word pill box (Marker / Roleplay)
        if (sp.box === 'active') {
          ctx.fillStyle = sp.boxCol;
          ctx.beginPath();
          ctx.roundRect(sx + cw1 - 4, cY - cFs * 0.68, cw2 + 8, cFs * 1.36, 4);
          ctx.fill();
        }
        // Optional neon glow halo
        if (sp.glow) {
          ctx.shadowColor = sp.glow;
          ctx.shadowBlur = 9;
        }
        // Draw word 1
        if (w1) {
          const col1 = sp.swap ? sp.act : sp.base;
          if (sp.outW > 0) {
            ctx.strokeStyle = sp.out;
            ctx.lineWidth = sp.outW;
            ctx.strokeText(w1, sx, cY);
          }
          ctx.fillStyle = col1;
          ctx.fillText(w1, sx, cY);
        }
        // Draw word 2
        const col2 = sp.swap ? sp.base : sp.act;
        if (sp.outW > 0 && sp.box !== 'active') {
          ctx.strokeStyle = sp.out;
          ctx.lineWidth = sp.outW;
          ctx.strokeText(w2, sx + cw1, cY);
        } else if (sp.box === 'active' && state.agCapStyle === 'roleplay') {
          ctx.strokeStyle = 'rgba(0,0,0,0.4)';
          ctx.lineWidth = 1.2;
          ctx.strokeText(w2, sx + cw1, cY);
        }
        ctx.fillStyle = col2;
        ctx.fillText(w2, sx + cw1, cY);
        ctx.restore();
      }

      const grad = ctx.createLinearGradient(x0, cy, x0 + spanW, cy);
      grad.addColorStop(0, c1);
      grad.addColorStop(1, c2);

      if (ws === 'radial' || ws === 'vinyl_spin') {
        const baseR = Math.min(w, h) * 0.165;
        const rms = 0.55 + 0.35 * Math.sin(t * 4.4);
        const pulseR = baseR + rms * 3.5;
        const rays = 44;
        ctx.lineWidth = Math.max(1.6, Math.min(w, h) * 0.012);
        ctx.lineCap = 'round';
        for (let i = 0; i < rays; i++) {
          const ang = (Math.PI * 2 * i) / rays - Math.PI / 2;
          const v = 0.22 + 0.78 * Math.pow(Math.abs(Math.sin(i * 0.45 + t * 4.0) * Math.cos(i * 0.2 - t * 2.2)), 0.7);
          const rl = 4 + v * Math.min(w, h) * 0.105;
          ctx.strokeStyle = i % 2 === 0 ? c1 : c2;
          ctx.beginPath();
          ctx.moveTo(cx + Math.cos(ang) * (pulseR + 3), cy + Math.sin(ang) * (pulseR + 3));
          ctx.lineTo(cx + Math.cos(ang) * (pulseR + 3 + rl), cy + Math.sin(ang) * (pulseR + 3 + rl));
          ctx.stroke();
        }
        ctx.beginPath();
        ctx.arc(cx, cy, baseR, 0, Math.PI * 2);
        ctx.fillStyle = ws === 'vinyl_spin' ? '#0e1016' : 'rgba(10,14,24,0.7)';
        ctx.fill();
        ctx.lineWidth = 2;
        ctx.strokeStyle = c1;
        ctx.stroke();
        if (ws === 'vinyl_spin') {
          for (const f of [0.78, 0.62, 0.46]) {
            ctx.beginPath();
            ctx.arc(cx, cy, baseR * f, 0, Math.PI * 2);
            ctx.strokeStyle = 'rgba(255,255,255,0.18)';
            ctx.lineWidth = 0.8;
            ctx.stroke();
          }
          ctx.beginPath();
          ctx.arc(cx, cy, baseR * 0.34, 0, Math.PI * 2);
          ctx.fillStyle = c1;
          ctx.fill();
          ctx.beginPath();
          ctx.arc(cx, cy, baseR * 0.08, 0, Math.PI * 2);
          ctx.fillStyle = '#0c0e14';
          ctx.fill();
          ctx.beginPath();
          ctx.arc(cx, cy, baseR * 0.70, t * 2.4, t * 2.4 + 0.8);
          ctx.strokeStyle = 'rgba(255,255,255,0.7)';
          ctx.lineWidth = 1.6;
          ctx.stroke();
        } else {
          ctx.beginPath();
          ctx.arc(cx, cy, baseR * (0.42 + rms * 0.12), 0, Math.PI * 2);
          ctx.fillStyle = c1 + '55';
          ctx.fill();
        }
      } else if (ws === 'wave_line') {
        const rib = (freq, ph, col, lw, mul) => {
          ctx.beginPath();
          for (let i = 0; i <= 64; i++) {
            const f = i / 64;
            const env = Math.sin(f * Math.PI);
            const y = cy + Math.sin(f * freq + ph) * maxAmp * mul * env * (0.55 + 0.45 * Math.sin(t * 3.4 + f * 4));
            if (i === 0) ctx.moveTo(x0 + f * spanW, y);
            else ctx.lineTo(x0 + f * spanW, y);
          }
          ctx.strokeStyle = col;
          ctx.lineWidth = lw;
          ctx.lineCap = 'round';
          ctx.stroke();
        };
        ctx.save();
        ctx.shadowBlur = 10;
        ctx.shadowColor = c2;
        rib(11, t * 4.8, c2, 2.4, 0.76);
        ctx.shadowColor = c1;
        rib(15, -t * 6.0, '#ffffff', 2.2, 0.94);
        ctx.restore();
      } else if (ws === 'dots') {
        const n = 20;
        for (let i = 0; i < n; i++) {
          const f = i / (n - 1);
          const v = 0.18 + 0.82 * Math.abs(Math.sin(f * 7.5 - t * 4.5));
          const off = v * maxAmp * 0.78;
          const px = x0 + f * spanW;
          ctx.fillStyle = i % 2 === 0 ? c1 : c2;
          ctx.beginPath();
          ctx.arc(px, cy - off, 2.5, 0, Math.PI * 2);
          ctx.arc(px, cy + off, 2.5, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = 'rgba(255,255,255,0.75)';
          ctx.beginPath();
          ctx.arc(px, cy, 1.4, 0, Math.PI * 2);
          ctx.fill();
        }
      } else if (ws === 'progress_wave') {
        const n = 34;
        const bw = Math.max(2, spanW / (n * 1.9));
        const step = spanW / n;
        for (let i = 0; i < n; i++) {
          const f = i / (n - 1);
          const v = 0.25 + 0.72 * Math.abs(Math.sin(i * 0.55) * Math.cos(i * 0.22));
          const bh = v * maxAmp * 1.38;
          ctx.fillStyle = f <= prog ? grad : 'rgba(255,255,255,0.34)';
          ctx.beginPath();
          ctx.roundRect(x0 + i * step, cy - bh / 2, bw, bh, bw / 2);
          ctx.fill();
        }
      } else if (ws === 'spectrum') {
        const n = 24;
        const bw = Math.max(2, spanW / (n * 1.7));
        const step = spanW / n;
        ctx.strokeStyle = 'rgba(255,255,255,0.35)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x0, cy);
        ctx.lineTo(x0 + spanW, cy);
        ctx.stroke();
        for (let i = 0; i < n; i++) {
          const v = 0.2 + 0.8 * Math.abs(Math.sin(i * 0.5 + t * 4.7));
          const bu = v * maxAmp * 0.96;
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.roundRect(x0 + i * step, cy - bu, bw, bu - 1, 2);
          ctx.fill();
          ctx.fillStyle = c2 + '88';
          ctx.beginPath();
          ctx.roundRect(x0 + i * step, cy + 1, bw, bu * 0.45, 2);
          ctx.fill();
        }
      } else if (ws === 'mirror_bars') {
        const n = 15;
        const bw = Math.max(4, spanW / (n * 1.85));
        const step = spanW / n;
        for (let i = 0; i < n; i++) {
          const dc = Math.abs(i - (n - 1) / 2) / ((n - 1) / 2);
          const v = (0.28 + 0.72 * Math.abs(Math.sin(i * 0.65 - t * 5.0))) * (1 - 0.3 * dc);
          const bh = v * maxAmp * 1.75;
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.roundRect(x0 + i * step, cy - bh / 2, bw, bh, bw / 2);
          ctx.fill();
        }
      } else {
        const n = 23;
        const bw = Math.max(2.5, spanW / (n * 1.85));
        const step = spanW / n;
        for (let i = 0; i < n; i++) {
          const dc = Math.abs(i - (n - 1) / 2) / ((n - 1) / 2);
          const v = (0.22 + 0.78 * Math.abs(Math.sin(i * 0.58 + t * 5.2))) * (1 - 0.25 * dc);
          const bh = v * maxAmp * 1.6;
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.roundRect(x0 + i * step, cy - bh / 2, bw, bh, bw / 2);
          ctx.fill();
        }
      }
    };
    spAgRaf = requestAnimationFrame(tick);
  }

  function renderAudiogramBody() {
    const cards = AG_TEMPLATES.map(tpl => {
      const photoUrl = agPhotoCache[tpl.id];
      const bgStyle = photoUrl ? `background-image:url('${photoUrl}');background-size:cover;background-position:center;` : '';
      return `
        <button type="button" class="sp-ag-card ${state.agTemplate === tpl.id ? 'active' : ''}" data-sp-set="agTemplate" data-val="${tpl.id}">
          <div class="sp-ag-thumb sp-art-${tpl.id}" style="${bgStyle}" data-ag-thumb="${tpl.id}">
            <span class="sp-ag-scrim"></span>
            <span class="sp-ag-wave"><i></i><i></i><i></i><i></i><i></i></span>
          </div>
          <span class="sp-ag-name">${esc(tpl.label)}</span>
        </button>
      `;
    }).join('');

    const activePhoto = agPhotoCache[state.agTemplate];
    const stageCls = state.agAspect === '9:16' ? 'asp-9-16' : (state.agAspect === '16:9' ? 'asp-16-9' : 'asp-1-1');
    const stageBg = activePhoto ? `background-image:url('${activePhoto}');background-size:cover;background-position:center;` : '';
    const wsObj = AG_WAVE_STYLES.find(w => w.id === state.agWaveStyle) || AG_WAVE_STYLES[0];
    const tplObj = AG_TEMPLATES.find(t => t.id === state.agTemplate) || AG_TEMPLATES[0];

    return `
      <div class="sp-ag-split">
        <div class="sp-ag-left">
          <div class="sp-field-row no-border">
            <span class="sp-label">Aspect Ratio</span>
            <div class="sp-seg">
              ${[['1:1', '1:1 Square'], ['9:16', '9:16 Vertical'], ['16:9', '16:9 Wide']]
                .map(([v, l]) => `<button type="button" class="sp-pill ${state.agAspect === v ? 'active' : ''}" data-sp-set="agAspect" data-val="${v}">${l}</button>`).join('')}
            </div>
          </div>

          <div class="sp-field">
            <div class="sp-label">Waveform Style</div>
            <div class="sp-seg">
              ${AG_WAVE_STYLES.map(w => `<button type="button" class="sp-pill ${state.agWaveStyle === w.id ? 'active' : ''}" data-sp-set="agWaveStyle" data-val="${w.id}">${w.label}</button>`).join('')}
            </div>
          </div>

          <div class="sp-field">
            <div class="sp-label-line">
              <span class="sp-label">Background Template</span>
              <span class="sp-hint">14 Studio Photos</span>
            </div>
            <div class="sp-ag-grid">${cards}</div>
          </div>

          <div class="sp-field-row">
            <div>
              <div class="sp-label">Animated Subtitles</div>
              <div class="sp-hint">Placed in platform-safe zone (above TikTok/Reels/Shorts UI)</div>
            </div>
            <button type="button" class="sp-toggle" data-sp-toggle="agCaptions" aria-pressed="${state.agCaptions ? 'true' : 'false'}"><span class="sp-knob"></span></button>
          </div>
          ${state.agCaptions ? renderCapStyleGrid('agCapStyle', state.agCapStyle, false) + renderAnimFontControls() : ''}
        </div>

        <div class="sp-ag-right">
          <div class="sp-ag-preview-head">
            <span>● Live Preview</span>
            <span>${esc(state.agAspect)}</span>
          </div>
          <div class="sp-ag-stage ${stageCls} sp-art-${state.agTemplate}" id="sp-ag-stage" style="${stageBg}">
            <canvas class="sp-ag-stage-canvas" id="sp-ag-live-canvas"></canvas>
          </div>
          <div class="sp-ag-preview-meta">${esc(tplObj.label)} · ${esc(wsObj.label)}</div>
        </div>
      </div>
    `;
  }

  function renderBarcodeBody() {
    return `
      <div class="sp-field">
        <div class="sp-label">Barcode Format</div>
        <div class="sp-seg">
          ${[['code128', 'Code-128'], ['ean13', 'EAN-13'], ['upca', 'UPC-A'], ['code39', 'Code-39'], ['ean8', 'EAN-8'], ['qr', 'QR Code']]
            .map(([v, l]) => `<button type="button" class="sp-pill ${state.bcdFormat === v ? 'active' : ''}" data-sp-set="bcdFormat" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field">
        <div class="sp-label">Output Layout</div>
        <div class="sp-seg">
          ${[['bc_only_png', 'Barcode Only'], ['bc_with_photo', 'Photo + Tag'], ['bc_stamp_photo', 'Stamp Photo'], ['bc_sheet_a4', 'A4 Sheet PDF']]
            .map(([v, l]) => `<button type="button" class="sp-pill ${state.bcdLayout === v ? 'active' : ''}" data-sp-set="bcdLayout" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field-row">
        <span class="sp-label">Brand / Header</span>
        <input type="text" class="sp-text-input" id="sp-bcd-brand" placeholder="e.g. MY SHOP" value="${esc(state.bcdBrand)}" />
        <button type="button" class="sp-toggle" data-sp-toggle="bcdShowBrand" aria-pressed="${state.bcdShowBrand ? 'true' : 'false'}"><span class="sp-knob"></span></button>
      </div>

      <div class="sp-field-row">
        <span class="sp-label">Price / Note</span>
        <input type="text" class="sp-text-input" id="sp-bcd-price" placeholder="e.g. $19.99" value="${esc(state.bcdPrice)}" />
        <button type="button" class="sp-toggle" data-sp-toggle="bcdShowPrice" aria-pressed="${state.bcdShowPrice ? 'true' : 'false'}"><span class="sp-knob"></span></button>
      </div>

      <div class="sp-field-row">
        <div>
          <div class="sp-label">Custom Code</div>
          <div class="sp-hint">Leave blank to auto-generate</div>
        </div>
        <input type="text" class="sp-text-input" id="sp-bcd-code" placeholder="Optional SKU / URL" value="${esc(state.bcdCustomCode)}" />
      </div>
    `;
  }

  async function ensureAudiogramPhotosLoaded() {
    if (agPhotosLoading) return;
    const missing = AG_TEMPLATES.filter(t => t.photo && !agPhotoCache[t.id]);
    if (!missing.length) return;
    agPhotosLoading = true;
    for (const tpl of missing) {
      try {
        const dataUrl = await invoke('audiogram_template_bg_cmd', { tpl: tpl.id });
        if (dataUrl && typeof dataUrl === 'string') {
          agPhotoCache[tpl.id] = dataUrl;
          const thumbEl = panelEl()?.querySelector(`[data-ag-thumb="${tpl.id}"]`);
          if (thumbEl) {
            thumbEl.style.backgroundImage = `url('${dataUrl}')`;
            thumbEl.style.backgroundSize = 'cover';
            thumbEl.style.backgroundPosition = 'center';
          }
          if (state.mode === 'ai_audiogram' && state.agTemplate === tpl.id) {
            const stg = panelEl()?.querySelector('#sp-ag-stage');
            if (stg) {
              stg.style.backgroundImage = `url('${dataUrl}')`;
              stg.style.backgroundSize = 'cover';
              stg.style.backgroundPosition = 'center';
            }
          }
        }
      } catch (_) { }
    }
    agPhotosLoading = false;
  }

  async function refreshDubSidecar() {
    state.dubSidecarInfo = null;
    state.dubReuseSidecar = false;
    if (state.mode !== 'ai_dubbing' || typeof files === 'undefined' || !files.length) return;
    try {
      const info = await invoke('check_dub_sidecar_cmd', { input: files[0], target: state.dubTarget });
      if (info && info.exists) {
        state.dubSidecarInfo = info;
        state.dubReuseSidecar = true;
        render();
      }
    } catch (_) { }
  }

  function render() {
    const el = panelEl();
    if (!el) return;
    if (state.mode !== 'ai_audiogram') stopSpAgLiveLoop();
    const baseName = getFileBaseName();
    const audioOnly = isAudioFile();
    const imgOnly = isImageFile();
    const durStr = (typeof videoDurationDisplay === 'string' && videoDurationDisplay)
      ? videoDurationDisplay
      : (audioOnly ? 'Audio' : (imgOnly ? 'Image' : 'Video'));
    const thumbHtml = (typeof currentThumbUrl !== 'undefined' && currentThumbUrl)
      ? `<img class="sp-thumb" src="${esc(currentThumbUrl)}" alt=""/>`
      : `<div class="sp-thumb-fallback">${audioOnly ? '🎵' : (imgOnly ? '🏷️' : '🎬')}</div>`;

    const modeTitle = {
      ai_studio: 'AI Highlight',
      ai_dubbing: 'AI Dubbing',
      ai_review: 'AI Review',
      ai_burn_captions: 'Burn Captions',
      ai_subtitles: 'AI Subtitles',
      ai_audiogram: 'Audiogram',
      barcode_studio: 'Barcode Studio',
    }[state.mode] || 'Studio';

    const startLabel = {
      ai_studio: 'Start Render',
      ai_dubbing: 'Start Dubbing',
      ai_review: 'Start Review',
      ai_burn_captions: 'Burn Captions',
      ai_subtitles: 'Export Subtitles',
      ai_audiogram: 'Create Audiogram',
      barcode_studio: 'Generate Barcode',
    }[state.mode] || 'Start';

    const tabList = audioOnly
      ? [['ai_audiogram', 'Audiogram'], ['ai_subtitles', 'Subtitles']]
      : (imgOnly
        ? [['barcode_studio', 'Barcode']]
        : [['ai_studio', 'Highlight'], ['ai_dubbing', 'Dubbing'], ['ai_review', 'Review'], ['ai_burn_captions', 'Captions'], ['ai_subtitles', 'Subs']]);

    let bodyHtml = '';
    if (state.mode === 'ai_studio') bodyHtml = renderHighlightBody();
    else if (state.mode === 'ai_dubbing') bodyHtml = renderDubbingBody();
    else if (state.mode === 'ai_review') bodyHtml = renderReviewBody();
    else if (state.mode === 'ai_audiogram') bodyHtml = renderAudiogramBody();
    else if (state.mode === 'ai_subtitles') bodyHtml = renderSubtitlesBody();
    else if (state.mode === 'barcode_studio') bodyHtml = renderBarcodeBody();
    else bodyHtml = renderCaptionsBody();

    const prevBodyScroll = el.querySelector('.sp-body')?.scrollTop || 0;
    const prevAgLeftScroll = el.querySelector('.sp-ag-left')?.scrollTop || 0;
    const prevMode = el.dataset.spMode || '';

    el.innerHTML = `
      <div class="sp-header">
        <div class="sp-head-left">
          ${thumbHtml}
          <div class="sp-title-wrap">
            <div class="sp-title">${esc(modeTitle)} · ${esc(baseName)}</div>
            <div class="sp-sub">${esc(durStr)}</div>
          </div>
        </div>
        <button type="button" class="sp-close" id="sp-btn-close" title="Close">✕</button>
      </div>
      ${tabList.length > 1 ? `<div class="sp-tabs">${tabList.map(([id, lbl]) => `<button type="button" class="sp-tab ${state.mode === id ? 'active' : ''}" data-sp-tab="${id}">${lbl}</button>`).join('')}</div>` : ''}
      <div class="sp-body${state.mode === 'ai_audiogram' ? ' sp-body-ag' : ''}">${bodyHtml}</div>
      <div class="sp-footer">
        <div class="sp-est" id="sp-est-line">${computeEstimate()}</div>
        <div class="sp-actions">
          <label class="sp-remember"><input type="checkbox" id="sp-remember-chk" ${state.remember ? 'checked' : ''}/><span>Remember defaults</span></label>
          <div class="sp-btns">
            <button type="button" class="sp-btn-cancel" id="sp-btn-cancel">Cancel</button>
            <button type="button" class="sp-btn-start" id="sp-btn-start">${startLabel}</button>
          </div>
        </div>
      </div>
    `;
    el.dataset.spMode = state.mode;
    if (prevMode === state.mode) {
      const nb = el.querySelector('.sp-body');
      if (nb && prevBodyScroll > 0) nb.scrollTop = prevBodyScroll;
      const nal = el.querySelector('.sp-ag-left');
      if (nal && prevAgLeftScroll > 0) nal.scrollTop = prevAgLeftScroll;
    }

    el.querySelector('#sp-btn-close')?.addEventListener('click', window.closeAiSetupPanel);
    el.querySelector('#sp-btn-cancel')?.addEventListener('click', window.closeAiSetupPanel);
    el.querySelector('#sp-btn-start')?.addEventListener('click', runSetupAction);
    el.querySelector('#sp-remember-chk')?.addEventListener('change', e => { state.remember = !!e.target.checked; });

    el.querySelectorAll('[data-sp-tab]').forEach(btn => {
      btn.addEventListener('click', () => {
        state.mode = btn.dataset.spTab;
        render();
        if (state.mode === 'ai_dubbing') refreshDubSidecar();
        if (state.mode === 'ai_audiogram') {
      ensureAudiogramPhotosLoaded();
      startSpAgLiveLoop();
    }
      });
    });

    el.querySelectorAll('[data-sp-set]').forEach(btn => {
      btn.addEventListener('click', () => {
        state[btn.dataset.spSet] = btn.dataset.val;
        render();
        if (state.mode === 'ai_audiogram') {
      ensureAudiogramPhotosLoaded();
      startSpAgLiveLoop();
    }
      });
    });

    el.querySelectorAll('[data-sp-toggle]').forEach(btn => {
      btn.addEventListener('click', () => {
        state[btn.dataset.spToggle] = !state[btn.dataset.spToggle];
        render();
        if (state.mode === 'ai_audiogram') {
      ensureAudiogramPhotosLoaded();
      startSpAgLiveLoop();
    }
      });
    });

    const numInp = el.querySelector('#sp-clip-num');
    if (numInp) {
      numInp.addEventListener('input', () => {
        const n = Math.max(1, Math.min(40, parseInt(numInp.value, 10) || 1));
        state.clipCount = String(n);
        const estEl = el.querySelector('#sp-est-line');
        if (estEl) estEl.innerHTML = computeEstimate();
        el.querySelectorAll('[data-sp-set="clipCount"]').forEach(b => {
          b.classList.toggle('active', b.dataset.val === state.clipCount);
        });
      });
    }

    const sumMinInp = el.querySelector('#sp-summary-min');
    if (sumMinInp) {
      sumMinInp.addEventListener('input', () => {
        const maxM = parseInt(sumMinInp.max, 10) || 180;
        const m = Math.max(1, Math.min(maxM, parseInt(sumMinInp.value, 10) || 1));
        state.summaryDur = `${m}m`;
        const estEl = el.querySelector('#sp-est-line');
        if (estEl) estEl.innerHTML = computeEstimate();
        el.querySelectorAll('[data-sp-set="summaryDur"]').forEach(b => {
          b.classList.toggle('active', b.dataset.val === state.summaryDur);
        });
      });
    }

    const revMinInp = el.querySelector('#sp-rev-min');
    if (revMinInp) {
      revMinInp.addEventListener('input', () => {
        const m = Math.max(1, Math.min(120, parseInt(revMinInp.value, 10) || 1));
        state.revLength = `${m}m`;
        const estEl = el.querySelector('#sp-est-line');
        if (estEl) estEl.innerHTML = computeEstimate();
        el.querySelectorAll('[data-sp-set="revLength"]').forEach(b => {
          b.classList.toggle('active', b.dataset.val === state.revLength);
        });
      });
    }

    el.querySelector('#sp-dub-lang')?.addEventListener('change', e => {
      state.dubTarget = e.target.value;
      state.dubVoice = 'auto';
      render();
      refreshDubSidecar();
    });
    el.querySelector('#sp-dub-voice')?.addEventListener('change', e => { state.dubVoice = e.target.value; });
    el.querySelector('#sp-rev-target')?.addEventListener('change', e => {
      state.revTarget = e.target.value;
      state.revVoice = 'auto';
      render();
    });
    el.querySelector('#sp-rev-voice')?.addEventListener('change', e => { state.revVoice = e.target.value; });
    el.querySelector('#sp-bc-lang')?.addEventListener('change', e => { state.bcLang = e.target.value; });
    el.querySelector('#sp-cap-font')?.addEventListener('change', e => {
      state.capFont = e.target.value;
      render();
    });
    el.querySelector('#sp-sub-lang')?.addEventListener('change', e => {
      state.subLangCode = e.target.value;
      render();
    });

    el.querySelector('#sp-bcd-brand')?.addEventListener('input', e => { state.bcdBrand = e.target.value; });
    el.querySelector('#sp-bcd-price')?.addEventListener('input', e => { state.bcdPrice = e.target.value; });
    el.querySelector('#sp-bcd-code')?.addEventListener('input', e => {
      state.bcdCustomCode = e.target.value;
      const estEl = el.querySelector('#sp-est-line');
      if (estEl) estEl.innerHTML = computeEstimate();
    });

    el.querySelector('#sp-open-voicestudio')?.addEventListener('click', () => {
      window.closeAiSetupPanel();
      invoke('open_settings_view', { view: 'voicestudio' }).catch(() => {});
      invoke('hide_radial_cmd').catch(() => {});
    });

    if (state.mode === 'ai_audiogram') {
      ensureAudiogramPhotosLoaded();
      startSpAgLiveLoop();
    }
  }

  async function persistDefaults() {
    if (state.mode === 'ai_studio') {
      aiCfg.aspect = state.aspect;
      aiCfg.captions = state.captions;
      aiCfg.clean_fillers = state.cleanFillers;
      aiCfg.clip_count = state.clipCount;
      aiCfg.clip_duration = state.clipDur;
      aiCfg.summary_duration = state.summaryDur;
      aiCfg.cap_style = state.capStyle;
      aiCfg.cap_anim = state.capAnim;
      aiCfg.cap_font = state.capFont;
      if (state.remember || state.hlMode === 'ai_summary' || state.captions) {
        await invoke('set_ai_highlight_config', {
          aspect: state.aspect,
          captions: state.captions,
          cleanFillers: state.cleanFillers,
          clean_fillers: state.cleanFillers,
          clipCount: state.clipCount,
          clip_count: state.clipCount,
          clipDuration: state.clipDur,
          clip_duration: state.clipDur,
          summaryDuration: state.summaryDur,
          summary_duration: state.summaryDur,
          capStyle: state.capStyle,
          capAnim: state.capAnim,
          capFont: state.capFont,
        }).catch(() => {});
      }
    } else if (state.mode === 'ai_dubbing') {
      aiCfg.dub_context = state.dubContext;
      aiCfg.dub_voice = state.dubVoice;
      aiCfg.dub_burn_sub = state.dubCapStyle !== 'none';
      aiCfg.cap_anim = state.capAnim;
      aiCfg.cap_font = state.capFont;
      if (state.dubCapStyle !== 'none') aiCfg.dub_cap_style = state.dubCapStyle;
      await invoke('set_ai_highlight_config', {
        dubContext: state.dubContext,
        dubVoice: state.dubVoice,
        dubBurnSub: state.dubCapStyle !== 'none',
        dubCapStyle: state.dubCapStyle === 'none' ? (aiCfg.dub_cap_style || 'beasty') : state.dubCapStyle,
        capAnim: state.capAnim,
        capFont: state.capFont,
      }).catch(() => {});
    } else if (state.mode === 'ai_review') {
      aiCfg.review_length = state.revLength;
      aiCfg.review_genre = state.revGenre;
      aiCfg.review_aspect = state.revAspect;
      aiCfg.review_captions = state.revCaptions;
      aiCfg.review_cap_style = state.revCapStyle;
      aiCfg.review_logo_enabled = state.revLogo;
      aiCfg.cap_anim = state.capAnim;
      aiCfg.cap_font = state.capFont;
      await invoke('set_ai_highlight_config', {
        reviewLength: state.revLength,
        reviewGenre: state.revGenre,
        reviewAspect: state.revAspect,
        reviewCaptions: state.revCaptions,
        reviewCapStyle: state.revCapStyle,
        reviewLogoEnabled: state.revLogo,
        capAnim: state.capAnim,
        capFont: state.capFont,
      }).catch(() => {});
    } else if (state.mode === 'ai_audiogram') {
      aiCfg.ag_template = state.agTemplate;
      aiCfg.ag_aspect = state.agAspect;
      aiCfg.ag_wave_style = state.agWaveStyle;
      aiCfg.ag_captions = state.agCaptions;
      aiCfg.ag_cap_style = state.agCapStyle;
      aiCfg.cap_anim = state.capAnim;
      aiCfg.cap_font = state.capFont;
      await invoke('set_ai_highlight_config', {
        agTemplate: state.agTemplate,
        agAspect: state.agAspect,
        agWaveStyle: state.agWaveStyle,
        agCaptions: state.agCaptions,
        agCapStyle: state.agCapStyle,
        capAnim: state.capAnim,
        capFont: state.capFont,
      }).catch(() => {});
    } else if (state.mode === 'ai_subtitles') {
      const langObj = WORLD_LANGS.find(x => x.code === state.subLangCode) || WORLD_LANGS[0];
      aiCfg.sub_bilingual = state.subBilingual;
      if (langObj.target === 'sub_custom') {
        aiCfg.custom_lang_code = langObj.code;
        aiCfg.custom_lang_name = langObj.name;
      }
      if (state.remember) {
        await invoke('set_ai_highlight_config', {
          subBilingual: state.subBilingual,
          sub_bilingual: state.subBilingual,
          subFormat: state.subFormat,
          customLangCode: langObj.target === 'sub_custom' ? langObj.code : undefined,
          customLangName: langObj.target === 'sub_custom' ? langObj.name : undefined,
        }).catch(() => {});
      }
    } else if (state.mode === 'barcode_studio') {
      const bcLayoutShort = state.bcdLayout.replace(/^bc_/, '');
      aiCfg.bc_format = state.bcdFormat;
      aiCfg.bc_layout = bcLayoutShort;
      aiCfg.bc_brand_text = state.bcdBrand;
      aiCfg.bc_price_text = state.bcdPrice;
      aiCfg.bc_custom_code = state.bcdCustomCode;
      aiCfg.bc_show_brand = state.bcdShowBrand;
      aiCfg.bc_show_price = state.bcdShowPrice;
      await invoke('set_design_config', {
        bcFormat: state.bcdFormat,
        bcLayout: bcLayoutShort,
        bcBrandText: state.bcdBrand,
        bcPriceText: state.bcdPrice,
        bcCustomCode: state.bcdCustomCode,
        bcShowBrand: state.bcdShowBrand,
        bcShowPrice: state.bcdShowPrice,
      }).catch(() => {});
    } else if (state.mode === 'ai_burn_captions') {
      aiCfg.cap_style = state.bcStyle;
      aiCfg.cap_lang = state.bcLang;
      aiCfg.cap_size = state.bcSize;
      aiCfg.cap_pos = state.bcPos;
      aiCfg.cap_emoji = state.bcEmoji;
      aiCfg.cap_anim = state.capAnim;
      aiCfg.cap_font = state.capFont;
      await invoke('set_ai_highlight_config', {
        capStyle: state.bcStyle,
        capLang: state.bcLang,
        capSize: state.bcSize,
        capPos: state.bcPos,
        capEmoji: state.bcEmoji,
        capAnim: state.capAnim,
        capFont: state.capFont,
      }).catch(() => {});
    }
  }

  async function runSetupAction() {
    if (typeof files === 'undefined' || !files.length) return;
    await persistDefaults();

    let targetId = 'ai_shorts';
    if (state.mode === 'ai_studio') {
      targetId = state.hlMode;
    } else if (state.mode === 'ai_dubbing') {
      targetId = `${state.dubTarget}:${state.dubCapStyle}:${state.dubVoice || 'auto'}`;
      if (state.dubSidecarInfo && state.dubSidecarInfo.exists && state.dubReuseSidecar) {
        targetId = `${targetId}:reuse`;
      }
    } else if (state.mode === 'ai_review') {
      targetId = `${state.revTarget}:${state.revVoice || 'auto'}`;
    } else if (state.mode === 'ai_audiogram') {
      targetId = `ag_${state.agTemplate}`;
    } else if (state.mode === 'ai_subtitles') {
      const langObj = WORLD_LANGS.find(x => x.code === state.subLangCode) || WORLD_LANGS[0];
      targetId = langObj.target || state.subFormat;
    } else if (state.mode === 'barcode_studio') {
      targetId = state.bcdLayout;
    } else {
      targetId = `cap_${state.bcStyle}`;
    }

    const inputs = files.slice();
    window.closeAiSetupPanel();
    invoke('hide_radial_cmd').catch(() => {});

    try {
      await invoke('convert_any_cmd', { inputs, target: targetId, quality: 90, password: null });
    } catch (e) {
      const errStr = String(e || 'Conversion failed');
      if (errStr.includes('Pizza Converter Pro')) {
        invoke('show_settings');
      } else if (window.__TAURI__?.event?.emit) {
        window.__TAURI__.event.emit('convert-progress', {
          target: targetId,
          state: 'error',
          percent: 0,
          error: errStr,
        }).catch(() => {});
      }
    }
  }

  window.openAiSetupPanel = async function (mode) {
    const el = panelEl();
    if (!el) return;
    try {
      if (typeof userClonedVoices !== 'undefined') {
        const list = await invoke('get_cloned_voices');
        if (Array.isArray(list)) userClonedVoices = list;
      }
    } catch (_) { }
    loadStateFromCfg();
    state.mode = ALL_MODES.includes(mode)
      ? mode
      : (isAudioFile() ? 'ai_audiogram' : (isImageFile() ? 'barcode_studio' : 'ai_studio'));
    window._setupPanelOpen = true;
    el.classList.remove('hidden');
    ['ring-in', 'ring-in-hi', 'ring-out', 'ring-out-hi', 'labels', 'accents', 'center', 'hint', 'smart-pill'].forEach(id => {
      document.getElementById(id)?.classList.add('sp-dimmed');
    });
    render();
    if (state.mode === 'ai_dubbing') refreshDubSidecar();
  };

  window.closeAiSetupPanel = function () {
    const el = panelEl();
    stopSpAgLiveLoop();
    window._setupPanelOpen = false;
    if (el) el.classList.add('hidden');
    ['ring-in', 'ring-in-hi', 'ring-out', 'ring-out-hi', 'labels', 'accents', 'center', 'hint', 'smart-pill'].forEach(id => {
      document.getElementById(id)?.classList.remove('sp-dimmed');
    });
  };

  document.addEventListener('keydown', (e) => {
    if (!window._setupPanelOpen) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      window.closeAiSetupPanel();
    } else if (e.key === 'Enter' && e.target.tagName !== 'SELECT' && e.target.tagName !== 'BUTTON') {
      e.preventDefault();
      runSetupAction();
    }
  }, true);
})();
