import sys, re, json, time, random, asyncio, subprocess
from pathlib import Path
from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

PY_DIR = Path(__file__).resolve().parent
ROOT = PY_DIR.parent
sys.path.insert(0, str(PY_DIR))
from analyzer import SCENARIOS, evaluate_track, compare_submissions  # type: ignore

STATIC_DIR = ROOT / "static"
JS_DIR = ROOT / "js"
UPLOADS = ROOT / "data" / "uploads"
STORE = ROOT / "data" / "store.json"
UPLOADS.mkdir(parents=True, exist_ok=True)

app = FastAPI()
DRAW_STATE = {"draw_id": int(time.time())}

UUID_PATTERN = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
SONG_UUID_RE = re.compile(rf"/(?:song|embed)/({UUID_PATTERN})")
CDN_MEDIA_RE = re.compile(rf"https://cdn[12]\.suno\.ai/({UUID_PATTERN})\.(?:mp3|m4a|mp4)")
RAW_UUID_RE = re.compile(rf"({UUID_PATTERN})")

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"


def fetch_suno_track(suno_url: str, dest_path: Path) -> dict:
    url = suno_url.strip()
    if "/create" in url and not RAW_UUID_RE.search(url):
        raise RuntimeError("You pasted the suno.com/create workspace URL. Click 'Copy Link' on your specific song and paste that link.")

    song_title, song_desc, song_uid = "", "", None
    m_url = SONG_UUID_RE.search(url) or CDN_MEDIA_RE.search(url) or RAW_UUID_RE.search(url)
    if m_url:
        song_uid = m_url.group(1)

    html_body = ""
    try:
        proc = subprocess.run(
            ["curl", "-sL", "-A", UA, "-w", "\nEFFECTIVE_URL:%{url_effective}", url],
            capture_output=True, text=True, timeout=20
        )
        out = proc.stdout or ""
        html_body, _, effective_url = out.rpartition("EFFECTIVE_URL:")

        if not song_uid and effective_url:
            m_eff = SONG_UUID_RE.search(effective_url) or RAW_UUID_RE.search(effective_url)
            if m_eff:
                song_uid = m_eff.group(1)

        if not song_uid and html_body:
            m_html = CDN_MEDIA_RE.search(html_body) or SONG_UUID_RE.search(html_body)
            if m_html:
                song_uid = m_html.group(1)

        og_title = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', html_body, re.I)
        if og_title:
            song_title = og_title.group(1).replace(" | Suno", "").strip()

        og_desc = re.search(r'<meta[^>]+(?:property=["\']og:description["\']|name=["\']description["\'])[^>]+content=["\']([^"\']+)["\']', html_body, re.I)
        if og_desc:
            song_desc = og_desc.group(1).strip()
    except Exception as e:
        print(f"[SUNO RESOLVE WARNING] {e}")

    if not song_uid:
        raise RuntimeError("Could not find a valid Suno song ID in that link. Make sure you copied the song's Share link.")

    title = song_title or f"Suno {song_uid[:8]}"
    embed_url = f"https://suno.com/embed/{song_uid}"

    # Fetch embed page as well and unescape Next.js RSC payload quotes (\" -> ")
    embed_text = ""
    try:
        proc_emb = subprocess.run(["curl", "-sL", "-A", UA, embed_url], capture_output=True, text=True, timeout=15)
        embed_text = proc_emb.stdout or ""
    except Exception:
        pass

    unescaped = (html_body + "\n" + embed_text).replace('\\"', '"').replace("\\/", "/").replace("\\n", "\n")

    # Extract style tags, user prompt, and full lyrics from the unescaped Next.js payload
    tags_list = re.findall(r'"(?:tags|display_tags|gpt_description_prompt)"\s*:\s*"([^"]{2,400})"', unescaped)
    lyrics_list = re.findall(r'"prompt"\s*:\s*"([^"]{5,3000})"', unescaped)
    style_tags = " | ".join(dict.fromkeys(t.strip() for t in tags_list if t.strip()))[:600]
    lyrics_text = "\n".join(dict.fromkeys(l.strip() for l in lyrics_list if l.strip()))[:2500]

    print(f"[SUNO FETCH] UUID={song_uid} | Title='{title}' | Style='{style_tags[:80]}'")

    # 1. Try downloading direct audio/video media stream (CloudFront / Suno CDN)
    candidates = []
    seen_urls = set()

    def add_candidate(u: str) -> None:
        u = u.strip()
        if not u or u in seen_urls or "sil-100.mp3" in u or "/forbidden" in u:
            return
        seen_urls.add(u)
        candidates.append(u)

    for meta_url in re.findall(rf'https://[^\s"\'<>]*{re.escape(song_uid)}[^\s"\'<>]*\.(?:mp3|m4a|mp4|wav|aac|ogg)(?:\?[^\s"\'<>]*)?', unescaped, re.I):
        add_candidate(meta_url)
    for meta_url in re.findall(r'"(?:audio_url|video_url)"\s*:\s*"(https://[^"]+)"', unescaped):
        add_candidate(meta_url)
    for meta_url in re.findall(r'<meta[^>]+property=["\']og:(?:audio|video)["\'][^>]+content=["\']([^"\']+)["\']', unescaped, re.I):
        add_candidate(meta_url)
    for ext in ("m4a", "mp3", "mp4"):
        for host in ("cdn1.suno.ai", "cdn2.suno.ai"):
            add_candidate(f"https://{host}/{song_uid}.{ext}")
    add_candidate(f"https://audiopipe.suno.ai/?item_id={song_uid}")

    for cdn_url in candidates:
        try:
            subprocess.run(
                ["curl", "-sL", "-A", UA, "-H", "Referer: https://suno.com/", "-H", "Origin: https://suno.com", "-o", str(dest_path), cdn_url],
                check=True, timeout=18
            )
            if dest_path.exists() and dest_path.stat().st_size > 25000:
                head = dest_path.read_bytes()[:64].lstrip()
                if not head.startswith((b"<?xml", b"<!DOCTYPE", b"<html", b"<Error", b"{")):
                    ext = Path(cdn_url.split("?")[0]).suffix.lower()
                    if ext not in (".mp3", ".m4a", ".mp4", ".wav", ".aac", ".ogg"):
                        ext = dest_path.suffix
                    final_path = dest_path.with_suffix(ext) if ext != dest_path.suffix else dest_path
                    if final_path != dest_path:
                        dest_path.replace(final_path)
                    print(f"[SUNO FETCH] Downloaded {final_path.stat().st_size} bytes from {cdn_url}")
                    return {"title": title, "embed_url": embed_url, "is_audio": True, "path": final_path}
        except Exception:
            continue

    # 2. Save rich unescaped Suno metadata (Title, Style/Instrumentation Tags, Full Lyrics, Description) for Gemini
    meta_payload = {
        "suno_temp_meta": True,
        "uuid": song_uid,
        "title": title,
        "style_tags": style_tags or song_desc,
        "description": song_desc,
        "lyrics": lyrics_text,
    }
    dest_path.write_text(json.dumps(meta_payload, indent=2), encoding="utf-8")
    print(f"[SUNO METADATA EXTRACTED] Title='{title}' | Tags={len(style_tags)} chars | Lyrics={len(lyrics_text)} chars")
    return {"title": title, "embed_url": embed_url, "is_audio": False, "path": dest_path}


