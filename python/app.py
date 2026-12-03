import sys, re, hashlib, json, time, random, asyncio, subprocess, threading
from pathlib import Path
from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
import uvicorn

PY_DIR = Path(__file__).resolve().parent
ROOT = PY_DIR.parent
sys.path.insert(0, str(PY_DIR))
from analyzer import SCENARIOS, evaluate_track, compare_submissions, probe_gemini_health  # type: ignore

STATIC_DIR = ROOT / "static"
JS_DIR = ROOT / "js"
UPLOADS = ROOT / "data" / "uploads"
STORE = ROOT / "data" / "store.json"
UPLOADS.mkdir(parents=True, exist_ok=True)

app = FastAPI()
DRAW_STATE = {"draw_id": int(time.time())}
DB_LOCK = threading.Lock()

UUID_RE = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
SONG_UUID_RE = re.compile(rf"/(?:song|embed)/({UUID_RE})")
ANY_UUID_RE = re.compile(rf"({UUID_RE})")
SHORT_CODE_RE = re.compile(r"suno\.com/s/([A-Za-z0-9_-]+)")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"


def fetch_suno_track(suno_url: str, dest_path: Path) -> dict:
    raw = suno_url.strip()
    url_m = re.search(r"https?://[^\s\"'<>]+", raw)
    url = url_m.group(0) if url_m else raw

    if "/create" in url and not ANY_UUID_RE.search(url):
        raise RuntimeError("You pasted the suno.com/create workspace URL. Click 'Copy Link' on your specific song and paste that link.")

    m_init = SONG_UUID_RE.search(url) or ANY_UUID_RE.search(url)
    song_uid = m_init.group(1) if m_init else None
    song_title, song_desc, unescaped = "", "", ""

    try:
        proc = subprocess.run(
            ["curl", "-sL", "-A", UA, "-w", "\nEFFECTIVE_URL:%{url_effective}", url],
            capture_output=True, text=True, timeout=20,
        )
        unescaped = (proc.stdout or "").replace('\\"', '"').replace("\\/", "/").replace("\\n", "\n")
        body_part, _, effective_url = unescaped.rpartition("EFFECTIVE_URL:")

        if not song_uid:
            for pattern in (SONG_UUID_RE, ANY_UUID_RE):
                m = pattern.search(effective_url) or pattern.search(body_part)
                if m:
                    song_uid = m.group(1)
                    break

        og_title = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', unescaped, re.I)
        if og_title:
            song_title = og_title.group(1).replace(" | Suno", "").strip()
        og_desc = re.search(r'<meta[^>]+(?:property=["\']og:description["\']|name=["\']description["\'])[^>]+content=["\']([^"\']+)["\']', unescaped, re.I)
        if og_desc:
            song_desc = og_desc.group(1).strip()
    except Exception as e:
        print(f"[SUNO RESOLVE WARNING] {e}")

    if not song_uid:
        short_m = SHORT_CODE_RE.search(url)
        song_uid = short_m.group(1) if short_m else hashlib.sha256(url.encode()).hexdigest()[:12]

    is_uuid = bool(ANY_UUID_RE.fullmatch(song_uid))
    embed_url = f"https://suno.com/embed/{song_uid}" if is_uuid else url
    style_tags, lyrics_text = "", ""

    if is_uuid:
        try:
            proc_api = subprocess.run(
                ["curl", "-sL", "-A", UA, f"https://studio-api.prod.suno.com/api/clip/{song_uid}"],
                capture_output=True, text=True, timeout=15,
            )
            clip = json.loads(proc_api.stdout or "{}")
            if isinstance(clip, dict) and clip.get("id"):
                if clip.get("title"):
                    song_title = clip["title"].strip()
                meta = clip.get("metadata") or {}
                style_tags = str(meta.get("tags") or meta.get("gpt_description_prompt") or "").strip()
                lyrics_text = str(meta.get("prompt") or "").strip()
        except Exception:
            pass

    if not style_tags:
        tags = re.findall(r'"(?:tags|display_tags|gpt_description_prompt)"\s*:\s*"([^"]{2,400})"', unescaped)
        style_tags = " | ".join(dict.fromkeys(t.strip() for t in tags if t.strip()))[:600]
    if not lyrics_text:
        lyrics = re.findall(r'"prompt"\s*:\s*"([^"]{5,3000})"', unescaped)
        lyrics_text = "\n".join(dict.fromkeys(l.strip() for l in lyrics if l.strip()))[:2500]

    title = song_title or f"Suno {song_uid[:8]}"
    dest_path.write_text(json.dumps({
        "suno_temp_meta": True,
        "uuid": song_uid,
        "url": url,
        "title": title,
        "style_tags": style_tags or song_desc or title,
        "description": song_desc or title,
        "lyrics": lyrics_text,
    }, indent=2), encoding="utf-8")
    print(f"[SUNO FETCH] ID={song_uid} | Title='{title}'")
    return {"title": title, "embed_url": embed_url, "suno_url": url, "path": dest_path}


