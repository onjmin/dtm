"""rpp_slices の出力から、トラックを役に分け、役ごとに「どんな音を・どこで切り・どう加工したか」をまとめる。

使い方: python -I rpp_roles.py slices.jsonl [--authors 対応表.tsv]
役は測った性質で決める（名前は答え合わせにだけ使う）。作者ごとに中央値を取ってから並べる（1人の本数に引っぱられない）。
"""
import argparse
import json
import re
import statistics as st
import sys
from collections import Counter, defaultdict

sys.stdout.reconfigure(encoding="utf-8")

NAME_HINT = [("キック", r"kick|キック|bd\b|ｷｯｸ"), ("スネア・クラップ", r"snare|スネア|clap|クラップ|sd\b"),
             ("ハット・シャカ", r"hat|ハット|hh|shaker|シェイカー|ride|cymbal|シンバル"), ("ベース", r"bass|ベース|ﾍﾞｰｽ"),
             ("和音", r"chord|コード|和音|pad|パッド"), ("旋律・リフ", r"melo|メロ|lead|リード|主旋律|arp|アルペ|riff|リフ"),
             ("台詞", r"セリフ|台詞|voice|ボイス")]


FX_CAT = {
    "歪み": r"shock|distort|satur|trash|temper|excite|ignite|amplistort|crush|bitcrush|decimat|fuzz|clip",
    "ローパス・EQ": r"\beq\b|equaliz|lecto|filter|reaeq|geq|fnequal|lowpass|highpass|marvel",
    "圧縮・リミッタ": r"comp|limit|ott|kotelnikov|attack knob|bittersweet|transient|loudmax|pocket",
    "残響": r"reverb|chamber|raum|verb|room",
    "ディレイ": r"delay|deelay|replika|echo",
    "コーラス・広がり": r"chorus|multiply|wider|imager|dimension|stereo|mid side|pan",
    "高さ・ビブラート": r"reapitch|pitch|vibrato|melodyne|autotune|graillon",
}


def fx_categories(fx):
    out = set()
    for x in fx:
        for c, pat in FX_CAT.items():
            if re.search(pat, x, re.I):
                out.add(c)
    return out


def src_midi(r):
    s = r["slice"]
    if not s.get("f0") or s.get("periodicity", 0) < 0.5:
        return None
    import math
    return round(69 + 12 * math.log2(s["f0"] / 440), 1)


def role(r):
    s = r.get("slice") or {}
    pd, reg = r["pitch_distinct"], r.get("register_midi")
    if r["top_share"] < 0.5 and pd <= 2:
        return "台詞"
    if pd <= 2:
        pos = r["pos16"]
        back = sum(v for k, v in pos.items() if k in ("4", "12"))
        if s.get("low_share", 0) >= 0.5 and s.get("centroid", 9999) < 500:
            return "キック"
        if s.get("centroid", 0) >= 2500 or s.get("flatness", 0) >= 0.15:
            return "ハット・シャカ"
        if back >= 0.5:
            return "スネア・クラップ"
        return "打楽器（その他）"
    if reg is not None and reg < 50:
        return "ベース"
    if r["stack_share"] >= 0.3 or r["len16_med"] >= 8:
        return "和音"
    return "旋律・リフ"


def hint(name):
    for k, pat in NAME_HINT:
        if re.search(pat, name, re.I):
            return k
    return None