def load_db():
    if STORE.exists():
        try:
            d = json.loads(STORE.read_text())
            if isinstance(d.get("scenario"), str) and "submissions" in d:
                valid = [
                    s for s in d["submissions"]
                    if s.get("status") == "evaluating" or Path(s.get("path", "")).exists()
                ]
                if len(valid) != len(d["submissions"]):
                    d["submissions"] = compare_submissions(valid)
                    STORE.write_text(json.dumps(d, indent=2))
                return d
        except Exception:
            pass
    d = {"scenario": SCENARIOS[0], "submissions": []}
    STORE.write_text(json.dumps(d, indent=2))
    return d


def save_db(d):
    d["submissions"] = compare_submissions(d.get("submissions", []))
    STORE.write_text(json.dumps(d, indent=2))


@app.get("/api/state")
def state():
    db = load_db()
    return {
        "scenario": db["scenario"],
        "draw_id": DRAW_STATE["draw_id"],
        "pool": SCENARIOS,
        "leaderboard": compare_submissions(db["submissions"]),
    }


@app.post("/api/draw-scenario")
async def draw_scenario():
    db = load_db()
    db["scenario"] = random.choice([s for s in SCENARIOS if s != db["scenario"]] or SCENARIOS)
    for s in db["submissions"]:
        s["status"] = "evaluating"
    save_db(db)
    DRAW_STATE["draw_id"] += 1

    updated = []
    for s in db["submissions"]:
        if Path(s.get("path", "")).exists():
            try:
                res = await asyncio.to_thread(evaluate_track, s["path"], db["scenario"])
                updated.append(dict(s, status="completed", **res))
            except Exception as e:
                print(f"[RESCORE ERROR] {s.get('team')}: {e}")
                updated.append(dict(s, status="completed"))
    db["submissions"] = updated
    save_db(db)
    return {"selected": db["scenario"], "pool": SCENARIOS, "draw_id": DRAW_STATE["draw_id"]}


