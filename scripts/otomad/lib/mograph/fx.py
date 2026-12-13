"""層と画面に掛ける効果。どれも `f(img, t) -> img` を返す関数で、層の fx=[...] にも場面の post=[...] にも入れられる。

img は (3, H, W) の画面か、掛け済みアルファの (4, H, W) の層。強さなどの値は定数・Track・関数のどれでもよい。

  ぼかし blur・流し directional・放射 radial・回転 spin・光 glow・ふち stroke・影 shadow・色のずれ chroma・
  周辺減光 vignette・粒 grain・網点 halftone・色の寄せ grade・ポスタリゼーション posterize・走査線 scanlines
"""

from __future__ import annotations

import math

import torch
import torch.nn.functional as F

from .core import DEV, val

# ---------------------------------------------------------------- ぼかしの下ごしらえ


def _gauss_kernel(sigma: float) -> torch.Tensor:
    r = max(1, int(math.ceil(sigma * 3)))
    x = torch.arange(-r, r + 1, device=DEV, dtype=torch.float32)
    k = torch.exp(-(x * x) / (2 * sigma * sigma))
    return k / k.sum()


def gauss(img: torch.Tensor, sigma: float) -> torch.Tensor:
    """ガウスぼかし。大きいぼかしは縮めてからかけて戻す（速さのため）"""
    if sigma < 0.3:
        return img
    x = img[None]
    down = 1
    while sigma / down > 6 and min(x.shape[2:]) > 64:
        x = F.avg_pool2d(x, 2)
        down *= 2
    s = sigma / down
    k = _gauss_kernel(s)
    c = x.shape[1]
    r = (k.numel() - 1) // 2
    x = F.conv2d(F.pad(x, (r, r, 0, 0), mode="replicate"), k.view(1, 1, 1, -1).expand(c, 1, 1, -1), groups=c)
    x = F.conv2d(F.pad(x, (0, 0, r, r), mode="replicate"), k.view(1, 1, -1, 1).expand(c, 1, -1, 1), groups=c)
    if down > 1:
        x = F.interpolate(x, size=img.shape[1:], mode="bilinear", align_corners=False)
    return x[0]


def _grid(h, w):
    ys = (torch.arange(h, device=DEV, dtype=torch.float32) + 0.5) / h * 2 - 1
    xs = (torch.arange(w, device=DEV, dtype=torch.float32) + 0.5) / w * 2 - 1
    yy, xx = torch.meshgrid(ys, xs, indexing="ij")
    return xx, yy


_GRID = {}


def grid(h, w):
    k = (h, w)
    if k not in _GRID:
        _GRID[k] = _grid(h, w)
    return _GRID[k]


def _warp(img, gx, gy, pad="zeros"):
    return F.grid_sample(img[None], torch.stack([gx, gy], -1)[None], mode="bilinear", padding_mode=pad, align_corners=False)[0]


# ---------------------------------------------------------------- 効果


def blur(sigma):
    return lambda img, t: gauss(img, val(sigma, t))


def directional(length, angle=0.0, samples=16):
    """角度 angle（度）の向きに length 画素だけ流す（流し撮り・横に払う切り替え）"""

    def f(img, t):
        L = val(length, t)
        if L < 1:
            return img
        a = math.radians(val(angle, t))
        h, w = img.shape[1:]
        xx, yy = grid(h, w)
        n = int(min(48, max(4, L / 3, samples)))
        acc = torch.zeros_like(img)
        for k in range(n):
            d = (k / (n - 1) - 0.5) * L
            acc += _warp(img, xx + d * math.cos(a) * 2 / w, yy + d * math.sin(a) * 2 / h, "border")
        return acc / n

    return f


def radial(strength, center=(0.5, 0.5), samples=20):
    """中心へ向かう放射のぼかし（寄り・引きの切り替え、トンネル）。strength は 0〜0.5 くらい"""

    def f(img, t):
        s = val(strength, t)
        if abs(s) < 0.002:
            return img
        h, w = img.shape[1:]
        xx, yy = grid(h, w)
        cx, cy = val(center, t)
        cx, cy = cx * 2 - 1, cy * 2 - 1
        n = int(min(40, max(6, samples * abs(s) / 0.15)))
        acc = torch.zeros_like(img)
        for k in range(n):
            z = 1 - s * k / (n - 1)
            acc += _warp(img, cx + (xx - cx) * z, cy + (yy - cy) * z, "border")
        return acc / n

    return f


