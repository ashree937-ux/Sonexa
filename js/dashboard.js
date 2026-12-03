const LIST_KEY = 'sonexa_cached_list';
const IDX_KEY = 'sonexa_cur_idx';
const EVAL_WORDS = ['LOADING...', 'ANALYZING...', 'EVALUATING...', 'SCORING...'];

localStorage.removeItem('sonexa_started');

let playlist = JSON.parse(localStorage.getItem(LIST_KEY) || '[]');
let curIdx = parseInt(localStorage.getItem(IDX_KEY) || '0', 10) || 0;
let isDrawing = false, audioCtx = null, hadSubmissions = playlist.length > 0;

const mcAudio = document.getElementById('mcAudio');
const mcDisc = document.getElementById('mcDisc');
const mcPlayBtn = document.getElementById('mcPlayBtn');
const mcSeek = document.getElementById('mcSeek');
const mcWave = document.getElementById('mcWave');

if (mcWave && !mcWave.children.length) {
  const heights = [28, 45, 62, 38, 80, 54, 92, 66, 40, 74, 88, 50, 96, 60, 42, 78, 64, 90, 48, 70, 84, 52, 94, 58, 36, 76, 68, 86, 44, 72, 60, 40];
  mcWave.innerHTML = heights.map(h => `<div class="wp-bar" style="height:${h}%"></div>`).join('');
  mcWave.onclick = (e) => {
    if (!mcAudio.duration) return;
    const rect = mcWave.getBoundingClientRect();
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    mcAudio.currentTime = pct * mcAudio.duration;
  };
}

function enterGame() {
  const intro = document.getElementById('introScreen');
  const main = document.getElementById('mainDashboard');
  if (intro) intro.style.display = 'none';
  if (main) main.style.display = 'flex';
  load();
}
window.enterGame = enterGame;

const formatTime = (s) => (!Number.isFinite(s) || s < 0) ? '0:00' : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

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

function updateWaveProgress(pct) {
  if (!mcWave) return;
  const bars = mcWave.querySelectorAll('.wp-bar');
  const activeCount = Math.round((pct / 100) * bars.length);
  bars.forEach((b, idx) => b.classList.toggle('played', idx < activeCount));
}

function updateTopSlotAndPlayer() {
  const scenSec = document.getElementById('scenarioSection');
  const playSec = document.getElementById('playerSection');
  const embedBox = document.getElementById('mcEmbedBox');
  const progRow = document.getElementById('mcProgRow');
  const skipBack = document.getElementById('mcSkipBack');
  const skipFwd = document.getElementById('mcSkipFwd');

  if (!playlist.length) {
    if (scenSec) scenSec.style.display = 'block';
    if (playSec) playSec.style.display = 'none';
    mcAudio.removeAttribute('src');
    mcAudio.removeAttribute('data-id');
    mcDisc.classList.remove('spinning');
    if (mcWave) mcWave.classList.remove('playing');
    mcPlayBtn.textContent = '▶';
    if (embedBox) { embedBox.style.display = 'none'; embedBox.innerHTML = ''; embedBox.removeAttribute('data-id'); }
    return;
  }

  if (scenSec) scenSec.style.display = 'none';
  if (playSec) playSec.style.display = 'block';

  if (curIdx >= playlist.length) curIdx = 0;
  localStorage.setItem(IDX_KEY, String(curIdx));
  const item = playlist[curIdx];

  document.getElementById('mcTitle').textContent = `${item.team} — ${item.title}`;
  document.getElementById('mcScore').textContent = `Score: ${getScoreStatus(item)}`;

  if (item.url) {
    if (embedBox) { embedBox.style.display = 'none'; embedBox.innerHTML = ''; embedBox.removeAttribute('data-id'); }
    if (progRow) progRow.style.display = 'flex';
    if (mcWave) mcWave.style.display = 'flex';
    if (skipBack) skipBack.style.display = 'inline-block';
    if (skipFwd) skipFwd.style.display = 'inline-block';
    mcPlayBtn.style.display = 'inline-block';
    if (mcAudio.getAttribute('data-id') !== item.id) {
      mcAudio.src = item.url;
      mcAudio.setAttribute('data-id', item.id);
      mcSeek.value = 0;
      updateWaveProgress(0);
      document.getElementById('mcCur').textContent = '0:00';
      document.getElementById('mcDur').textContent = '0:00';
    }
  } else if (item.embed_url) {
    if (!mcAudio.paused) mcAudio.pause();
    mcDisc.classList.remove('spinning');
    if (progRow) progRow.style.display = 'none';
    if (mcWave) mcWave.style.display = 'none';
    if (skipBack) skipBack.style.display = 'none';
    if (skipFwd) skipFwd.style.display = 'none';
    mcPlayBtn.style.display = 'none';
    if (embedBox) {
      embedBox.style.display = 'block';
      if (embedBox.getAttribute('data-id') !== item.id) {
        embedBox.setAttribute('data-id', item.id);
        embedBox.innerHTML = `<iframe src="${item.embed_url}" width="100%" height="118" frameborder="0" allow="autoplay; encrypted-media" style="border-radius:6px; border:1px solid rgba(255,255,255,0.2);"></iframe>`;
      }
    }
  }
}

