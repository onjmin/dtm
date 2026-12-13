"""地と質感: 網点・水玉・縞・格子（透視も）・放射・柄の敷き詰め・雲・漂う粒・光の漏れ。

どれも層（Fn か Image）を返す。地は情報量を落とすのが基本（手本の地は明るさの差 5% ほどの柄）。
色は (r, g, b) の 0〜1。動く量（scroll・drift）は定数・Track・関数のどれでもよい。
"""

from __future__ import annotations

import math

import numpy as np
import torch

from .core import DEV, H, W, Fn, Image, Tex, val


def _rgb(c):
    return torch.tensor(c, device=DEV, dtype=torch.float32).view(3, 1, 1)


def _screen_xy():
    ys = torch.arange(H, device=DEV, dtype=torch.float32) + 0.5
    xs = torch.arange(W, device=DEV, dtype=torch.float32) + 0.5
    return torch.meshgrid(ys, xs, indexing="ij")


_YY, _XX = None, None


def _xy():
    global _YY, _XX
    if _YY is None:
        _YY, _XX = _screen_xy()
    return _XX, _YY


def _opaque(rgb):
    return torch.cat([rgb, torch.ones_like(rgb[:1])], 0)


def _mix(c0, c1, m):
    return _rgb(c0) * (1 - m) + _rgb(c1) * m


def dots(bg, fg, spacing=48.0, radius=0.22, angle=0.0, scroll=(0.0, 0.0), stagger=True, **kw):
    """水玉（網点）。radius は間隔に対する割合"""

    def f(t):
        xx, yy = _xy()
        sx, sy = val(scroll, t)
        a = math.radians(val(angle, t))
        x, y = xx - sx, yy - sy
        u = (x * math.cos(a) + y * math.sin(a)) / spacing
        v = (-x * math.sin(a) + y * math.cos(a)) / spacing
        if stagger:
            u = u + 0.5 * (torch.floor(v) % 2)
        d = torch.sqrt((u - torch.floor(u) - 0.5) ** 2 + (v - torch.floor(v) - 0.5) ** 2)
        r = val(radius, t)
        m = ((r - d) * spacing * 0.7).clamp(0, 1)
        return _opaque(_mix(bg, fg, m))

    return Fn(f, **kw)


def stripes(c0, c1, width=60.0, angle=45.0, scroll=0.0, ratio=0.5, **kw):
    """斜めの縞。scroll は縞に直角な向きに流れる画素"""

    def f(t):
        xx, yy = _xy()
        a = math.radians(val(angle, t))
        u = (xx * math.cos(a) + yy * math.sin(a) - val(scroll, t)) / width
        fr = u - torch.floor(u)
        aa = 1.5 / width
        m = ((fr - ratio) / aa).clamp(0, 1) * ((1 - fr) / aa).clamp(0, 1)
        return _opaque(_mix(c0, c1, m))

    return Fn(f, **kw)


def grid(bg, line, spacing=64.0, width=2.0, scroll=(0.0, 0.0), perspective=None, **kw):
    """格子。perspective=(地平線の y, 奥行きの強さ) で床のような透視の格子にする"""

    def f(t):
        xx, yy = _xy()
        sx, sy = val(scroll, t)
        if perspective is None:
            u = (xx - sx) / spacing
            v = (yy - sy) / spacing
            du = (u - torch.round(u)).abs() * spacing
            dv = (v - torch.round(v)).abs() * spacing
            fade = torch.ones_like(u)
        else:  # 床: 地平線 hy より下だけ。Z = depth / (y - hy)、X = (x - 中央) * Z / 600
            hy, depth = val(perspective, t)
            dy = (yy - hy).clamp(min=1.0)
            Z = depth / dy
            X = (xx - W / 2) * Z / 600.0
            u = (X + sx) / spacing
            v = (Z + sy) / spacing
            du = (u - torch.round(u)).abs() * spacing / (Z / 600.0)
            dv = (v - torch.round(v)).abs() * spacing / (depth / (dy * dy))
            fade = (dy / (H - hy) * 3).clamp(0, 1) * (yy > hy).float()
        m = torch.maximum((width - du).clamp(0, 1), (width - dv).clamp(0, 1)) * fade
        return _opaque(_mix(bg, line, m))

    return Fn(f, **kw)


def sunburst(c0, c1, rays=24, center=(W / 2, H / 2), rot=0.0, **kw):
    def f(t):
        xx, yy = _xy()
        cx, cy = val(center, t)
        ang = torch.atan2(yy - cy, xx - cx) + math.radians(val(rot, t))
        u = (ang / (2 * math.pi) * rays) % 1.0
        m = ((u - 0.5) * 40).clamp(0, 1) * ((1 - u) * 40).clamp(0, 1)
        return _opaque(_mix(c0, c1, m))

    return Fn(f, **kw)


def gradient(stops, angle=90.0, **kw):
    """線形のグラデーション。stops = [(0〜1, (r, g, b)), ...]、angle 90 で上から下"""

    def f(t):
        xx, yy = _xy()
        a = math.radians(val(angle, t))
        u = ((xx - W / 2) * math.cos(a) + (yy - H / 2) * math.sin(a)) / (abs(W * math.cos(a)) + abs(H * math.sin(a))) + 0.5
        out = _rgb(stops[0][1]).expand(3, H, W).clone()
        for (p0, c0), (p1, c1) in zip(stops[:-1], stops[1:]):
            k = ((u - p0) / max(1e-4, p1 - p0)).clamp(0, 1)
            out = torch.where((u >= p0)[None], _rgb(c0) * (1 - k) + _rgb(c1) * k, out)
        return _opaque(out)

    return Fn(f, **kw)


