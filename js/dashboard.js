if (window.location.hostname === '0.0.0.0' || window.location.hostname === '127.0.1.1') {
  const u = new URL(window.location.href);
  u.hostname = 'localhost';
  window.location.replace(u.toString());
}

const LIST_KEY = 'sonexa_cached_list';
const IDX_KEY = 'sonexa_cur_idx';
const EVAL_WORDS = ['LOADING...', 'ANALYZING...', 'EVALUATING...', 'SCORING...'];

let playlist = [];
try {
  const parsed = JSON.parse(localStorage.getItem(LIST_KEY) || '[]');
  if (Array.isArray(parsed)) playlist = parsed;
} catch (_) {
  localStorage.removeItem(LIST_KEY);
}
let curIdx = parseInt(localStorage.getItem(IDX_KEY) || '0', 10) || 0;
let isDrawing = false, audioCtx = null, hadSubmissions = playlist.length > 0;
let embedPlayNonce = 0, activeEmbedKey = '', lastTableHtml = '';

const mcAudio = document.getElementById('mcAudio');
const mcPlayBtn = document.getElementById('mcPlayBtn');

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
));

function getCoverUrl(item) {
  if (!item) return '';
  if (item.cover_url) return item.cover_url;
  const m = String(item.embed_url || '').match(/\/embed\/([0-9a-fA-F-]{36})/);
  return m ? `https://cdn2.suno.ai/image_${m[1]}.jpeg` : '';
}

function getAudioUrl(item) {
  return (item && (item.audio_url || item.url)) ? (item.audio_url || item.url) : '';
}

function withAutoplay(embedUrl, nonce) {
  if (!nonce) return embedUrl;
  try {
    const u = new URL(embedUrl);
    u.searchParams.set('autoplay', '1');
    u.searchParams.set('_p', String(nonce));
    return u.toString();
  } catch (_) {
    return `${embedUrl}${embedUrl.includes('?') ? '&' : '?'}autoplay=1&_p=${nonce}`;
  }
}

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
  if (item.status !== 'evaluating') return item.scores?.total ?? '—';
  const step = Math.floor(Math.max(0, Date.now() - (item.time || Date.now() / 1000) * 1000) / 1400) % EVAL_WORDS.length;
  return EVAL_WORDS[step];
}

function enterGame() {
  document.getElementById('introScreen').style.display = 'none';
  document.getElementById('mainDashboard').style.display = 'flex';
  load();
}
window.enterGame = enterGame;