function playTeamIndex(idx) {
  if (!playlist.length || idx < 0 || idx >= playlist.length) return;
  const isSame = (curIdx === idx);
  curIdx = idx;
  updateTopSlotAndPlayer();

  const item = playlist[curIdx];
  if (item && item.url) {
    if (isSame && !mcAudio.paused) {
      mcAudio.pause();
      mcDisc.classList.remove('spinning');
      if (mcWave) mcWave.classList.remove('playing');
      mcPlayBtn.textContent = '▶';
    } else {
      mcAudio.play().catch(() => {});
      mcDisc.classList.add('spinning');
      if (mcWave) mcWave.classList.add('playing');
      mcPlayBtn.textContent = '❚❚';
    }
  } else if (item && item.embed_url) {
    const playSec = document.getElementById('playerSection');
    if (playSec) playSec.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }
  renderTable();
}
window.playTeamIndex = playTeamIndex;

function toggleCardPlay() {
  if (!playlist.length) return;
  playTeamIndex(curIdx);
}
window.toggleCardPlay = toggleCardPlay;

function seekBy(sec) {
  if (mcAudio && mcAudio.duration > 0) {
    mcAudio.currentTime = Math.max(0, Math.min(mcAudio.duration, mcAudio.currentTime + sec));
  }
}
window.seekBy = seekBy;

function nextTrack() {
  if (!playlist.length) return;
  const wasPlaying = !mcAudio.paused;
  curIdx = (curIdx + 1) % playlist.length;
  updateTopSlotAndPlayer();
  if (wasPlaying && playlist[curIdx].url) {
    mcAudio.play().catch(() => {});
    mcDisc.classList.add('spinning');
    if (mcWave) mcWave.classList.add('playing');
    mcPlayBtn.textContent = '❚❚';
  }
  renderTable();
}
window.nextTrack = nextTrack;

function prevTrack() {
  if (!playlist.length) return;
  const wasPlaying = !mcAudio.paused;
  curIdx = (curIdx - 1 + playlist.length) % playlist.length;
  updateTopSlotAndPlayer();
  if (wasPlaying && playlist[curIdx].url) {
    mcAudio.play().catch(() => {});
    mcDisc.classList.add('spinning');
    if (mcWave) mcWave.classList.add('playing');
    mcPlayBtn.textContent = '❚❚';
  }
  renderTable();
}
window.prevTrack = prevTrack;

mcAudio.ontimeupdate = () => {
  document.getElementById('mcCur').textContent = formatTime(mcAudio.currentTime);
  document.getElementById('mcDur').textContent = formatTime(mcAudio.duration);
  if (mcAudio.duration > 0) {
    const pct = (mcAudio.currentTime / mcAudio.duration) * 100;
    mcSeek.value = pct;
    updateWaveProgress(pct);
  }
};

mcAudio.onended = () => {
  mcDisc.classList.remove('spinning');
  if (mcWave) mcWave.classList.remove('playing');
  mcPlayBtn.textContent = '▶';
  renderTable();
};

mcSeek.oninput = () => {
  if (mcAudio.duration > 0) {
    mcAudio.currentTime = (mcSeek.value / 100) * mcAudio.duration;
    updateWaveProgress(mcSeek.value);
  }
};

function renderTable() {
  const tb = document.getElementById('tbody');
  if (!tb) return;

  tb.innerHTML = playlist.length ? playlist.map((x, i) => {
    const isThisPlaying = (i === curIdx && !mcAudio.paused && Boolean(x.url));
    const btnLabel = isThisPlaying ? '❚❚ Pause' : (i === curIdx && !x.url ? 'Active' : '▶ Play');
    return `
      <tr class="${i === 0 ? 'top' : ''} ${i === curIdx ? 'active-row' : ''}">
        <td class="mono muted" style="text-align:left;">${String(i + 1).padStart(2, '0')}</td>
        <td style="font-weight:600; text-align:left;">${x.team} <span class="muted" style="font-weight:400; font-size:12px;">— ${x.title}</span></td>
        <td class="mono" style="font-weight:700; text-align:right;">${getScoreStatus(x)}</td>
        <td style="text-align:right;">
          <button type="button" class="spin-inline-btn" onclick="playTeamIndex(${i})" style="padding:4px 12px; font-size:10px;">
            ${btnLabel}
          </button>
        </td>
      </tr>`;
  }).join('') : '<tr><td colspan="4" class="muted" style="text-align:center; padding:24px;">Waiting for teams to submit their tracks...</td></tr>';
}

async function load() {
  if (isDrawing) return;
  try {
    const d = await (await fetch('/api/state')).json();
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
setInterval(() => { if (!isDrawing) { updateTopSlotAndPlayer(); renderTable(); } }, 500);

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
    if (win) win.classList.replace('playing', 'locked');
    if (status) { status.textContent = 'LOCKED'; status.classList.add('live'); }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Start Spinning'; }
    isDrawing = false;
    load();
  }
}