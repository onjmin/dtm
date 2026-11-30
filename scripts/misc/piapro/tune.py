"""音符だけの JSON に調声を付ける（PIT・DYN・BRE・BRI と音符ごとの表情）。

python scripts/misc/piapro/tune.py in.json out.json [--seed 1]

手でやる調声の定番を規則にしたもの。量は既定の倍率（tune の A）を掛けた後のもの。
- 句（休符で区切る）の頭: 下からしゃくる（−0.4〜−0.6 半音 → わずかに上へ抜けて 0）。エンジンのベンドは切る
- 句の中の上行: 着地の直後に小さく上へ行き過ぎて戻る。下行: 少し沈んで戻る
- 句の終わり: 語尾を下げる（長い音は −0.75 半音、短い音は −0.35 半音）
- 長い音: PIT でビブラートを描く（遅れて入り、深さを上げる、±0.4〜0.6 半音、5.6→6.0Hz、揺らぎあり）。
  エンジンのビブラートは深さの曲線が効かないため使わない
- 強弱: 句ごとに山なり（高い音ほど強く、DYN 52〜88）、句末の長い音はしぼる。強拍に小さなアクセント
- 息: 句末の後半で BRE を上げて抜く。明るさ: 句の最高音へ BRI を少し上げる
"""
import argparse
import json
import math
import random

TPQ = 480
PBS = 6  # PIT の幅 ±6 半音（1 半音 = 8192/6）
UNIT = 8192 / PBS


def ms_to_tick(ms, bpm):
    return ms / 1000 * bpm / 60 * TPQ


def phrases(notes, bpm):
    out, cur = [], [0]
    gap = ms_to_tick(120, bpm)
    for i in range(1, len(notes)):
        p = notes[i - 1]
        if notes[i]["tick"] - (p["tick"] + p["dur"]) >= gap:
            out.append(cur)
            cur = []
        cur.append(i)
    out.append(cur)
    return out


