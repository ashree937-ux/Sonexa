import shutil, subprocess, tempfile
from pathlib import Path
import numpy as np
import librosa

MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
KEYS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

SCENARIOS = [
    "School Memories: Create a nostalgic song about friendship, classroom memories, and the final days of school.",
    "The Monsoon Mood: Create a song capturing the romance, freshness, and emotions associated with rainy days.",
    "Midnight Street Race: High-speed midnight street race through a neon city — fast driving drums, tense minor-key electric guitar riff, high energy.",
    "Final Boss Battle: Intense fast tempo showdown in an underground arena — dark dramatic minor chords, heavy punchy percussion."
]

FEATURE_CACHE = {}
gauss = lambda val, target, tol: float(np.exp(-0.5 * (((val - target) / tol) ** 2)))


def get_scenario_id(text: str) -> str:
    t = text.lower()
    if "school" in t or "memories" in t or "friendship" in t:
        return "school"
    if "monsoon" in t or "rain" in t or "romance" in t:
        return "monsoon"
    if "race" in t or "street" in t or "neon" in t:
        return "race"
    return "boss"


def load_audio(file_path: str):
    try:
        return librosa.load(file_path, sr=22050, mono=True)
    except Exception as err:
        if not shutil.which("afconvert"):
            raise err
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_wav = Path(tmp.name)
        try:
            subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@22050", "-c", "1", file_path, str(tmp_wav)], check=True, capture_output=True)
            return librosa.load(str(tmp_wav), sr=22050, mono=True)
        finally:
            tmp_wav.unlink(missing_ok=True)


