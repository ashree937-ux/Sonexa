import sys, re, hashlib, json, time, random, asyncio, subprocess, threading, shutil
from pathlib import Path
from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import FileResponse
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

UUID_PATTERN = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
SONG_UUID_RE = re.compile(rf"/(?:song|embed)/({UUID_PATTERN})")
CDN_ANY_UUID_RE = re.compile(rf"cdn[12]\.suno\.ai/(?:image_(?:large_)?)?({UUID_PATTERN})")
JSON_ID_UUID_RE = re.compile(rf'"(?:id|clip_id|song_id)"\s*:\s*"({UUID_PATTERN})"')
RAW_UUID_RE = re.compile(rf"({UUID_PATTERN})")
SHORT_CODE_RE = re.compile(r"suno\.com/s/([A-Za-z0-9_-]+)")

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"


def _is_valid_media_bytes(path: Path) -> tuple[bool, str]:
    """Strictly verifies real audio container magic bytes so HTML/encrypted bytes are never treated as audio."""
    if not path.exists() or path.stat().st_size < 25000:
        return False, ""
    head = path.read_bytes()[:64]
    low = head.lstrip().lower()
    if low.startswith((b"<!doctype", b"<html", b"<?xml", b"<error", b"{", b"[", b"<script", b"<!--")):
        return False, ""

    ext = ""
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        ext = ".mp3"
    elif len(head) >= 8 and head[4:8] == b"ftyp":
        ext = ".m4a"
    elif head.startswith(b"OggS"):
        ext = ".ogg"
    elif head.startswith(b"RIFF") and len(head) >= 12 and head[8:12] == b"WAVE":
        ext = ".wav"
    elif head.startswith(b"fLaC"):
        ext = ".flac"
    else:
        return False, ""

    if shutil.which("afinfo"):
        chk = subprocess.run(["afinfo", str(path)], capture_output=True)
        if chk.returncode != 0:
            return False, ""
    elif shutil.which("ffprobe"):
        chk = subprocess.run(["ffprobe", "-v", "error", str(path)], capture_output=True)
        if chk.returncode != 0:
            return False, ""

    return True, ext


