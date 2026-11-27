let isDrawing = false, audioCtx = null;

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

function toggleDisc(deckEl) {
  const audio = deckEl.querySelector('audio'), icon = deckEl.querySelector('.play-trigger');
  const stateTxt = deckEl.querySelector('.deck-state'), timeTxt = deckEl.querySelector('.deck-time');

  document.querySelectorAll('.disc-deck').forEach(el => {
    if (el !== deckEl) {
      const a = el.querySelector('audio');
      if (a && !a.paused) a.pause();
      el.classList.remove('playing');
      el.querySelector('.play-trigger').textContent = '▶';
      el.querySelector('.deck-state').textContent = 'PLAY';
    }
  });

  if (audio.paused) {
    audio.play();
    deckEl.classList.add('playing');
    icon.textContent = '❚❚';
    stateTxt.textContent = 'PLAYING';
  } else {
    audio.pause();
    deckEl.classList.remove('playing');
    icon.textContent = '▶';
    stateTxt.textContent = 'PAUSED';
  }

  audio.ontimeupdate = () => { timeTxt.textContent = formatTime(audio.currentTime); };
  audio.onended = () => {
    deckEl.classList.remove('playing');
    icon.textContent = '▶';
    stateTxt.textContent = 'PLAY';
    timeTxt.textContent = '0:00';
  };
}

async function load() {
  if (isDrawing) return;
  try {
    const d = await (await fetch('/api/state')).json();
    document.getElementById('host').textContent = d.host || window.location.origin;
    document.getElementById('scenarioText').textContent = d.scenario;

    const list = d.leaderboard || [], tb = document.getElementById('tbody');
    if (Array.from(tb.querySelectorAll('audio')).some(a => !a.paused) && tb.children.length === list.length) return;

    tb.innerHTML = list.length ? list.map((x, i) => `
      <tr class="${i === 0 ? 'top' : ''}">
        <td style="font-weight:600; font-size:15px;">${x.team}</td>
        <td class="mono" style="font-size:18px; font-weight:700;">${x.scores.total}</td>
        <td>
          <div class="disc-deck" onclick="toggleDisc(this)">
            <div class="vinyl-disc"></div>
            <div class="deck-controls">
              <div class="play-trigger">▶</div>
              <div class="deck-meta"><span class="deck-state">PLAY</span><span class="deck-time">0:00</span></div>
            </div>
            <audio preload="none" src="${x.url}"></audio>
          </div>
        </td>
      </tr>`).join('') : '<tr><td colspan="3" class="muted" style="text-align:center; padding:20px;">No submissions yet.</td></tr>';
  } catch (e) { console.error(e); }
}
load();
setInterval(load, 2000);

async function runLuckyDraw() {
  if (isDrawing) return;
  isDrawing = true;
  const lever = document.getElementById('leverBox'), win = document.getElementById('drawWindow');
  const txt = document.getElementById('scenarioText'), status = document.getElementById('drawStatus');

  try {
    lever.classList.add('pulled');
    playTick(110, 0.04);
    setTimeout(() => lever.classList.remove('pulled'), 340);

    win.classList.replace('locked', 'playing') || win.classList.add('playing');
    status.classList.remove('live');
    status.textContent = 'ROLLING...';

    const { pool, selected } = await (await fetch('/api/draw-scenario', { method: 'POST' })).json();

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
    win.classList.replace('playing', 'locked');
    status.textContent = 'FIXED';
    status.classList.add('live');
  } finally {
    isDrawing = false;
    load();
  }
}