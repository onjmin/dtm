"""役ごとの「素材の選び方・切り方・加工」の型（人の rpp の実測、OTOMAD_DOCS/research/rpp-human-placement.md 12-01 2回目）。

使い方:
    start, length = pick_cut(path, "bass")          # 役に合う所を素材から探す
    role = voice_inst.Role(path, start, ...)       # 1トラック1切り抜きで置く
    ... role.put(bus, t, midi, dur) ...
    out = TRACK_FX["bass"](bus)                    # 加工はトラック（bus）ごとにまとめて掛ける

役: kick / snare / hat / bass / chord / lead
- 音程の役（lead・chord・bass）は周期的な所、打楽器の役（kick・snare・hat）は雑音的・短い所を選ぶ。
- lead・bass は立ち上がりを捨てて伸びの途中、kick・chord は立ち上がりごと、hat は雑音の途中を短く切る。
"""
import numpy as np
from scipy.signal import butter, sosfilt

import voice_inst as vi

FS = vi.FS

# 役ごとの切り抜きの長さ（人の rpp の中央値、ms）と、どこを取るか
CUT = {
    "lead": dict(ms=110, where="sustain", tonal=True),
    "chord": dict(ms=365, where="onset", tonal=True),
    "bass": dict(ms=140, where="sustain", tonal=True),
    "kick": dict(ms=130, where="onset", tonal=False),
    "snare": dict(ms=200, where="onset", tonal=False),
    "hat": dict(ms=88, where="sustain", tonal=False),
}


# 素材が役に合わないときに高さで寄せる量（半音）。声のキックは 12 下げないと 200Hz 以下が 2 割しか残らない（下げて 9 割）。
SEMIS = {"kick": -12}


def _load(path):
    import soundfile as sf
    from scipy.signal import resample_poly

    y, sr = sf.read(str(path), always_2d=True)
    y = y.mean(1)
    if sr != FS:
        y = resample_poly(y, FS, sr)
    return y.astype(np.float64)


def _frames(y, hop):
    n = len(y) // hop
    return y[: n * hop].reshape(n, hop)


def character(seg):
    """切り抜きの性質: 周期性（0〜1）・雑音度（spectral flatness）・重心 Hz・音量 dB。"""
    x = seg - seg.mean()
    n = len(x)
    if n < 512:
        return dict(periodicity=0.0, flatness=1.0, centroid=0.0, db=-120.0)
    r = np.fft.irfft(np.abs(np.fft.rfft(x, 2 * n)) ** 2)[:n]
    r = r / max(r[0], 1e-12) * n / np.maximum(1, n - np.arange(n))
    a, b = FS // 1100, min(n // 2, FS // 50)
    per = float(min(1.0, r[a:b].max())) if b > a + 2 else 0.0
    m = 1 << int(np.log2(min(n, 8192)))
    p = np.abs(np.fft.rfft(x[:m] * np.hanning(m))) ** 2 + 1e-18
    f = np.fft.rfftfreq(m, 1 / FS)
    return dict(periodicity=per, flatness=float(np.exp(np.mean(np.log(p))) / np.mean(p)),
                centroid=float((f * p).sum() / p.sum()), db=float(10 * np.log10(np.mean(x ** 2) + 1e-12)))


