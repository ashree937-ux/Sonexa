const EVAL_WORDS = ['LOADING...', 'ANALYZING...', 'LISTENING...', 'SCORING...'];
const MAX_AUDIO_BYTES = 14 * 1024 * 1024;
const MAX_HISTORY_ITEMS = 5;
const SCENARIO_KEY = 'sonexa_scenario';
const RESULT_KEY = 'sonexa_last_result';
const HISTORY_KEY = 'sonexa_history';

const introScreen = document.getElementById('introScreen');
const launchBgVideo = document.getElementById('launchBgVideo');
const mainBgVideo = document.getElementById('mainBgVideo');
const startBtn = document.getElementById('startBtn');
const brandBtn = document.getElementById('brandBtn');
const mainApp = document.getElementById('mainApp');

const form = document.getElementById('form');
const scenarioInput = document.getElementById('scenarioInput');
const audioInput = document.getElementById('audioInput');
const dropZone = document.getElementById('dropZone');
const fileMeta = document.getElementById('fileMeta');
const previewAudio = document.getElementById('previewAudio');
const uploadProgressWrap = document.getElementById('uploadProgressWrap');
const uploadProgressFill = document.getElementById('uploadProgressFill');
const uploadProgressText = document.getElementById('uploadProgressText');
const errorBox = document.getElementById('errorBox');
const btn = document.getElementById('btn');
const box = document.getElementById('result');
const historySection = document.getElementById('historySection');

let isEvaluating = false;
let evalTimer = null;
let previewObjectUrl = null;

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
));

function enterApp() {
  if (launchBgVideo) launchBgVideo.pause();
  if (mainBgVideo) mainBgVideo.play().catch(() => {});
  if (introScreen) introScreen.style.display = 'none';
  if (mainApp) mainApp.style.display = 'block';
  if (!scenarioInput.value.trim()) scenarioInput.focus();
}

function returnToLaunch() {
  if (isEvaluating) return;
  if (mainBgVideo) mainBgVideo.pause();
  if (mainApp) mainApp.style.display = 'none';
  if (introScreen) introScreen.style.display = 'flex';
  if (launchBgVideo) launchBgVideo.play().catch(() => {});
}

if (startBtn) startBtn.addEventListener('click', enterApp);
if (brandBtn) brandBtn.addEventListener('click', returnToLaunch);
window.enterApp = enterApp;

function showError(msg) {
  if (!msg) {
    errorBox.style.display = 'none';
    errorBox.textContent = '';
    return;
  }
  errorBox.textContent = msg;
  errorBox.style.display = 'block';
}

function setProgress(pct, label, indeterminate = false) {
  uploadProgressWrap.style.display = 'block';
  uploadProgressFill.classList.toggle('indeterminate', indeterminate);
  uploadProgressFill.style.width = indeterminate ? '40%' : `${Math.max(0, Math.min(100, pct))}%`;
  uploadProgressText.textContent = label;
}

function hideProgress() {
  uploadProgressWrap.style.display = 'none';
  uploadProgressFill.classList.remove('indeterminate');
  uploadProgressFill.style.width = '0%';
}

