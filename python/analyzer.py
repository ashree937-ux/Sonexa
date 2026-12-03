import os, re, json, time, hashlib, threading, urllib.request, urllib.error
from pathlib import Path

PY_DIR = Path(__file__).resolve().parent
ROOT = PY_DIR.parent
AI_CACHE_FILE = ROOT / "data" / "ai_cache.json"
EVAL_LOCK = threading.Lock()

CURATED_FLASH_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite",
    "gemini-3.1-flash-lite-preview",
    "gemini-3-flash-preview",
    "gemini-3.8-flash",
)

SCENARIOS = [
    "School Memories: Create a nostalgic song about friendship, classroom memories, and the final days of school.",
    "The Monsoon Mood: Create a song capturing the romance, freshness, and emotions associated with rainy days.",
    "Midnight Street Race: High-speed midnight street race through a neon city — fast driving drums, tense minor-key electric guitar riff, high energy.",
    "Final Boss Battle: Intense fast tempo showdown in an underground arena — dark dramatic minor chords, heavy punchy percussion.",
]

SCENARIO_RULES = {
    "school": (
        "SCENARIO REQUIREMENTS (School Memories): Must evoke nostalgia, friendship, classroom/campus memories, growing up, and farewell emotion. "
        "Expected musical style: warm acoustic guitar, piano, indie pop/folk, heartfelt vocals or nostalgic melody at a gentle-to-moderate tempo. "
        "PENALTY RULE: If the song is dark cyberpunk, heavy metal, aggressive action/combat, or unrelated to school/friendship/nostalgia, score scenario_relevance between 4 and 10 out of 30."
    ),
    "monsoon": (
        "SCENARIO REQUIREMENTS (The Monsoon Mood): Must evoke rain, monsoon freshness, romance, petrichor, and emotional warmth. "
        "Expected musical style: lush, smooth, flowing melody (acoustic guitar, piano, flute, strings, soft lo-fi/acoustic percussion, romantic vocals). "
        "PENALTY RULE: If the song is fast aggressive rock, harsh synth/industrial, battle music, or unrelated to rain/romance/monsoon mood, score scenario_relevance between 4 and 10 out of 30."
    ),
    "race": (
        "SCENARIO REQUIREMENTS (Midnight Street Race): Must evoke high-speed night racing through a neon city, adrenaline, velocity, and tension. "
        "Expected musical style: fast driving drums (120-160+ BPM), tense minor-key electric guitar riff or synthwave/electro-rock bassline, non-stop kinetic energy. "
        "PENALTY RULE: If the song is a slow acoustic ballad, soft lullaby, gentle rain song, or low-energy track, score scenario_relevance between 4 and 10 out of 30."
    ),
    "boss": (
        "SCENARIO REQUIREMENTS (Final Boss Battle): Must evoke an intense, high-stakes climactic arena showdown, danger, and dramatic power. "
        "Expected musical style: fast/intense tempo, dark dramatic minor or diminished chords, heavy punchy war drums/percussion, aggressive rock/metal/orchestral energy. "
        "PENALTY RULE: If the song is cheerful carefree pop, soft lo-fi cafe music, or a gentle romantic acoustic song, score scenario_relevance between 4 and 10 out of 30."
    ),
}


def _get_api_keys() -> list:
    env_vals = {}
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


def get_scenario_key(text: str) -> str:
    t = text.lower()
    if "school" in t or "memories" in t:
        return "school"
    if "monsoon" in t or "rain" in t:
        return "monsoon"
    if "race" in t or "street" in t:
        return "race"
    return "boss"


def _read_cache() -> dict:
    if AI_CACHE_FILE.exists():
        try:
            return json.loads(AI_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _write_cache(cache: dict) -> None:
    AI_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = AI_CACHE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    tmp.replace(AI_CACHE_FILE)


def _clamp(val, lo, hi) -> float:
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


def _gemini_post(model_name: str, api_key: str, prompt_text: str, timeout: int = 22) -> dict:
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt_text}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.15},
    }).encode("utf-8")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return _extract_scores_json(json.loads(resp.read().decode("utf-8")))


def probe_gemini_health(check_live: bool = False) -> dict:
    keys = _get_api_keys()
    info = {"keys_configured": len(keys), "ok": len(keys) > 0}
    if not keys or not check_live:
        if not keys:
            info["error"] = "No GEMINI_API_KEY configured in python/.env"
        return info

    for key_idx, api_key in enumerate(keys, 1):
        for model_name in CURATED_FLASH_MODELS[:4]:
            try:
                _gemini_post(model_name, api_key, 'Return JSON: {"ok": true}', timeout=10)
                info.update({"ok": True, "working_model": model_name, "working_key_index": key_idx})
                return info
            except Exception as e:
                info["last_error"] = f"{model_name}: {e}"
    info["ok"] = False
    return info


