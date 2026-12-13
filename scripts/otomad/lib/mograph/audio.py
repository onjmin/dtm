"""音から動きの時刻を取る: 拍の格子・音の頭・声の大きさ（口の開き）。"""

from __future__ import annotations

import numpy as np


def beat_grid(bpm: float, offset: float, t0: float, t1: float, div: int = 1) -> list[float]:
    """offset（ある 1 拍目の時刻）から bpm の格子。div=2 で 8 分、div=0.5 で 2 拍ごと"""
    step = 60.0 / bpm / div
    k0 = int(np.ceil((t0 - offset) / step))
    out, k = [], k0
    while True:
        t = offset + k * step
        if t >= t1:
            break
        out.append(round(t, 5))
        k += 1
    return out


def bars(bpm: float, offset: float, t0: float, t1: float, beats_per_bar: int = 4) -> list[float]:
    return beat_grid(bpm, offset, t0, t1, div=1 / beats_per_bar)


def load_mono(path, sr=22050):
    import librosa

    y, _ = librosa.load(str(path), sr=sr, mono=True)
    return y, sr


def envelope(path, fps=60, sr=22050, smooth=0.04, floor_db=-45.0):
    """声の大きさを 0〜1 にした関数 f(t)（口の開き・字の揺れ用）"""
    y, sr = load_mono(path, sr)
    hop = int(sr / fps)
    n = len(y) // hop
    rms = np.sqrt(np.mean(y[: n * hop].reshape(n, hop) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms)
    top = np.percentile(db, 98)
    e = np.clip((db - floor_db) / max(1e-3, top - floor_db), 0, 1)
    k = max(1, int(smooth * fps))
    if k > 1:
        e = np.convolve(e, np.ones(k) / k, mode="same")

    def f(t):
        i = int(t * fps)
        return float(e[i]) if 0 <= i < len(e) else 0.0

    return f


def onsets(path, sr=22050, delta=0.08, band=None):
    """音の頭の時刻（ドラムの stem なら打ち）。band=(lo, hi) Hz で帯域を絞る（キックなら (30, 150)）"""
    import librosa

    y, sr = load_mono(path, sr)
    if band:
        S = np.abs(librosa.stft(y, n_fft=2048, hop_length=256))
        fr = librosa.fft_frequencies(sr=sr, n_fft=2048)
        m = (fr >= band[0]) & (fr <= band[1])
        env = librosa.onset.onset_strength(S=librosa.amplitude_to_db(S[m]), sr=sr, hop_length=256)
        fr_t = librosa.onset.onset_detect(onset_envelope=env, sr=sr, hop_length=256, delta=delta, units="time")
    else:
        fr_t = librosa.onset.onset_detect(y=y, sr=sr, hop_length=256, delta=delta, units="time")
    return [float(x) for x in fr_t]
