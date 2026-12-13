"""音符だけの JSON に調声を付ける（音符・発音記号の手直しと PIT・DYN・BRE・BRI）。

python scripts/misc/piapro/tune.py in.json out.json [--seed 1]

量は手本の調声済み VSQX（ミク V4X の日本語曲1本の調声版と調声なし版の組み）を
measure.py で測り、同じ曲に付けた結果が手本の値に揃うように決めた（2026-11-30）。
PIT（手本の値）
- 句頭はしゃくる（頭 60ms で −0.7 半音前後）。同じ高さの連続も 2 割は軽く
- 上がる移りは遅れて着く: 音程差の 35% 下から 110ms で着く。跳躍はほぼ全部、2度上行は 6 割
- 下がる移り: 前の音の終わり 50ms で次へ 25% 先に動き、着いた所で少し沈む。跳躍は上から着く
- 移りの前に逆へ振れる動き・語尾を下げる動きは手本に無いので入れない（fall は既定 0）
- 長い音のビブラート: 音の 15% から入り、幅 35 セント前後・約 6Hz。中くらいの音はごく浅く
- 微細な揺れ（10Hz 未満、±4 セント）を全体に
DYN: 句頭と句末が句の中より強い（絞らない）。拍の強さで音ごとに起伏、句の中の幅は 25〜30
音符・発音記号: 後ろの母音を遅らせる（「ない」「あい」）、破裂音の子音を短く（VEL）。
母音消し（devoice）と語尾の息（tail）は調声講座の技法だが手本には無く、既定では切ってある。
"""
import argparse
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kana_ph  # noqa: E402

TPQ = 480
PBS = 6  # PIT の幅 ±6 半音（1 半音 = 8192/6）
UNIT = 8192 / PBS
VOICELESS = {"k", "k'", "s", "S", "t", "tS", "ts", "h", "C", "p\\", "p\\'", "p", "p'"}
PLOSIVE = {"k", "k'", "g", "g'", "t", "d", "p", "p'", "b", "b'", "ts", "tS", "dz", "dZ"}
SOFT = {"m", "m'", "n", "J", "w", "j", "h", "C", "4", "4'"}
TAIL_BREATH = {"a": "h", "e": "h", "o": "h", "i": "C", "M": "p\\"}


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


def split_ph(ph):
    p = ph.split()
    return (p[0] if len(p) > 1 else ""), p[-1]


def edit_notes(notes, bpm, on=None):
    on = {"devoice": 1, "delay": 1, "vel": 1, **(on or {})}
    """音符と発音記号の手直し（母音消し・後ろの母音の遅れ・子音の長さ）。語尾の息は最後に分ける。"""
    T = lambda ms: ms_to_tick(ms, bpm)  # noqa: E731
    ms = lambda d: d / TPQ * 60 / bpm * 1000  # noqa: E731
    for ph in phrases(notes, bpm):
        for k, i in enumerate(ph):
            n = notes[i]
            c, v = split_ph(n["ph"])
            nxt = notes[ph[k + 1]] if k + 1 < len(ph) else None
            # 母音消し
            if on["devoice"] and k and v in ("i", "M") and c in VOICELESS and ms(n["dur"]) <= 260 and "_0" not in n["ph"]:
                nc = split_ph(nxt["ph"])[0] if nxt else None
                if nxt is None or nc in VOICELESS:
                    n["ph"] = f"{c} {v}_0"
            # 後ろの母音を遅らせる（次が母音だけで、母音が変わる）
            if on["delay"] and nxt and nxt["ph"] in ("a", "i", "M", "e", "o") and nxt["ph"] != v and nxt["tick"] == n["tick"] + n["dur"]:
                sh = int(min(T(50), nxt["dur"] * 0.25))
                n["dur"] += sh
                nxt["tick"] += sh
                nxt["dur"] -= sh
            # 子音の長さ
            on_beat = n["tick"] % TPQ == 0
            if on["vel"] and "vel" not in n:
                if c in PLOSIVE and (ms(n["dur"]) < 200 or on_beat):
                    n["vel"] = 84
                elif c in SOFT and k == 0:
                    n["vel"] = 48
    return notes


def tail_breaths(notes, bpm, rng):
    """句末の長い音の最後 90ms を息の音素の音符に分ける。"""
    T = lambda ms: ms_to_tick(ms, bpm)  # noqa: E731
    out = []
    last_idx = {ph[-1] for ph in phrases(notes, bpm)}
    for i, n in enumerate(notes):
        out.append(n)
        if i in last_idx and n["dur"] >= T(300):
            v = split_ph(n["ph"])[1].replace("_0", "")
            tail = int(T(90))
            n["dur"] -= tail
            out.append({"tick": n["tick"] + n["dur"], "dur": tail, "midi": n["midi"], "lyric": "息",
                        "ph": TAIL_BREATH.get(v, "h"), "vel": 64, "bend_dep": 0})
    return out