def evaluate_track(file_path: str, scenario_text: str) -> dict:
    keys = _get_api_keys()
    if not keys:
        raise RuntimeError("No GEMINI_API_KEY found in .env file.")

    p = Path(file_path)
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        raise RuntimeError(f"Track metadata file is unreadable: {e}")
    file_hash = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    skey = get_scenario_key(scenario_text)
    cache_key = f"v4_{file_hash}_{skey}"

    cache = _read_cache()
    if cache_key in cache and cache[cache_key].get("scores", {}).get("total", 0) > 0:
        print(f"[GEMINI CACHE HIT] {p.name} ({skey})")
        return cache[cache_key]

    prompt = (
        f'You are a strict, expert music competition judge. Never return 0 for all fields.\n'
        f'Assigned Scenario: "{scenario_text}"\n'
        f'{SCENARIO_RULES[skey]}\n\n'
        f'SCORING CALIBRATION ANCHORS:\n'
        f'- 82 to 96: Exceptional match — nails the exact scenario theme, lyrics/story, mood, tempo, and instrumentation.\n'
        f'- 62 to 81: Good match — fits the general mood or theme, though some musical or lyrical elements are generic.\n'
        f'- 40 to 61: Weak/Partial fit — only loosely connected to the scenario.\n'
        f'- 18 to 39: Mismatched — wrong genre, wrong mood, or unrelated theme/lyrics for this scenario.\n\n'
        f'First write a 1-sentence "critique", then assign exact decimal scores:\n'
        f'1. scenario_relevance (4.0 to 30.0)\n'
        f'2. creativity (4.0 to 25.0)\n'
        f'3. lyrics_storytelling (4.0 to 20.0)\n'
        f'4. composition (4.0 to 15.0)\n'
        f'5. impact (2.0 to 10.0)\n\n'
        f'Return ONLY valid JSON:\n'
        f'{{"critique": "...", "specs": "Detected Genre/Mood | ~BPM", "scenario_relevance": 22.5, "creativity": 19.0, "lyrics_storytelling": 15.5, "composition": 12.0, "impact": 7.5}}\n\n'
        f'--- SUBMITTED SUNO TRACK DATA ---\n'
        f'Song Title: {meta.get("title")}\n'
        f'Musical Style & Instrumentation Tags: {meta.get("style_tags")}\n'
        f'Page Description: {meta.get("description")}\n'
        f'Song Lyrics / Structure:\n{meta.get("lyrics") or "(Evaluate based on title, style tags, and musical description above)"}'
    )

    last_err = "Unknown Gemini API error"
    with EVAL_LOCK:
        bad_keys = set()
        for model_name in CURATED_FLASH_MODELS:
            for api_key in keys:
                if api_key in bad_keys:
                    continue
                try:
                    data = _gemini_post(model_name, api_key, prompt)
                    s_rel = _clamp(data.get("scenario_relevance") or data.get("scenario") or 16.0, 2.0, 30.0)
                    s_cre = _clamp(data.get("creativity") or data.get("originality") or 14.0, 2.0, 25.0)
                    s_lyr = _clamp(data.get("lyrics_storytelling") or data.get("lyrics") or 11.0, 2.0, 20.0)
                    s_com = _clamp(data.get("composition") or data.get("musicality") or 9.0, 2.0, 15.0)
                    s_imp = _clamp(data.get("impact") or data.get("overall_impact") or 5.5, 1.0, 10.0)
                    total = round(s_rel + s_cre + s_lyr + s_com + s_imp, 2)
                    cat = "Top Contender" if total >= 78 else ("Strong Fit" if total >= 64 else ("Moderate Fit" if total >= 50 else "Weak Fit"))

                    result = {
                        "category": cat,
                        "specs": str(data.get("specs") or "AI Evaluated"),
                        "scores": {
                            "scenario": round((s_rel / 30.0) * 100.0, 1),
                            "musicality": round(((s_cre + s_lyr) / 45.0) * 100.0, 1),
                            "production": round(((s_com + s_imp) / 25.0) * 100.0, 1),
                            "raw_total": total,
                            "total": total,
                        },
                    }
                    cache[cache_key] = result
                    _write_cache(cache)
                    print(f"[GEMINI AI:{model_name}] {p.name} ({skey.upper()}) => TOTAL={total}/100")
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
                    time.sleep(0.35)
                except Exception as e:
                    last_err = f"{model_name}: {e}"
                    print(f"[GEMINI ERROR] {last_err}")
                    time.sleep(0.35)

    raise RuntimeError(f"Gemini AI evaluation failed: {last_err}")


def compare_submissions(subs: list) -> list:
    for s in subs:
        tot = round(float(s["scores"].get("raw_total", s["scores"]["total"])), 2)
        s["scores"]["total"] = tot
        s["category"] = "Top Contender" if tot >= 78 else ("Strong Fit" if tot >= 64 else ("Moderate Fit" if tot >= 50 else "Weak Fit"))
    subs.sort(key=lambda x: (-x["scores"]["total"], -x["scores"].get("scenario", 0), x.get("time", 0)))
    return subs
