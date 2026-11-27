import sys, json, time, random, socket, shutil
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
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


def get_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "localhost"


def load_db():
    if STORE.exists():
        try:
            d = json.loads(STORE.read_text())
            if isinstance(d.get("scenario"), str) and "submissions" in d:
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
    return {"host": f"http://{get_ip()}:8000", "scenario": db["scenario"], "leaderboard": compare_submissions(db["submissions"])}


@app.post("/api/draw-scenario")
def draw_scenario():
    db = load_db()
    db["scenario"] = random.choice([s for s in SCENARIOS if s != db["scenario"]] or SCENARIOS)
    db["submissions"] = [dict(s, **evaluate_track(s["path"], db["scenario"])) for s in db["submissions"] if Path(s.get("path", "")).exists()]
    save_db(db)
    return {"selected": db["scenario"], "pool": SCENARIOS}


@app.post("/api/upload")
def upload(team_name: str = Form(...), song_title: str = Form(""), audio_file: UploadFile = File(...)):
    db = load_db()
    clean_team = team_name.strip()

    if any(s.get("team", "").lower() == clean_team.lower() for s in db["submissions"]):
        raise HTTPException(400, "This team has already submitted. Submissions cannot be modified.")

    orig = Path(audio_file.filename or "track.mp3")
    fname = f"{int(time.time()*1000)}{orig.suffix or '.mp3'}"
    fpath = UPLOADS / fname
    with fpath.open("wb") as f:
        shutil.copyfileobj(audio_file.file, f)

    try:
        res = evaluate_track(str(fpath), db["scenario"])
    except Exception as e:
        fpath.unlink(missing_ok=True)
        raise HTTPException(400, str(e))

    entry = {"id": fname, "path": str(fpath), "team": clean_team, "title": song_title.strip() or orig.stem, "url": f"/uploads/{fname}", "time": time.time(), **res}
    db["submissions"].append(entry)
    save_db(db)

    ranked = db["submissions"]
    rank = next((i + 1 for i, s in enumerate(ranked) if s["id"] == fname), 1)
    return {"rank": rank, "total": len(ranked), "submission": next((s for s in ranked if s["id"] == fname), entry)}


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