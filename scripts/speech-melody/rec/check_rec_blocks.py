"""実時間で録った wav に、音声ブロック（128 サンプル）の取りこぼしが無いかを調べる。

取りこぼしがあると、波形がブロックの境目で段差になり、「プツッ」という破裂音になる
（2026-11 の「華麗な華麗な華麗なカレイ」1:35。歌の母音の途中で 0.7 フルスケールの段差）。
ミックスに入れる前に、録った wav を 1 本ずつこれに通す。

見るもの:
  1. 段差の位置。大きい段差（波形の折れ）のうち、ファイル頭から数えて 128 の倍数に
     乗っているものを数える。ふつうの音（子音の立ち上がりなど）は 128 分の 1 しか乗らない。
  2. 合図の間隔（--bpm と --cue を付けたとき）。小節頭の合図の間隔が、128 サンプルの
     倍数だけ短い・長い小節を数える。ずれが次の小節で打ち消されるもの（+1 ブロック → −1 ブロック）は、
     合図が 1 回だけ 1 ブロック遅れて鳴っただけで、音は欠けていない。注意として出すだけにする。

  python -B check_rec_blocks.py voice_t0.wav
  python -B check_rec_blocks.py voice_t0.wav --bpm 142 --cue 0     # 左チャンネルに小節頭の合図
終了コード: 取りこぼしが見つかれば 1。
"""
import argparse
import sys

import numpy as np
import soundfile as sf

BLOCK = 128


def steps_on_boundary(v, sr):
    """大きい折れ（2 階の差）の位置と、そのうちブロックの境目に乗っている数。"""
    d1 = np.abs(np.diff(v))
    d2 = np.abs(np.diff(v, n=2))
    pk = float(np.abs(v).max())
    if pk < 1e-4:
        return [], []
    idx = np.nonzero(d2 > 0.2 * pk)[0]
    hits = []
    for i in idx:
        if not hits or i - hits[-1] > 2 * BLOCK:
            hits.append(int(i))
    on, off = [], []
    for h in hits:
        k = h - 2 + int(np.argmax(d1[max(0, h - 2):h + 3])) + 1      # 段差のすぐ後のサンプル
        (on if k % BLOCK == 0 else off).append(k)
    return on, off


def cue_intervals(c, sr, bpm):
    """合図の間隔の、決まった長さからのずれ（サンプル）。"""
    bar = 60.0 / bpm * 4 * sr
    c = np.abs(c)
    thr = 0.3 * float(c.max())
    if thr <= 0:
        return np.array([])
    on = []
    i = int(np.argmax(c > thr))
    while i < len(c) - 10:
        on.append(i)
        a = int(i + bar - 0.06 * sr)
        seg = c[a:a + int(0.12 * sr)]
        if len(seg) == 0 or seg.max() < thr * 0.5:
            break
        i = a + int(np.argmax(seg > thr))
    return np.diff(np.array(on)) - bar


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wav", nargs="+")
    ap.add_argument("--bpm", type=float)
    ap.add_argument("--cue", type=int, help="小節頭の合図が入っているチャンネル（0 始まり）")
    a = ap.parse_args()
    bad = False
    for path in a.wav:
        x, sr = sf.read(path, always_2d=True)
        print(f"{path}  ({sr} Hz, {len(x) / sr:.1f} s, {x.shape[1]} ch)")
        for ch in range(x.shape[1]):
            if a.cue is not None and ch == a.cue:
                continue
            on, off = steps_on_boundary(x[:, ch], sr)
            n = len(on) + len(off)
            # 偶然なら 128 分の 1。2 つ以上、かつ全体の 1 割を超えて境目に乗っていたら取りこぼし
            hit = len(on) >= 2 and len(on) > 0.1 * n
            bad |= hit
            print(f"  ch{ch}: 大きい段差 {n} か所、うちブロックの境目 {len(on)} か所 {'← 取りこぼし' if hit else ''}")
            for k in on[:20]:
                print(f"     {k / sr:8.3f} s")
        if a.bpm and a.cue is not None:
            dev = cue_intervals(x[:, a.cue], sr, a.bpm)
            off_all = [(j, int(round(d))) for j, d in enumerate(dev) if abs(d) > BLOCK * 0.5]
            late, skip = [], set()
            for j, d in off_all:      # 次の小節で打ち消されるずれ＝合図が 1 回遅れただけ
                if j not in skip and j + 1 < len(dev) and abs(d + dev[j + 1]) < BLOCK * 0.25:
                    late.append(j + 1)
                    skip |= {j, j + 1}
            off_bars = [(j, d) for j, d in off_all if j not in skip]
            bad |= bool(off_bars)
            print(f"  合図: {len(dev)} 小節のうち、間隔が欠けた・増えた小節 {len(off_bars)} {'← 取りこぼし' if off_bars else ''}"
                  f" / 合図が 1 ブロック遅れた小節 {len(late)}（音は欠けていない）")
            for j, d in off_bars[:20]:
                print(f"     {j} 小節目: {d:+d} サンプル（{d / sr * 1000:+.1f} ms、{d / BLOCK:+.1f} ブロック）")
    print("NG: ブロックの取りこぼしがある。録り直す" if bad else "OK: 取りこぼしは見つからない")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
