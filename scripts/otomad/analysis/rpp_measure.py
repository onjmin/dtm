"""人の音MADの REAPER プロジェクト（.rpp）から、声の置き方を数える。

使い方: python -I rpp_measure.py a.rpp b.rpp ... [--json out.json]
配置型（声を1粒ずつアイテムで置く）とサンプラー型（MIDI＋ReaSamplOmatic5000）の両方を読む。
原曲を敷いたトラック（2個以下で 30 秒超）は「下敷き」として数えない。
"""
import argparse
import json
import math
import re
import shlex
import statistics as st
import sys
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")


def parse(text):
    root = {"tag": "ROOT", "args": [], "lines": [], "kids": []}
    stack = [root]
    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("<"):
            try:
                toks = shlex.split(s[1:], posix=True)
            except ValueError:
                toks = s[1:].split()
            node = {"tag": toks[0] if toks else "", "args": toks[1:], "lines": [], "kids": []}
            stack[-1]["kids"].append(node)
            stack.append(node)
        elif s == ">":
            if len(stack) > 1:
                stack.pop()
        else:
            stack[-1]["lines"].append(s)
    return root


def field(node, key):
    for ln in node["lines"]:
        if ln.split(" ", 1)[0] == key:
            return ln.split()[1:]
    return None


def kids(node, tag):
    return [k for k in node["kids"] if k["tag"] == tag]


class TempoMap:
    """秒→拍。テンポ包絡は段（square）として読む。"""

    def __init__(self, proj):
        t = field(proj, "TEMPO")
        bpm0 = float(t[0]) if t else 120.0
        pts = []
        for env in kids(proj, "TEMPOENVEX"):
            for ln in env["lines"]:
                if ln.startswith("PT "):
                    a = ln.split()
                    pts.append((float(a[1]), float(a[2])))
        if not pts or pts[0][0] > 0:
            pts.insert(0, (0.0, bpm0))
        self.pts = sorted(pts)

    def beat(self, sec):
        b = 0.0
        for i, (t0, bpm) in enumerate(self.pts):
            t1 = self.pts[i + 1][0] if i + 1 < len(self.pts) else math.inf
            if sec <= t1:
                return b + (sec - t0) * bpm / 60
            b += (t1 - t0) * bpm / 60
        return b

    def bpm_at(self, sec):
        cur = self.pts[0][1]
        for t0, bpm in self.pts:
            if t0 <= sec:
                cur = bpm
        return cur


def pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def hist(xs, bins):
    c = Counter()
    for x in xs:
        for name, lo, hi in bins:
            if lo <= x < hi:
                c[name] += 1
                break
    n = len(xs) or 1
    return {name: round(c[name] / n, 3) for name, _, _ in bins}


LEN_BINS = [("<1/16", 0, 0.75), ("1/16", 0.75, 1.5), ("1/8", 1.5, 3), ("1/4", 3, 6), ("1/2+", 6, 1e9)]
GATE_BINS = [("<0.5", 0, 0.5), ("0.5-0.8", 0.5, 0.8), ("0.8-0.97", 0.8, 0.97), ("0.97-1.03", 0.97, 1.03), (">1.03", 1.03, 1e9)]
STEP_BINS = [("same", 0, 0.5), ("2nd", 0.5, 2.5), ("3rd", 2.5, 4.5), ("4-5th", 4.5, 7.5), ("6th+", 7.5, 1e9)]


def item_info(it):
    pos = float(field(it, "POSITION")[0])
    length = float(field(it, "LENGTH")[0])
    pr = field(it, "PLAYRATE") or ["1", "1", "0"]
    rate, keep, semi = float(pr[0]), pr[1] == "1", float(pr[2])
    heard = semi + (0 if keep else 12 * math.log2(rate))
    fi = field(it, "FADEIN") or ["0", "0"]
    fo = field(it, "FADEOUT") or ["0", "0"]
    vp = field(it, "VOLPAN") or ["1"]
    vol = float(vp[0]) * (float(vp[2]) if len(vp) > 2 else 1.0)
    soffs = float((field(it, "SOFFS") or ["0"])[0])
    mute = (field(it, "MUTE") or ["0"])[0] == "1"
    src = kids(it, "SOURCE")
    stype = src[0]["args"][0] if src and src[0]["args"] else ""
    sfile = ""
    if src:
        inner = src[0]
        while inner["kids"] and not field(inner, "FILE"):
            inner = inner["kids"][0]
        f = field(inner, "FILE")
        sfile = " ".join(f).strip('"') if f else ""
    rev = bool(src and stype == "SECTION" and (field(src[0], "MODE") or ["0"])[0] in ("2", "3"))
    penv = len(kids(it, "PITCHENV"))
    return dict(pos=pos, len=length, rate=rate, keep=keep, semi=semi, heard=heard,
                fin=float(fi[1]), fout=float(fo[1]), vol=vol, soffs=soffs, mute=mute,
                stype=stype, src=Path(sfile.replace("\\", "/")).name, rev=rev, penv=penv, midi=src[0] if stype == "MIDI" else None)


