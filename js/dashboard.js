const LIST_KEY = 'sonexa_cached_list';
const IDX_KEY = 'sonexa_cur_idx';
const EVAL_WORDS = ['LOADING...', 'ANALYZING...', 'EVALUATING...', 'SCORING...'];
const WAVE_HEIGHTS = [
  24, 42, 68, 52, 34, 22, 48, 76, 62, 38, 28, 56, 84, 60, 36, 26,
  50, 74, 88, 64, 40, 24, 46, 72, 58, 32, 22, 54, 82, 94, 70, 44,
  30, 52, 78, 60, 34, 24, 48, 86, 66, 42, 60, 36
];

let playlist = JSON.parse(localStorage.getItem(LIST_KEY) || '[]');
let curIdx = parseInt(localStorage.getItem(IDX_KEY) || '0', 10) || 0;
let isDrawing = false, audioCtx = null, hadSubmissions = playlist.length > 0;

const mcAudio = document.getElementById('mcAudio');
const mcDisc = document.getElementById('mcDisc');
const mcPlayBtn = document.getElementById('mcPlayBtn');
const mcSeek = document.getElementById('mcSeek');
const mcWave = document.getElementById('mcWave');

if (mcWave) {
  mcWave.innerHTML = WAVE_HEIGHTS
    .map((h, idx) => `<span class="wp-bar" style="height:${h}%; animation-delay:${(idx % 8) * 90}ms;"></span>`)
    .join('');

  mcWave.onclick = (e) => {
    if (!mcAudio.duration) return;
    const rect = mcWave.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    mcAudio.currentTime = ratio * mcAudio.duration;
    updateWaveformProgress();
  };
}

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
));

const formatTime = (s) => (!Number.isFinite(s) || s < 0)
  ? '0:00'
  : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

function enterGame() {
  const intro = document.getElementById('introScreen');
  const main = document.getElementById('mainDashboard');
  if (intro) intro.style.display = 'none';
  if (main) main.style.display = 'flex';
  load();
}
window.enterGame = enterGame;