def _save_db_unlocked(d: dict) -> None:
    d["submissions"] = compare_submissions(d.get("submissions", []))
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
    tmp.replace(STORE)


def _load_db_unlocked() -> dict:
    if STORE.exists():
        try:
            d = json.loads(STORE.read_text(encoding="utf-8"))
            if isinstance(d.get("scenario"), str) and "submissions" in d:
                valid = [
                    s for s in d["submissions"]
                    if s.get("status") == "evaluating" or Path(s.get("path", "")).exists()
                ]
                if len(valid) != len(d["submissions"]):
                    d["submissions"] = valid
                    _save_db_unlocked(d)
                return d
        except Exception as e:
            print(f"[DB LOAD WARNING] Could not parse store.json cleanly: {e}")
            try:
                STORE.replace(STORE.with_suffix(f".corrupt.{int(time.time())}.json"))
            except Exception:
                pass
    d = {"scenario": SCENARIOS[0], "submissions": []}
    _save_db_unlocked(d)
    return d


def load_db() -> dict:
    with DB_LOCK:
        return _load_db_unlocked()


def update_db(mutator):
    with DB_LOCK:
        d = _load_db_unlocked()
        out = mutator(d)
        _save_db_unlocked(d)
        return d, out


def _cleanup_stale_evaluating() -> None:
    def _clean(d: dict):
        kept = []
        for s in d.get("submissions", []):
            p = Path(s.get("path", ""))
            if s.get("status") == "evaluating" and (not p.exists() or p.stat().st_size < 20):
                p.unlink(missing_ok=True)
                continue
            if s.get("status") == "evaluating":
                s["status"] = "completed"
            kept.append(s)
        d["submissions"] = kept
    update_db(_clean)


_cleanup_stale_evaluating()


@app.get("/api/health")
def health(live: int = 0):
    db = load_db()
    gem = probe_gemini_health(check_live=bool(live))
    return {"status": "ok" if gem.get("ok") else "degraded", "gemini": gem, "submissions": len(db.get("submissions", []))}


@app.get("/api/state")
def state():
    db = load_db()
    return {
        "scenario": db["scenario"],
        "draw_id": DRAW_STATE["draw_id"],
        "pool": SCENARIOS,
        "leaderboard": compare_submissions(db["submissions"]),
    }


async def _rescore_all(scenario_text: str, draw_id: int):
    try:
        for s in list(load_db().get("submissions", [])):
            if DRAW_STATE["draw_id"] != draw_id:
                return
            sid, spath = s.get("id"), s.get("path", "")
            patch = {"status": "completed"}
            if Path(spath).exists():
                try:
                    patch.update(await asyncio.to_thread(evaluate_track, spath, scenario_text))
                except Exception as e:
                    print(f"[RESCORE ERROR] {s.get('team')}: {e}")
            def _apply(d, _sid=sid, _patch=patch):
                for item in d["submissions"]:
                    if item.get("id") == _sid:
                        item.update(**_patch)
                        break
            update_db(_apply)
    except Exception as e:
        print(f"[RESCORE TASK ERROR] {e}")