def midi_notes(src, pos, tm):
    """<SOURCE MIDI> の E 行から (開始秒, 長さ秒, 音高, 強さ)。"""
    hd = field(src, "HASDATA") or ["1", "960", "QN"]
    ppq = int(hd[1])
    tick, on, out = 0, {}, []
    b0 = tm.beat(pos)
    for ln in src["lines"]:
        a = ln.split()
        if a[0] not in ("E", "e") or len(a) < 5:
            continue
        tick += int(a[1])
        st_, nn, vv = int(a[2], 16), int(a[3], 16), int(a[4], 16)
        kind = st_ & 0xF0
        if kind == 0x90 and vv > 0:
            on[nn] = (tick, vv)
        elif kind == 0x80 or (kind == 0x90 and vv == 0):
            if nn in on:
                t0, v = on.pop(nn)
                out.append((b0 + t0 / ppq, (tick - t0) / ppq, nn, v))
    return out  # 拍単位


def measure_events(ev, bpm):
    """ev: [(開始拍, 長さ拍, 音高, 音量, 付帯dict)] を1声部として数える。"""
    ev = sorted(ev, key=lambda e: e[0])
    lens16 = [e[1] * 4 for e in ev]
    gates, iois = [], []
    for a, b in zip(ev, ev[1:]):
        ioi = b[0] - a[0]
        if ioi <= 0:
            continue
        iois.append(ioi * 4)
        if ioi <= 2:  # 2拍を超える間は休符として gate に入れない
            gates.append(a[1] / ioi)
    dev_ms = [((e[0] * 4) - round(e[0] * 4)) / 4 * 60000 / bpm for e in ev]
    steps = [abs(b[2] - a[2]) for a, b in zip(ev, ev[1:]) if b[0] - a[0] <= 1]
    pitches = [e[2] for e in ev]
    on16 = [round(e[0] * 4) % 4 for e in ev]
    return {
        "n": len(ev),
        "len16_med": round(pct(lens16, 0.5) or 0, 2),
        "len_hist": hist(lens16, LEN_BINS),
        "ioi16_med": round(pct(iois, 0.5) or 0, 2),
        "gate_med": round(pct(gates, 0.5) or 0, 3),
        "gate_hist": hist(gates, GATE_BINS),
        "onset_dev_ms_abs_med": round(pct([abs(d) for d in dev_ms], 0.5) or 0, 1),
        "onset_dev_ms_med": round(pct(dev_ms, 0.5) or 0, 1),
        "beat_pos_16th": {k: round(v / max(1, len(on16)), 3) for k, v in sorted(Counter(on16).items())},
        "pitch_range": round(max(pitches) - min(pitches), 1) if pitches else 0,
        "pitch_distinct": len({round(p) for p in pitches}),
        "step_hist": hist(steps, STEP_BINS),
    }