def author_of(d, table):
    for k, v in table.items():
        if k in d.replace("\\", "/"):
            return v
    return "syou2"


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(st.median(xs), 2) if xs else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("jsonl")
    ap.add_argument("--authors", help="フォルダ名の一部<TAB>作者")
    a = ap.parse_args()
    table = {}
    if a.authors:
        for ln in open(a.authors, encoding="utf-8"):
            if ln.strip():
                k, v = ln.rstrip("\n").split("\t")[:2]
                table[k] = v
    rows = [json.loads(l) for l in open(a.jsonl, encoding="utf-8")]
    rows = [r for r in rows if r.get("found") and r.get("slice")]
    for r in rows:
        r["fxcat"] = fx_categories(r["fx"])
    # 名前との答え合わせ
    conf = Counter()
    for r in rows:
        r["role"] = role(r)
        r["author"] = author_of(r["dir"], table)
        h = hint(r["name"])
        if h:
            conf[(h, r["role"])] += 1
    print("== 名前（答え）と測った役の一致")
    tot = sum(conf.values())
    ok = sum(v for (h, ro), v in conf.items() if h == ro)
    print(f"名前つき {tot} トラック中 一致 {ok}（{ok / max(1, tot):.0%}）")
    for (h, ro), v in conf.most_common(20):
        print(f"  名前={h} → 測定={ro}: {v}")

    # 役はトラック名で決める（作者が付けた答え）。切った音だけでは役は決まらず、加工で役になるため（Windows の音を下げてローパスでキックにする等）。
    named = [r for r in rows if hint(r["name"])]
    for r in named:
        r["role"] = hint(r["name"])
    print(f"\n名前で役が分かるトラック {len(named)}（作者 {len({r['author'] for r in named})} 人）だけを使う")
    rows = named
    feats = {
        "切り抜きの長さms": lambda r: r["slice"]["dur_ms"],
        "立ち上がりごと切った割合": lambda r: None if r["cut"]["pre_rel_db"] is None else float(r["cut"]["pre_rel_db"] < -15),
        "切った点の手前dB": lambda r: r["cut"]["pre_rel_db"],
        "周期性": lambda r: r["slice"]["periodicity"],
        "重心Hz": lambda r: r["slice"]["centroid"],
        "雑音度(flatness)": lambda r: r["slice"]["flatness"],
        "200Hz以下の割合": lambda r: r["slice"]["low_share"],
        "立ち上がりms": lambda r: r["slice"]["attack_ms"],
        "伸縮した粒の割合": lambda r: r["stretched"],
        "再生速度": lambda r: r["rate_med"],
        "逆再生の粒": lambda r: float(r["reversed"] > 0),
        "高さの種類": lambda r: r["pitch_distinct"],
        "音域(MIDI)": lambda r: r.get("register_midi"),
        "1トラックの切り抜き数": lambda r: r["slices"],
        "置いた長さ(16分)": lambda r: r["len16_med"],
        "16分あたりの粒": lambda r: r["per16"],
        "素材の高さ(MIDI)": lambda r: src_midi(r),
        "ずらした半音(中央値)": lambda r: r["semis_med"],
        "エフェクト数": lambda r: len(r["fx"]),
        **{f"fx:{c}": (lambda c: lambda r: float(c in r["fxcat"]))(c) for c in FX_CAT},
    }
    by = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by[r["role"]][r["author"]].append(r)
    roles = sorted(by, key=lambda k: -sum(len(v) for v in by[k].values()))
    print("\n== 役ごと（作者ごとの中央値の中央値）")
    print("役\tトラック\t作者数\t" + "\t".join(feats))
    for ro in roles:
        per_author = {au: {k: med([f(r) for r in rs]) for k, f in feats.items()} for au, rs in by[ro].items()}
        vals = [str(med([pa[k] for pa in per_author.values()])) for k in feats]
        n = sum(len(v) for v in by[ro].values())
        print(f"{ro}\t{n}\t{len(per_author)}\t" + "\t".join(vals))
    print("\n== 役ごとのよく使うエフェクト（トラックに挿した割合、作者をまたいで）")
    for ro in roles:
        rs = [r for v in by[ro].values() for r in v]
        c = Counter()
        for r in rs:
            for fx in set(re.sub(r"^(VST3?i?|JS|AU|CLAP): ", "", x).split(" (")[0] for x in r["fx"]):
                c[fx] += 1
        top = ", ".join(f"{k} {v / len(rs):.0%}" for k, v in c.most_common(6))
        print(f"{ro}: {top}")
    print("\n== 役ごとの素材の種類（素材ファイル名の拡張子と、よく使われた素材名）")
    for ro in roles:
        rs = [r for v in by[ro].values() for r in v]
        ext = Counter(r["src"].rsplit(".", 1)[-1].lower() for r in rs)
        names = Counter(re.sub(r"\.\w+$", "", r["src"])[:24] for r in rs)
        print(f"{ro}: 拡張子 {dict(ext.most_common(4))} / 素材 {', '.join(k for k, _ in names.most_common(6))}")


if __name__ == "__main__":
    main()