def spin(angle_deg, center=(0.5, 0.5), samples=16):
    """中心まわりに回すぼかし"""

    def f(img, t):
        A = val(angle_deg, t)
        if abs(A) < 0.2:
            return img
        h, w = img.shape[1:]
        xx, yy = grid(h, w)
        cx, cy = val(center, t)
        cx, cy = cx * 2 - 1, cy * 2 - 1
        asp = w / h
        n = int(min(40, max(6, samples * abs(A) / 20)))
        acc = torch.zeros_like(img)
        for k in range(n):
            r = math.radians(A * (k / (n - 1) - 0.5))
            c, s = math.cos(r), math.sin(r)
            dx, dy = (xx - cx) * asp, yy - cy
            acc += _warp(img, cx + (c * dx - s * dy) / asp, cy + s * dx + c * dy, "border")
        return acc / n

    return f


def glow(sigma=18.0, strength=0.8, threshold=0.0, color=None):
    """明るい所（層なら形そのもの）をぼかして足す。color を渡すとその色の光にする"""

    def f(img, t):
        st = val(strength, t)
        if st <= 0:
            return img
        if img.shape[0] == 4:
            src = img
            if color is not None:
                c = torch.tensor(val(color, t), device=DEV, dtype=torch.float32).view(3, 1, 1)
                src = torch.cat([c * img[3:4], img[3:4]], 0)
            g = gauss(src, val(sigma, t)) * st
            out = img + g * (1 - img[3:4])
            out[3:4] = (img[3:4] + g[3:4] * (1 - img[3:4])).clamp(0, 1)
            return out
        lum = img.max(0, keepdim=True)[0]
        m = ((lum - threshold) / max(1e-3, 1 - threshold)).clamp(0, 1)
        src = img * m
        if color is not None:
            src = torch.tensor(val(color, t), device=DEV, dtype=torch.float32).view(3, 1, 1) * m
        return img + gauss(src, val(sigma, t)) * st

    return f


def stroke(width=6, rgb=(1, 1, 1), soft=1.0):
    """層の形のまわりにふちを付ける（掛け済み (4, H, W) 用）"""

    def f(img, t):
        wd = val(width, t)
        if wd < 0.5:
            return img
        a = img[3:4][None]
        k = int(math.ceil(wd))
        grown = F.max_pool2d(a, 2 * k + 1, stride=1, padding=k)[0]
        if soft > 0:
            grown = gauss(grown, soft)
        c = torch.tensor(val(rgb, t), device=DEV, dtype=torch.float32).view(3, 1, 1)
        ring = torch.cat([c * grown, grown], 0)
        return img + ring * (1 - img[3:4])

    return f


def shadow(dx=10, dy=14, sigma=8, alpha=0.5, rgb=(0, 0, 0)):
    def f(img, t):
        a = img[3:4]
        sh = torch.roll(a, shifts=(int(val(dy, t)), int(val(dx, t))), dims=(1, 2))
        sh = gauss(sh, val(sigma, t)) * val(alpha, t)
        c = torch.tensor(rgb, device=DEV, dtype=torch.float32).view(3, 1, 1)
        s = torch.cat([c * sh, sh], 0)
        return img + s * (1 - a)

    return f


def chroma(amount=4.0, radial_mode=True):
    """赤と青を逆へずらす（色収差）。radial_mode なら中心から外へ行くほど大きく"""

    def f(img, t):
        a = val(amount, t)
        if abs(a) < 0.2:
            return img
        h, w = img.shape[1:]
        xx, yy = grid(h, w)
        if radial_mode:
            r = 1 + a * 2 / w
            R = _warp(img, xx / r, yy / r, "border")
            B = _warp(img, xx * r, yy * r, "border")
        else:
            d = a * 2 / w
            R = _warp(img, xx - d, yy, "border")
            B = _warp(img, xx + d, yy, "border")
        out = img.clone()
        out[0] = R[0]
        out[2] = B[2]
        if img.shape[0] == 4:
            out[3] = torch.maximum(torch.maximum(R[3], B[3]), img[3])
        return out

    return f


def vignette(strength=0.35, softness=0.9):
    def f(img, t):
        h, w = img.shape[1:]
        xx, yy = grid(h, w)
        d = torch.sqrt(xx * xx + yy * yy) / math.sqrt(2)
        m = 1 - val(strength, t) * ((d - (1 - softness)).clamp(min=0) / softness) ** 2
        return img * m.clamp(0, 1)

    return f