def analyze(path):
    text = Path(path).read_bytes().decode("utf-8", "replace")
    proj = parse(text)["kids"][0]
    tm = TempoMap(proj)
    out = {"file": Path(path).name, "path": str(path),"reaper": proj["args"][1] if len(proj["args"]) > 1 else "",
           "bpm": [p[1] for p in tm.pts][:4], "tracks": []}
    pooled = []
    for tr in kids(proj, "TRACK"):
        name = " ".join(field(tr, "NAME") or [""]).strip('"')
        ms = field(tr, "MUTESOLO") or ["0"]
        items = [item_info(i) for i in kids(tr, "ITEM")]
        fx = [k["args"][0] for ch in kids(tr, "FXCHAIN") for k in ch["kids"] if k["tag"] in ("VST", "JS", "AU")]
        row = {"name": name, "muted": ms[0] == "1", "items": len(items), "fx": fx}
        if not items:
            out["tracks"].append(row)
            continue
        if len(items) <= 2 and sum(i["len"] for i in items) > 30 and not items[0]["midi"]:
            row["role"] = "下敷き"
            out["tracks"].append(row)
            continue
        live = [i for i in items if not i["mute"]]
        if items[0]["midi"]:
            row["role"] = "MIDI"
            ev = []
            for it in live:
                for b, l, nn, v in midi_notes(it["midi"], it["pos"], tm):
                    ev.append((b, l, nn, v / 127, {}))
        else:
            row["role"] = "配置"
            ev = [(tm.beat(i["pos"]), tm.beat(i["pos"] + i["len"]) - tm.beat(i["pos"]), i["heard"], i["vol"], i) for i in live]
            sl = Counter((i["src"], round(i["soffs"], 2)) for i in live)
            row["sources"] = len({i["src"] for i in live})
            row["slices"] = len(sl)
            row["top_slice_share"] = round(sl.most_common(1)[0][1] / len(live), 3)
            row["pitch_by_rate"] = round(sum(1 for i in live if not i["keep"] and abs(i["rate"] - 1) > 1e-6) / len(live), 3)
            row["pitch_by_semi"] = round(sum(1 for i in live if abs(i["semi"]) > 1e-6) / len(live), 3)
            row["rate_med"] = round(pct([i["rate"] for i in live], 0.5), 3)
            row["fadein_ms_med"] = round(pct([i["fin"] * 1000 for i in live], 0.5), 1)
            row["fadeout_ms_med"] = round(pct([i["fout"] * 1000 for i in live], 0.5), 1)
            row["fadeout_ms_p90"] = round(pct([i["fout"] * 1000 for i in live], 0.9), 1)
            row["fadeout_share"] = round(sum(1 for i in live if i["fout"] > 0.002) / len(live), 3)
            db = [20 * math.log10(max(i["vol"], 1e-6)) for i in live]
            row["vol_db_med"] = round(pct(db, 0.5), 1)
            row["vol_db_sd"] = round(st.pstdev(db), 2) if len(db) > 1 else 0
            row["vol_changed_share"] = round(sum(1 for d in db if abs(d - pct(db, 0.5)) > 0.5) / len(db), 3)
            row["pitchenv_items"] = sum(1 for i in live if i["penv"])
            row["reversed"] = sum(1 for i in live if i["rev"])
            row["soffs_ms_med"] = round(pct([i["soffs"] * 1000 for i in live], 0.5), 1)
        row.update(measure_events([(b, l, p, v, x) for b, l, p, v, x in ev], tm.bpm_at(0)))
        pooled.extend(ev)
        out["tracks"].append(row)
    # 同時に鳴る声の数（下敷きを除く）
    edges = sorted([(e[0], 1) for e in pooled] + [(e[0] + e[1], -1) for e in pooled], key=lambda x: (x[0], x[1]))
    cur = mx = 0
    for _, d in edges:
        cur += d
        mx = max(mx, cur)
    out["max_poly"] = mx
    out["voice_events"] = len(pooled)
    if pooled:
        span = max(e[0] + e[1] for e in pooled) - min(e[0] for e in pooled)
        out["events_per_16th"] = round(len(pooled) / max(1e-9, span * 4), 3)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rpp", nargs="+")
    ap.add_argument("--json")
    a = ap.parse_args()
    res = []
    for p in a.rpp:
        try:
            res.append(analyze(p))
        except Exception as e:  # noqa: BLE001 読めない rpp は飛ばして名前を出す
            print(f"読めない: {p}: {type(e).__name__} {e}", file=sys.stderr)
    if a.json:
        Path(a.json).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in res:
        print(f"== {r['file']}  REAPER {r['reaper']}  bpm {r['bpm']}  声の粒 {r['voice_events']}  "
              f"16分あたり {r.get('events_per_16th')}  最大同時 {r['max_poly']}")
        for t in r["tracks"]:
            if t.get("role") in ("配置", "MIDI"):
                keys = ["role", "items", "muted", "sources", "slices", "top_slice_share", "pitch_by_rate", "pitch_by_semi", "rate_med",
                        "fadein_ms_med", "fadeout_ms_med", "fadeout_ms_p90", "fadeout_share", "vol_db_sd", "vol_changed_share",
                        "pitchenv_items", "reversed", "soffs_ms_med", "len16_med", "len_hist", "ioi16_med", "gate_med", "gate_hist",
                        "onset_dev_ms_abs_med", "onset_dev_ms_med", "beat_pos_16th", "pitch_range", "pitch_distinct", "step_hist", "fx"]
                print(f"  [{t['name'][:30]}] " + "  ".join(f"{k}={t[k]}" for k in keys if k in t))
            else:
                print(f"  [{t['name'][:30]}] role={t.get('role', '-')} items={t['items']} fx={t['fx']}")


if __name__ == "__main__":
    main()
