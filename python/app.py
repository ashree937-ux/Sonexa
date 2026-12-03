import sys, re, hashlib, json, time, random, asyncio, subprocess, threading, urllib.request
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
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
AUDIO_EXTS = {".mp3", ".m4a", ".mp4", ".wav", ".ogg", ".flac", ".aac"}
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"


def _http_get(url: str, timeout: int = 18) -> tuple[bytes, str]:
    """Fetch bytes + final URL cleanly via stdlib urllib (works on any Linux/macOS setup without curl)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://suno.com/"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(), resp.geturl()
    except Exception:
        proc = subprocess.run(
            ["curl", "-sL", "-A", UA, "-H", "Referer: https://suno.com/", "-w", "\nEFFECTIVE_URL:%{url_effective}", url],
            capture_output=True, timeout=timeout,
        )
        raw = proc.stdout or b""
        body, _, eff = raw.rpartition(b"EFFECTIVE_URL:")
        return body, eff.decode("utf-8", errors="ignore").strip() or url


def _is_valid_audio_bytes(data: bytes) -> bool:
    if len(data) < 4096:
        return False
    head = data[:64]
    if head.lstrip().lower().startswith((b"<!doctype", b"<html", b"<?xml", b"<error", b"{", b"[")):
        return False
    return (
        head.startswith((b"ID3", b"OggS", b"fLaC"))
        or (head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
        or (len(head) >= 8 and head[4:8] == b"ftyp")
        or (head[:4] == b"RIFF" and len(head) >= 12 and head[8:12] == b"WAVE")
    )


def _is_valid_image_bytes(data: bytes) -> bool:
    return len(data) > 500 and (
        data.startswith(b"\xff\xd8\xff")
        or data.startswith(b"\x89PNG\r\n\x1a\n")
        or (data.startswith(b"RIFF") and b"WEBP" in data[:16])
    )


def fetch_suno_track(suno_url: str, dest_path: Path) -> dict:
    raw = suno_url.strip()
    url_m = re.search(r"https?://[^\s\"'<>]+", raw)
    url = url_m.group(0) if url_m else raw

    if "/create" in url and not ANY_UUID_RE.search(url):
        raise RuntimeError("You pasted the suno.com/create workspace URL. Click 'Copy Link' on your specific song and paste that link.")

    m_init = SONG_UUID_RE.search(url) or ANY_UUID_RE.search(url)
    song_uid = m_init.group(1) if m_init else None
    song_title, song_desc, image_url, audio_dl_url, unescaped = "", "", "", "", ""

    try:
        raw_bytes, effective_url = _http_get(url, timeout=20)
        unescaped = raw_bytes.decode("utf-8", errors="ignore").replace('\\"', '"').replace("\\/", "/").replace("\\n", "\n")

        if not song_uid:
            for pattern in (SONG_UUID_RE, ANY_UUID_RE):
                m = pattern.search(effective_url) or pattern.search(unescaped)
                if m:
                    song_uid = m.group(1)
                    break

        og_t = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', unescaped, re.I)
        if og_t:
            song_title = og_t.group(1).replace(" | Suno", "").strip()
        og_d = re.search(r'<meta[^>]+(?:property=["\']og:description["\']|name=["\']description["\'])[^>]+content=["\']([^"\']+)["\']', unescaped, re.I)
        if og_d:
            song_desc = og_d.group(1).strip()
        og_i = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', unescaped, re.I)
        if og_i:
            image_url = og_i.group(1).strip()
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
            clip_raw, _ = _http_get(f"https://studio-api.prod.suno.com/api/clip/{song_uid}", timeout=15)
            clip = json.loads(clip_raw.decode("utf-8", errors="ignore") or "{}")
            if isinstance(clip, dict) and clip.get("id"):
                if clip.get("title"):
                    song_title = clip["title"].strip()
                image_url = str(clip.get("image_large_url") or clip.get("image_url") or image_url).strip()
                au = str(clip.get("audio_url") or "").strip()
                if au and "/forbidden" not in au:
                    audio_dl_url = au
                meta = clip.get("metadata") or {}
                style_tags = str(meta.get("tags") or meta.get("gpt_description_prompt") or "").strip()
                lyrics_text = str(meta.get("prompt") or "").strip()
        except Exception:
            pass
        if not image_url:
            image_url = f"https://cdn2.suno.ai/image_{song_uid}.jpeg"

    if not style_tags:
        tags = re.findall(r'"(?:tags|display_tags|gpt_description_prompt)"\s*:\s*"([^"]{2,400})"', unescaped)
        style_tags = " | ".join(dict.fromkeys(t.strip() for t in tags if t.strip()))[:600]
    if not lyrics_text:
        lyrics = re.findall(r'"prompt"\s*:\s*"([^"]{5,3000})"', unescaped)
        lyrics_text = "\n".join(dict.fromkeys(l.strip() for l in lyrics if l.strip()))[:2500]

    # Cache song cover image locally so Linux/LAN browsers never suffer cross-origin image failures
    cover_url = image_url
    if image_url:
        try:
            img_bytes, _ = _http_get(image_url, timeout=12)
            if _is_valid_image_bytes(img_bytes):
                cover_path = dest_path.with_suffix(".jpg")
                cover_path.write_bytes(img_bytes)
                cover_url = f"/uploads/{cover_path.name}"
        except Exception:
            pass

    # If Suno returned a public unencrypted audio URL, download & verify it
    audio_url = ""
    if audio_dl_url:
        try:
            au_bytes, _ = _http_get(audio_dl_url, timeout=20)
            if _is_valid_audio_bytes(au_bytes):
                ext = Path(audio_dl_url.split("?")[0]).suffix.lower()
                if ext not in AUDIO_EXTS:
                    ext = ".mp3"
                audio_path = dest_path.with_suffix(ext)
                audio_path.write_bytes(au_bytes)
                audio_url = f"/uploads/{audio_path.name}"
        except Exception:
            pass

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
    print(f"[SUNO FETCH] ID={song_uid} | Title='{title}' | Cover={bool(cover_url)} | Audio={bool(audio_url)}")
    return {"title": title, "embed_url": embed_url, "suno_url": url, "cover_url": cover_url, "audio_url": audio_url}


def _save_db_unlocked(d: dict) -> None:
    d["submissions"] = compare_submissions(d.get("submissions", []))
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
    tmp.replace(STORE)


def _resolve_upload_path(raw_path: str) -> Path:
    p = Path(raw_path)
    if p.exists():
        return p
    local = UPLOADS / p.name
    return local if local.exists() else p


def _load_db_unlocked() -> dict:
    if STORE.exists():
        try:
            d = json.loads(STORE.read_text(encoding="utf-8"))
            if isinstance(d.get("scenario"), str) and "submissions" in d:
                valid = []
                changed = False
                for s in d["submissions"]:
                    resolved = _resolve_upload_path(s.get("path", ""))
                    if str(resolved) != s.get("path", ""):
                        s["path"] = str(resolved)
                        changed = True
                    if s.get("status") == "evaluating" or resolved.exists():
                        valid.append(s)
                    else:
                        changed = True
                if changed:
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
            p = _resolve_upload_path(s.get("path", ""))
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
async def upload(team_name: str = Form(...), suno_url: str = Form(...), audio_file: Optional[UploadFile] = File(None)):
    clean_team, clean_url = team_name.strip(), suno_url.strip()
    if not clean_team:
        raise HTTPException(400, "Please enter a valid team name.")
    if not clean_url:
        raise HTTPException(400, "Please paste a valid Suno song link.")

    stem = str(int(time.time() * 1000))
    fname = f"{stem}.json"
    fpath = UPLOADS / fname
    fpath.write_bytes(b"pending")

    uploaded_audio_url = ""
    if audio_file and audio_file.filename:
        raw_audio = await audio_file.read()
        if not _is_valid_audio_bytes(raw_audio):
            fpath.unlink(missing_ok=True)
            raise HTTPException(400, "Uploaded audio file is invalid or empty. Upload a valid .mp3, .wav, or .m4a.")
        ext = Path(audio_file.filename).suffix.lower()
        if ext not in AUDIO_EXTS:
            ext = ".mp3"
        (UPLOADS / f"{stem}{ext}").write_bytes(raw_audio)
        uploaded_audio_url = f"/uploads/{stem}{ext}"

    pending_entry = {
        "id": fname,
        "path": str(fpath),
        "team": clean_team,
        "title": "Suno Track",
        "url": uploaded_audio_url,
        "audio_url": uploaded_audio_url,
        "cover_url": "",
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
        for p in UPLOADS.glob(f"{stem}.*"):
            p.unlink(missing_ok=True)
        raise HTTPException(400, "This team has already submitted. Submissions cannot be modified.")

    try:
        info = await asyncio.to_thread(fetch_suno_track, clean_url, fpath)
        play_url = uploaded_audio_url or info["audio_url"]
        def _attach(d):
            for s in d["submissions"]:
                if s["id"] == fname:
                    s.update(
                        title=info["title"],
                        url=play_url,
                        audio_url=play_url,
                        cover_url=info["cover_url"],
                        embed_url=info["embed_url"],
                        suno_url=info["suno_url"],
                    )
                    break
        db, _ = update_db(_attach)
        res = await asyncio.to_thread(evaluate_track, str(fpath), db["scenario"])
    except Exception as e:
        def _rollback(d):
            d["submissions"] = [s for s in d["submissions"] if s["id"] != fname]
        update_db(_rollback)
        for p in UPLOADS.glob(f"{stem}.*"):
            p.unlink(missing_ok=True)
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
        for p in UPLOADS.glob("*"):
            if p.is_file():
                p.unlink(missing_ok=True)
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


app.mount("/uploads", StaticFiles(directory=str(UPLOADS)), name="uploads")
app.mount("/js", StaticFiles(directory=str(JS_DIR)), name="js")
app.mount("/", StaticFiles(directory=str(STATIC_DIR)), name="static")

if __name__ == "__main__":
    print("Dashboard URL (use localhost for Suno embed playback): http://localhost:8000/dashboard.html")
    print("Submit URL: http://localhost:8000/")
    uvicorn.run(app, host="0.0.0.0", port=8000)
