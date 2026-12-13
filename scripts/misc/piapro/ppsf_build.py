"""型紙の PPSF の音符だけを差し替えて、Piapro Studio 2 の状態を作る。

差し替えるのは EVTS（エンジンが歌う音符）・CLPS（音符と自動化の参照）・EDTS（エディタに出る音符）。
ほかのチャンク（歌手・ミキサー・プラグイン）は型紙のまま。歌手は型紙の MIKU_V4X_Solid_EVEC。
ビブラート・PIT・強弱は出さない。
"""
import struct

import ppsf_read as r

# 型紙の自動化クリップの番号（template.ppsf で固定）
TEMPO_CLIP, METER_CLIP, PARAM_CLIP = 55, 57, 52
# PARAM_CLIP の11本の並び（先頭が event_indices、残りが sub_event_indices）
PARAMS = ("DYN", "BRE", "BRI", "CLE", "GEN", "POR", "PIT", "PBS", "XSY", "GWL", "P10")


def venc(n):
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append(0x80 | (n & 0x7F))
        n >>= 7
    return bytes(reversed(out))


def vstr(s):
    b = s.encode("utf-8")
    return venc(len(b)) + b


def pstr(s):
    b = s.encode("utf-8")
    return bytes([len(b)]) + b


def idxarr(ix):
    return venc(len(ix)) + struct.pack("<%dI" % len(ix), *ix)


def bp_list(points):
    """[(位置, 値)] → ビブラートの折れ線。位置はビブラート区間の中の 0〜65535。"""
    return venc(len(points)) + b"".join(struct.pack("<IH", v, p) for p, v in points)


def note_event(n):
    body = struct.pack("<IBIB", n["tick"], n["midi"], n["dur"], n.get("vel", 64))
    body += bytes([
        n.get("bend_dep", 8), n.get("bend_len", 0), n.get("port", 0),
        n.get("decay", 50), n.get("accent", 50), n.get("opening", 127),
    ])
    body += vstr(n["lyric"]) + b"\x00" + vstr(n["ph"])
    # エンジンのビブラート {"len": 音の終わりから数えた長さ tick, "depth": [(位置, 0〜127)], "rate": [...]}
    # 実測: 深さ 50・速さ 50 で幅 0.9 半音。深さの曲線（点を2つ以上）はほとんど効かない。tune.py は PIT で描く
    vib = n.get("vib")
    body += b"\x00\x00" + vstr("normal") + b"\x00\x00"
    if vib:
        body += struct.pack("<H", vib["len"]) + bp_list(vib["depth"]) + bp_list(vib["rate"])
    else:
        body += b"\x00\x00\x00\x00"
    body += b"\x00\x00"
    return bytes([8]) + struct.pack("<H", len(body)) + body


def auto_event(tick, value):
    body = struct.pack("<IIB", tick, value, 0)
    return bytes([0]) + struct.pack("<H", len(body)) + body


def editor_data(tag, payload):
    return tag + struct.pack("<I", len(payload)) + payload


def enot(i, n):
    vsqs = struct.pack("<III", 15, 0xFFFF0000, 0xFFFFFFFF)
    vsqs += pstr("") + pstr(n["lyric"]) + pstr(n["ph"]) + pstr("")
    vsqa = b"".join(
        editor_data(b"VSQA", pstr("-1") + struct.pack("<I", 0xFFFFFFFF) + b"\x00" + pstr(t))
        for t in ("CVV", "VSil", "CTop", "EndC", "ALT")
    )
    vib_from = n["dur"] - n["vib"]["len"] if n.get("vib") else n["dur"]  # エディタはビブラートの始まり位置を持つ
    body = struct.pack("<IIIHHBBII", n["tick"], n["dur"], vib_from, 0, 0, 0, 0, 0, 0xFFFFFFFF)
    body += venc(1) + editor_data(b"VSQS", vsqs)
    body += idxarr([i, 0xFFFFFFFF, 0xFFFFFFFF])
    body += venc(5) + vsqa
    return editor_data(b"ENOT", body)


def rebuild_clps(b, n_notes, tempo_idx, meter_idx, end_tick, param_idx=None):
    param_idx = param_idx or {}
    lists, rest = r.clips(b)
    out = b""
    for lst in lists:
        out += venc(len(lst))
        for tag, idx, data in lst:
            if tag == b"V3CL":
                c = r.v3cl(data)
                tail = bytearray(c["rest"])
                struct.pack_into("<I", tail, 10, end_tick)
                struct.pack_into("<I", tail, 18, end_tick)
                data = c["pre"] + idxarr(list(range(n_notes))) + vstr(c["name"]) + bytes(tail)
            elif tag == b"AMCL":
                a = r.amcl(data)
                ev = {TEMPO_CLIP: [tempo_idx], METER_CLIP: [meter_idx]}.get(idx, [])
                subs = [[] for _ in a["subs"]]
                if idx == PARAM_CLIP:
                    ev = param_idx.get(PARAMS[0], [])
                    subs = [param_idx.get(p, []) for p in PARAMS[1 : 1 + len(a["subs"])]]
                data = struct.pack("<HB", a["f4"], a["f6"]) + idxarr(ev)
                data += b"".join(idxarr(s) for s in subs) + a["tail"]
            out += tag + struct.pack("<IH", len(data) + 2, idx) + data
    return out + rest