function formatSize(bytes) {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function saveScenarioDraft() {
  try {
    const val = scenarioInput.value;
    if (val) localStorage.setItem(SCENARIO_KEY, val);
    else localStorage.removeItem(SCENARIO_KEY);
  } catch (_) {}
}

function loadHistory() {
  try {
    const raw = localStorage.getItem(HISTORY_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch (_) {
    return [];
  }
}

function saveEvaluation(data) {
  const entry = { ...data, savedAt: Date.now() };
  try {
    localStorage.setItem(RESULT_KEY, JSON.stringify(entry));
    const current = loadHistory().filter(
      (item) => !(item.filename === entry.filename && item.scenario === entry.scenario && item.scores?.total === entry.scores?.total)
    );
    const next = [entry, ...current].slice(0, MAX_HISTORY_ITEMS);
    localStorage.setItem(HISTORY_KEY, JSON.stringify(next));
  } catch (_) {}
  renderHistory();
}

function clearSavedInfo() {
  try {
    localStorage.removeItem(SCENARIO_KEY);
    localStorage.removeItem(RESULT_KEY);
  } catch (_) {}
  scenarioInput.value = '';
  box.style.display = 'none';
  box.innerHTML = '';
}

function clearHistory() {
  try {
    localStorage.removeItem(HISTORY_KEY);
  } catch (_) {}
  renderHistory();
}

function renderHistory() {
  const items = loadHistory();
  if (!items.length) {
    historySection.style.display = 'none';
    historySection.innerHTML = '';
    return;
  }

  const rowsHtml = items.map((item, idx) => `
    <button type="button" class="history-item" data-idx="${idx}">
      <div class="history-item-main">
        <div class="history-item-title">${esc(item.filename)}</div>
        <div class="history-item-sub muted">${esc(item.scenario)}</div>
      </div>
      <div class="history-item-score mono">${esc(item.scores?.total ?? '—')}<span>/100</span></div>
    </button>
  `).join('');

  historySection.style.display = 'block';
  historySection.innerHTML = `
    <details class="history-details">
      <summary class="history-summary">
        <span>Your Recent Checks (${items.length})</span>
        <span class="muted mono" style="font-size:11px;">Stored locally in browser</span>
      </summary>
      <div class="history-list">
        ${rowsHtml}
      </div>
      <div class="history-actions">
        <button type="button" id="clearHistoryBtn" class="clear-saved-btn">Clear History</button>
      </div>
    </details>`;

  historySection.querySelectorAll('.history-item').forEach((el) => {
    el.addEventListener('click', () => {
      const item = items[Number(el.dataset.idx)];
      if (!item || isEvaluating) return;
      if (item.scenario) {
        scenarioInput.value = item.scenario;
        saveScenarioDraft();
      }
      renderResult(item, true);
    });
  });

  const clearHistBtn = document.getElementById('clearHistoryBtn');
  if (clearHistBtn) clearHistBtn.addEventListener('click', clearHistory);
}

function updateSelectedFile(file) {
  showError('');
  if (previewObjectUrl) {
    URL.revokeObjectURL(previewObjectUrl);
    previewObjectUrl = null;
  }
  if (!file) {
    fileMeta.textContent = 'MP3, WAV, M4A, OGG, FLAC, AAC, or WebM • max 14 MB';
    previewAudio.style.display = 'none';
    previewAudio.removeAttribute('src');
    return;
  }

  fileMeta.textContent = `${file.name} (${formatSize(file.size)})`;
  if (file.size > MAX_AUDIO_BYTES) {
    showError('Audio file is over 14 MB. Please choose a smaller track.');
  }
  previewObjectUrl = URL.createObjectURL(file);
  previewAudio.src = previewObjectUrl;
  previewAudio.style.display = 'block';
}

audioInput.addEventListener('change', () => {
  updateSelectedFile(audioInput.files?.[0] || null);
});

['dragenter', 'dragover'].forEach((evt) => {
  dropZone.addEventListener(evt, (e) => {
    e.preventDefault();
    dropZone.classList.add('dragover');
  });
});

['dragleave', 'drop'].forEach((evt) => {
  dropZone.addEventListener(evt, (e) => {
    e.preventDefault();
    dropZone.classList.remove('dragover');
  });
});

dropZone.addEventListener('drop', (e) => {
  const file = e.dataTransfer?.files?.[0];
  if (!file) return;
  const dt = new DataTransfer();
  dt.items.add(file);
  audioInput.files = dt.files;
  updateSelectedFile(file);
});

scenarioInput.addEventListener('input', saveScenarioDraft);

document.querySelectorAll('.preset-chip').forEach((chip) => {
  chip.addEventListener('click', () => {
    if (isEvaluating) return;
    scenarioInput.value = chip.dataset.scenario || '';
    saveScenarioDraft();
    showError('');
    scenarioInput.focus();
  });
});

function renderLoadingState(filename, word) {
  box.style.display = 'block';
  box.innerHTML = `
    <div class="result-head">
      <div>
        <span class="tag">${esc(word)}</span>
        <div class="result-title">${esc(filename)}</div>
        <div class="muted mono" style="font-size:12px;">AI is listening and judging against your scenario...</div>
      </div>
      <div class="mono score-loading">${esc(word)}</div>
    </div>`;
}

function buildShareText(data) {
  const s = data.scores || {};
  const b = s.breakdown || {};
  const lines = [
    `Sonexa AI Evaluation: ${s.total}/100 (${data.category})`,
    `Track: ${data.filename}`,
    `Scenario: ${data.scenario}`,
    `Specs: ${data.specs}`,
  ];
  if (data.critique) lines.push(`Critique: ${data.critique}`);
  if (b.scenario_fit) {
    lines.push(
      `Breakdown: Scenario ${b.scenario_fit.score}/${b.scenario_fit.max} | ` +
      `Creativity ${b.creativity.score}/${b.creativity.max} | ` +
      `Storytelling ${b.storytelling.score}/${b.storytelling.max} | ` +
      `Composition ${b.composition.score}/${b.composition.max} | ` +
      `Impact ${b.impact.score}/${b.impact.max}`
    );
  }
  return lines.join('\n');
}

async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  document.execCommand('copy');
  document.body.removeChild(ta);
}

function renderBreakdown(scores) {
  const b = scores?.breakdown;
  if (!b) {
    return `
      <div class="grid3">
        <div class="stat"><div class="muted stat-label">SCENARIO FIT</div><div class="mono stat-val">${esc(scores.scenario)}%</div></div>
        <div class="stat"><div class="muted stat-label">MUSICALITY</div><div class="mono stat-val">${esc(scores.musicality)}%</div></div>
        <div class="stat"><div class="muted stat-label">PRODUCTION</div><div class="mono stat-val">${esc(scores.production)}%</div></div>
      </div>`;
  }

  const metrics = [
    ['Scenario Fit', b.scenario_fit],
    ['Creativity', b.creativity],
    ['Storytelling', b.storytelling],
    ['Composition', b.composition],
    ['Impact', b.impact],
  ].filter(([, m]) => m);

  return `
    <div class="breakdown-list">
      ${metrics.map(([label, m]) => `
        <div class="metric-row">
          <div class="metric-top">
            <span class="metric-label">${esc(label)}</span>
            <span class="metric-val mono">${esc(m.score)} / ${esc(m.max)} <span class="muted">(${esc(m.pct)}%)</span></span>
          </div>
          <div class="metric-bar"><div class="metric-bar-fill" style="width:${Math.min(100, Math.max(0, Number(m.pct) || 0))}%"></div></div>
        </div>
      `).join('')}
    </div>`;
}

function renderResult(data, shouldScroll = true) {
  const s = data.scores || {};
  const critiqueHtml = data.critique
    ? `<div class="critique-box">${esc(data.critique)}</div>`
    : '';
  const scenarioLine = data.scenario
    ? `<div class="muted" style="font-size:12px; margin-top:4px;">Scenario: ${esc(data.scenario)}</div>`
    : '';
  const tipsHtml = Array.isArray(data.tips) && data.tips.length
    ? `
      <div class="tips-box">
        <div class="tips-title">How to Improve</div>
        <ul>${data.tips.map((t) => `<li>${esc(t)}</li>`).join('')}</ul>
      </div>`
    : '';

  box.style.display = 'block';
  box.innerHTML = `
    <div class="result-head">
      <div style="min-width:0;">
        <div class="result-meta-row">
          <span class="tag">${esc(data.category)}</span>
          <button type="button" id="copyResultBtn" class="clear-saved-btn">Copy Result</button>
          <button type="button" id="clearSavedBtn" class="clear-saved-btn">Clear Saved</button>
        </div>
        <div class="result-title">${esc(data.filename)}</div>
        <div class="muted mono" style="font-size:12px;">${esc(data.specs)}</div>
        ${scenarioLine}
      </div>
      <div class="score-hero mono">${esc(s.total)}<span>/100</span></div>
    </div>
    ${critiqueHtml}
    ${tipsHtml}
    ${renderBreakdown(s)}`;

  const clearBtn = document.getElementById('clearSavedBtn');
  if (clearBtn) clearBtn.addEventListener('click', clearSavedInfo);

  const copyBtn = document.getElementById('copyResultBtn');
  if (copyBtn) {
    copyBtn.addEventListener('click', async () => {
      try {
        await copyText(buildShareText(data));
        copyBtn.textContent = 'Copied!';
        setTimeout(() => { copyBtn.textContent = 'Copy Result'; }, 1800);
      } catch (_) {}
    });
  }

  if (shouldScroll) {
    box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }
}

function uploadWithProgress(fd) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/evaluate');
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      const pct = Math.round((e.loaded / e.total) * 100);
      if (pct < 100) {
        setProgress(pct, `Uploading track... ${pct}%`, false);
      } else {
        setProgress(100, 'AI is listening & evaluating...', true);
      }
    };
    xhr.onload = () => {
      let parsed = {};
      try { parsed = JSON.parse(xhr.responseText || '{}'); } catch (_) {}
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(parsed);
      } else {
        const msg = Array.isArray(parsed.detail)
          ? parsed.detail.map((x) => x.msg).join(', ')
          : (parsed.detail || xhr.responseText || `Evaluation failed (HTTP ${xhr.status})`);
        reject(new Error(msg));
      }
    };
    xhr.onerror = () => reject(new Error('Network error while uploading track.'));
    xhr.send(fd);
  });
}

