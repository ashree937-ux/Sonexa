import numpy as np
import librosa
from scipy.spatial.distance import cosine

# Krumhansl-Schmuckler Key Profiles for verifiable key detection
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
PITCH_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _safe_cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    a_flat = np.nan_to_num(a.flatten(), nan=0.0)
    b_flat = np.nan_to_num(b.flatten(), nan=0.0)
    if np.linalg.norm(a_flat) < 1e-8 or np.linalg.norm(b_flat) < 1e-8:
        return 0.0
    return float(np.clip(1.0 - cosine(a_flat, b_flat), 0.0, 1.0))


def detect_key(chroma_mean: np.ndarray) -> str:
    best_corr, best_key = -1.0, "C Major"
    for i in range(12):
        maj_c = float(np.corrcoef(np.roll(MAJOR_PROFILE, i), chroma_mean)[0, 1])
        min_c = float(np.corrcoef(np.roll(MINOR_PROFILE, i), chroma_mean)[0, 1])
        if maj_c > best_corr:
            best_corr, best_key = maj_c, f"{PITCH_NAMES[i]} Major"
        if min_c > best_corr:
            best_corr, best_key = min_c, f"{PITCH_NAMES[i]} Minor"
    return best_key


def extract_features(file_path: str, max_duration: float = 45.0) -> dict:
    """Separates harmonic & percussive stems and extracts pitch, rhythm, and timbre descriptors."""
    y, sr = librosa.load(file_path, sr=22050, mono=True, duration=max_duration)
    y, _ = librosa.effects.trim(y, top_db=28)

    if len(y) < sr * 2.0:
        raise ValueError("Audio track is too short (must be at least 2 seconds).")

    y = librosa.util.normalize(y)

    # Separate Harmonic (guitar, piano, bass) from Percussive (drums)
    y_harm, y_perc = librosa.effects.hpss(y)

    # --- 1. PITCH & HARMONY FEATURES (from Harmonic stem) ---
    chroma = librosa.feature.chroma_cens(y=y_harm, sr=sr, hop_length=512)
    chroma_mean = np.mean(chroma, axis=1)
    # 12x12 harmonic co-occurrence / chord transition matrix
    chroma_cov = np.cov(chroma)
    tonnetz = librosa.feature.tonnetz(y=y_harm, sr=sr, chroma=chroma)
    tonnetz_stats = np.concatenate([np.mean(tonnetz, axis=1), np.std(tonnetz, axis=1)])

    # --- 2. RHYTHM & GROOVE FEATURES (from Percussive drum stem) ---
    onset_env = librosa.onset.onset_strength(y=y_perc, sr=sr, hop_length=512)
    tempo, _ = librosa.beat.beat_track(onset_envelope=onset_env, sr=sr)
    bpm = float(np.atleast_1d(tempo)[0])

    tempogram = librosa.feature.tempogram(onset_envelope=onset_env, sr=sr, hop_length=512)
    tempogram_mean = np.mean(tempogram, axis=1)

    # Onset density (drum hits per second)
    onsets = librosa.onset.onset_detect(onset_envelope=onset_env, sr=sr, hop_length=512)
    duration_sec = len(y) / sr
    onset_rate = float(len(onsets) / max(duration_sec, 1.0))

    # --- 3. TIMBRE & INSTRUMENTATION FEATURES (from Full Mix) ---
    mfcc = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=20)[1:]  # Drop 0th loudness coefficient
    mfcc_mean = np.mean(mfcc, axis=1)
    mfcc_std = np.std(mfcc, axis=1)

    # 7-Band Spectral Contrast (sub-bass to high treble peak-vs-valley texture)
    contrast = librosa.feature.spectral_contrast(y=y, sr=sr, n_bands=6)
    contrast_mean = np.mean(contrast, axis=1)
    contrast_std = np.std(contrast, axis=1)

    # Spectral Centroid (Brightness) & Percussive-to-Harmonic balance
    centroid_hz = float(np.mean(librosa.feature.spectral_centroid(y=y, sr=sr)))
    harm_rms = float(np.mean(librosa.feature.rms(y=y_harm)))
    perc_rms = float(np.mean(librosa.feature.rms(y=y_perc)))
    perc_ratio = perc_rms / max(harm_rms + perc_rms, 1e-6)

    return {
        "chroma": chroma,
        "chroma_mean": chroma_mean,
        "chroma_cov": chroma_cov,
        "tonnetz_stats": tonnetz_stats,
        "bpm": round(bpm, 1),
        "key": detect_key(chroma_mean),
        "tempogram_mean": tempogram_mean,
        "onset_rate": onset_rate,
        "mfcc": mfcc,
        "mfcc_mean": mfcc_mean,
        "mfcc_std": mfcc_std,
        "contrast_mean": contrast_mean,
        "contrast_std": contrast_std,
        "centroid_hz": centroid_hz,
        "perc_ratio": perc_ratio,
    }