# V4X Solid が PIT なしで描く移り（夕日坂の調声なし版の書き出しから実測）。境目の -100ms から +150ms まで
# 10ms おき、前の音 0・次の音 1。上行は境目から動いて 80ms で 8 割、下行は 90ms 前から動き出す。
ENG_UP = [0, 0, 0, 0, 0, 0, 0, 0, .03, .05, .11, .16, .22, .32, .37, .51, .68, .79, .84, .84, .89, .89, .93, .95, .95, .97]
ENG_DOWN = [.04, .08, .08, .11, .15, .17, .22, .27, .31, .36, .42, .5, .59, .63, .68, .77, .82, .86, .86, .91, .91, .91, .95, .95, .95, 1]
# 句末の音は切れる前の 150ms で 0.3〜0.4 半音ずり下がる（同じく実測）
ENG_END = [0, 0, 0, .1, .1, .1, .1, .1, .1, .2, .2, .2, .2, .2, .2]

# 手本ごとの量。deco = DECO*27「ゴーストルール」本人の調声。サビを採譜して同じ譜面を歌わせ、音高を重ねて測った（2026-11-30）:
# ビブラートなし・句頭のしゃくりなし・句末も下げない。移りは次の音の頭より前（子音の間）に済ませ、母音の頭で着く
# （2度上行は -60〜-15ms、下行は -50〜-10ms。エンジン任せだと頭から 80ms 遅れて着く）。
STYLES = {
    "yuhi": {},
    "deco": {"scoop": 0, "trans": 0, "vib": 0, "fine": 1.0, "early": 1, "hold_end": 0.8, "delay": 0},
    "human": {"scoop": 0, "trans": 0, "fine": 1.0, "templ": 1, "delay": 0},
}

# 人が耳で直した夕日坂（VSQX）の PIT を、音の境目の前後で移りの種類ごとに中央値を取った形（|音程| 1 半音あたり、-80〜+200ms を 10ms 刻み）。
# 同じ音符・同じ工程で PIT だけ入れると 2度の移りが 29→17ms になった（12-05 切り分け）。前に溜めて頭で行き過ぎ、少し沈んで戻る。
HUMAN_TR = {
    "up2": [0, .015, .015, .001, -.03, -.065, -.033, .042, .179, .087, .022, -.059, -.131, -.171, -.201, -.238, -.259, -.219, -.196, -.176, -.163, -.091, -.052, -.003, .032, .042, .056, .054, 0],
    "dn2": [0, -.065, -.113, -.145, -.117, -.04, -.049, -.156, .063, .066, .055, .039, .043, .012, -.022, -.038, -.039, -.05, -.033, -.015, -.011, -.002, .02, .031, .046, .062, .062, .071, 0],
    "upL": [0, -.025, -.057, -.103, -.142, -.152, -.128, -.097, -.055, -.029, -.095, -.133, -.172, -.189, -.189, -.156, -.141, -.096, -.07, -.05, -.041, -.018, .001, .017, .02, .021, .013, .008, 0],
    "dnL": [0, .018, .032, .039, .038, .04, .065, .085, .135, .075, -.029, -.059, -.048, -.058, -.057, -.05, -.027, -.019, -.018, -.005, -.004, .002, .003, .006, .011, .02, .017, .018, 0],
}


def _table(tab, t_ms):
    x = (t_ms + 100) / 10
    i = max(0, min(len(tab) - 2, int(x)))
    f = min(1, max(0, x - i))
    return tab[i] * (1 - f) + tab[i + 1] * f


def _tr(tab, t_ms):
    x = (t_ms + 80) / 10
    i = max(0, min(len(tab) - 2, int(x)))
    f = min(1, max(0, x - i))
    return tab[i] * (1 - f) + tab[i + 1] * f


