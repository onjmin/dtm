"""人の rpp から「どんな音を・どこで切り・どう加工し・曲のどの役に置いたか」をトラックごとに出す。

使い方: python -I rpp_slices.py 出力.jsonl rppの入ったフォルダ [...] [--cache キャッシュ]
rpp と同じフォルダの下にある素材の音声を、FILE のファイル名で探して読む（作者の PC の絶対パスは使えない）。
各トラックの切り抜きを、開始位置（SOFFS）と使った長さ（LENGTH × PLAYRATE）で素材から切り出して測る。
"""
import argparse
import json
import math
import subprocess
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pyworld
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rpp_measure as rm  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
SR = 22050
AUDIO_EXT = {".wav", ".mp3", ".ogg", ".flac", ".mp4", ".m4a", ".aif", ".aiff", ".wma"}
_cache = {}


def load(path, cache_dir):
    if path in _cache:
        return _cache[path]
    p = Path(path)
    try:
        y, sr = sf.read(str(p), always_2d=True)
    except Exception:
        out = cache_dir / (str(abs(hash(str(p)))) + ".wav")
        if not out.exists():
            cache_dir.mkdir(parents=True, exist_ok=True)
            subprocess.run(["ffmpeg", "-v", "quiet", "-y", "-i", str(p), "-vn", "-ac", "1", "-ar", str(SR), str(out)], check=False)
        if not out.exists():
            _cache[path] = None
            return None
        y, sr = sf.read(str(out), always_2d=True)
    y = y.mean(1)
    if sr != SR:
        n = int(len(y) * SR / sr)
        y = np.interp(np.linspace(0, len(y) - 1, n), np.arange(len(y)), y)
    _cache[path] = y.astype(np.float64)
    return _cache[path]


