"""字: 書体の一覧・字ごとの出方（ぼけて晴れる・弾む・落ちる・叩きつける…）・塗り（網点・押し出し・ネオン・グラデーション）・縦書き。

  Text("自由研究", font="mincho_heavy", size=260, pos=(600, 500), times=[t0, t0 + .1], enter="blur", style=Style(fill=(1, .3, .6)))

字は 1 字ずつ層になり、times（字ごとの出る時刻）か start＋stagger で出る。字の並び全体は Group なので、
まとめて動かす（pos・scale・rot を Track に）こともできる。書体は語ごとに選ぶ（1 本の MV で何種も使う）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image as PImage
from PIL import ImageDraw, ImageFont

from . import fx
from .core import H, W, Group, Layer, ease, tex, val

# ---------------------------------------------------------------- 書体

_HERE = Path(__file__).resolve()
_ROOTS = [
    Path(os.environ.get("MOGRAPH_FONTS", "")) if os.environ.get("MOGRAPH_FONTS") else None,
    Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts" if os.environ.get("LOCALAPPDATA") else None,
]
# 手元で前に落とした OFL の書体（Google Fonts）。無ければ次の候補へ落ちる
for up in _HERE.parents:
    if up.name == "dtm":
        _ROOTS += [up / "scratch/deco1/fonts", up / "scratch/kusa1/video/fonts", up.parent / "agent/tools/fonts",
                   up.parent / "utau-kit/fonts/Corporate-Logo-Bold-ver3"]
        break
_ROOTS = [r for r in _ROOTS if r and r.exists()]

# 役の名前 → 候補のファイル（上から探す）
FONTS: dict[str, list[str]] = {
    "mincho": ["yumindb.ttf", "BIZ-UDMinchoM.ttc", "NotoSerifJP-VF.ttf", "msmincho.ttc"],
    "mincho_light": ["yuminl.ttf", "yumin.ttf", "msmincho.ttc"],
    "mincho_heavy": ["craftmincho.otf", "ShipporiAntique-Regular.ttf", "yumindb.ttf"],
    "antique": ["ZenAntique-Regular.ttf", "ShipporiAntique-Regular.ttf", "yumindb.ttf"],
    "gothic": ["YuGothB.ttc", "BIZ-UDGothicB.ttc", "meiryob.ttc"],
    "gothic_light": ["YuGothL.ttc", "YuGothR.ttc", "meiryo.ttc"],
    "gothic_heavy": ["DelaGothicOne-Regular.ttf", "YuGothB.ttc"],
    "round": ["RocknRollOne-Regular.ttf", "YuGothB.ttc"],
    "logo": ["Corporate-Logo-Bold-ver3.otf", "YuGothB.ttc"],
    "hand": ["UDDigiKyokashoN-B.ttc", "UDDigiKyokashoN-R.ttc", "YuGothM.ttc"],
    "pixel": ["DotGothic16-Regular.ttf", "misaki_gothic.ttf", "msgothic.ttc"],
    "sans": ["NotoSansJP-VF.ttf", "YuGothM.ttc"],
    "latin": ["segoeuib.ttf", "arialbd.ttf", "YuGothB.ttc"],
    "latin_serif": ["georgiab.ttf", "timesbd.ttf", "yumindb.ttf"],
    "latin_script": ["segoesc.ttf", "segoepr.ttf", "georgiai.ttf"],
    "mono": ["UbuntuMono[wght].ttf", "consola.ttf", "msgothic.ttc"],
}


def font_path(name: str) -> str:
    """役の名前かファイル名かパスから、ある書体のパスを返す"""
    if os.path.exists(name):
        return name
    cands = FONTS.get(name, [name])
    for c in cands:
        for r in _ROOTS:
            p = r / c
            if p.exists():
                return str(p)
    for r in _ROOTS:  # 最後は游ゴシック
        p = r / "YuGothB.ttc"
        if p.exists():
            return str(p)
    raise FileNotFoundError(name)


_FONT_CACHE: dict = {}


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    k = (name, size)
    if k not in _FONT_CACHE:
        _FONT_CACHE[k] = ImageFont.truetype(font_path(name), size)
    return _FONT_CACHE[k]


def available() -> dict[str, str]:
    """役ごとに実際に使われる書体のファイル名（確かめ用）"""
    return {k: os.path.basename(font_path(k)) for k in FONTS}


# ---------------------------------------------------------------- 塗り


@dataclass
class Style:
    fill: tuple = (1.0, 1.0, 1.0)
    fill2: tuple | None = None  # 縦のグラデーションの下の色
    stroke: float = 0.0  # ふちの太さ（字の大きさに対する割合ではなく画素）
    stroke_rgb: tuple = (0.0, 0.0, 0.0)
    halftone: float = 0.0  # 網点で塗る（間隔の画素。0 で無し）
    halftone_bg: tuple | None = None  # 網点の地（None で透過）
    extrude: int = 0  # 押し出しの段の数（立体の字）
    extrude_dir: tuple = (1.0, 1.0)
    extrude_rgb: tuple = (0.2, 0.2, 0.25)
    outline_only: bool = False  # ふちだけ（ネオン向き）
    italic: float = 0.0  # 斜体の傾き（0.2 くらい）
    extra: dict = field(default_factory=dict)

    def key(self):
        return (self.fill, self.fill2, self.stroke, self.stroke_rgb, self.halftone, self.halftone_bg, self.extrude,
                self.extrude_dir, self.extrude_rgb, self.outline_only, self.italic)


def _c(c, a=255):
    return tuple(int(max(0, min(1, x)) * 255) for x in c) + (a,)


_GLYPHS: dict = {}


def glyph(ch: str, font_name: str, size: int, style: Style, rotate90=False):
    """1 字を RGBA の PIL 画像に。返り値 (画像, 字の箱の左上から見た字の基準のずれ)"""
    k = (ch, font_name, size, style.key(), rotate90)
    if k in _GLYPHS:
        return _GLYPHS[k]
    f = font(font_name, size)
    pad = int(style.stroke * 2 + style.extrude * max(abs(style.extrude_dir[0]), abs(style.extrude_dir[1])) + size * 0.25)
    bw, bh = int(size * 1.6) + pad * 2, int(size * 1.6) + pad * 2
    ox, oy = pad + size * 0.3, pad + size * 0.3

    def mask(dx=0.0, dy=0.0, sw=0):
        m = PImage.new("L", (bw, bh), 0)
        ImageDraw.Draw(m).text((ox + dx, oy + dy), ch, font=f, fill=255, stroke_width=int(sw), stroke_fill=255)
        return m

    im = PImage.new("RGBA", (bw, bh), (0, 0, 0, 0))
    if style.extrude:
        ex, ey = style.extrude_dir
        for i in range(style.extrude, 0, -1):
            k2 = 0.7 + 0.3 * (1 - i / style.extrude)
            col = _c(tuple(c * k2 for c in style.extrude_rgb))
            im.paste(PImage.new("RGBA", (bw, bh), col), (0, 0), mask(ex * i, ey * i, style.stroke))
    if style.stroke > 0:
        im.paste(PImage.new("RGBA", (bw, bh), _c(style.stroke_rgb)), (0, 0), mask(sw=style.stroke))
    body = mask()
    if style.outline_only:
        inner = mask()
        ring = PImage.new("L", (bw, bh), 0)
        ring.paste(mask(sw=max(2, size // 22)), (0, 0))
        arr = np.maximum(0, np.asarray(ring, np.int16) - np.asarray(inner, np.int16)).astype(np.uint8)
        body = PImage.fromarray(arr)
    fill = np.zeros((bh, bw, 4), np.float32)
    c0 = np.array(style.fill, np.float32)
    if style.fill2 is not None:
        ys = np.linspace(0, 1, bh, dtype=np.float32)[:, None, None]
        top, bot = oy + size * 0.1, oy + size * 1.05
        k3 = np.clip((ys * bh - top) / (bot - top), 0, 1)
        fill[..., :3] = c0 * (1 - k3) + np.array(style.fill2, np.float32) * k3
    else:
        fill[..., :3] = c0
    fill[..., 3] = 1
    if style.halftone > 0:
        sp = style.halftone
        yy, xx = np.mgrid[0:bh, 0:bw].astype(np.float32)
        u, v = (xx + yy) / sp / 1.414, (xx - yy) / sp / 1.414
        d = np.sqrt((u - np.round(u)) ** 2 + (v - np.round(v)) ** 2)
        ys = np.clip((yy - oy) / (size * 1.1), 0, 1)
        rad = 0.15 + 0.4 * ys  # 下ほど点が大きい
        dot = np.clip((rad - d) * sp * 0.8, 0, 1)
        if style.halftone_bg is not None:
            fill[..., :3] = np.array(style.halftone_bg, np.float32) * (1 - dot[..., None]) + fill[..., :3] * dot[..., None]
        else:
            fill[..., 3] = dot
    a = np.asarray(body, np.float32) / 255.0
    fl = PImage.fromarray((np.dstack([fill[..., :3], fill[..., 3] * a]) * 255).astype(np.uint8), "RGBA")
    im = PImage.alpha_composite(im, fl)
    if style.italic:
        im = im.transform(im.size, PImage.AFFINE, (1, style.italic, -style.italic * bh * 0.5, 0, 1, 0), resample=PImage.BICUBIC)
    if rotate90:
        im = im.rotate(-90, resample=PImage.BICUBIC, center=(ox + size * 0.5, oy + size * 0.55))
    res = (im, (ox, oy))
    _GLYPHS[k] = res
    return res


# ---------------------------------------------------------------- 出方・消え方


def _enter(kind, p, rnd):
    """p は 0〜1（出始め→出きり）。返り値 dict: dx, dy, scale, rot, alpha, blur"""
    e = {"dx": 0.0, "dy": 0.0, "scale": 1.0, "rot": 0.0, "alpha": 1.0, "blur": 0.0}
    if p >= 1:
        return e
    if kind == "type":
        return e if p >= 0 else {**e, "alpha": 0.0}
    q = max(0.0, p)
    if kind == "blur":  # ぼけた大きめの字が晴れて縮む（手本 1.85 秒）
        k = ease("out3", q)
        e.update(alpha=ease("out2", min(1, q * 1.6)), scale=1.35 - 0.35 * k, blur=18 * (1 - k))
    elif kind == "pop":
        e.update(alpha=min(1, q * 4), scale=ease("outback2", q))
    elif kind == "drop":
        e.update(alpha=min(1, q * 3), dy=-90 * (1 - ease("outback", q)))
    elif kind == "rise":
        e.update(alpha=min(1, q * 2), dy=70 * (1 - ease("out4", q)))
    elif kind == "slam":  # 大きく叩きつける
        k = ease("out4", q)
        e.update(alpha=min(1, q * 5), scale=2.6 - 1.6 * k, rot=rnd * 14 * (1 - k), blur=6 * (1 - k))
    elif kind == "spin":
        k = ease("outback", q)
        e.update(alpha=min(1, q * 3), rot=-120 * (1 - k), scale=0.3 + 0.7 * k)
    elif kind == "slide":
        e.update(alpha=min(1, q * 3), dx=-140 * (1 - ease("out4", q)), blur=8 * (1 - q))
    elif kind == "stamp":  # 判を押す: 大きく出て一瞬で縮み、少し跳ね返る
        k = ease("outback2", q)
        e.update(alpha=1.0 if q > 0 else 0.0, scale=1.9 - 0.9 * k)
    elif kind == "glitch":
        on = (int(q * 9) % 2 == 0) or q > 0.75
        e.update(alpha=1.0 if on else 0.0, dx=(rnd * 40) * (1 - q))
    else:
        raise ValueError(kind)
    return e


def _exit(kind, p, rnd):
    e = {"dx": 0.0, "dy": 0.0, "scale": 1.0, "rot": 0.0, "alpha": 1.0, "blur": 0.0}
    if p <= 0:
        return e
    q = min(1.0, p)
    if kind == "cut":
        e["alpha"] = 0.0
    elif kind == "fade":
        e["alpha"] = 1 - q
    elif kind == "blur":
        e.update(alpha=1 - ease("in2", q), blur=16 * q, scale=1 + 0.2 * q)
    elif kind == "fall":
        e.update(dy=400 * ease("in3", q), rot=rnd * 50 * q, alpha=1 - ease("in4", q))
    elif kind == "shrink":
        e.update(scale=1 - ease("in3", q), alpha=1 - q * 0.3)
    elif kind == "fly":
        e.update(dx=900 * ease("in3", q), blur=10 * q, alpha=1 - ease("in4", q))
    else:
        raise ValueError(kind)
    return e


_SMALL = set("ゃゅょっぁぃぅぇぉャュョッァィゥェォヮゎ")
_ROT = set("ー〜～…‥－―(（)）「」『』[]［］<>＜＞-~")
_PUNCT = set("、。，．")


class Text(Group):
    """字の並び。times を渡すと字ごとの出る時刻（足りない分は最後から stagger で続ける）。

    pos は字の並びの基準点（align の位置）。vertical=True で縦書き（右上から下へ）。
    enter / exit は出方・消え方の名前、exit_at はまとめて消え始める時刻（None で消えない）。
    jitter は字ごとの大きさ・角度のばらつき（手描きふうの並び）。
    """

    def __init__(self, text, *, font="gothic", size=120, pos=(W / 2, H / 2), align="center", vertical=False,
                 style: Style | None = None, start=0.0, times=None, stagger=0.08, enter="blur", enter_dur=0.14,
                 exit=None, exit_at=None, exit_dur=0.2, exit_stagger=0.02, tracking=0.0, jitter=0.0, seed=0,
                 line_gap=1.25, glyph_fx=(), **kw):
        self.font_name, self.size = font, size
        self.style = style or Style()
        rng = np.random.default_rng(seed)
        lines = text.split("\n")
        chars = []  # (ch, x, y, rot90)
        f = globals()["font"](font, size)
        for li, line in enumerate(lines):
            if vertical:
                x = -li * size * line_gap
                y = 0.0
                for ch in line:
                    adv = size * (1 + tracking)
                    dx = dy = 0.0
                    if ch in _SMALL:
                        dx, dy = size * 0.1, -size * 0.1
                    if ch in _PUNCT:
                        dx, dy = size * 0.6, -size * 0.55
                    chars.append((ch, x + dx, y + dy, ch in _ROT))
                    y += adv
            else:
                x = 0.0
                y = li * size * line_gap
                for ch in line:
                    chars.append((ch, x, y, False))
                    x += f.getlength(ch) + size * tracking
        if not chars:
            chars = [(" ", 0, 0, False)]
        xs = [c[1] for c in chars]
        ys = [c[2] for c in chars]
        if vertical:
            x0, x1 = min(xs), max(xs) + size
            y0, y1 = 0.0, max(ys) + size
        else:
            x0, x1 = 0.0, max(c[1] + f.getlength(c[0]) for c in chars)
            y0, y1 = min(ys), max(ys) + size
        bw, bh = x1 - x0, y1 - y0
        ax = {"left": 0.0, "center": 0.5, "right": 1.0}[align]
        p0 = val(pos, 0) if not callable(pos) else pos(start)
        ox = p0[0] - x0 - bw * ax
        oy = p0[1] - y0 - bh * 0.5 if not vertical else p0[1] - y0
        if vertical:
            ox = p0[0] - x1 + size * (1 - ax)  # 縦書きは右の行が基準
        n = len(chars)
        ts = list(times) if times is not None else []
        while len(ts) < n:
            ts.append((ts[-1] + stagger) if ts else start)
        self.box = (ox + x0, oy + y0, ox + x1, oy + y1)
        cxb, cyb = (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2
        # 動かす・回す・画面の外にはみ出すときは、字を画面の真ん中に組んでから Group ごと動かす（画面の外は描かれないため）
        inside = self.box[0] >= 0 and self.box[1] >= 0 and self.box[2] <= W and self.box[3] <= H
        moved = callable(pos) or not isinstance(pos, tuple) or "scale" in kw or "rot" in kw or not inside
        sx, sy = (W / 2 - cxb, H / 2 - cyb) if moved else (0.0, 0.0)
        layers = []
        self.glyph_times = ts[:n]
        for i, (ch, x, y, r90) in enumerate(chars):
            if ch.strip() == "":
                continue
            im, (gx, gy) = glyph(ch, font, size, self.style, rotate90=r90)
            cx, cy = ox + x - gx + im.width / 2 + sx, oy + y - gy + im.height / 2 + sy
            rnd = float(rng.uniform(-1, 1))
            js = 1 + jitter * float(rng.uniform(-1, 1))
            jr = jitter * 25 * float(rng.uniform(-1, 1))
            t_in = ts[i]
            t_out = None if exit_at is None else exit_at + i * exit_stagger
            layers.append(_GlyphLayer(im, (cx, cy), t_in, enter, enter_dur, t_out, exit, exit_dur, rnd, js, jr, glyph_fx))
        if not moved:
            mv = (W / 2, H / 2)
        elif callable(pos) or not isinstance(pos, tuple):
            mv = lambda t: (cxb + val(pos, t)[0] - p0[0], cyb + val(pos, t)[1] - p0[1])  # noqa: E731
        else:
            mv = (cxb, cyb)
        kw.setdefault("start", start - 1e-6)
        if exit_at is not None and exit is not None:
            kw.setdefault("end", exit_at + n * exit_stagger + exit_dur + 0.05)
        super().__init__(layers, pos=mv, **kw)

    @property
    def center(self):
        return ((self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2)


class _GlyphLayer(Layer):
    def __init__(self, im, pos, t_in, enter, enter_dur, t_out, exit, exit_dur, rnd, js, jr, glyph_fx):
        super().__init__(pos=self._pos, scale=self._scale, rot=self._rot, opacity=self._alpha, start=t_in - 1e-6,
                         fx=[self._blur] + list(glyph_fx))
        self.T = tex(im)
        self.p, self.t_in, self.enter, self.ed = pos, t_in, enter, enter_dur
        self.t_out, self.exit, self.xd = t_out, exit, exit_dur
        self.rnd, self.js, self.jr = rnd, js, jr
        if t_out is not None and exit is not None:
            self.end = t_out + exit_dur + 1e-3

    def _st(self, t):
        e = _enter(self.enter, (t - self.t_in) / max(1e-3, self.ed), self.rnd)
        if self.t_out is not None and self.exit is not None and t >= self.t_out:
            x = _exit(self.exit, (t - self.t_out) / max(1e-3, self.xd), self.rnd)
            e = {"dx": e["dx"] + x["dx"], "dy": e["dy"] + x["dy"], "scale": e["scale"] * x["scale"], "rot": e["rot"] + x["rot"],
                 "alpha": e["alpha"] * x["alpha"], "blur": e["blur"] + x["blur"]}
        return e

    def _pos(self, t):
        e = self._st(t)
        return (self.p[0] + e["dx"], self.p[1] + e["dy"])

    def _scale(self, t):
        return self._st(t)["scale"] * self.js

    def _rot(self, t):
        return self._st(t)["rot"] + self.jr

    def _alpha(self, t):
        return self._st(t)["alpha"]

    def _blur(self, img, t):
        b = self._st(t)["blur"]
        return fx.gauss(img, b) if b > 0.4 else img

    def source(self, t):
        return self.T


def subtitle(text, start, end, size=34, y=H - 46, font="gothic", rgb=(1, 1, 1), stroke=4, **kw):
    """下の小さな字幕（歌詞の 1 行）"""
    return Text(text, font=font, size=size, pos=(W / 2, y), style=Style(fill=rgb, stroke=stroke, stroke_rgb=(0.05, 0.05, 0.08)),
                start=start, stagger=0.0, enter="type", exit="cut", exit_at=end, exit_stagger=0.0, exit_dur=0.01, **kw)

