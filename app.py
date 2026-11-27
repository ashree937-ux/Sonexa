import json
import time
import wave
import math
import struct
import socket
import shutil
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

from analyzer import extract_features, score_submission

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
REF_DIR = DATA_DIR / "references"
STORE_PATH = DATA_DIR / "store.json"

for d in (DATA_DIR, UPLOAD_DIR, REF_DIR):
    d.mkdir(parents=True, exist_ok=True)

app = FastAPI()
REF_CACHE = {"path": None, "features": None}


def get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "localhost"


def create_default_wav(target_path: Path):
    if target_path.exists():
        return
    sample_rate = 22050
    duration = 6
    notes = [261.63, 329.63, 392.00, 523.25]

    with wave.open(str(target_path), "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(sample_rate * duration):
            t = i / sample_rate
            freq = notes[int(t * 2) % len(notes)]
            env = math.exp(-3.0 * ((t * 2) % 1.0))
            val = int(20000 * env * math.sin(2 * math.pi * freq * t))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(frames)


def get_latest_reference_file() -> Path:
    """Finds the newest audio file in data/references/ (prefers your custom .mp3/.wav over target.wav)."""
    audio_exts = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}
    files = [f for f in REF_DIR.iterdir() if f.is_file() and f.suffix.lower() in audio_exts]
    custom_files = [f for f in files if f.name != "target.wav"]
    if custom_files:
        return max(custom_files, key=lambda f: f.stat().st_mtime)
    default_ref = REF_DIR / "target.wav"
    create_default_wav(default_ref)
    return default_ref


def get_ref_features(ref_path: str) -> dict:
    if REF_CACHE["path"] != ref_path or REF_CACHE["features"] is None:
        REF_CACHE["features"] = extract_features(ref_path)
        REF_CACHE["path"] = ref_path
    return REF_CACHE["features"]


def read_store() -> dict:
    latest_ref = get_latest_reference_file()

    if not STORE_PATH.exists():
        feats = get_ref_features(str(latest_ref))
        initial = {
            "reference": {
                "title": latest_ref.name,
                "path": str(latest_ref),
                "url": f"/references/{latest_ref.name}",
                "key": feats["key"],
                "bpm": feats["bpm"],
            },
            "submissions": [],
        }
        write_store(initial)
        return initial

    try:
        data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
        ref = data.get("reference")
        if not ref or not Path(ref.get("path", "")).exists() or Path(ref["path"]) != latest_ref:
            feats = get_ref_features(str(latest_ref))
            data["reference"] = {
                "title": latest_ref.name,
                "path": str(latest_ref),
                "url": f"/references/{latest_ref.name}",
                "key": feats["key"],
                "bpm": feats["bpm"],
            }
            write_store(data)
        return data
    except Exception:
        return {"reference": None, "submissions": []}


def write_store(data: dict):
    STORE_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


@app.get("/api/state")
def get_state():
    store = read_store()
    ref = store.get("reference")
    subs = store.get("submissions", [])
    subs.sort(key=lambda x: (-x["scores"]["total_raw"], -x["scores"]["pitch"], x["timestamp"]))

    return {
        "host_url": f"http://{get_local_ip()}:8000",
        "reference": ref,
        # Also include "round" key so older cached HTML pages still work seamlessly
        "round": {
            "id": "round_1",
            "title": ref["title"] if ref else "Reference Track",
            "reference_url": ref["url"] if ref else "/references/target.wav",
        },
        "leaderboard": subs,
    }


@app.post("/api/upload")
def upload_song(
    team_name: str = Form(...),
    song_title: str = Form(...),
    audio_file: UploadFile = File(...),
):
    store = read_store()
    ref_info = store.get("reference")
    if not ref_info:
        raise HTTPException(status_code=400, detail="Reference track not configured.")

    ext = Path(audio_file.filename).suffix or ".mp3"
    safe_team = team_name.strip().replace(" ", "_")
    filename = f"{int(time.time() * 1000)}_{safe_team}{ext}"
    save_path = UPLOAD_DIR / filename

    with save_path.open("wb") as buffer:
        shutil.copyfileobj(audio_file.file, buffer)

    try:
        ref_features = get_ref_features(ref_info["path"])
        up_features = extract_features(str(save_path))
        result = score_submission(ref_features, up_features)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Audio analysis error: {str(e)}")

    entry = {
        "id": f"sub_{int(time.time() * 1000)}",
        "round_id": "round_1",
        "team_name": team_name.strip(),
        "song_title": song_title.strip(),
        "file_url": f"/uploads/{filename}",
        "category": result["category"],
        "measured": result.get("measured", {"key": "-", "bpm": "-"}),
        "scores": result["scores"],
        "timestamp": time.time(),
    }

    store["submissions"] = [s for s in store.get("submissions", []) if s["team_name"] != entry["team_name"]]
    store["submissions"].append(entry)
    write_store(store)

    state = get_state()
    rank = next((i + 1 for i, s in enumerate(state["leaderboard"]) if s["id"] == entry["id"]), 1)

    return {
        "success": True,
        "rank": rank,
        "total_submissions": len(state["leaderboard"]),
        "submission": entry,
    }


def _handle_reference_upload(reference_file: UploadFile):
    ext = Path(reference_file.filename).suffix or ".mp3"
    filename = f"ref_{int(time.time())}{ext}"
    save_path = REF_DIR / filename

    with save_path.open("wb") as buffer:
        shutil.copyfileobj(reference_file.file, buffer)

    try:
        feats = get_ref_features(str(save_path))
    except Exception as e:
        save_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Invalid audio file: {str(e)}")

    store = read_store()
    store["reference"] = {
        "title": reference_file.filename,
        "path": str(save_path),
        "url": f"/references/{filename}",
        "key": feats.get("key", "-"),
        "bpm": feats.get("bpm", "-"),
    }
    store["submissions"] = []
    write_store(store)
    return {"success": True, "reference": store["reference"]}


@app.post("/api/set-reference")
def set_reference(reference_file: UploadFile = File(...)):
    return _handle_reference_upload(reference_file)


@app.post("/api/new-round")
def new_round(reference_file: UploadFile = File(...), round_title: Optional[str] = Form(None)):
    return _handle_reference_upload(reference_file)


@app.post("/api/clear")
def clear_submissions():
    store = read_store()
    store["submissions"] = []
    write_store(store)
    return {"success": True}


app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")
app.mount("/references", StaticFiles(directory=str(REF_DIR)), name="references")


@app.get("/")
def serve_index():
    return FileResponse(str(BASE_DIR / "static" / "index.html"))


@app.get("/dashboard.html")
def serve_dashboard():
    return FileResponse(str(BASE_DIR / "static" / "dashboard.html"))


app.mount("/", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

if __name__ == "__main__":
    read_store()
    ip = get_local_ip()
    print("\n------------------------------------------------------")
    print(f"Team Upload Page:      http://localhost:8000")
    print(f"Projector Dashboard:   http://localhost:8000/dashboard.html")
    print(f"Lab Network URL:       http://{ip}:8000")
    print(f"JSON Data File:        {STORE_PATH}")
    print("------------------------------------------------------\n")
    uvicorn.run(app, host="0.0.0.0", port=8000)