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

const PLAY_SVG = '<svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg>';
const PAUSE_SVG = '<svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/></svg>';

function setPlayIcon(isPlaying) {
  mcPlayBtn.innerHTML = isPlaying ? PAUSE_SVG : PLAY_SVG;
}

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
  const rankEl = document.getElementById('mcRank');
  const teamEl = document.getElementById('mcTeam');
  const titleEl = document.getElementById('mcTitle');
  rankEl.textContent = `RANK #${String(curIdx + 1).padStart(2, '0')}`;
  teamEl.textContent = item.team || 'Team';
  teamEl.title = item.team || '';
  titleEl.textContent = item.title || '';
  titleEl.title = item.title || '';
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
    mcPlayBtn.style.display = 'inline-flex';
    setPlayIcon(!mcAudio.paused);
  } else {
    mcAudio.pause();
    mcAudio.style.display = 'none';
    mcAudio.removeAttribute('src');
    mcAudio.removeAttribute('data-src');
    mcPlayBtn.style.display = 'none';
    if (item.embed_url) {
      embedBox.style.display = 'block';
      const key = `${item.id}:${embedPlayNonce}`;
      if (activeEmbedKey !== key) {
        activeEmbedKey = key;
        const srcUrl = withAutoplay(item.embed_url, embedPlayNonce);
        embedBox.innerHTML = `<iframe src="${esc(srcUrl)}" width="100%" height="152" frameborder="0" allow="autoplay; encrypted-media; fullscreen; picture-in-picture" allowfullscreen referrerpolicy="no-referrer-when-downgrade"></iframe>`;
      }
      if (!window.isSecureContext) {
        playHint.textContent = 'Linux/LAN HTTP blocks Suno WebCrypto audio: open via http://localhost:8000/dashboard.html or attach an .mp3 when submitting.';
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
    setPlayIcon(!mcAudio.paused);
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
    setPlayIcon(!mcAudio.paused);
  } else {
    if (embedPlayNonce > 0) embedPlayNonce += 1;
    updatePlayer();
  }
  renderTable();
}
window.stepTrack = stepTrack;

mcAudio.onplay = () => { setPlayIcon(true); renderTable(); };
mcAudio.onpause = () => { setPlayIcon(false); renderTable(); };
mcAudio.onended = () => { setPlayIcon(false); renderTable(); };

function renderRow(x, i) {
  const cover = getCoverUrl(x);
  const thumb = cover
    ? `<img class="lb-thumb" src="${esc(cover)}" alt="" onerror="this.style.display='none'" />`
    : `<span class="lb-thumb lb-thumb-empty"></span>`;

  return `
    <tr class="${i === 0 ? 'top' : ''} ${i === curIdx ? 'active-row' : ''}" onclick="playTeamIndex(${i})" style="cursor:pointer;">
      <td class="mono lb-rank" style="text-align:left;">#${String(i + 1).padStart(2, '0')}</td>
      <td>
        <div class="lb-song">
          ${thumb}
          <div class="lb-song-text">
            <div class="lb-team-name">${esc(x.team)}</div>
            <div class="muted lb-track-title">${esc(x.title)}</div>
          </div>
        </div>
      </td>
      <td class="mono lb-score" style="text-align:right;">${esc(getScoreStatus(x))}</td>
    </tr>`;
}

function renderTable() {
  const tbLeft = document.getElementById('tbodyLeft');
  const tbRight = document.getElementById('tbodyRight');
  const mid = Math.ceil(playlist.length / 2);

  const leftHtml = playlist.length
    ? playlist.slice(0, mid).map((x, idx) => renderRow(x, idx)).join('')
    : '<tr><td colspan="3" class="muted board-empty"></td></tr>';

  const rightHtml = playlist.length > mid
    ? playlist.slice(mid).map((x, idx) => renderRow(x, mid + idx)).join('')
    : '<tr><td colspan="3" class="muted board-empty"></td></tr>';

  const combinedKey = `${leftHtml}__SPLIT__${rightHtml}`;
  if (combinedKey !== lastTableHtml) {
    lastTableHtml = combinedKey;
    tbLeft.innerHTML = leftHtml;
    tbRight.innerHTML = rightHtml;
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
