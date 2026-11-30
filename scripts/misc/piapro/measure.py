"""調声の物差し: 手本の VSQX と tune.py の出力 JSON を同じ尺度で測る（句頭・移り・ビブラート・DYN）。
python scripts/misc/piapro/measure.py ref.vsqx mine.json ...
PIT は PBS を掛けて半音にし、音符ごとの頭・尾・移りの前・ビブラートを見る。手本の VSQX は git に入れない。"""
import json
import re
import sys
from collections import defaultdict

import numpy as np

TPQ = 480


def load_vsqx(p):
    s = open(p, encoding="utf-8", errors="replace").read()
    tempo = re.search(r"<tempo>\s*<t>\d+</t>\s*<v>(\d+)</v>", s)
    bpm = int(tempo.group(1)) / 100 if tempo else 120
    tracks = []
    for tr in re.findall(r"<vsTrack>(.*?)</vsTrack>", s, re.S):
        notes, cc = [], defaultdict(list)
        for part in re.findall(r"<vsPart>(.*?)</vsPart>", tr, re.S):
            po = int(re.search(r"<t>(\d+)</t>", part).group(1))
            for n in re.findall(r"<note>(.*?)</note>", part, re.S):
                g = lambda k: re.search(rf"<{k}>(.*?)</{k}>", n, re.S).group(1)  # noqa: E731
                ph = re.search(r"<p[^>]*><!\[CDATA\[(.*?)\]\]></p>", n)
                ly = re.search(r"<y><!\[CDATA\[(.*?)\]\]></y>", n)
                st = dict(re.findall(r'<v id="(\w+)">(-?\d+)</v>', n))
                notes.append({"tick": po + int(g("t")), "dur": int(g("dur")), "midi": int(g("n")), "vel": int(g("v")),
                              "lyric": ly.group(1) if ly else "", "ph": ph.group(1) if ph else "",
                              **{k: int(v) for k, v in st.items()}})
            for t, k, v in re.findall(r'<cc><t>(\d+)</t><v id="(\w+)">(-?\d+)</v></cc>', part):
                cc[k].append([po + int(t), int(v)])
        if notes:
            tracks.append({"bpm": bpm, "notes": sorted(notes, key=lambda n: n["tick"]),
                           "params": {{"P": "PIT", "S": "PBS", "D": "DYN", "B": "BRE", "R": "BRI", "G": "GEN"}.get(k, k): sorted(v) for k, v in cc.items()}})
    return tracks


def curve(pts, end, default):
    a = np.full(end + 1, float(default))
    pts = sorted(pts)
    for i, (t, v) in enumerate(pts):
        t2 = pts[i + 1][0] if i + 1 < len(pts) else end + 1
        a[max(0, t):max(0, min(end + 1, t2))] = v
    return a


def phrases(notes, bpm):
    gap = 120 / 1000 * bpm / 60 * TPQ
    out, cur = [], [0]
    for i in range(1, len(notes)):
        p = notes[i - 1]
        if notes[i]["tick"] - (p["tick"] + p["dur"]) >= gap:
            out.append(cur)
            cur = []
        cur.append(i)
    out.append(cur)
    return out


