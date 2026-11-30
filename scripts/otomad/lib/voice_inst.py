"""声を楽器にする部品（サムソン × 2号式の build から切り出し）。

WORLD で分析した母音の芯を伸ばした「声のシンセ」（vsyn）、音節を切った1粒（chop）、子音の破裂の打楽器（burst）。
"""
import numpy as np
import pyworld
import soundfile as sf
from scipy.signal import resample_poly

FS = 44100
_W = {}


def world(path):
    if path not in _W:
        y, sr = sf.read(str(path), always_2d=True)
        y = y.mean(1).astype(np.float64)
        if sr != FS:
            y = resample_poly(y, FS, sr).astype(np.float64)
        f0, t = pyworld.harvest(y, FS, f0_floor=60, f0_ceil=800, frame_period=5.0)
        _W[path] = (f0, pyworld.cheaptrick(y, f0, t, FS), pyworld.d4c(y, f0, t, FS))
    return _W[path]


_R = {}


def raw(path):
    """素材の波形（FS・モノラル）。"""
    if path not in _R:
        y, sr = sf.read(str(path), always_2d=True)
        y = y.mean(1).astype(np.float64)
        _R[path] = resample_poly(y, FS, sr).astype(np.float64) if sr != FS else y
    return _R[path]


def stable_vowel(path, win=24):
    """有声で音高が一番平らな 120ms（母音の芯）。→ (sp, ap, スコア)"""
    f0, sp, ap = world(path)
    e = np.log(sp.sum(axis=1) + 1e-12)
    best = None
    for a in range(0, len(f0) - win):
        w = f0[a:a + win]
        if (w <= 0).any():
            continue
        s = float(np.std(np.log(w))) - 0.02 * float(e[a:a + win].mean())
        if best is None or s < best[0]:
            best = (s, a)
    s, a = best
    return sp[a:a + win], ap[a:a + win], s


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def vsyn(src, midi, dur, att=0.012, rel=0.05, bright=0.5):
    """母音の芯を往復で伸ばし、f0 を一定の音程にした「声のシンセ」1音。"""
    sp, ap, _ = src
    nf = max(4, int(dur * 200) + 1)
    k = len(sp)
    idx = np.array([(i % (2 * k - 2)) for i in range(nf)])
    idx = np.where(idx < k, idx, 2 * k - 2 - idx)
    f0 = np.full(nf, hz(midi)) * (1 + 0.003 * np.sin(np.arange(nf) / 200 * 2 * np.pi * 5.5))
    x = pyworld.synthesize(f0, sp[idx].copy(), np.clip(ap[idx] * bright, 0, 1), FS, 5.0)
    env = np.ones(len(x))
    a, r = int(att * FS), min(len(x) // 2, int(rel * FS))
    env[:a] = np.linspace(0, 1, a)
    env[-r:] = np.linspace(1, 0, r)
    return x * env


def chop(c, mi, midi, length):
    """音節 mi を子音頭から length 秒だけ切り、有声部の f0 を midi に揃えた1粒。"""
    f0, sp, ap = world(c["path"])
    m = c["snd"][mi]
    a = int(max(0, m["start"] - 0.005) * 200)
    b = min(len(f0), a + max(3, int(length * 200)))
    f = f0[a:b].copy()
    if midi is not None:
        f[f > 0] = hz(midi)
    x = pyworld.synthesize(f, sp[a:b].copy(), ap[a:b].copy(), FS, 5.0)
    r = min(len(x) // 2, int(0.03 * FS))
    x[-r:] *= np.linspace(1, 0, r)
    x[:64] *= np.linspace(0, 1, 64)
    return x


def burst(c, mi, length=0.07):
    """子音の破裂（打楽器）。高域だけ残す。"""
    x = chop(c, mi, None, length)
    x = x - np.convolve(x, np.ones(9) / 9, mode="same")
    return x * np.exp(-np.arange(len(x)) / (0.02 * FS))


def place(buf, x, t, g=1.0):
    a = int(t * FS)
    m = min(len(x), len(buf) - a)
    if m > 0:
        buf[a:a + m] += g * x[:m]


def near(pc_midi, lo=57, hi=69):
    m = pc_midi
    while m < lo:
        m += 12
    while m > hi:
        m -= 12
    return m


# --- 人の rpp の置き方（OTOMAD_DOCS/research/rpp-human-placement.md） ---


def shift(path, start, semis, length, stretch=1.0):
    """start 秒から切った声を、抑揚を残したまま semis 半音ずらす（REAPER の音程を保つ半音ずらし）。
    stretch>1 は高さを変えずに長さだけ伸ばす（人の rpp の playrate<1 の使い方）。フェードは掛けない。"""
    if abs(semis) < 1e-6 and abs(stretch - 1) < 1e-6:
        # 高さも長さも変えない粒（打楽器の役）は WORLD を通さず素のまま切る（立ち上がりを丸めない）
        y = raw(path)
        a = int(max(0.0, start) * FS)
        return y[a:a + int(length * FS)].copy()
    f0, sp, ap = world(path)
    a = int(max(0.0, start) * 200)
    nf = max(3, int(length * 200) + 1)
    idx = np.minimum(a + (np.arange(nf) / stretch).astype(int), len(f0) - 1)
    f = f0[idx] * 2 ** (semis / 12)
    return pyworld.synthesize(f, sp[idx].copy(), ap[idx].copy(), FS, 5.0)


def slice_pitch(path, start, length=0.15):
    """切り抜きの有声部の f0 の中央値（MIDI 番号）。半音ずらしの基準にする。"""
    f0, _, _ = world(path)
    a = int(max(0.0, start) * 200)
    v = f0[a:a + max(3, int(length * 200))]
    v = v[v > 0]
    if not len(v):
        raise ValueError(f"有声部が無い: {path} @ {start}")
    return 69 + 12 * float(np.log2(np.median(v) / 440))


class Role:
    """1つの役（旋律・3度下・和音の1声・低音）。人の rpp と同じく、切り抜き・ゲート・フェード・音量を最後まで固定する。
    1粒ずつ音量や位置を揺らさない。強弱はトラック（この役の bus）の音量で付ける。"""

    def __init__(self, path, start, gate=1.0, fade_in=0.01, fade_out=0.01, gain=1.0, base=None):
        # フェード 10/10ms は REAPER の初期値。配布 rpp 7人中4人がそのまま使っていた。
        self.path, self.start, self.gate, self.gain = path, start, gate, gain
        self.fi, self.fo = fade_in, fade_out
        self.base = slice_pitch(path, start) if base is None else base
        self._cache = {}

    def note(self, midi, dur, src_len=None):
        """長さ dur（次の粒までの間）の1粒。src_len より長い音は高さを変えずに引き伸ばす。"""
        key = (round(midi, 2), round(dur, 4))
        if key not in self._cache:
            L = dur * self.gate
            st = 1.0 if src_len is None or L <= src_len else L / src_len
            x = shift(self.path, self.start, midi - self.base, L, st)[: int(L * FS)]
            a, r = min(len(x), int(self.fi * FS)), min(len(x), int(self.fo * FS))
            if a:
                x[:a] *= np.linspace(0, 1, a)
            if r:
                x[-r:] *= np.linspace(1, 0, r)
            self._cache[key] = x * self.gain
        return self._cache[key]

    def put(self, buf, t, midi, dur, src_len=None):
        place(buf, self.note(midi, dur, src_len), t)


MAJOR = (0, 2, 4, 5, 7, 9, 11)
MINOR = (0, 2, 3, 5, 7, 8, 10)


def diatonic(m, steps, tonic=0, scale=MAJOR):
    """m を音階の上で steps 度ぶん動かす（-2 で3度下）。音階外の音は近い音階音に寄せてから動かす。"""
    pcs = {(tonic + s) % 12 for s in scale}
    ladder = [k for k in range(0, 128) if k % 12 in pcs]
    i = min(range(len(ladder)), key=lambda k: (abs(ladder[k] - m), ladder[k]))
    return ladder[max(0, min(len(ladder) - 1, i + steps))]


def triad(root, tonic=0, scale=MAJOR):
    """根音・3度・5度（和音の3声を3つの役に分けて鳴らす）。"""
    return [root, diatonic(root, 2, tonic, scale), diatonic(root, 4, tonic, scale)]


def octave_bass(root, t0, eighth, n=8, drop=24):
    """根音の drop 半音下から、8分でオクターブを行き来する低音 → [(時刻, midi, 長さ)]。"""
    lo = root - drop
    return [(t0 + k * eighth, lo + (12 if k % 2 else 0), eighth) for k in range(n)]


def fit_range(notes, lo, hi):
    """旋律全体を1つのオクターブ量だけ動かして lo..hi に寄せる。1音ずつ折り返さない（音域を潰さない）。"""
    if not notes:
        return []
    mn, mx = min(notes), max(notes)
    best = min(range(-4, 5), key=lambda o: max(0, lo - (mn + 12 * o)) + max(0, (mx + 12 * o) - hi) + abs((mn + mx) / 2 + 12 * o - (lo + hi) / 2) / 100)
    return [m + 12 * best for m in notes]
