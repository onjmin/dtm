"""ピアプロの書き出しの後で音高だけ描き直す（Melodyne でやる手直しの代わり）。WORLD で分けて F0 だけ替えて合成し直す。
python -I worldfix.py in.wav song.json out.wav [--width 4.5] [--over 0.12] [--null]
song.json は render.py に渡したもの（tick 0 = wav の 0 秒）。音の境目の前後だけ、前後の台の高さをつなぐ速い S 字に置き換える。
ピアプロは音符の設定だけだと隣の音へ 30〜60ms かけて移る。V4X の歌ってみた 6 曲は 2度で 12〜29ms（12-05 実測）。
--null は F0 を替えずに合成し直すだけ（WORLD を通したことによる音の劣化を測る対照）。"""
import argparse
import json

import numpy as np
import pyworld as pw
import soundfile as sf

FP = 5.0  # ms


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inp")
    ap.add_argument("song")
    ap.add_argument("out")
    ap.add_argument("--width", type=float, default=6.0, help="S 字の幅 ms（10→90% はこの約 4.4 倍）")
    ap.add_argument("--over", type=float, default=0.12, help="着いた所の行き過ぎ（音程に対する割合）")
    ap.add_argument("--null", action="store_true")
    a = ap.parse_args()

    x, sr = sf.read(a.inp, always_2d=True)
    mono = x.mean(1).astype(np.float64)
    f0, t = pw.harvest(mono, sr, f0_floor=150, f0_ceil=1100, frame_period=FP)
    f0 = pw.stonemask(mono, f0, t, sr)
    sp = pw.cheaptrick(mono, f0, t, sr)
    ap_ = pw.d4c(mono, f0, t, sr)
    if a.null:
        return write(a.out, pw.synthesize(f0, sp, ap_, sr, FP), x, sr)

    song = json.load(open(a.song, encoding="utf-8"))
    sec = lambda tk: tk / 480 * 60 / song["bpm"]  # noqa: E731
    ns = sorted([n for n in song["notes"] if n.get("ph") not in ("Sil", "br1", "br2", "br3", "br4", "br5") and n.get("lyric") != "っ"],
                key=lambda n: n["tick"])
    v = f0 > 0
    m = np.where(v, 12 * np.log2(np.maximum(f0, 1) / 440) + 69, np.nan)

    # 書き出しの遅れ: 音符の高さと 0.5 半音以内に入るフレームが一番多くなるずらしを探す
    def hits(lag):
        c = 0
        for n in ns:
            i0, i1 = int((sec(n["tick"]) + lag) * 1000 / FP), int((sec(n["tick"] + n["dur"]) + lag) * 1000 / FP)
            seg = m[max(0, i0):max(0, i1)]
            c += np.sum(np.abs(seg - n["midi"]) < 0.5)
        return c
    lag = max(np.arange(-0.06, 0.061, 0.005), key=hits)

    fr = lambda s: int(round((s + lag) * 1000 / FP))  # noqa: E731
    m2 = m.copy()
    done = 0
    for p, q in zip(ns, ns[1:]):
        if q["tick"] - (p["tick"] + p["dur"]) > 20:
            continue
        tb = sec(q["tick"])
        a0, a1 = fr(tb - 0.14), fr(tb - 0.08)
        b0, b1 = fr(tb + 0.11), fr(tb + 0.17)
        if a0 < 0 or b1 >= len(m):
            continue
        pv, qv = m[a0:a1], m[b0:b1]
        if np.isnan(pv).mean() > 0.5 or np.isnan(qv).mean() > 0.5:
            continue
        lo_, hi_ = float(np.nanmedian(pv)), float(np.nanmedian(qv))
        iv = hi_ - lo_
        if abs(iv) < 0.5 or abs(iv - (q["midi"] - p["midi"])) > 1.0:  # 測った高さが譜面と食い違う所は触らない
            continue
        w0, w1 = fr(tb - 0.09), fr(tb + 0.11)
        seg = m[w0:w1]
        if np.isnan(seg).mean() > 0.3:  # 子音で声が切れている所は合成し直すと崩れるので触らない
            continue
        mid = (lo_ + hi_) / 2
        cr = np.where(np.diff(np.sign(np.nan_to_num(seg, nan=lo_) - mid)) != 0)[0]
        tc = (w0 + (cr[0] if len(cr) else (w1 - w0) // 2)) * FP / 1000 - lag
        tc = min(max(tc, tb - 0.02), tb + 0.015)  # 母音の頭の前後に寄せる
        ii = np.arange(w0, w1)
        ts = ii * FP / 1000 - lag
        dt = (ts - tc) * 1000
        new = lo_ + iv * (1 / (1 + np.exp(-dt / a.width)))
        new += a.over * iv * np.where(dt > 0, (dt / 25) * np.exp(1 - dt / 25), 0)
        # 窓の端 20ms でなじませる
        wgt = np.clip(np.minimum((ts - (tb - 0.09)) / 0.02, ((tb + 0.11) - ts) / 0.02), 0, 1)
        ok = ~np.isnan(seg)
        m2[ii[ok]] = (1 - wgt[ok]) * seg[ok] + wgt[ok] * new[ok]
        done += 1
    f02 = np.where(v, 440 * 2 ** ((np.nan_to_num(m2) - 69) / 12), 0)
    y = pw.synthesize(f02, sp, ap_, sr, FP)
    print("ずらし %.0f ms / 直した境目 %d / 音符 %d" % (lag * 1000, done, len(ns)))
    write(a.out, y, x, sr)


def write(out, y, x, sr):
    y = np.pad(y, (0, max(0, len(x) - len(y))))[:len(x)]
    sf.write(out, np.stack([y, y], 1).astype(np.float32), sr, subtype="FLOAT")


if __name__ == "__main__":
    main()