def grain(amount=0.04, size=1.0, mono=True):
    """コマごとに変わる粒（フィルムの粒・紙の粒）"""

    def f(img, t):
        h, w = img.shape[1:]
        g = torch.Generator(device=DEV)
        g.manual_seed(int(t * 1000) & 0x7FFFFFFF)
        hh, ww = max(1, int(h / size)), max(1, int(w / size))
        n = torch.randn((1 if mono else 3, hh, ww), device=DEV, generator=g)
        if size != 1:
            n = F.interpolate(n[None], size=(h, w), mode="nearest")[0]
        rgb = img[:3] + n * val(amount, t) * (img[3:4] if img.shape[0] == 4 else 1)
        return torch.cat([rgb, img[3:4]], 0) if img.shape[0] == 4 else rgb

    return f


def halftone(spacing=10.0, strength=0.25, angle=45.0, rgb=None):
    """網点を重ねる（乗算）。rgb を渡すとその色の網点を足す"""

    def f(img, t):
        h, w = img.shape[1:]
        ys = torch.arange(h, device=DEV, dtype=torch.float32)
        xs = torch.arange(w, device=DEV, dtype=torch.float32)
        yy, xx = torch.meshgrid(ys, xs, indexing="ij")
        a = math.radians(angle)
        sp = val(spacing, t)
        u = (xx * math.cos(a) + yy * math.sin(a)) / sp
        v = (-xx * math.sin(a) + yy * math.cos(a)) / sp
        d = torch.sqrt((u - torch.round(u)) ** 2 + (v - torch.round(v)) ** 2)
        lum = img[:3].mean(0)
        rad = 0.15 + 0.45 * (1 - lum)
        dot = ((rad - d) * sp).clamp(0, 1)
        st = val(strength, t)
        if rgb is None:
            out = img[:3] * (1 - st * dot)
        else:
            c = torch.tensor(rgb, device=DEV, dtype=torch.float32).view(3, 1, 1)
            out = img[:3] * (1 - st * dot) + c * st * dot
        return torch.cat([out, img[3:4]], 0) if img.shape[0] == 4 else out

    return f


def _lum(rgb):
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def _hue_sat(rgb):
    mx, _ = rgb.max(0)
    mn, _ = rgb.min(0)
    d = mx - mn
    s = torch.where(mx > 1e-4, d / mx.clamp(min=1e-4), torch.zeros_like(mx))
    r, g, b = rgb
    hh = torch.zeros_like(mx)
    m = d > 1e-5
    rc = torch.where(m & (mx == r), ((g - b) / d.clamp(min=1e-5)) % 6, hh)
    gc = torch.where(m & (mx == g) & (mx != r), (b - r) / d.clamp(min=1e-5) + 2, rc)
    bc = torch.where(m & (mx == b) & (mx != r) & (mx != g), (r - g) / d.clamp(min=1e-5) + 4, gc)
    return (bc / 6) % 1.0, s


def grade(palette, keep_hue=None, keep_width=0.08, mix=1.0, contrast=1.0):
    """色を明るさの段（palette = [(明るさ, (r, g, b)), ...]）へ寄せる。keep_hue（0〜1 の色相）に近い色は残す。

    別々の素材（写真・BB・3D・実在の人のネタ）を 1 本の色にまとめるための効果。
    """
    import torch as _t

    stops = sorted(palette, key=lambda p: p[0])

    def f(img, t):
        rgb = img[:3]
        a = img[3:4] if img.shape[0] == 4 else None
        un = rgb / a.clamp(min=1e-4) if a is not None else rgb
        L = _lum(un)
        if contrast != 1.0:
            L = ((L - 0.5) * contrast + 0.5).clamp(0, 1)
        out = _t.zeros_like(un)
        for (l0, c0), (l1, c1) in zip(stops[:-1], stops[1:]):
            m = (L >= l0) & (L <= l1)
            k = ((L - l0) / max(1e-4, l1 - l0)).clamp(0, 1)
            c0t = _t.tensor(c0, device=DEV, dtype=_t.float32).view(3, 1, 1)
            c1t = _t.tensor(c1, device=DEV, dtype=_t.float32).view(3, 1, 1)
            out = _t.where(m[None], c0t + (c1t - c0t) * k[None], out)
        lo = _t.tensor(stops[0][1], device=DEV, dtype=_t.float32).view(3, 1, 1)
        hi = _t.tensor(stops[-1][1], device=DEV, dtype=_t.float32).view(3, 1, 1)
        out = _t.where((L < stops[0][0])[None], lo.expand_as(out), out)
        out = _t.where((L > stops[-1][0])[None], hi.expand_as(out), out)
        mx = val(mix, t)
        if keep_hue is not None:
            hue, sat = _hue_sat(un)
            dh = _t.minimum((hue - keep_hue).abs(), 1 - (hue - keep_hue).abs())
            keep = ((1 - dh / keep_width).clamp(0, 1) * (sat * 2).clamp(0, 1))[None]
            res = un * keep + (un * (1 - mx) + out * mx) * (1 - keep)
        else:
            res = un * (1 - mx) + out * mx
        if a is not None:
            return _t.cat([res * a, a], 0)
        return res

    return f


