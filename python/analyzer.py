import base64
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from pathlib import Path

PY_DIR = Path(__file__).resolve().parent
ROOT = PY_DIR.parent

CURATED_FLASH_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite",
    "gemini-3.1-flash-lite-preview",
    "gemini-3-flash-preview",
    "gemini-3.8-flash",
)

AUDIO_MIME_TYPES = {
    ".mp3": "audio/mp3",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
    ".webm": "audio/webm",
}

CACHE_LOCK = threading.Lock()
_EVAL_CACHE: OrderedDict[str, dict] = OrderedDict()
MAX_CACHE_ENTRIES = 128


def _get_api_keys() -> list[str]:
    """Load Gemini API keys from .env files or process environment."""
    env_vals: dict[str, str] = {}
    for env_path in (PY_DIR / ".env", ROOT / ".env"):
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, v = line.split("=", 1)
                    env_vals[k.strip()] = v.strip().strip('"').strip("'")
                elif line.startswith(("AIza", "AQ.")):
                    env_vals["GEMINI_API_KEY"] = line.strip('"').strip("'")

    raw = (
        env_vals.get("GEMINI_API_KEY")
        or env_vals.get("GEMINI_API_KEYS")
        or env_vals.get("GOOGLE_API_KEY")
        or env_vals.get("API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GEMINI_API_KEYS")
        or os.environ.get("GOOGLE_API_KEY")
        or os.environ.get("API_KEY")
        or ""
    )
    return [k.strip() for k in raw.split(",") if k.strip() and "your_actual" not in k and "PASTE_" not in k]


def _clamp(val, lo: float, hi: float) -> float:
    try:
        return max(lo, min(hi, float(val)))
    except Exception:
        return float(lo)


def _extract_scores_json(body: dict) -> dict:
    candidates = body.get("candidates") or []
    if not candidates:
        raise ValueError("Gemini returned empty candidates")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    raw_text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()
    cleaned = re.sub(r"^```(?:json)?|```$", "", raw_text, flags=re.MULTILINE).strip()
    data = json.loads(cleaned)
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data.get("scores"), dict):
        data = {**data, **data["scores"]}
    return data


