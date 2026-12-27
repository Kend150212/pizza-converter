/* =========================================================================
   Pizza Converter — Unified AI Quick Setup Panel (Apple Studio Style)
   Single clean popover for the 4 complex AI Studio features:
     - ai_studio         (AI Highlight: Smart Clips / Full Parts / Summary / Clean)
     - ai_dubbing        (AI Dubbing: Language / Voice / Clone / Tone / Captions)
     - ai_review         (AI Review: Language / Voice / Length / Genre / Aspect)
     - ai_burn_captions  (Burn Captions: Style / Language / Size / Pos / Emoji)
   Simple 1-click actions remain directly on the radial wheel.
   100% English UI by default (User Rule #5).
   ========================================================================= */

(function () {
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
      { id: 'auto', label: 'Auto (Recommended)' },
      { id: 'male', label: 'Male (Default)' },
      { id: 'female', label: 'Female (Default)' },
      { id: 'namminh', label: 'Nam Minh (Warm Male)' },
      { id: 'hoaimy', label: 'Hoai My (Expressive Female)' },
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

  const CAP_STYLES = [
    { id: 'beasty', label: 'Beasty' },
    { id: 'roleplay', label: 'Roleplay' },
    { id: 'popline', label: 'Popline' },
    { id: 'deep_diver', label: 'Deep Diver' },
    { id: 'one_punch', label: 'One Punch' },
    { id: 'glow', label: 'Glow' },
  ];

  const state = {
    mode: 'ai_studio',
    remember: true,
    hlMode: 'ai_shorts',      // ai_shorts | ai_full_parts | ai_summary | ai_clean_um
    clipCount: 'auto',        // 'auto' or '1'..'40'
    clipDur: 'mix',           // mix | short_60 | med_90 | long_2m | long_3m
    aspect: '9:16',           // 9:16 | 9:16_fit | 9:16_crop | 16:9
    captions: true,
    cleanFillers: true,
    capStyle: 'beasty',

    dubTarget: 'dub_vi',
    dubVoice: 'auto',
    dubContext: 'auto',       // auto | cinema | vlog | news | documentary
    dubCapStyle: 'beasty',    // none or style key
    dubReuseSidecar: false,
    dubSidecarInfo: null,

    revTarget: 'rev_pin_1',
    revVoice: 'auto',
    revLength: 'auto_scale',  // auto_scale | short_90s | std_3m | deep_5m | full_10m
    revGenre: 'auto',
    revAspect: '16:9',
    revCaptions: true,
    revLogo: true,

    bcStyle: 'beasty',
    bcLang: 'orig',           // orig | en | vi | zh | ja | ko | es | fr
    bcSize: 'medium',         // small | medium | large
    bcPos: 'bottom',          // bottom | middle
    bcEmoji: true,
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

  function getFileBaseName() {
    const f = (typeof files !== 'undefined' && files && files[0]) ? files[0] : '';
    const norm = f.replace(/\\/g, '/');
    return norm.split('/').pop() || 'Video';
  }

  function loadStateFromCfg() {
    if (typeof aiCfg === 'undefined' || !aiCfg) return;
    state.clipCount = String(aiCfg.clip_count || 'auto');
    state.clipDur = aiCfg.clip_duration || 'mix';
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
    state.revLogo = aiCfg.review_logo_enabled !== false;

    state.bcStyle = aiCfg.cap_style || 'beasty';
    state.bcLang = aiCfg.cap_lang || 'orig';
    state.bcSize = aiCfg.cap_size || 'medium';
    state.bcPos = aiCfg.cap_pos || 'bottom';
    state.bcEmoji = aiCfg.cap_emoji !== false;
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
        return `Est: <b>1 summary video</b> · ${esc(state.aspect)} · Captions ${state.captions ? 'ON' : 'OFF'}`;
      }
      if (state.hlMode === 'ai_clean_um') {
        return `Est: <b>1 cleaned video</b> (fillers &amp; pauses cut) · ${esc(state.aspect)}`;
      }
      const n = state.clipCount === 'auto' ? `~${autoClipEstimate(dur)}` : state.clipCount;
      return `Est: <b>${n} clips</b> · Full-episode scan · ${esc(state.aspect)} · Captions ${state.captions ? 'ON' : 'OFF'}`;
    }
    if (state.mode === 'ai_dubbing') {
      const langObj = DUB_LANGS.find(x => x.target === state.dubTarget) || DUB_LANGS[0];
      const capTxt = state.dubCapStyle === 'none' ? 'No subs' : `Subs: ${state.dubCapStyle}`;
      const reuseTxt = (state.dubSidecarInfo && state.dubSidecarInfo.exists && state.dubReuseSidecar) ? ' · Reusing translation' : '';
      return `Out: <b>${langObj.label} dub</b> · ${capTxt}${reuseTxt}`;
    }
    if (state.mode === 'ai_review') {
      let lenTxt = 'Auto (~30%)';
      if (dur > 60 && state.revLength === 'auto_scale') {
        const s = Math.round(Math.max(120, Math.min(780, dur * 0.30)));
        lenTxt = `~${Math.floor(s / 60)}m ${s % 60}s`;
      } else {
        lenTxt = { short_90s: '~90s', std_3m: '~3m', deep_5m: '~5m', full_10m: '~10m' }[state.revLength] || lenTxt;
      }
      return `Est: <b>${lenTxt} recap</b> · ${esc(state.revAspect)} · Captions ${state.revCaptions ? 'ON' : 'OFF'}`;
    }
    return `Out: <b>${esc(baseName.replace(/\.[^.]+$/, ''))}_captioned.mp4</b> · Style: ${esc(state.bcStyle)} · ${esc(state.bcPos)}`;
  }

  function renderHighlightBody() {
    const dur = (typeof videoDurationSec === 'number' && videoDurationSec > 0) ? videoDurationSec : 0;
    const estAuto = autoClipEstimate(dur);
    const isShorts = state.hlMode === 'ai_shorts';
    const isParts = state.hlMode === 'ai_full_parts';
    const showLen = isShorts || isParts || state.hlMode === 'ai_summary';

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
          <div class="sp-hint">Word-by-word stylized subtitles</div>
        </div>
        <button type="button" class="sp-toggle" data-sp-toggle="captions" aria-pressed="${state.captions ? 'true' : 'false'}"><span class="sp-knob"></span></button>
      </div>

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
        <div class="sp-label">Translation Tone</div>
        <div class="sp-seg">
          ${[['auto', 'Auto'], ['cinema', 'Cinema'], ['vlog', 'Vlog / Natural'], ['news', 'News'], ['documentary', 'Documentary']]
            .map(([v, l]) => `<button type="button" class="sp-pill ${state.dubContext === v ? 'active' : ''}" data-sp-set="dubContext" data-val="${v}">${l}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field">
        <div class="sp-label">Burn Subtitles</div>
        <div class="sp-seg">
          <button type="button" class="sp-pill ${state.dubCapStyle === 'none' ? 'active' : ''}" data-sp-set="dubCapStyle" data-val="none">Off</button>
          ${CAP_STYLES.map(s => `<button type="button" class="sp-pill ${state.dubCapStyle === s.id ? 'active' : ''}" data-sp-set="dubCapStyle" data-val="${s.id}">${s.label}</button>`).join('')}
        </div>
      </div>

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
        <div class="sp-label">Recap Length</div>
        <div class="sp-seg">
          ${[['auto_scale', 'Auto 30%'], ['short_90s', '~90s'], ['std_3m', '~3m'], ['deep_5m', '~5m'], ['full_10m', '~10m']]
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

      <div class="sp-field-row">
        <span class="sp-label">Brand Logo Overlay</span>
        <button type="button" class="sp-toggle" data-sp-toggle="revLogo" aria-pressed="${state.revLogo ? 'true' : 'false'}"><span class="sp-knob"></span></button>
      </div>
    `;
  }

  function renderCaptionsBody() {
    return `
      <div class="sp-field">
        <div class="sp-label">Caption Style</div>
        <div class="sp-seg">
          ${CAP_STYLES.map(s => `<button type="button" class="sp-pill ${state.bcStyle === s.id ? 'active' : ''}" data-sp-set="bcStyle" data-val="${s.id}">${s.label}</button>`).join('')}
        </div>
      </div>

      <div class="sp-field-row">
        <span class="sp-label">Language</span>
        <select class="sp-select" id="sp-bc-lang">
          ${[['orig', 'Original (Auto)'], ['en', 'English'], ['vi', 'Vietnamese'], ['zh', 'Chinese'], ['ja', 'Japanese'], ['ko', 'Korean'], ['es', 'Spanish'], ['fr', 'French']]
            .map(([v, l]) => `<option value="${v}" ${v === state.bcLang ? 'selected' : ''}>${l}</option>`).join('')}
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
    const baseName = getFileBaseName();
    const durStr = (typeof videoDurationDisplay === 'string' && videoDurationDisplay) ? videoDurationDisplay : 'Video';
    const thumbHtml = (typeof currentThumbUrl !== 'undefined' && currentThumbUrl)
      ? `<img class="sp-thumb" src="${esc(currentThumbUrl)}" alt=""/>`
      : `<div class="sp-thumb-fallback">🎬</div>`;

    const modeTitle = {
      ai_studio: 'AI Highlight',
      ai_dubbing: 'AI Dubbing',
      ai_review: 'AI Review',
      ai_burn_captions: 'Burn Captions',
    }[state.mode] || 'AI Studio';

    const startLabel = {
      ai_studio: 'Start Render',
      ai_dubbing: 'Start Dubbing',
      ai_review: 'Start Review',
      ai_burn_captions: 'Burn Captions',
    }[state.mode] || 'Start';

    let bodyHtml = '';
    if (state.mode === 'ai_studio') bodyHtml = renderHighlightBody();
    else if (state.mode === 'ai_dubbing') bodyHtml = renderDubbingBody();
    else if (state.mode === 'ai_review') bodyHtml = renderReviewBody();
    else bodyHtml = renderCaptionsBody();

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
      <div class="sp-tabs">
        <button type="button" class="sp-tab ${state.mode === 'ai_studio' ? 'active' : ''}" data-sp-tab="ai_studio">Highlight</button>
        <button type="button" class="sp-tab ${state.mode === 'ai_dubbing' ? 'active' : ''}" data-sp-tab="ai_dubbing">Dubbing</button>
        <button type="button" class="sp-tab ${state.mode === 'ai_review' ? 'active' : ''}" data-sp-tab="ai_review">Review</button>
        <button type="button" class="sp-tab ${state.mode === 'ai_burn_captions' ? 'active' : ''}" data-sp-tab="ai_burn_captions">Captions</button>
      </div>
      <div class="sp-body">${bodyHtml}</div>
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

    // Bind events
    el.querySelector('#sp-btn-close')?.addEventListener('click', window.closeAiSetupPanel);
    el.querySelector('#sp-btn-cancel')?.addEventListener('click', window.closeAiSetupPanel);
    el.querySelector('#sp-btn-start')?.addEventListener('click', runSetupAction);
    el.querySelector('#sp-remember-chk')?.addEventListener('change', e => { state.remember = !!e.target.checked; });

    el.querySelectorAll('[data-sp-tab]').forEach(btn => {
      btn.addEventListener('click', () => {
        state.mode = btn.dataset.spTab;
        render();
        if (state.mode === 'ai_dubbing') refreshDubSidecar();
      });
    });

    el.querySelectorAll('[data-sp-set]').forEach(btn => {
      btn.addEventListener('click', () => {
        const k = btn.dataset.spSet;
        const v = btn.dataset.val;
        state[k] = v;
        render();
      });
    });

    el.querySelectorAll('[data-sp-toggle]').forEach(btn => {
      btn.addEventListener('click', () => {
        const k = btn.dataset.spToggle;
        state[k] = !state[k];
        render();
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

    el.querySelector('#sp-open-voicestudio')?.addEventListener('click', () => {
      window.closeAiSetupPanel();
      invoke('open_settings_view', { view: 'voicestudio' }).catch(() => {});
      invoke('hide_radial_cmd').catch(() => {});
    });
  }

  async function persistDefaults() {
    if (state.mode === 'ai_studio') {
      aiCfg.aspect = state.aspect;
      aiCfg.captions = state.captions;
      aiCfg.clean_fillers = state.cleanFillers;
      aiCfg.clip_count = state.clipCount;
      aiCfg.clip_duration = state.clipDur;
      if (state.remember) {
        await invoke('set_ai_highlight_config', {
          aspect: state.aspect,
          captions: state.captions,
          cleanFillers: state.cleanFillers,
          clean_fillers: state.cleanFillers,
          clipCount: state.clipCount,
          clip_count: state.clipCount,
          clipDuration: state.clipDur,
          clip_duration: state.clipDur,
        }).catch(() => {});
      }
    } else if (state.mode === 'ai_dubbing') {
      aiCfg.dub_context = state.dubContext;
      aiCfg.dub_voice = state.dubVoice;
      aiCfg.dub_burn_sub = state.dubCapStyle !== 'none';
      if (state.dubCapStyle !== 'none') aiCfg.dub_cap_style = state.dubCapStyle;
      if (state.remember) {
        await invoke('set_ai_highlight_config', {
          dubContext: state.dubContext,
          dubVoice: state.dubVoice,
          dubBurnSub: state.dubCapStyle !== 'none',
          dubCapStyle: state.dubCapStyle === 'none' ? (aiCfg.dub_cap_style || 'beasty') : state.dubCapStyle,
        }).catch(() => {});
      }
    } else if (state.mode === 'ai_review') {
      aiCfg.review_length = state.revLength;
      aiCfg.review_genre = state.revGenre;
      aiCfg.review_aspect = state.revAspect;
      aiCfg.review_captions = state.revCaptions;
      aiCfg.review_logo_enabled = state.revLogo;
      if (state.remember) {
        await invoke('set_ai_highlight_config', {
          reviewLength: state.revLength,
          reviewGenre: state.revGenre,
          reviewAspect: state.revAspect,
          reviewCaptions: state.revCaptions,
          reviewLogoEnabled: state.revLogo,
        }).catch(() => {});
      }
    } else if (state.mode === 'ai_burn_captions') {
      aiCfg.cap_style = state.bcStyle;
      aiCfg.cap_lang = state.bcLang;
      aiCfg.cap_size = state.bcSize;
      aiCfg.cap_pos = state.bcPos;
      aiCfg.cap_emoji = state.bcEmoji;
      if (state.remember) {
        await invoke('set_ai_highlight_config', {
          capStyle: state.bcStyle,
          capLang: state.bcLang,
          capSize: state.bcSize,
          capPos: state.bcPos,
          capEmoji: state.bcEmoji,
        }).catch(() => {});
      }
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
    state.mode = ['ai_studio', 'ai_dubbing', 'ai_review', 'ai_burn_captions'].includes(mode) ? mode : 'ai_studio';
    window._setupPanelOpen = true;
    el.classList.remove('hidden');
    // Dim wheel subtly behind panel
    ['ring-in', 'ring-in-hi', 'ring-out', 'ring-out-hi', 'labels', 'accents', 'center', 'hint', 'smart-pill'].forEach(id => {
      document.getElementById(id)?.classList.add('sp-dimmed');
    });
    render();
    if (state.mode === 'ai_dubbing') refreshDubSidecar();
  };

  window.closeAiSetupPanel = function () {
    const el = panelEl();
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