def tint(rgb, amount=1.0, mode="multiply"):
    """色をかぶせる（multiply・screen・duotone 風の置き換え）"""

    def f(img, t):
        c = torch.tensor(val(rgb, t), device=DEV, dtype=torch.float32).view(3, 1, 1)
        k = val(amount, t)
        x = img[:3]
        if mode == "multiply":
            y = x * c
        elif mode == "screen":
            y = x + c - x * c
        else:  # replace: 明るさを保ったままその色に
            a = img[3:4] if img.shape[0] == 4 else 1
            y = _lum(x / (a.clamp(min=1e-4) if img.shape[0] == 4 else 1))[None] * c * (a if img.shape[0] == 4 else 1)
        out = x * (1 - k) + y * k
        return torch.cat([out, img[3:4]], 0) if img.shape[0] == 4 else out

    return f


def brightness(gain):
    def f(img, t):
        g = val(gain, t)
        if img.shape[0] == 4:
            return torch.cat([img[:3] * g, img[3:4]], 0)
        return img * g

    return f


def flash(amount, rgb=(1, 1, 1)):
    """白（色）を足す。amount は 0〜1 の関数（pulse など）"""

    def f(img, t):
        k = val(amount, t)
        if k <= 0.001:
            return img
        c = torch.tensor(rgb, device=DEV, dtype=torch.float32).view(3, 1, 1)
        x = img[:3] * (1 - k) + c * k
        return torch.cat([x, img[3:4]], 0) if img.shape[0] == 4 else x

    return f


def scanlines(period=4, strength=0.12):
    def f(img, t):
        h = img.shape[1]
        m = 1 - val(strength, t) * ((torch.arange(h, device=DEV) % period) < period / 2).float().view(1, h, 1)
        return img * m if img.shape[0] == 3 else torch.cat([img[:3] * m, img[3:4]], 0)

    return f


def posterize(levels=5):
    def f(img, t):
        n = val(levels, t)
        x = torch.round(img[:3] * (n - 1)) / (n - 1)
        return torch.cat([x, img[3:4]], 0) if img.shape[0] == 4 else x

    return f


def mosaic(block):
    """モザイク（ブロックの大きさ。1 以下で無し）"""

    def f(img, t):
        b = int(val(block, t))
        if b <= 1:
            return img
        h, w = img.shape[1:]
        x = F.avg_pool2d(img[None], b, ceil_mode=True)
        return F.interpolate(x, size=(h, w), mode="nearest")[0]

    return f


def crop(box, soft=1.5):
    """画面の箱 (x0, y0, x1, y1) の中だけ残す（ワイプ・カラオケの色替え）。box は定数・Track・関数"""

    def f(img, t):
        x0, y0, x1, y1 = val(box, t)
        h, w = img.shape[1:]
        xs = torch.arange(w, device=DEV, dtype=torch.float32) + 0.5
        ys = torch.arange(h, device=DEV, dtype=torch.float32) + 0.5
        mx = ((xs - x0) / soft + 0.5).clamp(0, 1) * ((x1 - xs) / soft + 0.5).clamp(0, 1)
        my = ((ys - y0) / soft + 0.5).clamp(0, 1) * ((y1 - ys) / soft + 0.5).clamp(0, 1)
        return img * (my.view(1, h, 1) * mx.view(1, 1, w))

    return f


def chain(*fs):
    def f(img, t):
        for g in fs:
            img = g(img, t)
        return img

    return f


def when(active, effect):
    """active(t) が真のときだけ effect を掛ける"""

    def f(img, t):
        return effect(img, t) if val(active, t) else img

    return f