function updatePlayer() {
  const scenSec = document.getElementById('scenarioSection');
  const playSec = document.getElementById('playerSection');
  const embedBox = document.getElementById('mcEmbedBox');
  const playHint = document.getElementById('mcPlayHint');
  const extLink = document.getElementById('mcExtLink');
  const coverEl = document.getElementById('mcCover');
  const discEl = document.getElementById('mcDisc');

  if (!playlist.length) {
    scenSec.style.display = 'block';
    playSec.style.display = 'none';
    mcAudio.pause();
    mcAudio.removeAttribute('src');
    mcAudio.removeAttribute('data-src');
    embedBox.innerHTML = '';
    activeEmbedKey = '';
    return;
  }

  scenSec.style.display = 'none';
  playSec.style.display = 'block';
  if (curIdx >= playlist.length || curIdx < 0) curIdx = 0;
  localStorage.setItem(IDX_KEY, String(curIdx));

  const item = playlist[curIdx];
  const titleEl = document.getElementById('mcTitle');
  const fullTitle = `${item.team} — ${item.title}`;
  titleEl.textContent = fullTitle;
  titleEl.title = fullTitle;
  document.getElementById('mcScore').textContent = `Score: ${getScoreStatus(item)}`;

  const cover = getCoverUrl(item);
  if (cover) {
    if (coverEl.getAttribute('src') !== cover) coverEl.src = cover;
    coverEl.style.display = 'block';
    discEl.style.display = 'none';
    coverEl.onerror = () => { coverEl.style.display = 'none'; discEl.style.display = 'flex'; };
  } else {
    coverEl.style.display = 'none';
    discEl.style.display = 'flex';
  }

  const extHref = item.suno_url || item.embed_url || '';
  extLink.href = extHref || '#';
  extLink.style.display = extHref ? 'inline-block' : 'none';

  const audioSrc = getAudioUrl(item);
  if (audioSrc) {
    embedBox.style.display = 'none';
    embedBox.innerHTML = '';
    activeEmbedKey = '';
    playHint.style.display = 'none';
    mcAudio.style.display = 'block';
    if (mcAudio.getAttribute('data-src') !== audioSrc) {
      mcAudio.src = audioSrc;
      mcAudio.setAttribute('data-src', audioSrc);
    }
    mcPlayBtn.textContent = mcAudio.paused ? '▶' : '❚❚';
  } else {
    mcAudio.pause();
    mcAudio.style.display = 'none';
    mcAudio.removeAttribute('src');
    mcAudio.removeAttribute('data-src');
    mcPlayBtn.textContent = '▶';
    if (item.embed_url) {
      embedBox.style.display = 'block';
      const key = `${item.id}:${embedPlayNonce}`;
      if (activeEmbedKey !== key) {
        activeEmbedKey = key;
        const srcUrl = withAutoplay(item.embed_url, embedPlayNonce);
        embedBox.innerHTML = `<iframe src="${esc(srcUrl)}" width="100%" height="152" frameborder="0" allow="autoplay; encrypted-media; fullscreen; picture-in-picture" allowfullscreen referrerpolicy="no-referrer-when-downgrade"></iframe>`;
      }
      if (!window.isSecureContext) {
        playHint.textContent = 'Linux/LAN HTTP blocks Suno WebCrypto audio: open via http://localhost:8000/dashboard.html, attach an .mp3 when submitting, or click Open on Suno ↗.';
        playHint.style.display = 'block';
      } else {
        playHint.style.display = 'none';
      }
    } else {
      embedBox.style.display = 'none';
      playHint.style.display = 'none';
    }
  }
}

function playTeamIndex(idx) {
  if (!playlist.length || idx < 0 || idx >= playlist.length) return;
  const isSame = (curIdx === idx);
  curIdx = idx;
  const item = playlist[curIdx];
  const audioSrc = getAudioUrl(item);

  if (audioSrc) {
    updatePlayer();
    if (isSame && !mcAudio.paused) {
      mcAudio.pause();
    } else {
      mcAudio.play().catch((err) => console.error('Audio playback error:', err));
    }
    mcPlayBtn.textContent = mcAudio.paused ? '▶' : '❚❚';
  } else if (item && item.embed_url) {
    embedPlayNonce += 1;
    updatePlayer();
  }
  renderTable();
}
window.playTeamIndex = playTeamIndex;

function stepTrack(delta) {
  if (!playlist.length) return;
  const wasPlayingAudio = !mcAudio.paused;
  curIdx = (curIdx + delta + playlist.length) % playlist.length;
  const audioSrc = getAudioUrl(playlist[curIdx]);
  if (audioSrc) {
    updatePlayer();
    if (wasPlayingAudio) mcAudio.play().catch(() => {});
    mcPlayBtn.textContent = mcAudio.paused ? '▶' : '❚❚';
  } else {
    if (embedPlayNonce > 0) embedPlayNonce += 1;
    updatePlayer();
  }
  renderTable();
}
window.stepTrack = stepTrack;

mcAudio.onplay = () => { mcPlayBtn.textContent = '❚❚'; renderTable(); };
mcAudio.onpause = () => { mcPlayBtn.textContent = '▶'; renderTable(); };
mcAudio.onended = () => { mcPlayBtn.textContent = '▶'; renderTable(); };