def tune(song, seed=1, amt=None, style="yuhi"):
    """amt: 各技法の強さの倍率 {"scoop","trans","fall","vib","dyn","bre","fine","snap","over","hold_end"}。
    "tail","devoice","delay","vel" は 0 で音符の手直しを切る。style は STYLES の名前（amt が上書きする）。"""
    A = {"scoop": 1.0, "trans": 1.0, "fall": 0, "vib": 1.0, "dyn": 3.0, "bre": 1.0, "fine": 1.0,
         "snap": 0, "over": 0, "hold_end": 0, "early": 0, "templ": 0,
         "tail": 0, "devoice": 0, "delay": 1, "vel": 1, **STYLES[style], **(amt or {})}
    rnd = random.Random(seed)
    bpm = song["bpm"]
    notes = kana_ph.fill_phonemes([dict(n) for n in sorted(song["notes"], key=lambda n: n["tick"])])
    notes = edit_notes(notes, bpm, {k: A[k] for k in ("devoice", "delay", "vel")})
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

            n.setdefault("vel", 90 if dur_ms < 150 else 64)
            n.setdefault("bend_dep", 0 if first or A["early"] else 8)  # 移りを PIT で描く型ではエンジンの曲げを切る
            n.setdefault("decay", 40 if dur_ms > 500 else 50)
            n.setdefault("accent", 60 if t0 % (TPQ * 4) == 0 else 50)
            if n.get("pit_adj"):  # 書き出しを測って足す直し（半音）。短い音で高さに着かない分を前もって足す
                add(pit, t0, t1, lambda t, v=n["pit_adj"]: v)

            # --- PIT: 句頭はしゃくる。音の移りは手本（夕日坂の調声版）の形: 上は遅れて着き、下は前の音の終わりで先に動く ---
            if first:
                depth = A["scoop"] * (0.6 + 0.3 * rnd.random())
                L = T(min(90, max(50, dur_ms * 0.3)))
                add(pit, t0, t0 + L, lambda t: -depth * (1 - ease((t - t0) / L)))
            elif iv > 0 and (iv >= 3 or rnd.random() < 0.6):  # 手本は2度上行の 6 割、跳躍のほぼ全部
                lag = A["trans"] * min(2.0, 0.35 * iv)
                L = T(min(110, dur_ms * 0.5))
                add(pit, t0, t0 + L, lambda t: -lag * (1 - ease((t - t0) / L)))
            elif iv == 0 and rnd.random() < 0.2:  # 同じ高さの連続も 2 割は軽くしゃくる
                depth = A["scoop"] * 0.4
                L = T(min(70, dur_ms * 0.3))
                add(pit, t0, t0 + L, lambda t: -depth * (1 - ease((t - t0) / L)))
            elif iv <= -3:
                lag = A["trans"] * min(1.0, 0.15 * -iv)
                L = T(min(70, dur_ms * 0.4))
                add(pit, t0, t0 + L, lambda t: lag * (1 - ease((t - t0) / L)))
            elif iv < 0 and prev["tick"] + prev["dur"] >= t0 - T(30):
                ant, und = A["trans"] * min(0.6, 0.25 * -iv), A["trans"] * min(0.3, 0.12 * -iv)
                La, Lu = T(min(50, dur_ms * 0.3)), T(min(50, dur_ms * 0.4))
                add(pit, t0 - La, t0, lambda t: iv / abs(iv) * ant * ease((t - (t0 - La)) / La))
                add(pit, t0, t0 + Lu, lambda t: -und * (1 - ease((t - t0) / Lu)))

            # エンジンの遅い移りを打ち消して素早く着かせ、着いた所で少し行き過ぎる
            if A["early"] and prev and iv and prev["tick"] + prev["dur"] >= t0 - T(60):
                # 境目の前に移り切る（中心と幅は手本の実測、ロジスティック曲線）
                # エンジンは子音の分（約 30ms）だけ早く次の音の高さに切り替えるので、PIT の基準もそこで切り替える
                c, w = (T(-50), T(12)) if 0 < iv < 3 else (T(-40), T(9)) if -3 < iv < 0 else (T(-35), T(10))
                w = max(1, round(w * A.get("early_w", 1)))  # 移りの幅（1 未満で速く。V4X の歌ってみた 6 曲は 2度の移り 12〜29ms、12-05 実測）
                if prev["dur"] >= T(280) and abs(iv) >= 3:  # 長い音から 3 度以上動く所（手本では句の継ぎ目）はゆっくり 200ms ほどかけて移る
                    c, w = T(-110), T(30)
                lo_t = t0 - min(T(260), prev["dur"] * 0.6)
                add(pit, lo_t, t0 + min(T(60), d * 0.5),
                    lambda t, pe=min(prev["tick"] + prev["dur"], t0 - T(30)): A["early"] * iv * (1 / (1 + math.exp(-(t - t0 - c) / w)) - (t >= pe)))
            if A["early"] and prev and iv == 0 and T(200) <= prev["dur"] <= T(420) and prev["tick"] + prev["dur"] >= t0 - T(10):
                # 同じ高さが続くときは前の音の終わりで 1.3 半音しゃくり上げて戻す（手本のサビで 2 回とも）
                Lb = min(T(200), prev["dur"] * 0.45)
                add(pit, t0 - Lb, t0, lambda t: A["early"] * 1.3 * math.sin(0.5 * math.pi * (t - (t0 - Lb)) / Lb) ** 2)
                add(pit, t0, t0 + T(30), lambda t: A["early"] * 1.3 * (1 - (t - t0) / T(30)))
            if A["templ"] and prev and iv and prev["tick"] + prev["dur"] >= t0 - T(20):
                tab = HUMAN_TR[("up" if iv > 0 else "dn") + ("2" if abs(iv) <= 2 else "L")]
                a_ = t0 - min(T(80), prev["dur"] * 0.5)
                b_ = t0 + min(T(200), d * 0.8)
                add(pit, a_, b_, lambda t, tab=tab: A["templ"] * abs(iv) * _tr(tab, (t - t0) / TPQ * 60 / bpm * 1000))
            if A["snap"] and prev and abs(iv) >= 1 and prev["tick"] + prev["dur"] >= t0 - T(10):
                tab = ENG_UP if iv > 0 else ENG_DOWN
                lo_t = t0 - min(T(100), prev["dur"] * 0.5)
                add(pit, lo_t, t0 + min(T(150), d * 0.6),
                    lambda t: A["snap"] * (1 if abs(iv) >= 3 else 0.8) * iv * (((t >= t0) - _table(tab, (t - t0) / TPQ * 60 / bpm * 1000))))
            if A["over"] and prev and abs(iv) >= 1:
                Lo = T(min(90, dur_ms * 0.4))
                add(pit, t0 + T(20), t0 + T(20) + Lo, lambda t: A["over"] * (1 if iv > 0 else -1) * math.sin(math.pi * (t - t0 - T(20)) / Lo))
            if last and A["hold_end"] and dur_ms >= 200:
                add(pit, t1 - T(140), t1, lambda t: A["hold_end"] * _table(ENG_END, (t - (t1 - T(140))) / TPQ * 60 / bpm * 1000 - 100) * 1.5)

            fall_len = 0
            if last and A["fall"]:
                fall_len = T(40 if dur_ms < 300 else 50)
                fall = A["fall"] * (0.5 + 0.5 * rnd.random())
                fs = t1 - fall_len
                add(pit, fs, t1, lambda t: -fall * ease((t - fs) / fall_len))

            if dur_ms >= 250:
                long_ = dur_ms >= 450
                onset = t0 + (max(T(120), d * 0.15) if long_ else d * 0.3)
                v_end = t1 - fall_len
                fade = T(220 if long_ else 120)
                depth = A["vib"] * ((0.2 if last else 0.17) if long_ else 0.06) * (1 + rnd.uniform(-0.1, 0.1))
                r0 = 5.85 + rnd.uniform(-0.15, 0.15)
                phase = rnd.uniform(0, 0.5)
                prev_t = onset
                for t in range(int(onset), int(v_end)):
                    x = (t - onset) / max(1, v_end - onset)
                    phase += 2 * math.pi * (r0 + 0.3 * x) * (t - prev_t) / TPQ * 60 / bpm
                    prev_t = t
                    env = ease((t - onset) / fade) * (0.75 + 0.25 * x) * (1 - ease((t - (v_end - T(40))) / T(40)))
                    if 0 <= t <= end:
                        pit[t] += depth * env * math.sin(phase)

            # --- DYN ---
            hgt = (n["midi"] - lo) / max(1, hi - lo)
            # 拍の強さで音ごとに起伏を付ける（表拍 +、8分裏 −、16分裏 −−）
            pos_b = t0 % TPQ
            beat = (3 if t0 % (TPQ * 2) == 0 else 2) if pos_b == 0 else (-2 if pos_b == TPQ // 2 else -4)
            beat += rnd.uniform(-1.5, 1.5)

            def dyn_f(t, t0=t0, d=d, last=last, hgt=hgt, dur_ms=dur_ms, beat=beat):
                pos = (t - p_start) / span
                # 手本: 句頭は平均より +5、句末も +3（絞らない）、最高音は平均並み、句の中の幅 32
                v = 5 * (1 - math.sin(math.pi * pos)) + 1 * hgt + beat
                if dur_ms > 600 and not last:
                    v += 4 * ease((t - t0) / d)
                if last:
                    v -= 2 * ease(((t - t0) / d - 0.5) / 0.5)
                return v * A["dyn"]

            add(dyn, t0, t1, dyn_f)
            if last:
                add(bre, t0 + d * 0.5, t1, lambda t, t0=t0, d=d: A["bre"] * 50 * ease(((t - t0) / d - 0.5) / 0.5))
            if n["midi"] == hi:
                add(bri, t0, t1, lambda t: 8)

    # 微細な揺れ: 10Hz 未満の正弦の和、±4 セント前後
    comps = [(rnd.uniform(2, 9), rnd.uniform(0, 2 * math.pi)) for _ in range(4)]
    for t in range(end + 1):
        s = t / TPQ * 60 / bpm
        pit[t] += A["fine"] * 0.02 * sum(math.sin(2 * math.pi * f * s + p) for f, p in comps)

    if A["tail"]:
        notes = tail_breaths(notes, bpm, rnd)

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