def clouds(c0, c1, scale=300.0, octaves=4, speed=(20.0, 0.0), seed=0, contrast=1.0, **kw):
    """ゆっくり流れる雲・煙（値のノイズを重ねたもの）"""
    rng = np.random.default_rng(seed)
    base = torch.tensor(rng.random((octaves, 64, 64)), device=DEV, dtype=torch.float32)

    def f(t):
        xx, yy = _xy()
        sx, sy = speed
        acc = torch.zeros((H, W), device=DEV)
        amp, tot = 1.0, 0.0
        for o in range(octaves):
            s = scale / (2**o)
            u = ((xx + sx * t * (1 + o * 0.3)) / s) % 64
            v = ((yy + sy * t * (1 + o * 0.3)) / s) % 64
            g = torch.stack([u / 32 - 1, v / 32 - 1], -1)[None]
            n = torch.nn.functional.grid_sample(base[o][None, None], g, mode="bilinear", padding_mode="reflection", align_corners=False)[0, 0]
            acc += n * amp
            tot += amp
            amp *= 0.5
        m = (((acc / tot) - 0.5) * contrast + 0.5).clamp(0, 1)
        return _opaque(_mix(c0, c1, m))

    return Fn(f, **kw)


def tile(img, scale=1.0, scroll=(0.0, 0.0), rot=0.0, **kw):
    """柄の絵を敷き詰めて流す"""
    L = Image(img, pos=lambda t: (W / 2 + val(scroll, t)[0], H / 2 + val(scroll, t)[1]), scale=scale, rot=rot, tile=True,
              motion_blur=False, **kw)
    return L


def particles(n=60, rgb=(1, 1, 1), size=(2.0, 6.0), speed=(-15.0, -40.0), sway=20.0, seed=1, alpha=(0.3, 0.9), blur=1.2, **kw):
    """漂う粒（ほこり・光の粒）。画面の中で決まった数が流れ続ける"""
    rng = np.random.default_rng(seed)
    x0 = torch.tensor(rng.uniform(0, W, n), device=DEV, dtype=torch.float32)
    y0 = torch.tensor(rng.uniform(0, H, n), device=DEV, dtype=torch.float32)
    sz = torch.tensor(rng.uniform(*size, n), device=DEV, dtype=torch.float32)
    al = torch.tensor(rng.uniform(*alpha, n), device=DEV, dtype=torch.float32)
    ph = torch.tensor(rng.uniform(0, 2 * math.pi, n), device=DEV, dtype=torch.float32)
    k = torch.tensor(rng.uniform(0.5, 1.5, n), device=DEV, dtype=torch.float32)
    c = _rgb(rgb)

    def f(t):
        xx, yy = _xy()
        vx, vy = speed
        px = (x0 + vx * k * t + sway * torch.sin(ph + t * 0.8 * k)) % W
        py = (y0 + vy * k * t) % H
        a = torch.zeros((H, W), device=DEV)
        for i in range(n):  # 粒は少ないので 1 つずつ小さな範囲に描く
            r = float(sz[i]) + blur * 2
            xa, xb = int(max(0, px[i] - r - 1)), int(min(W, px[i] + r + 2))
            ya, yb = int(max(0, py[i] - r - 1)), int(min(H, py[i] + r + 2))
            if xb <= xa or yb <= ya:
                continue
            d = torch.sqrt((xx[ya:yb, xa:xb] - px[i]) ** 2 + (yy[ya:yb, xa:xb] - py[i]) ** 2)
            m = ((sz[i] - d) / max(0.5, blur) + 0.5).clamp(0, 1) * al[i]
            a[ya:yb, xa:xb] = torch.maximum(a[ya:yb, xa:xb], m)
        return torch.cat([c * a, a[None]], 0)

    kw.setdefault("blend", "screen")
    return Fn(f, **kw)


def leak(colors=((1.0, 0.45, 0.7), (1.0, 0.85, 0.6)), strength=0.6, speed=0.15, seed=3, **kw):
    """光の漏れ（大きな柔らかい色の塊が画面の端を流れる）。blend=screen で重ねる"""
    rng = np.random.default_rng(seed)
    P = rng.uniform(0, 2 * math.pi, (len(colors), 3))

    def f(t):
        xx, yy = _xy()
        out = torch.zeros((3, H, W), device=DEV)
        st = val(strength, t)
        for i, c in enumerate(colors):
            cx = W * (0.5 + 0.55 * math.sin(speed * t * 2 * math.pi + P[i, 0]))
            cy = H * (0.5 + 0.45 * math.sin(speed * 0.7 * t * 2 * math.pi + P[i, 1]))
            r = W * (0.35 + 0.1 * math.sin(t + P[i, 2]))
            m = torch.exp(-(((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * r * r)))
            out += _rgb(c) * m * st
        a = out.max(0, keepdim=True)[0].clamp(0, 1)
        return torch.cat([out.clamp(0, 1), a], 0)

    kw.setdefault("blend", "screen")
    return Fn(f, **kw)


def pattern_tex(draw, size=(256, 256)) -> Tex:
    """PIL で 1 枚の柄を描いて Tex に（tile と組む）。draw(ImageDraw, w, h)"""
    from PIL import Image as PImage
    from PIL import ImageDraw

    from .core import tex

    im = PImage.new("RGBA", size, (0, 0, 0, 0))
    draw(ImageDraw.Draw(im), *size)
    return tex(im, key=("pattern", id(draw), size))