def fetch_suno_track(suno_url: str, dest_path: Path) -> dict:
    raw_input = suno_url.strip()
    url_m = re.search(r"https?://[^\s\"'<>]+", raw_input)
    url = url_m.group(0) if url_m else raw_input

    if "/create" in url and not RAW_UUID_RE.search(url):
        raise RuntimeError("You pasted the suno.com/create workspace URL. Click 'Copy Link' on your specific song and paste that link.")

    song_title, song_desc, song_uid = "", "", None
    m_url = SONG_UUID_RE.search(url) or CDN_ANY_UUID_RE.search(url) or RAW_UUID_RE.search(url)
    if m_url:
        song_uid = m_url.group(1)

    # 1. Resolve shortlinks & scrape page cleanly (no --compressed/-D flags)
    unescaped = ""
    try:
        proc = subprocess.run(
            ["curl", "-sL", "-A", UA, "-w", "\nEFFECTIVE_URL:%{url_effective}", url],
            capture_output=True, text=True, timeout=20
        )
        out = proc.stdout or ""
        unescaped = out.replace('\\"', '"').replace("\\/", "/").replace("\\n", "\n")
        body_part, _, effective_url = unescaped.rpartition("EFFECTIVE_URL:")

        if not song_uid:
            for pattern in (SONG_UUID_RE, CDN_ANY_UUID_RE, JSON_ID_UUID_RE, RAW_UUID_RE):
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

    short_m = SHORT_CODE_RE.search(url)
    if not song_uid and short_m:
        song_uid = short_m.group(1)
    elif not song_uid:
        song_uid = hashlib.sha256(url.encode()).hexdigest()[:12]

    is_uuid = bool(RAW_UUID_RE.fullmatch(song_uid))
    embed_url = f"https://suno.com/embed/{song_uid}" if is_uuid else url
    clip_api_audio_urls = []
    style_tags, lyrics_text = "", ""

    # 2. Query Suno's clip API for exact title, style tags, full lyrics, and audio_url
    if is_uuid:
        try:
            proc_api = subprocess.run(
                ["curl", "-sL", "-A", UA, f"https://studio-api.prod.suno.com/api/clip/{song_uid}"],
                capture_output=True, text=True, timeout=15
            )
            clip_json = json.loads(proc_api.stdout or "{}")
            if isinstance(clip_json, dict) and clip_json.get("id"):
                if clip_json.get("title"):
                    song_title = clip_json["title"].strip()
                meta = clip_json.get("metadata") or {}
                style_tags = str(meta.get("tags") or meta.get("gpt_description_prompt") or "").strip()
                lyrics_text = str(meta.get("prompt") or "").strip()
                if clip_json.get("audio_url"):
                    clip_api_audio_urls.append(clip_json["audio_url"])
        except Exception:
            pass

        try:
            proc_emb = subprocess.run(["curl", "-sL", "-A", UA, embed_url], capture_output=True, text=True, timeout=15)
            emb_out = proc_emb.stdout or ""
            unescaped += "\n" + emb_out.replace('\\"', '"').replace("\\/", "/").replace("\\n", "\n")
        except Exception:
            pass

    if not song_title:
        t_m = re.search(r'"title"\s*:\s*"([^"]{2,120})"', unescaped)
        if t_m:
            song_title = t_m.group(1).strip()

    if not style_tags:
        tags_list = re.findall(r'"(?:tags|display_tags|gpt_description_prompt)"\s*:\s*"([^"]{2,400})"', unescaped)
        style_tags = " | ".join(dict.fromkeys(t.strip() for t in tags_list if t.strip()))[:600]
    if not lyrics_text:
        lyrics_list = re.findall(r'"prompt"\s*:\s*"([^"]{5,3000})"', unescaped)
        lyrics_text = "\n".join(dict.fromkeys(l.strip() for l in lyrics_list if l.strip()))[:2500]

    title = song_title or f"Suno {song_uid[:8]}"
    print(f"[SUNO FETCH] ID={song_uid} | Title='{title}' | Style='{style_tags[:70]}' | Lyrics={len(lyrics_text)} chars")

    # Save sidecar metadata so analyzer can always fall back cleanly if audio fails
    meta_payload = {
        "suno_temp_meta": True,
        "uuid": song_uid,
        "url": url,
        "title": title,
        "style_tags": style_tags or song_desc or title,
        "description": song_desc or title,
        "lyrics": lyrics_text,
    }
    meta_sidecar = dest_path.with_suffix(".meta.json")
    meta_sidecar.write_text(json.dumps(meta_payload, indent=2), encoding="utf-8")

    # 3. Try downloading direct playable audio stream & validate real audio headers
    candidates = []
    seen_urls = set()

    def add_candidate(u: str) -> None:
        u = u.strip()
        if not u or u in seen_urls or "sil-100.mp3" in u or "/forbidden" in u or "m4a-opus" in u:
            return
        seen_urls.add(u)
        candidates.append(u)

    for u in clip_api_audio_urls:
        add_candidate(u)
    if is_uuid:
        for meta_url in re.findall(rf'https://[^\s"\'<>]*{re.escape(song_uid)}[^\s"\'<>]*\.(?:mp3|m4a|wav|aac|ogg)(?:\?[^\s"\'<>]*)?', unescaped, re.I):
            add_candidate(meta_url)
    for meta_url in re.findall(r'"audio_url"\s*:\s*"(https://[^"]+)"', unescaped):
        add_candidate(meta_url)
    for meta_url in re.findall(r'<meta[^>]+property=["\']og:audio["\'][^>]+content=["\']([^"\']+)["\']', unescaped, re.I):
        add_candidate(meta_url)
    if is_uuid:
        for ext in ("mp3", "m4a"):
            for host in ("cdn1.suno.ai", "cdn2.suno.ai"):
                add_candidate(f"https://{host}/{song_uid}.{ext}")

    for cdn_url in candidates:
        try:
            subprocess.run(
                ["curl", "-sLf", "-A", UA, "-H", "Referer: https://suno.com/", "-o", str(dest_path), cdn_url],
                check=True, timeout=18
            )
            valid, real_ext = _is_valid_media_bytes(dest_path)
            if valid:
                final_path = dest_path.with_suffix(real_ext) if real_ext != dest_path.suffix else dest_path
                if final_path != dest_path:
                    dest_path.replace(final_path)
                    meta_sidecar.replace(final_path.with_suffix(".meta.json"))
                print(f"[SUNO AUDIO OK] {final_path.stat().st_size} bytes ({real_ext}) from {cdn_url}")
                return {"title": title, "embed_url": embed_url, "suno_url": url, "is_audio": True, "path": final_path}
        except Exception:
            continue

    # 4. Fallback to Suno Embed Player + Metadata evaluation when CDN refuses unencrypted audio
    dest_path.write_text(json.dumps(meta_payload, indent=2), encoding="utf-8")
    print(f"[SUNO EMBED MODE] Using Suno Embed Player & metadata evaluation for '{title}'")
    return {"title": title, "embed_url": embed_url, "suno_url": url, "is_audio": False, "path": dest_path}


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
            backup = STORE.with_suffix(f".corrupt.{int(time.time())}.json")
            try:
                STORE.replace(backup)
            except Exception:
                pass
    d = {"scenario": SCENARIOS[0], "submissions": []}
    _save_db_unlocked(d)
    return d


