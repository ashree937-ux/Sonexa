import os, json, time, base64, hashlib, threading, urllib.request, urllib.error
from pathlib import Path

PY_DIR = Path(__file__).resolve().parent
ROOT = PY_DIR.parent

for env_path in (PY_DIR / ".env", ROOT / ".env"):
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            elif line.startswith("AIza"):
                os.environ.setdefault("GEMINI_API_KEY", line.strip('"').strip("'"))

raw_keys = (
    os.environ.get("GEMINI_API_KEY")
    or os.environ.get("GEMINI_API_KEYS")
    or os.environ.get("GOOGLE_API_KEY")
    or os.environ.get("API_KEY")
    or ""
)

GEMINI_API_KEYS = [
    k.strip() for k in raw_keys.split(",")
    if k.strip() and "your_actual" not in k and "PASTE_" not in k
]

AI_CACHE_FILE = ROOT / "data" / "ai_cache.json"
EVAL_LOCK = threading.Lock()
DISCOVERED_MODELS = []

SCENARIOS = [
    "School Memories: Create a nostalgic song about friendship, classroom memories, and the final days of school.",
    "The Monsoon Mood: Create a song capturing the romance, freshness, and emotions associated with rainy days.",
    "Midnight Street Race: High-speed midnight street race through a neon city — fast driving drums, tense minor-key electric guitar riff, high energy.",
    "Final Boss Battle: Intense fast tempo showdown in an underground arena — dark dramatic minor chords, heavy punchy percussion."
]

SCENARIO_RULES = {
    "school": (
        "SCENARIO REQUIREMENTS (School Memories): Must evoke nostalgia, friendship, classroom/campus memories, growing up, and farewell emotion. "
        "Expected musical style: warm acoustic guitar, piano, indie pop/folk, heartfelt vocals or nostalgic melody at a gentle-to-moderate tempo. "
        "PENALTY RULE: If the song is dark cyberpunk, heavy metal, aggressive action/combat, or unrelated to school/friendship/nostalgia, score scenario_relevance under 6/30 and total under 35."
    ),
    "monsoon": (
        "SCENARIO REQUIREMENTS (The Monsoon Mood): Must evoke rain, monsoon freshness, romance, petrichor, and emotional warmth. "
        "Expected musical style: lush, smooth, flowing melody (acoustic guitar, piano, flute, strings, soft lo-fi/acoustic percussion, romantic vocals). "
        "PENALTY RULE: If the song is fast aggressive rock, harsh synth/industrial, battle music, or unrelated to rain/romance/monsoon mood, score scenario_relevance under 6/30 and total under 35."
    ),
    "race": (
        "SCENARIO REQUIREMENTS (Midnight Street Race): Must evoke high-speed night racing through a neon city, adrenaline, velocity, and tension. "
        "Expected musical style: fast driving drums (120-160+ BPM), tense minor-key electric guitar riff or synthwave/electro-rock bassline, non-stop kinetic energy. "
        "PENALTY RULE: If the song is a slow acoustic ballad, soft lullaby, gentle rain song, or low-energy track, score scenario_relevance under 6/30 and total under 35."
    ),
    "boss": (
        "SCENARIO REQUIREMENTS (Final Boss Battle): Must evoke an intense, high-stakes climactic arena showdown, danger, and dramatic power. "
        "Expected musical style: fast/intense tempo, dark dramatic minor or diminished chords, heavy punchy war drums/percussion, aggressive rock/metal/orchestral energy. "
        "PENALTY RULE: If the song is cheerful carefree pop, soft lo-fi cafe music, or a gentle romantic acoustic song, score scenario_relevance under 6/30 and total under 35."
    ),
}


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
            return json.loads(AI_CACHE_FILE.read_text())
        except Exception:
            pass
    return {}


def _write_cache(cache: dict):
    AI_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    AI_CACHE_FILE.write_text(json.dumps(cache, indent=2))


def _clamp(val, lo, hi) -> float:
    return max(lo, min(hi, float(val)))


def _get_candidate_models(api_key: str) -> list:
    global DISCOVERED_MODELS
    if DISCOVERED_MODELS:
        return DISCOVERED_MODELS

    models = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-flash-latest"]
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            api_models = [
                m["name"].replace("models/", "")
                for m in data.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])
                and "gemini" in m.get("name", "")
                and "tts" not in m.get("name", "")
                and "image" not in m.get("name", "")
            ]
            flash_models = [m for m in api_models if "flash" in m]
            for m in flash_models + api_models:
                if m not in models:
                    models.append(m)
            DISCOVERED_MODELS = models
    except Exception:
        pass
    return models