@app.post("/api/upload")
async def upload(team_name: str = Form(...), suno_url: str = Form(...)):
    db = load_db()
    clean_team = team_name.strip()
    clean_url = suno_url.strip()

    if not clean_team:
        raise HTTPException(400, "Please enter a valid team name.")

    if not clean_url:
        raise HTTPException(400, "Please paste a valid Suno song link.")

    if any(s.get("team", "").lower() == clean_team.lower() for s in db["submissions"]):
        raise HTTPException(400, "This team has already submitted. Submissions cannot be modified.")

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
        "time": time.time(),
        "status": "evaluating",
        "category": "Evaluating",
        "specs": "AI Evaluating...",
        "scores": {"scenario": 0, "musicality": 0, "production": 0, "raw_total": 0, "total": 0},
    }
    db["submissions"].append(pending_entry)
    save_db(db)

    actual_path = fpath
    try:
        track_info = await asyncio.to_thread(fetch_suno_track, clean_url, fpath)
        actual_path = track_info.get("path", fpath)
        db = load_db()
        for s in db["submissions"]:
            if s["id"] == fname:
                s.update(
                    path=str(actual_path),
                    title=track_info["title"],
                    url=f"/uploads/{actual_path.name}" if track_info["is_audio"] else "",
                    embed_url=track_info["embed_url"],
                )
                break
        save_db(db)
        res = await asyncio.to_thread(evaluate_track, str(actual_path), db["scenario"])
    except Exception as e:
        db = load_db()
        db["submissions"] = [s for s in db["submissions"] if s["id"] != fname]
        save_db(db)
        fpath.unlink(missing_ok=True)
        actual_path.unlink(missing_ok=True)
        raise HTTPException(400, str(e))

    db = load_db()
    for s in db["submissions"]:
        if s["id"] == fname:
            s.update(
                path=str(actual_path),
                title=track_info["title"],
                url=f"/uploads/{actual_path.name}" if track_info["is_audio"] else "",
                embed_url=track_info["embed_url"],
                status="completed",
                **res,
            )
            break
    save_db(db)

    ranked = db["submissions"]
    rank = next((i + 1 for i, s in enumerate(ranked) if s["id"] == fname), 1)
    return {"rank": rank, "total": len(ranked), "submission": next((s for s in ranked if s["id"] == fname), pending_entry)}


@app.post("/api/clear")
def clear():
    save_db({"scenario": load_db()["scenario"], "submissions": []})
    return {"ok": True}


app.mount("/uploads", StaticFiles(directory=str(UPLOADS)), name="uploads")
app.mount("/js", StaticFiles(directory=str(JS_DIR)), name="js")
app.get("/")(lambda: FileResponse(str(STATIC_DIR / "index.html")))
app.get("/dashboard.html")(lambda: FileResponse(str(STATIC_DIR / "dashboard.html")))
app.mount("/", StaticFiles(directory=str(STATIC_DIR)), name="static")

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)