def _gemini_post(model_name: str, api_key: str, parts: list[dict], timeout: int = 60) -> dict:
    payload = json.dumps({
        "contents": [{"parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.15},
    }).encode("utf-8")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return _extract_scores_json(json.loads(resp.read().decode("utf-8")))


def probe_gemini_health(check_live: bool = False) -> dict:
    """Report whether Gemini API keys are configured and optionally test a live request."""
    keys = _get_api_keys()
    info: dict = {"keys_configured": len(keys), "ok": len(keys) > 0}
    if not keys or not check_live:
        if not keys:
            info["error"] = "No GEMINI_API_KEY configured."
        return info

    for key_idx, api_key in enumerate(keys, 1):
        for model_name in CURATED_FLASH_MODELS[:4]:
            try:
                _gemini_post(model_name, api_key, [{"text": 'Return JSON: {"ok": true}'}], timeout=10)
                info.update({"ok": True, "working_model": model_name, "working_key_index": key_idx})
                return info
            except Exception as e:
                info["last_error"] = f"{model_name}: {e}"
    info["ok"] = False
    return info


def _build_eval_prompt(scenario_text: str, filename: str) -> str:
    return (
        "You are a strict, expert music judge evaluating an uploaded audio track against a user-defined scenario.\n"
        f'USER SCENARIO / BRIEF:\n"{scenario_text}"\n\n'
        f'Uploaded Filename (for reference only, judge the actual audio): "{filename}"\n\n'
        "INSTRUCTIONS:\n"
        "Listen carefully to the uploaded audio: its tempo, rhythm, energy, instrumentation, chord progression, "
        "mood, production polish, vocal delivery, and lyrics (if present; if instrumental, judge thematic storytelling "
        "and atmosphere).\n"
        "Evaluate strictly how well the music matches the USER SCENARIO above. If the genre, tempo, mood, or theme "
        "clashes with the scenario, penalize scenario_relevance heavily (between 1.0 and 10.0 out of 30.0).\n\n"
        "SCORING CALIBRATION ANCHORS (total out of 100):\n"
        "- 82 to 96: Exceptional match — nails the scenario mood, pacing, instrumentation, and theme.\n"
        "- 64 to 81: Strong match — fits the scenario well, with minor generic or uneven elements.\n"
        "- 45 to 63: Moderate/Partial fit — loosely aligned or mixed mood/tempo match.\n"
        "- 15 to 44: Weak/Mismatched — wrong energy, mood, genre, or theme for the requested scenario.\n\n"
        'Write a concise, specific 1-2 sentence "critique" citing concrete musical/lyrical details from the audio '
        "and explaining how well it fits the scenario. Also provide 2 short actionable improvement tips in \"tips\" "
        "(concrete tweaks to instrumentation, tempo, mix, or lyrics that would raise its match to this scenario). "
        "Then assign decimal scores:\n"
        "1. scenario_relevance (1.0 to 30.0): Direct fit to the user scenario's mood, energy, setting, and theme.\n"
        "2. creativity (2.0 to 25.0): Distinctiveness, hook memorability, and musical originality.\n"
        "3. lyrics_storytelling (2.0 to 20.0): Lyrical relevance/imagery or instrumental emotional narrative.\n"
        "4. composition (2.0 to 15.0): Cohesion of melody, harmony, rhythm, and arrangement.\n"
        "5. impact (1.0 to 10.0): Emotional resonance and production punch.\n\n"
        "Return ONLY valid JSON:\n"
        '{"critique": "...", "tips": ["...", "..."], "specs": "Detected Genre/Mood | ~BPM", '
        '"scenario_relevance": 22.5, "creativity": 19.0, "lyrics_storytelling": 15.5, "composition": 12.0, "impact": 7.5}'
    )


def _metric(score: float, max_val: float) -> dict:
    s = round(score, 1)
    return {"score": s, "max": max_val, "pct": round((score / max_val) * 100.0, 1)}


def _normalize_tips(raw_tips) -> list[str]:
    if isinstance(raw_tips, str):
        raw_tips = [raw_tips]
    if not isinstance(raw_tips, list):
        return []
    return [str(t).strip() for t in raw_tips if str(t).strip()][:3]


def evaluate_audio(audio_bytes: bytes, ext: str, scenario_text: str, filename: str = "track.mp3") -> dict:
    """Evaluate uploaded audio bytes against a custom scenario using Gemini."""
    keys = _get_api_keys()
    if not keys:
        raise RuntimeError("No GEMINI_API_KEY configured on the server.")

    clean_scenario = re.sub(r"\s+", " ", scenario_text.strip())
    if not clean_scenario:
        raise ValueError("Please enter a scenario for the AI judge.")

    mime_type = AUDIO_MIME_TYPES.get(ext.lower(), "audio/mp3")
    audio_hash = hashlib.sha256(audio_bytes).hexdigest()[:16]
    scenario_hash = hashlib.sha256(clean_scenario.lower().encode("utf-8")).hexdigest()[:16]
    cache_key = f"v6_{audio_hash}_{scenario_hash}"

    with CACHE_LOCK:
        cached = _EVAL_CACHE.get(cache_key)
        if cached is not None:
            _EVAL_CACHE.move_to_end(cache_key)
            return cached

    parts = [
        {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(audio_bytes).decode("ascii")}},
        {"text": _build_eval_prompt(clean_scenario, filename)},
    ]

    last_err = "Unknown Gemini API error"
    bad_keys: set[str] = set()
    for model_name in CURATED_FLASH_MODELS:
        for api_key in keys:
            if api_key in bad_keys:
                continue
            try:
                data = _gemini_post(model_name, api_key, parts, timeout=60)
                s_rel = _clamp(data.get("scenario_relevance") or data.get("scenario") or 15.0, 1.0, 30.0)
                s_cre = _clamp(data.get("creativity") or data.get("originality") or 13.0, 2.0, 25.0)
                s_lyr = _clamp(data.get("lyrics_storytelling") or data.get("lyrics") or 10.0, 2.0, 20.0)
                s_com = _clamp(data.get("composition") or data.get("musicality") or 8.0, 2.0, 15.0)
                s_imp = _clamp(data.get("impact") or data.get("overall_impact") or 5.0, 1.0, 10.0)

                total = round(s_rel + s_cre + s_lyr + s_com + s_imp, 1)
                cat = (
                    "Top Contender" if total >= 78
                    else "Strong Fit" if total >= 64
                    else "Moderate Fit" if total >= 50
                    else "Weak Fit"
                )
                result = {
                    "category": cat,
                    "specs": str(data.get("specs") or "AI Evaluated"),
                    "critique": str(data.get("critique") or "").strip(),
                    "tips": _normalize_tips(data.get("tips")),
                    "scores": {
                        "scenario": round((s_rel / 30.0) * 100.0, 1),
                        "musicality": round(((s_cre + s_lyr) / 45.0) * 100.0, 1),
                        "production": round(((s_com + s_imp) / 25.0) * 100.0, 1),
                        "total": total,
                        "breakdown": {
                            "scenario_fit": _metric(s_rel, 30),
                            "creativity": _metric(s_cre, 25),
                            "storytelling": _metric(s_lyr, 20),
                            "composition": _metric(s_com, 15),
                            "impact": _metric(s_imp, 10),
                        },
                    },
                }
                with CACHE_LOCK:
                    _EVAL_CACHE[cache_key] = result
                    _EVAL_CACHE.move_to_end(cache_key)
                    if len(_EVAL_CACHE) > MAX_CACHE_ENTRIES:
                        _EVAL_CACHE.popitem(last=False)
                print(f"[GEMINI AI:{model_name}] {filename} => TOTAL={total}/100")
                return result
            except urllib.error.HTTPError as he:
                err_body = he.read().decode("utf-8", errors="ignore")
                last_err = f"HTTP {he.code} ({model_name}): {err_body[:240]}"
                print(f"[GEMINI ERROR] {last_err}")
                if he.code == 404:
                    break
                if he.code in (401, 403) or "API_KEY_INVALID" in err_body:
                    bad_keys.add(api_key)
                    continue
                if he.code == 400 and any(
                    msg in err_body for msg in ("Unable to process input", "media data is empty", "audio data is empty", "Request payload size exceeds")
                ):
                    raise RuntimeError("Could not process this audio file. Try a standard .mp3, .wav, or .m4a under 14 MB.")
                time.sleep(0.35)
            except Exception as e:
                last_err = f"{model_name}: {e}"
                print(f"[GEMINI ERROR] {last_err}")
                time.sleep(0.35)

    raise RuntimeError(f"Gemini AI evaluation failed: {last_err}")