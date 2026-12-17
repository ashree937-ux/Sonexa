import asyncio
import os
import sys
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

PY_DIR = Path(__file__).resolve().parent
ROOT = PY_DIR.parent
sys.path.insert(0, str(PY_DIR))
from analyzer import AUDIO_MIME_TYPES, evaluate_audio, probe_gemini_health  # type: ignore

STATIC_DIR = ROOT / "static"
JS_DIR = ROOT / "js"

MAX_SCENARIO_CHARS = 1000
MAX_AUDIO_BYTES = 14 * 1024 * 1024  # Keeps base64 JSON payload safely under Gemini's 20 MB limit
RATE_LIMIT_PER_MIN = int(os.environ.get("RATE_LIMIT_PER_MIN") or 6)
RATE_LIMIT_PER_DAY = int(os.environ.get("RATE_LIMIT_PER_DAY") or 40)

RATE_LOCK = threading.Lock()
_IP_HITS: dict[str, deque[float]] = defaultdict(deque)

app = FastAPI(title="Sonexa")


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "").strip()
    if fwd:
        return fwd.split(",")[0].strip()
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip
    return request.client.host if request.client else "unknown"


def _check_rate_limit(ip: str) -> None:
    """Enforce sliding-window per-minute and per-day evaluation limits per client IP."""
    now = time.monotonic()
    day_cutoff = now - 86400.0
    min_cutoff = now - 60.0

    with RATE_LOCK:
        if len(_IP_HITS) > 1024:
            stale = [k for k, dq in _IP_HITS.items() if not dq or dq[-1] < day_cutoff]
            for k in stale:
                del _IP_HITS[k]

        hits = _IP_HITS[ip]
        while hits and hits[0] < day_cutoff:
            hits.popleft()

        if len(hits) >= RATE_LIMIT_PER_DAY:
            retry_after = max(60, int(86400.0 - (now - hits[0])))
            raise HTTPException(
                429,
                "Daily evaluation limit reached for this network. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

        min_hits = [t for t in hits if t >= min_cutoff]
        if len(min_hits) >= RATE_LIMIT_PER_MIN:
            retry_after = max(1, int(60.0 - (now - min_hits[0])))
            raise HTTPException(
                429,
                f"Too many requests. Please wait {retry_after}s before judging another track.",
                headers={"Retry-After": str(retry_after)},
            )

        hits.append(now)


def _is_valid_audio_bytes(data: bytes) -> bool:
    if len(data) < 512:
        return False
    head = data[:64]
    if head.lstrip().lower().startswith((b"<!doctype", b"<html", b"<?xml", b"<error", b"{", b"[")):
        return False
    return (
        head.startswith((b"ID3", b"OggS", b"fLaC", b"\x1a\x45\xdf\xa3"))
        or (head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
        or (len(head) >= 8 and head[4:8] == b"ftyp")
        or (head[:4] == b"RIFF" and len(head) >= 12 and head[8:12] == b"WAVE")
    )


@app.get("/api/health")
def health(live: int = 0):
    gem = probe_gemini_health(check_live=bool(live))
    return {"status": "ok" if gem.get("ok") else "degraded", "gemini": gem}


@app.post("/api/evaluate")
async def evaluate(
    request: Request,
    scenario: str = Form(...),
    audio_file: UploadFile = File(...),
):
    clean_scenario = scenario.strip()
    if len(clean_scenario) < 3:
        raise HTTPException(400, "Please describe a scenario (at least 3 characters).")
    if len(clean_scenario) > MAX_SCENARIO_CHARS:
        raise HTTPException(400, f"Scenario is too long (max {MAX_SCENARIO_CHARS} characters).")

    filename = Path(audio_file.filename or "track.mp3").name
    ext = Path(filename).suffix.lower()
    if ext not in AUDIO_MIME_TYPES:
        supported = ", ".join(sorted(AUDIO_MIME_TYPES))
        raise HTTPException(400, f"Unsupported audio format. Upload one of: {supported}")

    raw_audio = await audio_file.read(MAX_AUDIO_BYTES + 1)
    if len(raw_audio) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "Audio file is too large. Please upload a track under 14 MB.")
    if not _is_valid_audio_bytes(raw_audio):
        raise HTTPException(400, "Uploaded file is empty or not a valid audio file.")

    _check_rate_limit(_client_ip(request))

    try:
        result = await asyncio.to_thread(evaluate_audio, raw_audio, ext, clean_scenario, filename)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e))

    return {
        "filename": filename,
        "scenario": clean_scenario,
        **result,
    }


@app.get("/favicon.ico")
def favicon():
    return FileResponse(str(STATIC_DIR / "favicon.svg"), media_type="image/svg+xml")


@app.get("/")
def index_page():
    return FileResponse(str(STATIC_DIR / "index.html"))


app.mount("/js", StaticFiles(directory=str(JS_DIR)), name="js")
app.mount("/", StaticFiles(directory=str(STATIC_DIR)), name="static")

if __name__ == "__main__":
    port = int(os.environ.get("PORT") or 8000)
    print(f"Sonexa running at http://localhost:{port}/")
    uvicorn.run(app, host="0.0.0.0", port=port)