function restoreSavedState() {
  try {
    const savedScenario = localStorage.getItem(SCENARIO_KEY);
    if (savedScenario) scenarioInput.value = savedScenario;

    const rawResult = localStorage.getItem(RESULT_KEY);
    if (rawResult) {
      const parsed = JSON.parse(rawResult);
      if (parsed && parsed.scores && parsed.filename) {
        renderResult(parsed, false);
      }
    }
  } catch (_) {
    localStorage.removeItem(RESULT_KEY);
  }
  renderHistory();
}

restoreSavedState();

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (isEvaluating) return;

  const scenario = scenarioInput.value.trim();
  const file = audioInput.files?.[0];

  if (scenario.length < 3) {
    showError('Please enter a scenario (at least 3 characters).');
    scenarioInput.focus();
    return;
  }
  if (!file) {
    showError('Please select or drop an audio track to judge.');
    audioInput.focus();
    return;
  }
  if (file.size > MAX_AUDIO_BYTES) {
    showError('Audio file is too large (max 14 MB).');
    return;
  }

  showError('');
  saveScenarioDraft();
  isEvaluating = true;
  btn.disabled = true;
  scenarioInput.readOnly = true;
  setProgress(0, 'Preparing upload...', false);

  let stepIdx = 0;
  const updateWords = () => {
    const w = EVAL_WORDS[stepIdx % EVAL_WORDS.length];
    btn.textContent = w;
    renderLoadingState(file.name, w);
    stepIdx += 1;
  };
  updateWords();
  evalTimer = setInterval(updateWords, 1400);

  try {
    const fd = new FormData();
    fd.append('scenario', scenario);
    fd.append('audio_file', file);
    const data = await uploadWithProgress(fd);
    saveEvaluation(data);
    renderResult(data, true);
  } catch (err) {
    box.style.display = 'none';
    showError(err.message || 'Evaluation failed. Please try again.');
  } finally {
    clearInterval(evalTimer);
    hideProgress();
    isEvaluating = false;
    btn.disabled = false;
    scenarioInput.readOnly = false;
    btn.textContent = 'Judge Track';
  }
});