function renderTable() {
  const tb = document.getElementById('tbody');
  const html = playlist.length ? playlist.map((x, i) => {
    const cover = getCoverUrl(x);
    const hasAudio = Boolean(getAudioUrl(x));
    const isPlaying = hasAudio ? (i === curIdx && !mcAudio.paused) : (i === curIdx && embedPlayNonce > 0);
    const btnText = hasAudio ? (isPlaying ? '❚❚ Pause' : '▶ Play') : (isPlaying ? '▶ Replay' : '▶ Play');
    const thumb = cover
      ? `<img class="lb-thumb" src="${esc(cover)}" alt="" onerror="this.style.display='none'" />`
      : `<span class="lb-thumb lb-thumb-empty"></span>`;

    return `
      <tr class="${i === 0 ? 'top' : ''} ${i === curIdx ? 'active-row' : ''}">
        <td class="mono muted" style="text-align:left;">${String(i + 1).padStart(2, '0')}</td>
        <td>
          <div class="lb-song">
            ${thumb}
            <div class="lb-song-text"><strong>${esc(x.team)}</strong> <span class="muted" style="font-size:12px;">— ${esc(x.title)}</span></div>
          </div>
        </td>
        <td class="mono" style="font-weight:700; text-align:right;">${esc(getScoreStatus(x))}</td>
        <td style="text-align:right;">
          <button type="button" class="spin-inline-btn" onclick="playTeamIndex(${i})">${btnText}</button>
        </td>
      </tr>`;
  }).join('') : '<tr><td colspan="4" class="muted" style="text-align:center; padding:24px;">Waiting for teams to submit their tracks...</td></tr>';

  if (html !== lastTableHtml) {
    lastTableHtml = html;
    tb.innerHTML = html;
  }
}

async function load() {
  if (isDrawing) return;
  try {
    const res = await fetch('/api/state');
    if (!res.ok) return;
    const d = await res.json();
    if (d.scenario) document.getElementById('dashScenarioText').textContent = d.scenario;

    const list = d.leaderboard || [];
    if (list.length === 0 && hadSubmissions) {
      curIdx = 0;
      embedPlayNonce = 0;
      hadSubmissions = false;
      localStorage.removeItem(LIST_KEY);
      localStorage.removeItem(IDX_KEY);
    } else if (list.length > 0) {
      hadSubmissions = true;
      localStorage.setItem(LIST_KEY, JSON.stringify(list));
    }

    playlist = list;
    updatePlayer();
    renderTable();
  } catch (e) { console.error(e); }
}

updatePlayer();
renderTable();
load();
setInterval(() => {
  load();
  if (!isDrawing && playlist.some(x => x.status === 'evaluating')) {
    const item = playlist[curIdx];
    if (item) document.getElementById('mcScore').textContent = `Score: ${getScoreStatus(item)}`;
    renderTable();
  }
}, 1000);

async function runLuckyDraw() {
  if (isDrawing) return;
  isDrawing = true;
  const btn = document.getElementById('spinBtn');
  const win = document.getElementById('dashDrawWindow');
  const txt = document.getElementById('dashScenarioText');
  const status = document.getElementById('dashDrawStatus');

  try {
    btn.disabled = true;
    btn.textContent = 'Spinning...';
    win.classList.remove('locked');
    win.classList.add('playing');
    status.classList.remove('live');
    status.textContent = 'ROLLING...';

    const res = await fetch('/api/draw-scenario', { method: 'POST' });
    if (!res.ok) throw new Error(`Scenario draw failed (${res.status})`);
    const { pool, selected } = await res.json();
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
  } catch (e) {
    console.error(e);
  } finally {
    win.classList.remove('playing');
    win.classList.add('locked');
    status.textContent = 'LOCKED';
    status.classList.add('live');
    btn.disabled = false;
    btn.textContent = 'Start Spinning';
    isDrawing = false;
    load();
  }
}
window.runLuckyDraw = runLuckyDraw;
