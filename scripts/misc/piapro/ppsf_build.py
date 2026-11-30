"""型紙の PPSF の音符だけを差し替えて、Piapro Studio 2 の状態を作る。

差し替えるのは EVTS（エンジンが歌う音符）・CLPS（音符と自動化の参照）・EDTS（エディタに出る音符）。
ほかのチャンク（歌手・ミキサー・プラグイン）は型紙のまま。歌手は型紙の MIKU_V4X_Solid_EVEC。
ビブラート・PIT・強弱は出さない。
"""
import struct

import ppsf_read as r

# 型紙の自動化クリップの番号（template.ppsf で固定）
TEMPO_CLIP, METER_CLIP = 55, 57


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


def note_event(n):
    body = struct.pack("<IBIB", n["tick"], n["midi"], n["dur"], n.get("vel", 64))
    body += bytes.fromhex("08000032327f")
    body += vstr(n["lyric"]) + b"\x00" + vstr(n["ph"])
    # ビブラートなし: handle, depth "normal", flag, rate "", start, amp[], freq[], 末尾
    body += b"\x00\x00" + vstr("normal") + b"\x00\x00" + b"\x00\x00" + b"\x00\x00" + b"\x00\x00"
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
    body = struct.pack("<IIIHHBBII", n["tick"], n["dur"], n["dur"], 0, 0, 0, 0, 0, 0xFFFFFFFF)
    body += venc(1) + editor_data(b"VSQS", vsqs)
    body += idxarr([i, 0xFFFFFFFF, 0xFFFFFFFF])
    body += venc(5) + vsqa
    return editor_data(b"ENOT", body)


def rebuild_clps(b, n_notes, tempo_idx, meter_idx, end_tick):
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
                data = struct.pack("<HB", a["f4"], a["f6"]) + idxarr(ev)
                data += b"".join(idxarr([]) for _ in a["subs"]) + a["tail"]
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
    out = b""
    for tag, data in chunks:
        if tag == b"EVTS":
            data = venc(len(events)) + b"".join(events) + b"\x00"
        elif tag == b"CLPS":
            data = rebuild_clps(data, len(notes), tempo_idx, meter_idx, end_tick)
        elif tag == b"EDTS":
            data = rebuild_edts(data, notes)
        out += tag + struct.pack("<I", len(data)) + data
    body = struct.pack("<H", len(ver)) + ver + out
    return b"PPSF" + struct.pack("<I", len(body)) + body
