const pcId = new URLSearchParams(window.location.search).get('pc') || 'default';
const TEAM_KEY = `lab_team_name_${pcId}`;
const SUB_KEY = `lab_submission_${pcId}`;
const EVAL_WORDS = ['LOADING...', 'ANALYZING...', 'EVALUATING...', 'SCORING...'];

const form = document.getElementById('form');
const teamInput = form.querySelector('input[name="team_name"]');
const urlInput = form.querySelector('input[name="suno_url"]');
const fileInput = form.querySelector('input[name="audio_file"]');
const btn = document.getElementById('btn');
const box = document.getElementById('result');

let lastDrawId = null, isSpinning = false, isSubmitting = false, evalTimer = null, audioCtx = null, hasUserGesture = false;
window.addEventListener('pointerdown', () => { hasUserGesture = true; }, { once: true, passive: true });
window.addEventListener('keydown', () => { hasUserGesture = true; }, { once: true, passive: true });

teamInput.value = localStorage.getItem(TEAM_KEY) || '';
teamInput.oninput = () => localStorage.setItem(TEAM_KEY, teamInput.value.trim());

function playTick(freq = 180, dur = 0.018) {
  if (!hasUserGesture) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
    const osc = audioCtx.createOscillator(), gain = audioCtx.createGain();
    osc.type = 'triangle';
    osc.frequency.setValueAtTime(freq, audioCtx.currentTime);
    gain.gain.setValueAtTime(0.12, audioCtx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + dur);
    osc.connect(gain);
    gain.connect(audioCtx.destination);
    osc.start();
    osc.stop(audioCtx.currentTime + dur);
  } catch (_) {}
}

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
));

function renderLoadingState(teamName, word) {
  box.style.display = 'block';
  box.innerHTML = `
    <div style="display:flex; justify-content:space-between; align-items:center;">
      <div>
        <span class="tag">${esc(word)}</span>
        <div style="font-weight:600; margin-top:8px;">${esc(teamName)}</div>
        <div class="muted mono" style="font-size:12px;">AI is evaluating your Suno track...</div>
      </div>
      <div class="mono" style="font-size:20px; font-weight:700;">${esc(word)}</div>
    </div>`;
}

function renderResult(sub, rank, total) {
  if (sub.status === 'evaluating') {
    const startMs = (sub.time || Date.now() / 1000) * 1000;
    const word = EVAL_WORDS[Math.floor(Math.max(0, Date.now() - startMs) / 1400) % EVAL_WORDS.length];
    renderLoadingState(sub.team, word);
    return;
  }
  const s = sub.scores;
  box.style.display = 'block';
  box.innerHTML = `
    <div style="display:flex; justify-content:space-between;">
      <div>
        <span class="tag">${esc(sub.category)}</span>
        <div style="font-weight:600; margin-top:8px;">${esc(sub.team)} — ${esc(sub.title)}</div>
        <div class="muted mono" style="font-size:12px;">Rank #${rank} of ${total} | ${esc(sub.specs)}</div>
      </div>
      <div class="mono" style="font-size:34px; font-weight:700; line-height:1;">${s.total}</div>
    </div>
    <div class="grid3">
      <div class="stat"><div class="muted" style="font-size:11px;">SCENARIO</div><div class="mono" style="font-size:18px;">${s.scenario}%</div></div>
      <div class="stat"><div class="muted" style="font-size:11px;">MUSICALITY</div><div class="mono" style="font-size:18px;">${s.musicality}%</div></div>
      <div class="stat"><div class="muted" style="font-size:11px;">PRODUCTION</div><div class="mono" style="font-size:18px;">${s.production}%</div></div>
    </div>`;
}

function setLocked(locked) {
  teamInput.readOnly = locked;
  urlInput.readOnly = locked;
  if (fileInput) fileInput.disabled = locked;
  btn.disabled = locked;
  if (!isSubmitting) {
    btn.textContent = locked ? 'Track Submitted (Locked)' : 'Submit Track';
  }
}