def load_db() -> dict:
    with DB_LOCK:
        return _load_db_unlocked()


def save_db(d: dict) -> None:
    with DB_LOCK:
        _save_db_unlocked(d)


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
            if s.get("status") == "evaluating" and (not p.exists() or p.stat().st_size < 200):
                p.unlink(missing_ok=True)
                p.with_suffix(".meta.json").unlink(missing_ok=True)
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
    status = "ok" if gem.get("ok") else "degraded"
    return {"status": status, "gemini": gem, "submissions": len(db.get("submissions", []))}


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
    db = load_db()
    for s in list(db.get("submissions", [])):
        if DRAW_STATE["draw_id"] != draw_id:
            return
        sid = s.get("id")
        spath = s.get("path", "")
        if Path(spath).exists():
            try:
                res = await asyncio.to_thread(evaluate_track, spath, scenario_text)
                def _apply(d):
                    for item in d["submissions"]:
                        if item.get("id") == sid:
                            item.update(status="completed", **res)
                            break
                update_db(_apply)
                continue
            except Exception as e:
                print(f"[RESCORE ERROR] {s.get('team')}: {e}")
        def _restore(d):
            for item in d["submissions"]:
                if item.get("id") == sid:
                    item["status"] = "completed"
                    break
        update_db(_restore)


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
    clean_team = team_name.strip()
    clean_url = suno_url.strip()

    if not clean_team:
        raise HTTPException(400, "Please enter a valid team name.")

    if not clean_url:
        raise HTTPException(400, "Please paste a valid Suno song link.")

    fname = f"{int(time.time()*1000)}.mp3"
    fpath = UPLOADS / fname
    fpath.write_bytes(b"pending")

    pending_entry = {
        "id": fname,
        "path": str(fpath),
        "team": clean_team,
        "title": "Suno Track",
        "url": "",
        "embed_url": "",
        "suno_url": clean_url,
        "time": time.time(),
        "status": "evaluating",
        "category": "Evaluating",
        "specs": "AI Evaluating...",
        "scores": {"scenario": 0, "musicality": 0, "production": 0, "raw_total": 0, "total": 0},
    }

    def _insert_pending(d):
        if any(s.get("team", "").lower() == clean_team.lower() for s in d["submissions"]):
            return False
        d["submissions"].append(pending_entry)
        return True

    db, inserted = update_db(_insert_pending)
    if not inserted:
        fpath.unlink(missing_ok=True)
        raise HTTPException(400, "This team has already submitted. Submissions cannot be modified.")

    actual_path = fpath
    try:
        track_info = await asyncio.to_thread(fetch_suno_track, clean_url, fpath)
        actual_path = track_info.get("path", fpath)

        def _attach_track(d):
            for s in d["submissions"]:
                if s["id"] == fname:
                    s.update(
                        path=str(actual_path),
                        title=track_info["title"],
                        url=f"/uploads/{actual_path.name}" if track_info["is_audio"] else "",
                        embed_url=track_info["embed_url"],
                        suno_url=track_info["suno_url"],
                    )
                    break

        db, _ = update_db(_attach_track)
        res = await asyncio.to_thread(evaluate_track, str(actual_path), db["scenario"])
    except Exception as e:
        def _rollback(d):
            d["submissions"] = [s for s in d["submissions"] if s["id"] != fname]
        update_db(_rollback)
        fpath.unlink(missing_ok=True)
        actual_path.unlink(missing_ok=True)
        actual_path.with_suffix(".meta.json").unlink(missing_ok=True)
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
            p = Path(s.get("path", ""))
            p.unlink(missing_ok=True)
            p.with_suffix(".meta.json").unlink(missing_ok=True)
        d["submissions"] = []
    update_db(_wipe)
    return {"ok": True}


app.mount("/uploads", StaticFiles(directory=str(UPLOADS)), name="uploads")
app.mount("/js", StaticFiles(directory=str(JS_DIR)), name="js")
app.get("/")(lambda: FileResponse(str(STATIC_DIR / "index.html")))
app.get("/dashboard.html")(lambda: FileResponse(str(STATIC_DIR / "dashboard.html")))
app.mount("/", StaticFiles(directory=str(STATIC_DIR)), name="static")

if __name__ == "__main__":
    print("Dashboard URL (use localhost for Suno playback): http://localhost:8000/dashboard.html")
    print("Submit URL: http://localhost:8000/")
    uvicorn.run(app, host="0.0.0.0", port=8000)