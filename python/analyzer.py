import os, re, json, time, base64, hashlib, threading, urllib.request, urllib.error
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
    try:
        return max(lo, min(hi, float(val)))
    except Exception:
        return float(lo)


def _extract_scores_from_json(raw_text: str) -> dict:
    cleaned = re.sub(r"^```(?:json)?|```$", "", raw_text.strip(), flags=re.MULTILINE).strip()
    data = json.loads(cleaned)
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data.get("scores"), dict):
        merged = dict(data)
        merged.update(data["scores"])
        data = merged
    return data


def _get_candidate_models(api_key: str) -> list:
    global DISCOVERED_MODELS
    if DISCOVERED_MODELS:
        return DISCOVERED_MODELS

    models = ["gemini-2.5-flash", "gemini-flash-latest"]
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


def _call_gemini(parts: list, skey: str, label: str) -> dict:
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
                        data = _extract_scores_from_json(raw_text)

                        s_rel = _clamp(data.get("scenario_relevance") or data.get("scenario") or 16.0, 2.0, 30.0)
                        s_cre = _clamp(data.get("creativity") or data.get("originality") or 14.0, 2.0, 25.0)
                        s_lyr = _clamp(data.get("lyrics_storytelling") or data.get("lyrics") or 11.0, 2.0, 20.0)
                        s_com = _clamp(data.get("composition") or data.get("musicality") or 9.0, 2.0, 15.0)
                        s_imp = _clamp(data.get("impact") or data.get("overall_impact") or 5.5, 1.0, 10.0)

                        total = round(s_rel + s_cre + s_lyr + s_com + s_imp, 2)
                        cat = "Top Contender" if total >= 78 else ("Strong Fit" if total >= 64 else ("Moderate Fit" if total >= 50 else "Weak Fit"))

                        print(f"[GEMINI AI:{model_name}] {label} ({skey.upper()}) => TOTAL={total}/100 | {data.get('critique', '')}")
                        return {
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
                except urllib.error.HTTPError as he:
                    err_body = he.read().decode("utf-8", errors="ignore")
                    last_err = f"HTTP {he.code} ({model_name}): {err_body}"
                    print(f"[GEMINI ERROR] {last_err}")
                    if he.code == 400 and "INVALID_ARGUMENT" in err_body:
                        raise ValueError(last_err)
                    if he.code == 404:
                        continue
                    time.sleep(1)
                except Exception as e:
                    last_err = f"{model_name}: {str(e)}"
                    print(f"[GEMINI ERROR] {last_err}")
                    time.sleep(1)

    raise RuntimeError(f"Gemini AI evaluation failed: {last_err}")


def evaluate_track(file_path: str, scenario_text: str) -> dict:
    if not GEMINI_API_KEYS:
        raise RuntimeError("No GEMINI_API_KEY found in .env file.")

    p = Path(file_path)
    raw_bytes = p.read_bytes()
    file_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
    skey = get_scenario_key(scenario_text)
    cache_key = f"v4_{file_hash}_{skey}"

    cache = _read_cache()
    if cache_key in cache and cache[cache_key].get("scores", {}).get("total", 0) > 0:
        print(f"[GEMINI CACHE HIT] {p.name} ({skey}) -> 0 API credits used")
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

    rubric_prompt = (
        f'You are a strict, expert music competition judge. Never return 0 for all fields.\n'
        f'Assigned Scenario: "{scenario_text}"\n'
        f'{SCENARIO_RULES[skey]}\n\n'
        f'SCORING CALIBRATION ANCHORS:\n'
        f'- 82 to 96: Exceptional match — nails the exact scenario theme, lyrics/story, mood, tempo, and instrumentation.\n'
        f'- 62 to 81: Good match — fits the general mood or theme, though some musical or lyrical elements are generic.\n'
        f'- 40 to 61: Weak/Partial fit — only loosely connected to the scenario.\n'
        f'- 18 to 39: Mismatched — wrong genre, wrong mood, or unrelated theme/lyrics for this scenario.\n\n'
        f'First write a 1-sentence "critique", then assign exact decimal scores (e.g. 24.6, 18.3) for each rubric parameter:\n'
        f'1. scenario_relevance (4.0 to 30.0): Direct fit with the assigned scenario mood, theme, and instruments.\n'
        f'2. creativity (4.0 to 25.0): Distinctiveness, hook catchiness, and musical originality.\n'
        f'3. lyrics_storytelling (4.0 to 20.0): How well the lyrics, title, or narrative fit the scenario.\n'
        f'4. composition (4.0 to 15.0): Cohesion of melody, chord progression, rhythm, and arrangement.\n'
        f'5. impact (2.0 to 10.0): Emotional resonance and memorability.\n\n'
        f'Return ONLY valid JSON with these exact top-level keys:\n'
        f'{{"critique": "...", "specs": "Detected Genre/Mood | ~BPM", "scenario_relevance": 22.5, "creativity": 19.0, "lyrics_storytelling": 15.5, "composition": 12.0, "impact": 7.5}}'
    )

    def _meta_parts(m: dict) -> list:
        return [{
            "text": (
                f"{rubric_prompt}\n\n"
                f"--- SUBMITTED SUNO TRACK DATA ---\n"
                f"Song Title: {m.get('title')}\n"
                f"Musical Style & Instrumentation Tags: {m.get('style_tags')}\n"
                f"Page Description: {m.get('description')}\n"
                f"Song Lyrics / Structure:\n{m.get('lyrics') or '(Evaluate based on title, style tags, and musical description above)'}"
            )
        }]

    if is_meta_json:
        result = _call_gemini(_meta_parts(meta_info), skey, p.name)
    else:
        ext = p.suffix.lower()
        mime_map = {
            ".mp3": "audio/mp3", ".wav": "audio/wav", ".m4a": "audio/mp4",
            ".ogg": "audio/ogg", ".flac": "audio/flac", ".aac": "audio/aac",
        }
        b64_media = base64.b64encode(raw_bytes).decode("utf-8")
        parts = [
            {"inline_data": {"mime_type": mime_map.get(ext, "audio/mp3"), "data": b64_media}},
            {"text": rubric_prompt},
        ]
        try:
            result = _call_gemini(parts, skey, p.name)
        except ValueError:
            sidecar = p.with_suffix(".meta.json")
            if sidecar.exists():
                sidecar_meta = json.loads(sidecar.read_text(encoding="utf-8"))
                result = _call_gemini(_meta_parts(sidecar_meta), skey, p.name)
            else:
                raise

    cache[cache_key] = result
    _write_cache(cache)
    return result


def compare_submissions(subs: list) -> list:
    for s in subs:
        tot = round(float(s["scores"].get("raw_total", s["scores"]["total"])), 2)
        s["scores"]["total"] = tot
        s["category"] = "Top Contender" if tot >= 78 else ("Strong Fit" if tot >= 64 else ("Moderate Fit" if tot >= 50 else "Weak Fit"))
    subs.sort(key=lambda x: (-x["scores"]["total"], -x["scores"].get("scenario", 0), x.get("time", 0)))
    return subs