function playTick(freq = 180, dur = 0.018) {
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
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

function getScoreStatus(item) {
  if (!item) return '—';
  if (item.status === 'evaluating') {
    const startMs = (item.time || Date.now() / 1000) * 1000;
    const step = Math.floor(Math.max(0, Date.now() - startMs) / 1400) % EVAL_WORDS.length;
    return EVAL_WORDS[step];
  }
  return item.scores.total;
}

function updateWaveformProgress() {
  if (!mcWave) return;
  const bars = mcWave.children;
  const pct = mcAudio.duration > 0 ? mcAudio.currentTime / mcAudio.duration : 0;
  const activeCount = Math.round(pct * bars.length);
  for (let i = 0; i < bars.length; i++) {
    bars[i].classList.toggle('played', i < activeCount);
  }
}

function setPlayUI(playing) {
  if (mcDisc) mcDisc.classList.toggle('spinning', playing);
  if (mcWave) mcWave.classList.toggle('playing', playing);
  if (mcPlayBtn) mcPlayBtn.textContent = playing ? '❚❚' : '▶';
}

function updateTopSlotAndPlayer() {
  const scenSec = document.getElementById('scenarioSection');
  const playSec = document.getElementById('playerSection');

  if (!playlist.length) {
    if (scenSec) scenSec.style.display = 'block';
    if (playSec) playSec.style.display = 'none';
    mcAudio.pause();
    mcAudio.removeAttribute('src');
    mcAudio.removeAttribute('data-id');
    mcAudio.removeAttribute('data-src');
    setPlayUI(false);
    updateWaveformProgress();
    return;
  }

  if (scenSec) scenSec.style.display = 'none';
  if (playSec) playSec.style.display = 'block';

  if (curIdx >= playlist.length || curIdx < 0) curIdx = 0;
  localStorage.setItem(IDX_KEY, String(curIdx));
  const item = playlist[curIdx];

  const titleEl = document.getElementById('mcTitle');
  titleEl.textContent = item.title || 'Untitled';
  titleEl.title = item.title || '';
  document.getElementById('mcScore').textContent = `Score: ${getScoreStatus(item)}`;

  if (mcPlayBtn) {
    mcPlayBtn.disabled = !item.url;
    mcPlayBtn.title = item.url ? 'Play / Pause' : 'Audio stream unavailable';
  }

  if (item.url) {
    if (mcAudio.getAttribute('data-id') !== item.id || mcAudio.getAttribute('data-src') !== item.url) {
      const wasPlaying = !mcAudio.paused;
      mcAudio.src = item.url;
      mcAudio.setAttribute('data-id', item.id);
      mcAudio.setAttribute('data-src', item.url);
      if (mcSeek) mcSeek.value = 0;
      document.getElementById('mcCur').textContent = '0:00';
      document.getElementById('mcDur').textContent = '0:00';
      updateWaveformProgress();
      if (wasPlaying) {
        mcAudio.play().then(() => setPlayUI(true)).catch(() => setPlayUI(false));
      } else {
        setPlayUI(false);
      }
    }
  } else {
    mcAudio.pause();
    mcAudio.removeAttribute('src');
    mcAudio.removeAttribute('data-id');
    mcAudio.removeAttribute('data-src');
    if (mcSeek) mcSeek.value = 0;
    document.getElementById('mcCur').textContent = '0:00';
    document.getElementById('mcDur').textContent = '0:00';
    setPlayUI(false);
    updateWaveformProgress();
  }
}

function toggleCardPlay() {
  if (!playlist.length) return;
  const item = playlist[curIdx];
  if (!item || !item.url) return;

  if (mcAudio.paused) {
    mcAudio.play().then(() => setPlayUI(true)).catch(() => setPlayUI(false));
  } else {
    mcAudio.pause();
    setPlayUI(false);
  }
}

function seekBy(deltaSec) {
  if (!mcAudio.duration) return;
  mcAudio.currentTime = Math.max(0, Math.min(mcAudio.duration, mcAudio.currentTime + deltaSec));
  updateWaveformProgress();
}

function selectTrack(idx) {
  if (!playlist.length) return;
  curIdx = idx;
  updateTopSlotAndPlayer();
  renderTable();
}

function nextTrack() {
  if (!playlist.length) return;
  selectTrack((curIdx + 1) % playlist.length);
}

function prevTrack() {
  if (!playlist.length) return;
  selectTrack((curIdx - 1 + playlist.length) % playlist.length);
}

mcAudio.ontimeupdate = () => {
  document.getElementById('mcCur').textContent = formatTime(mcAudio.currentTime);
  document.getElementById('mcDur').textContent = formatTime(mcAudio.duration);
  if (mcAudio.duration > 0 && mcSeek) mcSeek.value = (mcAudio.currentTime / mcAudio.duration) * 100;
  updateWaveformProgress();
};

mcAudio.onloadedmetadata = () => {
  document.getElementById('mcDur').textContent = formatTime(mcAudio.duration);
};

mcAudio.onended = () => setPlayUI(false);
mcAudio.onerror = () => setPlayUI(false);

if (mcSeek) {
  mcSeek.oninput = () => {
    if (mcAudio.duration > 0) {
      mcAudio.currentTime = (mcSeek.value / 100) * mcAudio.duration;
      updateWaveformProgress();
    }
  };
}

function renderTable() {
  const tb = document.getElementById('tbody');

  tb.innerHTML = playlist.length ? playlist.map((x, i) => `
    <tr class="${i === 0 ? 'top' : ''} ${i === curIdx ? 'active-row' : ''}" onclick="selectTrack(${i})" style="cursor:pointer;">
      <td class="mono muted">${String(i + 1).padStart(2, '0')}</td>
      <td style="font-weight:600;">${esc(x.team)}</td>
      <td class="mono" style="font-weight:700;">${getScoreStatus(x)}</td>
    </tr>`).join('') : '<tr><td colspan="3" class="muted" style="text-align:center; padding:24px;">Waiting for teams to submit their tracks...</td></tr>';
}

async function load() {
  if (isDrawing) return;
  try {
    const res = await fetch('/api/state');
    if (!res.ok) return;
    const d = await res.json();
    const scenTxt = document.getElementById('dashScenarioText');
    if (scenTxt && d.scenario) scenTxt.textContent = d.scenario;

    const serverList = d.leaderboard || [];
    if (serverList.length === 0 && hadSubmissions) {
      curIdx = 0;
      hadSubmissions = false;
      localStorage.removeItem(LIST_KEY);
      localStorage.removeItem(IDX_KEY);
    } else if (serverList.length > 0) {
      hadSubmissions = true;
      localStorage.setItem(LIST_KEY, JSON.stringify(serverList));
    }

    playlist = serverList;
    updateTopSlotAndPlayer();
    renderTable();
  } catch (e) { console.error(e); }
}

updateTopSlotAndPlayer();
renderTable();
load();
setInterval(load, 1000);
setInterval(() => { if (!isDrawing) { updateTopSlotAndPlayer(); renderTable(); } }, 400);

async function runLuckyDraw() {
  if (isDrawing) return;
  isDrawing = true;
  const btn = document.getElementById('spinBtn');
  const win = document.getElementById('dashDrawWindow');
  const txt = document.getElementById('dashScenarioText');
  const status = document.getElementById('dashDrawStatus');

  try {
    if (btn) { btn.disabled = true; btn.textContent = 'Spinning...'; }
    if (win) { win.classList.remove('locked'); win.classList.add('playing'); }
    if (status) { status.classList.remove('live'); status.textContent = 'ROLLING...'; }

    const res = await fetch('/api/draw-scenario', { method: 'POST' });
    if (!res.ok) throw new Error('Scenario draw failed');
    const { pool, selected } = await res.json();

    for (let i = 0; i < 16; i++) {
      if (txt) {
        txt.classList.add('roll-out');
        await new Promise(r => setTimeout(r, 45 + i * 5));
        txt.classList.add('no-transition');
        txt.textContent = (i === 15) ? selected : pool[i % pool.length];
        txt.classList.replace('roll-out', 'roll-in');
        void txt.offsetHeight;
        txt.classList.remove('no-transition', 'roll-in');
      }
      playTick(220 + i * 10, 0.015);
      await new Promise(r => setTimeout(r, 55 + i * 10));
    }

    if (txt) txt.textContent = selected;
    playTick(520, 0.08);
    if (win) { win.classList.remove('playing'); win.classList.add('locked'); }
    if (status) { status.textContent = 'LOCKED'; status.classList.add('live'); }
  } catch (e) {
    console.error(e);
    if (win) { win.classList.remove('playing'); win.classList.add('locked'); }
    if (status) { status.textContent = 'LOCKED'; status.classList.add('live'); }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Start Spinning'; }
    isDrawing = false;
    load();
  }
}