@app.post("/api/draw-scenario")
async def draw_scenario():
    def _pick(d):
        d["scenario"] = random.choice([s for s in SCENARIOS if s != d["scenario"]] or SCENARIOS)
        for s in d["submissions"]:
            s["status"] = "evaluating"
        return d["scenario"]

    db, selected = update_db(_pick)
    DRAW_STATE["draw_id"] += 1
    if db.get("submissions"):
        asyncio.create_task(_rescore_all(selected, DRAW_STATE["draw_id"]))
    return {"selected": selected, "pool": SCENARIOS, "draw_id": DRAW_STATE["draw_id"]}


@app.post("/api/upload")
async def upload(team_name: str = Form(...), suno_url: str = Form(...)):
    clean_team, clean_url = team_name.strip(), suno_url.strip()
    if not clean_team:
        raise HTTPException(400, "Please enter a valid team name.")
    if not clean_url:
        raise HTTPException(400, "Please paste a valid Suno song link.")

    fname = f"{int(time.time() * 1000)}.json"
    fpath = UPLOADS / fname
    fpath.write_bytes(b"pending")

    pending_entry = {
        "id": fname,
        "path": str(fpath),
        "team": clean_team,
        "title": "Suno Track",
        "embed_url": "",
        "suno_url": clean_url,
        "time": time.time(),
        "status": "evaluating",
        "category": "Evaluating",
        "specs": "AI Evaluating...",
        "scores": {"scenario": 0, "musicality": 0, "production": 0, "raw_total": 0, "total": 0},
    }

    def _insert(d):
        if any(s.get("team", "").lower() == clean_team.lower() for s in d["submissions"]):
            return False
        d["submissions"].append(pending_entry)
        return True

    db, inserted = update_db(_insert)
    if not inserted:
        fpath.unlink(missing_ok=True)
        raise HTTPException(400, "This team has already submitted. Submissions cannot be modified.")

    try:
        info = await asyncio.to_thread(fetch_suno_track, clean_url, fpath)
        def _attach(d):
            for s in d["submissions"]:
                if s["id"] == fname:
                    s.update(title=info["title"], embed_url=info["embed_url"], suno_url=info["suno_url"])
                    break
        db, _ = update_db(_attach)
        res = await asyncio.to_thread(evaluate_track, str(fpath), db["scenario"])
    except Exception as e:
        def _rollback(d):
            d["submissions"] = [s for s in d["submissions"] if s["id"] != fname]
        update_db(_rollback)
        fpath.unlink(missing_ok=True)
        raise HTTPException(400, str(e))

    def _finalize(d):
        for s in d["submissions"]:
            if s["id"] == fname:
                s.update(status="completed", **res)
                break

    db, _ = update_db(_finalize)
    ranked = db["submissions"]
    rank = next((i + 1 for i, s in enumerate(ranked) if s["id"] == fname), 1)
    return {"rank": rank, "total": len(ranked), "submission": next((s for s in ranked if s["id"] == fname), pending_entry)}


@app.post("/api/clear")
def clear():
    def _wipe(d):
        for s in d.get("submissions", []):
            Path(s.get("path", "")).unlink(missing_ok=True)
        d["submissions"] = []
    update_db(_wipe)
    return {"ok": True}


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.get("/")
def index_page():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/dashboard.html")
def dashboard_page():
    return FileResponse(str(STATIC_DIR / "dashboard.html"))


app.mount("/js", StaticFiles(directory=str(JS_DIR)), name="js")
app.mount("/", StaticFiles(directory=str(STATIC_DIR)), name="static")

if __name__ == "__main__":
    print("Dashboard URL (use localhost for Suno playback): http://localhost:8000/dashboard.html")
    print("Submit URL: http://localhost:8000/")
    uvicorn.run(app, host="0.0.0.0", port=8000)