def ease(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def tune(song, seed=1, amt=None):
    """amt: 各技法の強さの倍率 {"scoop","over","fall","vib","dyn","bre"}。
    既定は採点モデル（audiobox-aesthetics）で調声なし・倍率1と比べて決めた（2026-11-30、README）。"""
    A = {"scoop": 0.5, "over": 0.5, "fall": 0.5, "vib": 1.4, "dyn": 2.0, "bre": 1.5, **(amt or {})}
    rnd = random.Random(seed)
    bpm = song["bpm"]
    notes = [dict(n) for n in sorted(song["notes"], key=lambda n: n["tick"])]
    T = lambda ms: ms_to_tick(ms, bpm)  # noqa: E731
    end = max(n["tick"] + n["dur"] for n in notes)
    pit = [0.0] * (end + 1)  # 半音
    dyn = [64.0] * (end + 1)
    bre = [0.0] * (end + 1)
    bri = [64.0] * (end + 1)

    def add(arr, a, b, f):
        a, b = max(0, int(a)), min(end, int(b))
        for t in range(a, b):
            arr[t] += f(t)

    for ph in phrases(notes, bpm):
        pn = [notes[i] for i in ph]
        lo, hi = min(n["midi"] for n in pn), max(n["midi"] for n in pn)
        p_start, p_end = pn[0]["tick"], pn[-1]["tick"] + pn[-1]["dur"]
        span = max(1, p_end - p_start)
        for k, n in enumerate(pn):
            t0, d = n["tick"], n["dur"]
            t1 = t0 + d
            dur_ms = d / TPQ * 60 / bpm * 1000
            first, last = k == 0, k == len(pn) - 1
            prev = pn[k - 1] if k else None
            iv = n["midi"] - prev["midi"] if prev else 0

            # --- 音符の表情（エンジン側） ---
            n.setdefault("vel", 90 if dur_ms < 150 else (56 if first and dur_ms > 400 else 64))
            n.setdefault("bend_dep", 0 if first else 8)
            n.setdefault("decay", 40 if dur_ms > 500 else 50)
            n.setdefault("accent", 60 if t0 % (TPQ * 4) == 0 else 50)

            # --- PIT ---
            if first:
                depth = A["scoop"] * (0.8 + 0.4 * (n["midi"] - lo) / max(1, hi - lo))
                L = T(min(110, dur_ms * 0.5))
                add(pit, t0, t0 + L * 1.6, lambda t: (
                    -depth * (1 - ease((t - t0) / L)) + 0.06 * math.sin(math.pi * min(1, max(0, (t - t0 - L * 0.6) / L)))
                ))
            elif iv >= 2:
                a = A["over"] * min(0.22, 0.06 * iv)
                L = T(min(130, dur_ms * 0.6))
                add(pit, t0, t0 + L, lambda t: a * math.sin(math.pi * (t - t0) / L))
            elif iv <= -3:
                a = A["over"] * min(0.18, 0.04 * -iv)
                L = T(min(120, dur_ms * 0.6))
                add(pit, t0, t0 + L, lambda t: -a * math.sin(math.pi * (t - t0) / L))

            fall_len = 0
            if last:
                fall, fall_len = (1.5, T(110)) if dur_ms >= 300 else (0.7, T(60))
                fall *= A["fall"]
                fs = t1 - fall_len
                add(pit, fs, t1, lambda t: -fall * ease((t - fs) / fall_len) ** 1.5)

            if dur_ms >= 450:
                onset = t0 + max(T(200), d * (0.35 if last else 0.4))
                v_end = t1 - fall_len
                fade = T(260)
                depth = A["vib"] * (0.40 if last else 0.30) * (1 + rnd.uniform(-0.12, 0.12))
                r0 = 5.6 + rnd.uniform(-0.2, 0.2)
                phase = 0.0
                prev_t = onset
                for t in range(int(onset), int(v_end)):
                    x = (t - onset) / max(1, v_end - onset)
                    rate = r0 + 0.4 * x
                    phase += 2 * math.pi * rate * (t - prev_t) / TPQ * 60 / bpm
                    prev_t = t
                    env = ease((t - onset) / fade) * (1 - ease((t - (v_end - T(40))) / T(40)))
                    if 0 <= t <= end:
                        pit[t] += depth * env * math.sin(phase)

            # --- DYN: 句の山なり＋高さ＋句末のしぼり ---
            hgt = (n["midi"] - lo) / max(1, hi - lo)

            def dyn_f(t, t0=t0, d=d, last=last, hgt=hgt, dur_ms=dur_ms):
                pos = (t - p_start) / span
                v = -6 + 10 * math.sin(math.pi * min(1, pos * 1.15)) + 8 * hgt
                if dur_ms > 600 and not last:
                    v += 5 * (t - t0) / d
                if last:
                    v -= 14 * ease(((t - t0) / d - 0.45) / 0.55)
                if t0 % (TPQ * 4) == 0 and t - t0 < T(60):
                    v += 3
                return v * A["dyn"]

            add(dyn, t0, t1, dyn_f)
            if last:
                add(bre, t0 + d * 0.5, t1, lambda t, t0=t0, d=d: A["bre"] * 38 * ease(((t - t0) / d - 0.5) / 0.5))
            if n["midi"] == hi:
                add(bri, t0, t1, lambda t: 8)

    def events(arr, step, scale, lo, hi, rest):
        """step tick ごとに量子化し、値が変わった所だけ点にする（PIT 等は次の点まで値を保つ）。"""
        out, last = [], None
        for t in range(0, end + 1, step):
            v = max(lo, min(hi, round(arr[t] * scale)))
            if v != last:
                out.append([t, v])
                last = v
        out.append([end, rest])
        return out

    params = {
        "PBS": [[0, PBS]],
        "PIT": events(pit, 5, UNIT, -8192, 8191, 0),
        "DYN": events(dyn, 10, 1, 0, 127, 64),
        "BRE": events(bre, 20, 1, 0, 127, 0),
        "BRI": events(bri, 20, 1, 0, 127, 64),
    }
    return {**song, "notes": notes, "params": params}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("inp")
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    s = tune(json.load(open(a.inp, encoding="utf-8")), a.seed)
    json.dump(s, open(a.out, "w", encoding="utf-8"), ensure_ascii=False)
    print({k: len(v) for k, v in s["params"].items()})