async function animateScenarioSpin(pool, selected) {
  if (isSpinning) return;
  isSpinning = true;
  const win = document.getElementById('drawWindow');
  const txt = document.getElementById('scenario');
  const status = document.getElementById('drawStatus');

  win.classList.remove('locked');
  win.classList.add('playing');
  if (status) { status.classList.remove('live'); status.textContent = 'ROLLING...'; }

  for (let i = 0; i < 16; i++) {
    txt.classList.add('roll-out');
    await new Promise(r => setTimeout(r, 45 + i * 5));
    txt.classList.add('no-transition');
    txt.textContent = (i === 15) ? selected : pool[i % pool.length];
    txt.classList.replace('roll-out', 'roll-in');
    void txt.offsetHeight;
    txt.classList.remove('no-transition', 'roll-in');
    playTick(220 + i * 10, 0.015);
    await new Promise(r => setTimeout(r, 55 + i * 10));
  }

  txt.textContent = selected;
  playTick(520, 0.08);
  win.classList.remove('playing');
  win.classList.add('locked');
  if (status) { status.textContent = 'LOCKED'; status.classList.add('live'); }
  isSpinning = false;
}

async function syncState() {
  if (isSpinning) return;
  try {
    const res = await fetch('/api/state');
    if (!res.ok) return;
    const d = await res.json();

    if (lastDrawId !== null && d.draw_id !== lastDrawId && Array.isArray(d.pool)) {
      lastDrawId = d.draw_id;
      await animateScenarioSpin(d.pool, d.scenario);
    } else {
      lastDrawId = d.draw_id;
      document.getElementById('scenario').textContent = d.scenario;
    }

    if (isSubmitting) return;

    const savedTeam = (localStorage.getItem(TEAM_KEY) || '').toLowerCase();
    const list = d.leaderboard || [];
    const idx = savedTeam ? list.findIndex(x => (x.team || '').toLowerCase() === savedTeam) : -1;

    if (idx !== -1) {
      teamInput.value = list[idx].team;
      setLocked(true);
      renderResult(list[idx], idx + 1, list.length);
      localStorage.setItem(SUB_KEY, JSON.stringify({ sub: list[idx], rank: idx + 1, total: list.length }));
    } else if (localStorage.getItem(SUB_KEY)) {
      localStorage.removeItem(SUB_KEY);
      localStorage.removeItem(TEAM_KEY);
      form.reset();
      teamInput.value = '';
      box.style.display = 'none';
      setLocked(false);
    }
  } catch (_) {}
}

const cached = localStorage.getItem(SUB_KEY);
if (cached) {
  try {
    const { sub, rank, total } = JSON.parse(cached);
    teamInput.value = sub.team;
    setLocked(true);
    renderResult(sub, rank, total);
  } catch (_) {}
}

syncState();
setInterval(syncState, 1200);

form.onsubmit = async (e) => {
  e.preventDefault();
  if (teamInput.readOnly || isSubmitting) return;

  const tName = teamInput.value.trim();
  localStorage.setItem(TEAM_KEY, tName);

  isSubmitting = true;
  btn.disabled = true;
  let stepIdx = 0;
  const updateWords = () => {
    const w = EVAL_WORDS[stepIdx % EVAL_WORDS.length];
    btn.textContent = w;
    renderLoadingState(tName, w);
    stepIdx++;
  };
  updateWords();
  evalTimer = setInterval(updateWords, 1400);

  try {
    const fd = new FormData(form);
    const res = await fetch('/api/upload', { method: 'POST', body: fd });
    const raw = await res.text();
    let d = {};
    try { d = JSON.parse(raw); } catch (_) {}
    if (!res.ok) {
      const msg = Array.isArray(d.detail) ? d.detail.map(x => x.msg).join(', ') : (d.detail || raw || `Upload failed (HTTP ${res.status})`);
      throw new Error(msg);
    }

    clearInterval(evalTimer);
    isSubmitting = false;
    localStorage.setItem(SUB_KEY, JSON.stringify({ sub: d.submission, rank: d.rank, total: d.total }));
    setLocked(true);
    renderResult(d.submission, d.rank, d.total);
  } catch (err) {
    clearInterval(evalTimer);
    isSubmitting = false;
    box.style.display = 'none';
    alert(err.message);
    btn.disabled = false;
    btn.textContent = 'Submit Track';
  }
};