const pcId = new URLSearchParams(window.location.search).get('pc') || 'default';
const TEAM_KEY = `lab_team_name_${pcId}`;
const SUB_KEY = `lab_submission_${pcId}`;

const form = document.getElementById('form');
const teamInput = form.querySelector('input[name="team_name"]');
const fileInput = form.querySelector('input[name="audio_file"]');
const btn = document.getElementById('btn');
const box = document.getElementById('result');

teamInput.value = localStorage.getItem(TEAM_KEY) || '';
teamInput.oninput = () => localStorage.setItem(TEAM_KEY, teamInput.value.trim());

function renderResult(sub, rank, total) {
  const s = sub.scores;
  box.style.display = 'block';
  box.innerHTML = `
    <div style="display:flex; justify-content:space-between;">
      <div>
        <span class="tag">${sub.category}</span>
        <div style="font-weight:600; margin-top:8px;">${sub.team} — ${sub.title}</div>
        <div class="muted mono" style="font-size:12px;">Rank #${rank} of ${total} | ${sub.specs}</div>
      </div>
      <div class="mono" style="font-size:26px; font-weight:700;">${s.total}</div>
    </div>
    <div class="grid3">
      <div class="stat"><div class="muted" style="font-size:11px;">SCENARIO</div><div class="mono" style="font-size:18px;">${s.scenario}%</div></div>
      <div class="stat"><div class="muted" style="font-size:11px;">MUSICALITY</div><div class="mono" style="font-size:18px;">${s.musicality}%</div></div>
      <div class="stat"><div class="muted" style="font-size:11px;">PRODUCTION</div><div class="mono" style="font-size:18px;">${s.production}%</div></div>
    </div>`;
}

function setLocked(locked) {
  teamInput.readOnly = locked;
  fileInput.disabled = locked;
  btn.disabled = locked;
  btn.textContent = locked ? 'Track Submitted (Locked)' : 'Submit Track';
}

async function syncState() {
  const d = await (await fetch('/api/state')).json();
  document.getElementById('scenario').textContent = d.scenario;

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
    box.style.display = 'none';
    setLocked(false);
  }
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
setInterval(syncState, 3000);

form.onsubmit = async (e) => {
  e.preventDefault();
  if (teamInput.readOnly) return;
  localStorage.setItem(TEAM_KEY, teamInput.value.trim());
  btn.disabled = true;
  btn.textContent = 'Evaluating...';

  try {
    const fd = new FormData(form);
    const f = fd.get('audio_file');
    fd.append('song_title', f && f.name ? f.name.replace(/\.[^/.]+$/, '') : 'Track');

    const res = await fetch('/api/upload', { method: 'POST', body: fd });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || 'Upload error');

    localStorage.setItem(SUB_KEY, JSON.stringify({ sub: d.submission, rank: d.rank, total: d.total }));
    setLocked(true);
    renderResult(d.submission, d.rank, d.total);
  } catch (err) {
    alert(err.message);
    btn.disabled = false;
    btn.textContent = 'Submit Track';
  }
};