def pick_cut(path, role, search=None):
    """素材から役に合う切り抜きを探す → (開始秒, 長さ秒)。
    tonal の役は周期性の高い所、打楽器の役は雑音度・重心で選ぶ。onset は立ち上がりの直前から、sustain は立ち上がりの 30ms 以上後から。"""
    spec = CUT[role]
    y = _load(path)
    if search:
        a0, b0 = int(search[0] * FS), int(search[1] * FS)
        y = y[a0:b0]
    else:
        a0 = 0
    L = int(spec["ms"] / 1000 * FS)
    hop = int(0.005 * FS)
    e = 10 * np.log10(np.mean(_frames(y, hop) ** 2, axis=1) + 1e-12)
    loud = e.max() - 30
    ons = [i for i in range(10, len(e)) if e[i] > loud and e[i] - e[i - 10:i].min() > 9]
    cands = []
    if spec["where"] == "onset":
        cands = [max(0, (i - 2) * hop) for i in ons]
    else:
        step = hop * 2
        cands = [s for s in range(0, len(y) - L, step)
                 if e[s // hop] > loud and all(not (0 <= s - o * hop < int(0.03 * FS)) for o in ons)]
    best, bs = None, -1e9
    for s in cands:
        seg = y[s:s + L]
        if len(seg) < L:
            continue
        c = character(seg)
        if c["db"] < loud - 10:
            continue
        if role in ("lead", "chord", "bass"):
            score = 3 * c["periodicity"] - c["flatness"] + (0.5 if role == "bass" and c["centroid"] < 900 else 0)
        elif role == "kick":
            score = -c["centroid"] / 1000 + 0.5 * (c["db"] - loud) / 10
        elif role == "hat":
            score = 2 * c["flatness"] - abs(c["centroid"] - 4100) / 4000 - c["periodicity"]  # 人のハットの切り抜きは重心 4.1 kHz
        else:  # snare
            score = c["flatness"] + min(c["centroid"], 3000) / 3000 - abs(c["centroid"] - 2300) / 3000
        if score > bs:
            best, bs = s, score
    if best is None:
        raise ValueError(f"{role} に合う所が無い: {path}")
    return (a0 + best) / FS, L / FS


# --- 加工（トラックに掛ける） ---

def _sos(kind, f, order=4):
    return butter(order, f, btype=kind, fs=FS, output="sos")


def lowpass(x, f):
    return sosfilt(_sos("lowpass", f), x)


def highpass(x, f):
    return sosfilt(_sos("highpass", f), x)


def bandpass(x, lo, hi):
    return sosfilt(_sos("bandpass", [lo, hi], 2), x)


def drive(x, db):
    """歪み（tanh）。入力を db だけ持ち上げて丸め、元の大きさ近くへ戻す。"""
    g = 10 ** (db / 20)
    pk = np.abs(x).max() + 1e-12
    return np.tanh(x / pk * g) / np.tanh(g) * pk


def transient(x, amount=6.0):
    """アタック強調（BitterSweet 相当）。速い包絡と遅い包絡の差のぶんだけ頭を持ち上げる。"""
    a = np.abs(x)
    fast = sosfilt(_sos("lowpass", 400, 1), a)
    slow = sosfilt(_sos("lowpass", 25, 1), a)
    g = 1 + amount * np.clip((fast - slow) / (slow + 1e-4), 0, 1)
    return x * g


def compress(x, thr_db=-18, ratio=4.0, att=0.005, rel=0.08):
    env = np.abs(x)
    out = np.empty_like(env)
    aa, rr = np.exp(-1 / (att * FS)), np.exp(-1 / (rel * FS))
    v = 0.0
    for i, s in enumerate(env):
        v = aa * v + (1 - aa) * s if s > v else rr * v + (1 - rr) * s
        out[i] = v
    db = 20 * np.log10(out + 1e-9)
    gr = np.where(db > thr_db, (thr_db - db) * (1 - 1 / ratio), 0.0)
    return x * 10 ** (gr / 20)


def limit(x, ceil=0.9):
    pk = np.abs(x).max()
    return x if pk <= ceil else np.tanh(x / pk * 1.5) / np.tanh(1.5) * ceil


def chorus(x, depth_ms=4.0, rate=0.8, mix=0.5, phase=0.0):
    n = np.arange(len(x))
    d = (depth_ms / 2 * (1 + np.sin(2 * np.pi * rate * n / FS + phase)) + 8) / 1000 * FS
    idx = np.clip(n - d, 0, len(x) - 1)
    lo = idx.astype(int)
    fr = idx - lo
    hi = np.minimum(lo + 1, len(x) - 1)
    wet = x[lo] * (1 - fr) + x[hi] * fr
    return (1 - mix) * x + mix * wet


def reverb(x, sec=1.2, mix=0.25, seed=7):
    """指数で減る雑音を響きにした簡単な残響（畳み込み）。"""
    rng = np.random.default_rng(seed)
    n = int(sec * FS)
    ir = rng.standard_normal(n) * np.exp(-6.9 * np.arange(n) / n)
    ir = lowpass(ir, 6000)
    ir /= np.sqrt((ir ** 2).sum())
    from scipy.signal import fftconvolve

    wet = fftconvolve(x, ir)[: len(x)]
    return (1 - mix) * x + mix * wet


def widen(x, ms=12.0, amount=0.6):
    """左右の広がり（Haas）→ (n, 2)。中央は残し、片側を少し遅らせて足す。"""
    d = int(ms / 1000 * FS)
    y = np.concatenate([np.zeros(d), x[:-d]]) if d else x
    side = amount * (x - y) / 2
    return np.stack([x + side, x - side], axis=1)


def mono2(x):
    return np.stack([x, x], axis=1)


# 役ごとの型（人の rpp で多かった組み合わせ）。返り値は (n, 2)。
TRACK_FX = {
    # クリック・破裂の頭を、ローパス＋歪み＋アタック強調＋リミッターでキックにする
    "kick": lambda x: mono2(limit(transient(drive(lowpass(x, 180), 12), 6))),
    # 雑音の中ほど（2.3 kHz）を残し、歪みを少し、左右へ
    "snare": lambda x: widen(limit(drive(bandpass(x, 300, 8000), 6)), 8, 0.4),
    # 高い所だけ残す EQ と広がり
    "hat": lambda x: widen(highpass(x, 3000), 10, 0.8),
    # 歪み＋圧縮、上の倍音にだけコーラス。低い所は真ん中
    "bass": lambda x: _bass(x),
    # コーラス＋残響
    "chord": lambda x: np.stack([reverb(chorus(x, phase=0.0), 1.4, 0.3), reverb(chorus(x, phase=np.pi / 2), 1.4, 0.3, seed=11)], axis=1),
    # EQ（こもりを抜く）＋コーラスで広げる
    "lead": lambda x: np.stack([chorus(highpass(x, 150), 3, 0.6, 0.35), chorus(highpass(x, 150), 3, 0.6, 0.35, np.pi)], axis=1),
}


def _bass(x):
    y = compress(drive(x, 10), -20, 4)
    low = lowpass(y, 200)
    high = y - low
    return np.stack([low + chorus(high, phase=0.0), low + chorus(high, phase=np.pi)], axis=1)