def evaluate_track(file_path: str, scenario_text: str) -> dict:
    if not GEMINI_API_KEYS:
        raise RuntimeError("No GEMINI_API_KEY found in .env file.")

    raw_bytes = Path(file_path).read_bytes()
    file_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
    skey = get_scenario_key(scenario_text)
    cache_key = f"v2_{file_hash}_{skey}"

    cache = _read_cache()
    if cache_key in cache:
        print(f"[GEMINI CACHE HIT] {Path(file_path).name} ({skey}) -> 0 API credits used")
        return cache[cache_key]

    is_meta_json = False
    meta_info = {}
    if raw_bytes.lstrip().startswith(b"{"):
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
            if parsed.get("suno_temp_meta"):
                is_meta_json = True
                meta_info = parsed
        except Exception:
            pass

    specific_rule = SCENARIO_RULES[skey]

    rubric_prompt = (
        f'You are a strict, expert music competition judge. Do NOT inflate scores.\n'
        f'Assigned Scenario: "{scenario_text}"\n'
        f'{specific_rule}\n\n'
        f'SCORING CALIBRATION ANCHORS:\n'
        f'- 85 to 98: Exceptional match — nails the exact scenario theme, lyrics/story, mood, tempo, and instrumentation.\n'
        f'- 65 to 84: Good match — fits the general mood or theme, though some musical or lyrical elements are generic.\n'
        f'- 40 to 64: Weak/Partial fit — only loosely connected to the scenario.\n'
        f'- 10 to 39: Mismatched — wrong genre, wrong mood, or unrelated theme/lyrics for this scenario.\n\n'
        f'First analyze the submission in "critique" (1 sentence), then assign exact decimal scores (e.g. 24.6, 18.3) for each rubric parameter so teams never tie:\n'
        f'1. scenario_relevance (0.0 to 30.0): Direct fit with the assigned scenario mood, theme, and instruments.\n'
        f'2. creativity (0.0 to 25.0): Distinctiveness, hook catchiness, and musical originality for this theme.\n'
        f'3. lyrics_storytelling (0.0 to 20.0): How well the lyrics (or instrumental narrative) tell a story fitting the scenario.\n'
        f'4. composition (0.0 to 15.0): Cohesion of melody, chord progression, rhythm, and arrangement.\n'
        f'5. impact (0.0 to 10.0): Emotional resonance and memorability for this scenario.\n\n'
        f'Return ONLY valid JSON in this exact structure:\n'
        f'{{"critique": "...", "specs": "Detected Genre/Mood | ~BPM", "scenario_relevance": 0.0, "creativity": 0.0, "lyrics_storytelling": 0.0, "composition": 0.0, "impact": 0.0}}'
    )

    if is_meta_json:
        parts = [{
            "text": (
                f"{rubric_prompt}\n\n"
                f"--- SUBMITTED SUNO TRACK DATA ---\n"
                f"Song Title: {meta_info.get('title')}\n"
                f"Musical Style & Instrumentation Tags: {meta_info.get('style_tags')}\n"
                f"Page Description: {meta_info.get('description')}\n"
                f"Song Lyrics / Structure:\n{meta_info.get('lyrics') or '(Instrumental / No lyrics provided)'}"
            )
        }]
    else:
        ext = Path(file_path).suffix.lower()
        mime_map = {
            ".mp3": "audio/mp3", ".wav": "audio/wav", ".m4a": "audio/mp4",
            ".mp4": "video/mp4", ".ogg": "audio/ogg", ".flac": "audio/flac", ".aac": "audio/aac",
        }
        b64_media = base64.b64encode(raw_bytes).decode("utf-8")
        parts = [
            {"inline_data": {"mime_type": mime_map.get(ext, "audio/mp3"), "data": b64_media}},
            {"text": rubric_prompt},
        ]

    payload = json.dumps({
        "contents": [{"parts": parts}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.15,
        },
    }).encode("utf-8")

    last_err = "Unknown Gemini API error"
    with EVAL_LOCK:
        for api_key in GEMINI_API_KEYS:
            for model_name in _get_candidate_models(api_key):
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
                req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=60) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
                        raw_text = body["candidates"][0]["content"]["parts"][0]["text"]
                        data = json.loads(raw_text)

                        s_rel = _clamp(data.get("scenario_relevance", 0), 0, 30)
                        s_cre = _clamp(data.get("creativity", 0), 0, 25)
                        s_lyr = _clamp(data.get("lyrics_storytelling", 0), 0, 20)
                        s_com = _clamp(data.get("composition", 0), 0, 15)
                        s_imp = _clamp(data.get("impact", 0), 0, 10)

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
                        print(f"[GEMINI AI:{model_name}] ({skey.upper()}) => TOTAL={total}/100 | {data.get('critique', '')}")
                        return result
                except urllib.error.HTTPError as he:
                    err_body = he.read().decode("utf-8", errors="ignore")
                    last_err = f"HTTP {he.code} ({model_name}): {err_body}"
                    print(f"[GEMINI ERROR] {last_err}")
                    if he.code == 404:
                        continue
                    time.sleep(1)
                except Exception as e:
                    last_err = f"{model_name}: {str(e)}"
                    print(f"[GEMINI ERROR] {last_err}")
                    time.sleep(1)

    raise RuntimeError(f"Gemini AI evaluation failed: {last_err}")


def compare_submissions(subs: list) -> list:
    for s in subs:
        tot = round(float(s["scores"].get("raw_total", s["scores"]["total"])), 2)
        s["scores"]["total"] = tot
        s["category"] = "Top Contender" if tot >= 78 else ("Strong Fit" if tot >= 64 else ("Moderate Fit" if tot >= 50 else "Weak Fit"))
    subs.sort(key=lambda x: (-x["scores"]["total"], -x["scores"].get("scenario", 0), x.get("time", 0)))
    return subs