def rebuild_edts(b, notes):
    i = b.find(b"ETRS")
    etrs_size = struct.unpack_from("<I", b, i + 4)[0]
    etrs = b[i + 8 : i + 8 + etrs_size]
    j = etrs.find(b"ECLS")
    ecls_size = struct.unpack_from("<I", etrs, j + 4)[0]
    ecls = etrs[j + 8 : j + 8 + ecls_size]
    k = ecls.find(b"ENOT")
    # 音符数の varint は最初の ENOT の直前（1〜2バイト）
    cnt_start = k - 2 if ecls[k - 2] & 0x80 else k - 1
    n_old, _ = r.varint(ecls, cnt_start)
    o = k
    for _ in range(n_old):
        assert ecls[o : o + 4] == b"ENOT"
        o += 8 + struct.unpack_from("<I", ecls, o + 4)[0]
    new_ecls = ecls[:cnt_start] + venc(len(notes)) + b"".join(enot(x, n) for x, n in enumerate(notes)) + ecls[o:]
    new_etrs = etrs[:j] + editor_data(b"ECLS", new_ecls) + etrs[j + 8 + ecls_size :]
    return b[:i] + editor_data(b"ETRS", new_etrs) + b[i + 8 + etrs_size :]


# song["singer"] に書ける名前 → VOCALOID4 の声ライブラリの番号（レジストリ VOCALOID4\\DATABASE*）
SINGERS = {
    "MIKU_V4X_Solid_EVEC": "BKGHF6Y5PHTN4KD6",
    "MIKU_V4X_Original_EVEC": "BCNFCY43LB2LZCD4",
    "MIKU_V4X_Soft_EVEC": "BFPL93T7GE3RWFC9",
    "MIKU_V4X_Sweet": "BDGE8ZB2FCTKTDBA",
    "MIKU_V4X_Dark": "BHNME578NG2S3HD8",
    "MIKU_V4_English": "BMLTD846MLYP2MEK",  # ph は英語の発音記号（eng_ph.py）
}
_TEMPLATE_SINGER = "MIKU_V4X_Solid_EVEC"


def set_singer(proj, name):
    """PROJ の歌手（名前2つ＋番号）を差し替える。"""
    old, new = _TEMPLATE_SINGER, name
    # 名前の後ろの2バイト目が言語（0=日本語、1=英語）。0 のままだと英語の発音記号が無音になる（実測）
    lang = bytes([0, 1 if name.endswith("_English") else 0])
    proj = proj.replace(pstr(old) + pstr(old) + b"\x00\x00", pstr(new) + pstr(new) + lang)
    return proj.replace(pstr(SINGERS[old]), pstr(SINGERS[new]), 1)


def build(template, song):
    """song = {"bpm": 120, "notes": [{"tick", "dur", "midi", "lyric", "ph"}]}（480 tick/四分音符、4/4 固定）"""
    ver, chunks = r.chunks(template[template.find(b"PPSF") :])
    notes = sorted(song["notes"], key=lambda n: n["tick"])
    if not notes:
        raise ValueError("notes is empty")
    end_tick = max(n["tick"] + n["dur"] for n in notes)
    events = [note_event(n) for n in notes]
    tempo_idx, meter_idx = len(events), len(events) + 1
    events.append(auto_event(0, round(song["bpm"] * 10000)))
    events.append(auto_event(0, (4 << 8) | 4))
    # song["params"] = {"PIT": [[tick, 値], ...], ...}。値は VOCALOID の範囲（PIT は −8192〜8191、他は 0〜127）
    param_idx = {}
    for name, pts in (song.get("params") or {}).items():
        if name not in PARAMS:
            raise KeyError(name)
        param_idx[name] = []
        for tick, v in sorted(pts):
            param_idx[name].append(len(events))
            events.append(auto_event(int(tick), int(v) & 0xFFFFFFFF))
    out = b""
    for tag, data in chunks:
        if tag == b"EVTS":
            data = venc(len(events)) + b"".join(events) + b"\x00"
        elif tag == b"CLPS":
            data = rebuild_clps(data, len(notes), tempo_idx, meter_idx, end_tick, param_idx)
        elif tag == b"EDTS":
            data = rebuild_edts(data, notes)
        elif tag == b"PROJ" and song.get("singer"):
            data = set_singer(data, song["singer"])
        out += tag + struct.pack("<I", len(data)) + data
    body = struct.pack("<H", len(ver)) + ver + out
    return b"PPSF" + struct.pack("<I", len(body)) + body