def measure(song):
    bpm, notes, P = song["bpm"], song["notes"], song.get("params", {})
    notes = [n for n in notes if n.get("lyric") != "息"]
    end = max(n["tick"] + n["dur"] for n in notes) + 10
    pbs = curve(P.get("PBS", []), end, 2)
    pit = curve(P.get("PIT", []), end, 0) / 8192 * pbs  # 半音
    dyn = curve(P.get("DYN", []), end, 64)
    T = lambda ms: int(ms / 1000 * bpm / 60 * TPQ)  # noqa: E731
    ms = lambda d: d / TPQ * 60 / bpm * 1000  # noqa: E731
    R = defaultdict(list)
    for ph in phrases(notes, bpm):
        pn = [notes[i] for i in ph]
        dv = [dyn[n["tick"]:n["tick"] + n["dur"]].mean() for n in pn]
        if len(pn) >= 3:
            R["dyn_first-mean"].append(dv[0] - np.mean(dv))
            R["dyn_last-mean"].append(dv[-1] - np.mean(dv))
            R["dyn_range"].append(max(dv) - min(dv))
            hi = max(range(len(pn)), key=lambda k: pn[k]["midi"])
            R["dyn_high-mean"].append(dv[hi] - np.mean(dv))
        for k, n in enumerate(pn):
            t0, d = n["tick"], n["dur"]
            seg = pit[t0:t0 + d]
            if len(seg) < 4:
                continue
            iv = n["midi"] - pn[k - 1]["midi"] if k else None
            kind = "first" if k == 0 else ("up_leap" if iv >= 3 else "up_step" if iv > 0 else "same" if iv == 0 else "down_step" if iv >= -2 else "down_leap")
            head = seg[:T(60)].min() if kind != "down_leap" else seg[:T(60)].max()
            R[f"head60_{kind}"].append(head - np.median(seg))
            R[f"scoop_{kind}"].append(float(seg[:T(80)].min() - np.median(seg) < -0.3))
            if k == len(pn) - 1 and ms(d) >= 200:
                R["tail_last(st)"].append(seg[-T(60):].mean() - np.median(seg))
            if ms(d) >= 450:
                x = seg[T(150):len(seg) - T(60)]
                if len(x) > T(250):
                    xt = x - np.convolve(x, np.ones(T(170)) / T(170), "same")
                    xt = xt[T(90):-T(90)]
                    if len(xt) > 20:
                        sec = len(xt) / TPQ * 60 / bpm
                        zc = np.sum(np.diff(np.sign(xt)) != 0) / 2 / sec
                        R["vib_pp_cents"].append(np.ptp(xt) * 100)
                        R["vib_rate_hz"].append(zc)
                        # 揺れの始まり: 絶対値が全体の最大の 30% を越える最初の時刻
                        a = np.abs(seg - np.convolve(seg, np.ones(T(170)) / T(170), "same"))
                        on = np.argmax(a[T(40):] > 0.3 * a[T(40):-T(40)].max()) + T(40)
                        R["vib_onset_frac"].append(on / d)
            if k + 1 < len(pn) and pn[k + 1]["midi"] != n["midi"] and ms(d) >= 200:
                s2 = np.sign(pn[k + 1]["midi"] - n["midi"])
                R["prep_before_next(st,逆向きが正)"].append(-s2 * (seg[-T(100):].mean() - np.median(seg)))
    R["note_count"] = [len(notes)]
    return {k: (np.mean(v), len(v)) for k, v in sorted(R.items())}


def timing_diff(a, b, bpm):
    """同じ曲の調声なし a と調声あり b の音符の頭・長さの差（ms）。part の位置ずれは中央値で消す。"""
    ms = lambda d: d / TPQ * 60 / bpm * 1000  # noqa: E731
    na, nb = a["notes"], b["notes"]
    off = np.median([y["tick"] - x["tick"] for x, y in zip(na, nb)])
    sh = [ms(y["tick"] - x["tick"] - off) for x, y in zip(na, nb)]
    dd = [ms(y["dur"] - x["dur"]) for x, y in zip(na, nb)]
    phd = [(x["lyric"], x["ph"], y["ph"]) for x, y in zip(na, nb) if x["ph"] != y["ph"]]
    vel = [(x["vel"], y["vel"]) for x, y in zip(na, nb) if x["vel"] != y["vel"]]
    return sh, dd, phd, vel


if __name__ == "__main__":
    res = {}
    for p in sys.argv[1:]:
        tr = load_vsqx(p) if p.endswith(".vsqx") else [json.load(open(p, encoding="utf-8"))]
        for i, t in enumerate(tr):
            if len(t["notes"]) > 20:
                res[f"{p.split('/')[-1]}#{i}"] = measure(t)
    keys = sorted({k for r in res.values() for k in r})
    names = list(res)
    print("".ljust(34) + "".join(n[-12:].rjust(13) for n in names))
    for k in keys:
        print(k.ljust(34) + "".join(("%8.2f(%3d)" % res[n][k] if k in res[n] else " " * 13) for n in names))