def env_db(x, hop=110):  # 5ms
    n = max(1, len(x) // hop)
    e = np.sqrt(np.mean(x[: n * hop].reshape(n, hop) ** 2, axis=1) + 1e-12)
    return 20 * np.log10(e + 1e-9)


def onsets(e, thr=9.0):
    """5ms 刻みの音量で、直前 50ms の最小より thr dB 以上上がった所（立ち上がり）。"""
    out = []
    for i in range(10, len(e)):
        if e[i] > -50 and e[i] - e[i - 10:i].min() > thr and (not out or i - out[-1] > 20):
            out.append(i)
    return out


def features(seg):
    """切り抜き1つの音の性質。"""
    if len(seg) < 256:
        return None
    e = env_db(seg)
    peak = int(np.argmax(e))
    pk = e[peak]
    att = next((i for i in range(len(e)) if e[i] >= pk - 3), 0) * 5
    dec = next((i for i in range(peak, len(e)) if e[i] < pk - 20), None)
    spec = np.abs(np.fft.rfft(seg[: 1 << int(math.log2(min(len(seg), 16384)))] * np.hanning(1 << int(math.log2(min(len(seg), 16384))))))
    f = np.fft.rfftfreq((len(spec) - 1) * 2, 1 / SR)
    p = spec ** 2 + 1e-18
    cent = float((f * p).sum() / p.sum())
    flat = float(np.exp(np.mean(np.log(p))) / np.mean(p))
    low = float(p[f < 200].sum() / p.sum())
    f0, t = pyworld.dio(seg, SR, f0_floor=50, f0_ceil=1100, frame_period=5.0)
    v = f0[f0 > 0]
    voiced = len(v) / max(1, len(f0))
    f0sd = float(np.std(1200 * np.log2(v / np.median(v)))) if len(v) >= 3 else None
    per, f0a = periodicity(seg)
    tail = float(e[-4:].mean() - pk) if len(e) >= 4 else 0.0
    return {"dur_ms": round(len(seg) / SR * 1000), "attack_ms": att, "decay20_ms": None if dec is None else (dec - peak) * 5,
            "peak_db": round(float(pk), 1), "tail_rel_db": round(tail, 1), "centroid": round(cent), "flatness": round(flat, 4),
            "low_share": round(low, 3), "voiced": round(voiced, 2), "periodicity": round(per, 2),
            "f0": None if f0a is None else round(f0a, 1), "f0_sd_cents": None if f0sd is None else round(f0sd)}


def periodicity(seg, lo=50, hi=1100):
    """粒全体の正規化自己相関の山（0〜1、1に近いほど周期的＝音程がある）と、その周期の f0。短い粒（2周期以上）でも測れる。"""
    x = seg - seg.mean()
    n = len(x)
    if n < SR // hi * 3:
        return 0.0, None
    r = np.fft.irfft(np.abs(np.fft.rfft(x, 2 * n)) ** 2)[:n]
    if r[0] <= 0:
        return 0.0, None
    r = r / r[0] * n / np.maximum(1, n - np.arange(n))  # 重なりの減りを補正
    a, b = SR // hi, min(n // 2, SR // lo)
    if b <= a + 2:
        return 0.0, None
    k = a + int(np.argmax(r[a:b]))
    return float(min(1.0, r[k])), SR / k


def find_source(name, root, index):
    key = Path(name.replace("\\", "/")).name.lower()
    return index.get(key)


def fx_chain(tr):
    out = []
    for ch in rm.kids(tr, "FXCHAIN"):
        byp = False
        for k in ch["kids"]:
            if k["tag"] in ("VST", "JS", "AU", "DX", "CLAP"):
                out.append(k["args"][0] if k["args"] else k["tag"])
        _ = byp
    return out


def track_tree(proj):
    """ISBUS（フォルダの開始 1・終わり -1）からトラックごとの親フォルダ名の列を作る。"""
    names, stack = [], []
    for tr in rm.kids(proj, "TRACK"):
        name = " ".join(rm.field(tr, "NAME") or [""]).strip('"')
        names.append("/".join(stack))
        bus = rm.field(tr, "ISBUS") or ["0", "0"]
        if bus[0] == "1":
            stack.append(name or "(無名)")
        elif bus[0] == "2":
            for _ in range(abs(int(bus[1]))):
                if stack:
                    stack.pop()
    return names


def analyze(rpp, cache_dir):
    root = rpp.parent
    while root.parent != root and root.parent.name not in ("src", ""):
        root = root.parent
    index = {}
    for p in root.rglob("*"):
        if p.suffix.lower() in AUDIO_EXT:
            index.setdefault(p.name.lower(), p)
    proj = rm.parse(rpp.read_bytes().decode("utf-8", "replace"))["kids"][0]
    tm = rm.TempoMap(proj)
    parents = track_tree(proj)
    rows = []
    for ti, tr in enumerate(rm.kids(proj, "TRACK")):
        name = " ".join(rm.field(tr, "NAME") or [""]).strip('"')
        items = [i for i in rm.kids(tr, "ITEM")]
        info = [rm.item_info(i) for i in items]
        info = [i for i in info if not i["mute"] and i["stype"] not in ("MIDI", "")]
        if len(info) < 4:
            continue
        if len(info) <= 2 and sum(i["len"] for i in info) > 30:
            continue
        # 切り抜きごと
        sl = Counter((i["src"], round(i["soffs"], 3), round(i["len"] * i["rate"], 3)) for i in info)
        (sname, soffs, used), cnt = sl.most_common(1)[0]
        path = find_source(sname, root, index)
        y = load(str(path), cache_dir) if path else None
        feat = ctx = None
        if y is not None:
            a, b = int(soffs * SR), int((soffs + used) * SR)
            seg = y[a:b]
            feat = features(seg)
            e = env_db(y)
            ons = onsets(e)
            k = int(soffs * 200)
            before = [o for o in ons if o <= k + 2]
            after = [o for o in ons if o > k + 2]
            src_len = len(y) / SR
            # 切った点の 20ms 手前の音量（切り抜きの山との差）。大きく低ければ立ち上がりごと切った、近ければ鳴っている途中で切った。
            pre = y[max(0, a - int(0.02 * SR)):a]
            pre_db = None
            if feat and len(pre) > 32:
                pre_db = round(float(20 * np.log10(np.sqrt(np.mean(pre ** 2)) + 1e-9) - feat["peak_db"]), 1)
            ctx = {"pre_rel_db": pre_db,"src_ms": round(src_len * 1000), "cut_pos": round(soffs / max(src_len, 1e-9), 3),
                   "from_onset_ms": (k - before[-1]) * 5 if before else None,
                   "next_onset_ms": (after[0] - k) * 5 if after else None,
                   "src_onsets": len(ons), "used_ms": round(used * 1000),
                   "use_share_of_src": round(used / max(src_len, 1e-9), 3)}
        heard = [i["heard"] for i in info]
        f0 = feat["f0"] if feat and feat["f0"] and feat["periodicity"] >= 0.5 else None
        reg = None if f0 is None else round(69 + 12 * math.log2(f0 / 440) + float(np.median(heard)), 1)
        pos16 = Counter(int(round(tm.beat(i["pos"]) * 4)) % 16 for i in info)
        span = max(1e-9, tm.beat(max(i["pos"] + i["len"] for i in info)) - tm.beat(min(i["pos"] for i in info)))
        starts = sorted(round(i["pos"], 4) for i in info)
        poly = sum(1 for a, b in zip(starts, starts[1:]) if a == b) / max(1, len(starts))
        rows.append({
            "rpp": rpp.name, "track": ti, "name": name, "parent": parents[ti], "fx": fx_chain(tr),
            "items": len(info), "slices": len(sl), "top_share": round(cnt / len(info), 3), "src": sname, "found": bool(path),
            "pitch_distinct": len({round(h) for h in heard}), "pitch_range": round(max(heard) - min(heard), 1),
            "semis_med": round(float(np.median(heard)), 1), "register_midi": reg,
            "rate_med": round(float(np.median([i["rate"] for i in info])), 3),
            "stretched": round(sum(1 for i in info if abs(i["rate"] - 1) > 0.01) / len(info), 3),
            "reversed": sum(1 for i in info if i["rev"]), "pitchenv": sum(1 for i in info if i["penv"]),
            "len16_med": round(float(np.median([(tm.beat(i["pos"] + i["len"]) - tm.beat(i["pos"])) * 4 for i in info])), 2),
            "per16": round(len(info) / (span * 4), 3), "stack_share": round(poly, 3),
            "pos16": {str(k): round(v / len(info), 3) for k, v in sorted(pos16.items())},
            "fade_in_ms": round(float(np.median([i["fin"] for i in info])) * 1000, 1),
            "fade_out_ms": round(float(np.median([i["fout"] for i in info])) * 1000, 1),
            "slice": feat, "cut": ctx,
        })
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--cache", default="audio_cache")
    a = ap.parse_args()
    cache = Path(a.cache)
    n = 0
    with open(a.out, "w", encoding="utf-8") as f:
        for d in a.dirs:
            for rpp in sorted(p for p in Path(d).rglob("*") if p.suffix.lower() == ".rpp"):
                try:
                    rows = analyze(rpp, cache)
                except Exception as e:  # noqa: BLE001
                    print(f"読めない: {rpp}: {type(e).__name__} {e}", file=sys.stderr)
                    continue
                for r in rows:
                    r["dir"] = str(rpp.parent)
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    n += 1
                print(f"{rpp.name}: {len(rows)} トラック", file=sys.stderr)
    print("トラック", n)


if __name__ == "__main__":
    main()