def score_submission(ref: dict, up: dict) -> dict:
    """Evaluates uploaded song against reference across Pitch (35%), Rhythm (35%), and Timbre (30%)."""

    # =========================================================================
    # 1. PITCH & HARMONY SCORE (35% weight)
    #    - 40% Chroma DTW sequence alignment
    #    - 35% Scale / Key pitch-class profile match
    #    - 25% Chord co-occurrence & Tonnetz harmonic interval match
    # =========================================================================
    D_c, wp_c = librosa.sequence.dtw(X=ref["chroma"], Y=up["chroma"], metric="cosine")
    chroma_dtw_cost = D_c[-1, -1] / max(len(wp_c), 1)
    dtw_pitch_score = 100.0 * np.exp(-3.5 * chroma_dtw_cost)

    scale_sim = _safe_cosine_sim(ref["chroma_mean"], up["chroma_mean"])
    scale_score = 100.0 * (scale_sim ** 1.5)

    chord_cov_sim = _safe_cosine_sim(ref["chroma_cov"], up["chroma_cov"])
    tonnetz_sim = _safe_cosine_sim(ref["tonnetz_stats"], up["tonnetz_stats"])
    harmony_score = 100.0 * (0.6 * chord_cov_sim + 0.4 * tonnetz_sim)

    pitch_score = float(np.clip(
        0.40 * dtw_pitch_score + 0.35 * scale_score + 0.25 * harmony_score,
        0.0, 100.0
    ))

    # =========================================================================
    # 2. RHYTHM & GROOVE SCORE (35% weight)
    #    - 45% Octave-aware BPM match (Gaussian decay)
    #    - 35% Tempogram pulse pattern similarity
    #    - 20% Drum onset density match
    # =========================================================================
    ref_bpm = max(ref["bpm"], 1.0)
    rel_bpm_err = min(abs(ref_bpm - m * up["bpm"]) / ref_bpm for m in (0.5, 1.0, 2.0))
    bpm_score = 100.0 * np.exp(-12.0 * (rel_bpm_err ** 2))

    tempogram_sim = _safe_cosine_sim(ref["tempogram_mean"], up["tempogram_mean"])
    tempogram_score = 100.0 * (tempogram_sim ** 1.5)

    rate_diff = abs(ref["onset_rate"] - up["onset_rate"]) / max(ref["onset_rate"], 1.0)
    density_score = 100.0 * np.exp(-1.5 * rate_diff)

    rhythm_score = float(np.clip(
        0.45 * bpm_score + 0.35 * tempogram_score + 0.20 * density_score,
        0.0, 100.0
    ))

    # =========================================================================
    # 3. TIMBRE & INSTRUMENTATION SCORE (30% weight)
    #    - 45% Normalized MFCC spectral envelope distance
    #    - 35% 7-Band Spectral Contrast (instrument texture across octaves)
    #    - 20% Brightness & Drum-to-Instrument mix balance
    # =========================================================================
    mfcc_diff = np.linalg.norm(
        (ref["mfcc_mean"] - up["mfcc_mean"]) / (ref["mfcc_std"] + 1.0)
    ) / np.sqrt(len(ref["mfcc_mean"]))
    mfcc_stat_score = 100.0 * np.exp(-0.55 * mfcc_diff)

    contrast_diff = np.linalg.norm(
        (ref["contrast_mean"] - up["contrast_mean"]) / (ref["contrast_std"] + 1.0)
    ) / np.sqrt(len(ref["contrast_mean"]))
    contrast_score = 100.0 * np.exp(-0.50 * contrast_diff)

    centroid_err = abs(ref["centroid_hz"] - up["centroid_hz"]) / max(ref["centroid_hz"], 500.0)
    mix_err = abs(ref["perc_ratio"] - up["perc_ratio"])
    balance_score = 100.0 * (0.5 * np.exp(-1.8 * centroid_err) + 0.5 * np.exp(-3.0 * mix_err))

    timbre_score = float(np.clip(
        0.45 * mfcc_stat_score + 0.35 * contrast_score + 0.20 * balance_score,
        0.0, 100.0
    ))

    # =========================================================================
    # WEIGHTED TOTAL & SINGLE CATEGORY
    # =========================================================================
    total_raw = float(0.35 * pitch_score + 0.35 * rhythm_score + 0.30 * timbre_score)

    if total_raw >= 80.0:
        category = "High Match"
    elif total_raw >= 65.0:
        category = "Close Match"
    elif total_raw >= 50.0:
        category = "Partial Match"
    else:
        category = "Low Match"

    return {
        "category": category,
        "measured": {
            "key": up["key"],
            "bpm": up["bpm"],
        },
        "scores": {
            "pitch": round(pitch_score, 1),
            "rhythm": round(rhythm_score, 1),
            "timbre": round(timbre_score, 1),
            "total": round(total_raw, 2),
            "total_raw": total_raw,
        },
    }