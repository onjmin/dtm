"""Piapro Studio 2 の状態（旧 PPSF 形式）を読む部品。形式は LibreSVIP の legacy_model.py に合わせた。

単体で `python ppsf_read.py 状態.ppsf` とすると、チャンクと音符を一覧する。
"""
import struct
import sys


def varint(b, o):
    r = 0
    for _ in range(5):
        x = b[o]
        o += 1
        r = (r << 7) | (x & 0x7F)
        if not x & 0x80:
            return r, o
    raise ValueError("varint over 5 bytes")


def vstr(b, o):
    n, o = varint(b, o)
    return b[o : o + n].decode("utf-8"), o + n


def chunks(d):
    """PPSF → (版の文字列, [(タグ, 中身)])。"""
    assert d[:4] == b"PPSF"
    total = struct.unpack_from("<I", d, 4)[0]
    vl = struct.unpack_from("<H", d, 8)[0]
    o, end, out = 10 + vl, 8 + total, []
    while o < end:
        tag, sz = d[o : o + 4], struct.unpack_from("<I", d, o + 4)[0]
        out.append((tag, d[o + 8 : o + 8 + sz]))
        o += 8 + sz
    return d[10 : 10 + vl], out


def events(b):
    """EVTS → [(種類, 中身)]。種類 8 が V3 の音符、0 が自動化（テンポ・拍子・PIT など）。"""
    n, o = varint(b, 0)
    ev = []
    for _ in range(n):
        t, sz = b[o], struct.unpack_from("<H", b, o + 1)[0]
        ev.append((t, b[o + 3 : o + 3 + sz]))
        o += 3 + sz
    return ev


def v3note(e):
    tick, note, dur, vel = struct.unpack_from("<IBIB", e, 0)
    lyric, o = vstr(e, 16)
    ph, o = vstr(e, o + 1)
    return dict(tick=tick, midi=note, dur=dur, vel=vel, lyric=lyric, ph=ph)


def clips(b):
    """CLPS → 7種のクリップの並び [(タグ, 番号, 中身)] と残り。"""
    o, lists = 0, []
    for _ in range(7):
        n, o = varint(b, o)
        lst = []
        for _ in range(n):
            tag, sz = b[o : o + 4], struct.unpack_from("<I", b, o + 4)[0]
            idx = struct.unpack_from("<H", b, o + 8)[0]
            lst.append((tag, idx, b[o + 10 : o + 8 + sz]))
            o += 8 + sz
        lists.append(lst)
    return lists, b[o:]


def idxarr(b, o):
    n, o = varint(b, o)
    return list(struct.unpack_from("<%dI" % n, b, o)), o + 4 * n


def amcl(b):
    f4, f6 = struct.unpack_from("<HB", b, 0)
    ev, o = idxarr(b, 3)
    subs = []
    for _ in range(f4 - 1):
        s, o = idxarr(b, o)
        subs.append(s)
    return dict(f4=f4, f6=f6, ev=ev, subs=subs, tail=b[o:])


def v3cl(b):
    ev, o = idxarr(b, 3)
    name, o = vstr(b, o)
    return dict(pre=b[:3], ev=ev, name=name, rest=b[o:])


if __name__ == "__main__":
    d = open(sys.argv[1], "rb").read()
    ver, cs = chunks(d[d.find(b"PPSF") :])
    print(ver.decode(), [(t.decode(), len(x)) for t, x in cs])
    for t, e in events(dict(cs)[b"EVTS"]):
        if t == 8:
            print(v3note(e))