def extract_song_features(file_path: str) -> dict:
    if file_path in FEATURE_CACHE:
        return FEATURE_CACHE[file_path]

    y, sr = load_audio(file_path)
    y, _ = librosa.effects.trim(y, top_db=28)
    if len(y) < 2048:
        y = np.pad(y, (0, 2048 - len(y)))
    y = librosa.util.normalize(y)

    # Fast Spectrogram Harmonic-Percussive Separation (separates instruments/vocals from drums)
    S_mag = np.abs(librosa.stft(y, n_fft=2048, hop_length=512))
    S_harm, S_perc = librosa.decompose.hpss(S_mag, margin=2.0)
    P_harm, P_perc, P_tot = S_harm ** 2, S_perc ** 2, S_mag ** 2
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)

    # 1. Harmonic vs. Percussive Dominance (high for Monsoon/School, lower for Race/Boss)
    h_energy, p_energy = float(np.mean(S_harm)), float(np.mean(S_perc))
    harm_dom = h_energy / (h_energy + p_energy + 1e-8)
    perc_dom = 1.0 - harm_dom

    # 2. Instrument Frequency Signatures
    # Sub-bass (<180Hz), Warm Acoustic Body (220-1800Hz), Harsh Guitar/Synth Bite (2000-4800Hz), Air Shimmer (5000-9500Hz)
    e_sub = float(np.mean(P_tot[(freqs >= 30) & (freqs < 180)]))
    e_warm = float(np.mean(P_harm[(freqs >= 220) & (freqs < 1800)]))
    e_bite = float(np.mean(P_tot[(freqs >= 2000) & (freqs < 4800)]))
    e_air = float(np.mean(P_harm[(freqs >= 5000) & (freqs <= 9500)]))
    e_sum = e_sub + e_warm + e_bite + e_air + 1e-8

    sub_bass = float(np.clip((e_sub / e_sum) / 0.48, 0.0, 1.0))
    acoustic_warmth = float(np.clip((e_warm / e_sum) / 0.52, 0.0, 1.0))
    harsh_bite = float(np.clip((e_bite / e_sum) / 0.22, 0.0, 1.0))
    air_shimmer = float(np.clip((e_air / e_sum) / 0.08, 0.0, 1.0))

    # 3. Kick/Snare Sub-Band Tempo & Kinetic Momentum (40-1000 Hz percussive stem)
    S_kick_db = librosa.power_to_db(P_perc[(freqs >= 40) & (freqs <= 1000)], ref=np.max)
    kick_flux = np.maximum(0.0, np.diff(S_kick_db, axis=1)).mean(axis=0)
    kick_env = np.pad(kick_flux, (1, 0))
    tempo, _ = librosa.beat.beat_track(onset_envelope=kick_env, sr=sr, hop_length=512)
    bpm = round(float(np.atleast_1d(tempo)[0]), 1)

    tg = librosa.feature.tempogram(onset_envelope=kick_env, sr=sr, hop_length=512)
    tg_mus = np.mean(tg[14:44], axis=1)
    pulse_lock = float(np.clip(((np.max(tg_mus) / (np.median(tg_mus) + 1e-6)) - 1.08) / 1.35, 0.1, 1.0))

    # Legato Smoothness vs. Staccato Attack Jerk & Continuous Momentum
    rms_h = librosa.feature.rms(S=S_harm)[0]
    rms_tot = librosa.feature.rms(S=S_mag)[0]
    rms_norm = rms_tot / (np.mean(rms_tot) + 1e-6)
    attack_jerk = float(np.percentile(np.maximum(0.0, np.diff(rms_norm)), 90))
    legato_smooth = float(np.clip(1.0 - (attack_jerk / 0.52), 0.05, 0.98))

    # Sustained Kinetic Drive (high in Street Race where beat/bass never drops out)
    sustained_drive = float(np.clip(np.percentile(rms_tot, 20) / (np.percentile(rms_tot, 85) + 1e-6) / 0.55, 0.1, 1.0))
    kinetic_drive = float(np.clip(0.40 * ((bpm - 65.0) / 85.0) + 0.35 * (attack_jerk / 0.45) + 0.25 * sustained_drive, 0.05, 0.98))

    # Spectral Roughness / Distortion Aggression
    flatness = float(np.mean(librosa.feature.spectral_flatness(S=S_mag)))
    zcr = float(np.mean(librosa.feature.zero_crossing_rate(y, hop_length=512)))
    aggression = float(np.clip(0.40 * harsh_bite + 0.35 * (attack_jerk / 0.48) + 0.25 * (zcr / 0.13 + flatness / 0.06), 0.05, 0.98))

    # 4. Harmonic Chroma: Diatonic Purity vs. Chromatic Tension & Major/Minor Valence
    chroma = librosa.feature.chroma_stft(S=P_harm, sr=sr, n_fft=2048, hop_length=512)
    c_mean = np.mean(chroma, axis=1)
    best_maj_c, best_maj_k = max((float(np.corrcoef(np.roll(MAJ, i), c_mean)[0, 1]), f"{KEYS[i]} Major") for i in range(12))
    best_min_c, best_min_k = max((float(np.corrcoef(np.roll(MIN, i), c_mean)[0, 1]), f"{KEYS[i]} Minor") for i in range(12))

    # Diatonic purity: fraction of harmonic energy in the 7 in-scale notes vs 5 chromatic tension notes
    win = 172  # ~4-second windows
    n_wins = max(1, chroma.shape[1] // win)
    maj_wins, purities = 0, []
    for w_idx in range(n_wins):
        cw = np.mean(chroma[:, w_idx * win:(w_idx + 1) * win], axis=1)
        if np.sum(cw) < 1e-5:
            continue
        sorted_p = np.sort(cw)
        purities.append(float(np.sum(sorted_p[-7:]) / (np.sum(sorted_p) + 1e-8)))
        mc = max(float(np.corrcoef(np.roll(MAJ, i), cw)[0, 1]) for i in range(12))
        nc = max(float(np.corrcoef(np.roll(MIN, i), cw)[0, 1]) for i in range(12))
        if mc >= nc:
            maj_wins += 1

    diatonic_purity = float(np.clip((np.mean(purities) - 0.68) / 0.22, 0.1, 0.98)) if purities else 0.5
    chromatic_tension = 1.0 - diatonic_purity
    win_valence = (2.0 * (maj_wins / n_wins)) - 1.0
    valence = float(np.clip(0.60 * win_valence + 0.40 * np.clip((best_maj_c - best_min_c) * 4.5, -1.0, 1.0), -1.0, 1.0))
    key_name = best_maj_k if valence >= 0 else best_min_k

    # 5. Long-Range Hook Recurrence (>2s lag) & Production Balance
    step = max(1, chroma.shape[1] // 1200)
    c_sub = chroma[:, ::step] - np.mean(chroma[:, ::step], axis=1, keepdims=True)
    c_unit = c_sub / (np.linalg.norm(c_sub, axis=0, keepdims=True) + 1e-8)
    sim = np.dot(c_unit.T, c_unit)
    mask = np.abs(np.arange(sim.shape[0])[:, None] - np.arange(sim.shape[0])[None, :]) > max(4, int((2.0 * sr / 512) / step))
    hook = float(np.percentile(np.maximum(0.0, sim[mask]), 90)) if np.any(mask) else 0.25
    move = float(np.clip(np.mean(np.linalg.norm(np.diff(chroma, axis=1), axis=0)) / 0.14, 0.25, 1.0))
    clarity = float(np.clip((max(best_maj_c, best_min_c) - 0.22) / 0.58, 0.1, 1.0))

    musicality = float(np.clip((0.55 * np.clip((hook - 0.15) / 0.50, 0.15, 1.0) + 0.45 * (0.30 + 0.70 * clarity)) * 100.0 * move, 0.0, 100.0))
    production = float(np.clip(50.0 * pulse_lock + 50.0 * (0.4 + 0.6 * clarity), 0.0, 100.0))

    feats = {
        "bpm": bpm, "key": key_name, "valence": valence, "harm_dom": harm_dom, "perc_dom": perc_dom,
        "sub_bass": sub_bass, "warmth": acoustic_warmth, "bite": harsh_bite, "air": air_shimmer,
        "legato": legato_smooth, "drive": kinetic_drive, "aggr": aggression,
        "purity": diatonic_purity, "tension": chromatic_tension, "pulse": pulse_lock,
        "musicality": musicality, "production": production,
    }
    FEATURE_CACHE[file_path] = feats
    return feats


def evaluate_track(file_path: str, scenario_text: str) -> dict:
    f = extract_song_features(file_path)
    sid = get_scenario_id(scenario_text)

    if sid == "school":
        # School Memories: Warm acoustic midrange, high diatonic sing-along purity, moderate tempo, gentle drums
        s_warmth = gauss(f["warmth"], 0.75, 0.25)
        s_purity = gauss(f["purity"], 0.85, 0.22)
        s_harm   = gauss(f["harm_dom"], 0.76, 0.18)
        s_tempo  = max(gauss(f["bpm"], 96.0, 16.0), 0.75 * gauss(f["bpm"] * 0.5, 96.0, 14.0))
        s_legato = gauss(f["legato"], 0.72, 0.24)
        base = 0.25 * s_warmth + 0.25 * s_purity + 0.20 * s_harm + 0.15 * s_tempo + 0.15 * s_legato
        # Veto Gate: Penalize harsh distortion/aggression or heavy club sub-bass
        veto = (1.0 - 0.55 * max(0.0, f["aggr"] - 0.42)) * (1.0 - 0.45 * max(0.0, f["bite"] - 0.48))

    elif sid == "monsoon":
        # Monsoon Mood: High legato smoothness, high harmonic dominance (soft/minimal drums), warm body + fresh air shimmer, slow-mid flow
        s_legato = gauss(f["legato"], 0.86, 0.20)
        s_harm   = gauss(f["harm_dom"], 0.84, 0.16)
        s_warmth = 0.65 * gauss(f["warmth"], 0.78, 0.24) + 0.35 * gauss(f["air"], 0.55, 0.30)
        s_tempo  = max(gauss(f["bpm"], 86.0, 15.0), 0.75 * gauss(f["bpm"] * 0.5, 86.0, 13.0))
        s_calm   = gauss(f["aggr"], 0.15, 0.20)
        base = 0.28 * s_legato + 0.24 * s_harm + 0.20 * s_warmth + 0.14 * s_tempo + 0.14 * s_calm
        # Veto Gate: Heavily penalize fast/aggressive beats, loud drums, or harsh guitar/synth bite
        veto = (1.0 - 0.65 * max(0.0, f["aggr"] - 0.35)) * (1.0 - 0.55 * max(0.0, f["drive"] - 0.52)) * (1.0 - 0.50 * max(0.0, f["bite"] - 0.40))

    elif sid == "race":
        # Midnight Street Race: High kinetic drive, fast driving beat (136 BPM), cutting guitar/synth bite (2-4.8kHz), tense Minor valence
        s_drive  = gauss(f["drive"], 0.85, 0.22)
        s_bite   = gauss(f["bite"], 0.75, 0.25)
        s_tempo  = max(gauss(f["bpm"], 136.0, 16.0), 0.80 * gauss(f["bpm"] * 2.0, 136.0, 16.0))
        s_pulse  = gauss(f["pulse"], 0.82, 0.25)
        s_minor  = gauss(f["valence"], -0.45, 0.45)
        base = 0.26 * s_drive + 0.24 * s_bite + 0.20 * s_tempo + 0.15 * s_pulse + 0.15 * s_minor
        # Veto Gate: Penalize slow/soft acoustic ballads or weak drum drive
        veto = (1.0 - 0.65 * max(0.0, f["legato"] - 0.65)) * (1.0 - 0.55 * max(0.0, 0.42 - f["drive"]))

    else:
        # Final Boss Battle: High chromatic tension + dark Minor, heavy sub-bass + explosive percussion, high aggression
        s_aggr    = gauss(f["aggr"], 0.88, 0.22)
        s_tension = 0.55 * gauss(f["tension"], 0.65, 0.25) + 0.45 * gauss(f["valence"], -0.70, 0.40)
        s_heavy   = 0.55 * gauss(f["sub_bass"], 0.72, 0.26) + 0.45 * gauss(f["perc_dom"], 0.48, 0.18)
        s_tempo   = max(gauss(f["bpm"], 142.0, 18.0), 0.82 * gauss(f["bpm"] * 2.0, 142.0, 18.0))
        base = 0.28 * s_aggr + 0.26 * s_tension + 0.26 * s_heavy + 0.20 * s_tempo
        # Veto Gate: Penalize cheerful Major keys, soft legato ballads, or thin low-energy mixes
        veto = (1.0 - 0.65 * max(0.0, f["valence"] - 0.15)) * (1.0 - 0.60 * max(0.0, f["legato"] - 0.58)) * (1.0 - 0.50 * max(0.0, 0.45 - f["aggr"]))

    scenario_score = float(np.clip(100.0 * base * np.clip(veto, 0.20, 1.0), 5.0, 100.0))

    # Scenario signature drives 82% of the total score so off-topic random MP3s can never win on generic production alone
    raw = round(0.82 * scenario_score + 0.10 * f["musicality"] + 0.08 * f["production"], 2)
    cat = "Top Contender" if raw >= 76 else ("Strong Fit" if raw >= 62 else ("Moderate Fit" if raw >= 48 else "Weak Fit"))

    print(
        f"[EVAL:{sid.upper()}] {Path(file_path).name} | Key={f['key']} (val={f['valence']:+.2f}) | BPM={f['bpm']} | "
        f"Warm={f['warmth']:.2f} Legato={f['legato']:.2f} Bite={f['bite']:.2f} Drive={f['drive']:.2f} Aggr={f['aggr']:.2f} "
        f"Veto={veto:.2f} => Scenario={scenario_score:.1f} TOTAL={raw}"
    )

    return {
        "category": cat,
        "specs": f"{f['key']} | {f['bpm']} BPM",
        "scores": {
            "scenario": round(scenario_score, 1),
            "musicality": round(f["musicality"], 1),
            "production": round(f["production"], 1),
            "raw_total": raw,
            "total": raw,
        },
    }


def compare_submissions(subs: list) -> list:
    for s in subs:
        tot = round(float(s["scores"].get("raw_total", s["scores"]["total"])), 2)
        s["scores"]["total"] = tot
        s["category"] = "Top Contender" if tot >= 76 else ("Strong Fit" if tot >= 62 else ("Moderate Fit" if tot >= 48 else "Weak Fit"))
    subs.sort(key=lambda x: (-x["scores"]["total"], -x["scores"].get("scenario", 0), x.get("time", 0)))
    return subs