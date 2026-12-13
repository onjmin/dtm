"""場面の切り替え。どれも `f(A, B, p) -> 画面`（A は出ていく場面、B は入る場面、p は 0〜1）。

手本は 66 秒に約 25 回、17 種ほどを使い分け、同じ種を続けない。Timeline は切り替えごとに種を名前で選ぶ。

  cut flash dip fade zoom whip push slide iris bars blinds glitch spin defocus noise shutter pop split
"""

from __future__ import annotations

import math

import numpy as np
import torch
import torch.nn.functional as F

from . import fx
from .core import DEV, H, W, ease


def _xy():
    return fx.grid(H, W)


def _zoom(img, z, cx=0.0, cy=0.0, rot=0.0, dx=0.0, dy=0.0):
    """画面を z 倍に（中心 cx, cy は -1〜1）。dx, dy は画面の幅・高さの割合でずらす"""
    xx, yy = _xy()
    c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    asp = W / H
    u, v = (xx - cx - dx * 2) * asp, yy - cy - dy * 2
    u, v = (c * u + s * v) / z / asp + cx, (-s * u + c * v) / z + cy
    return fx._warp(img, u, v, "zeros")


def cut(A, B, p):
    return A if p < 0.5 else B


def flash(A, B, p, rgb=(1, 1, 1)):
    """白く飛ばして切り替える（半分で入れ替え、白は速く上がってゆっくり引く）"""
    c = torch.tensor(rgb, device=DEV).view(3, 1, 1)
    if p < 0.5:
        k = ease("in2", p / 0.5)
        return A * (1 - k) + c * k
    k = 1 - ease("out3", (p - 0.5) / 0.5)
    return B * (1 - k) + c * k


def dip(A, B, p):
    return flash(A, B, p, (0, 0, 0))


def fade(A, B, p):
    k = ease("io2", p)
    return A * (1 - k) + B * k


def zoom(A, B, p, center=(0.0, 0.0)):
    """A へ突っ込んでいき（放射ぼかし）、B は大きい所から引いて止まる"""
    cx, cy = center
    if p < 0.5:
        q = ease("in3", p / 0.5)
        img = _zoom(A, 1 + 2.5 * q, cx, cy)
        return fx.radial(0.35 * q, ((cx + 1) / 2, (cy + 1) / 2))(img, 0)
    q = 1 - ease("out3", (p - 0.5) / 0.5)
    img = _zoom(B, 1 + 1.6 * q, cx, cy)
    return fx.radial(0.3 * q, ((cx + 1) / 2, (cy + 1) / 2))(img, 0)


def whip(A, B, p, angle=0.0):
    """流し撮りで横へ払う（A と B がつながって流れる）"""
    a = math.radians(angle)
    k = ease("io4", p)
    dx, dy = math.cos(a), math.sin(a)
    sA = _zoom(A, 1, dx=-dx * k, dy=-dy * k)
    sB = _zoom(B, 1, dx=dx * (1 - k), dy=dy * (1 - k))
    img = sA + sB
    blur = 260 * math.sin(math.pi * p) ** 2
    return fx.directional(blur, angle)(img, 0)


def push(A, B, p, angle=0.0):
    """B が A を押し出す（ぼかし無し）"""
    a = math.radians(angle)
    k = ease("io4", p)
    dx, dy = math.cos(a), math.sin(a)
    return _zoom(A, 1, dx=-dx * k, dy=-dy * k) + _zoom(B, 1, dx=dx * (1 - k), dy=dy * (1 - k))


def slide(A, B, p, angle=-90.0):
    """B が上から（angle の向きから）滑り込んで A の上に乗る"""
    a = math.radians(angle)
    k = ease("out4", p)
    ox, oy = -math.cos(a) * (1 - k), -math.sin(a) * (1 - k)
    sB = _zoom(B, 1, dx=ox, dy=oy)
    xx, yy = _xy()
    inside = ((xx - 2 * ox).abs() <= 1) & ((yy - 2 * oy).abs() <= 1)
    return torch.where(inside[None], sB, A)


def iris(A, B, p, center=(0.0, 0.0), soft=0.01):
    """丸く開いて B が出る"""
    xx, yy = _xy()
    cx, cy = center
    d = torch.sqrt(((xx - cx) * W / H) ** 2 + (yy - cy) ** 2)
    r = ease("io3", p) * 2.3
    m = ((r - d) / soft).clamp(0, 1)[None]
    return A * (1 - m) + B * m


def bars(A, B, p, n=8, vertical=False, stagger=0.5):
    """帯ごとに時間差で入れ替わる（帯は左右に伸びる）"""
    xx, yy = _xy()
    pos = (yy + 1) / 2 if not vertical else (xx + 1) / 2
    along = (xx + 1) / 2 if not vertical else (yy + 1) / 2
    idx = torch.floor(pos * n)
    d = idx / max(1, n - 1)
    local = ((p - d * stagger) / (1 - stagger)).clamp(0, 1)
    k = torch.where((idx % 2) == 0, along, 1 - along)
    m = (k < local).float()[None]
    return A * (1 - m) + B * m


def blinds(A, B, p, n=12, angle=0.0):
    """すだれ（細い帯が太って B になる）"""
    xx, yy = _xy()
    a = math.radians(angle)
    u = ((xx * W / 2) * math.cos(a) + (yy * H / 2) * math.sin(a)) / (W / n)
    fr = u - torch.floor(u)
    m = (fr < ease("io2", p)).float()[None]
    return A * (1 - m) + B * m


def glitch(A, B, p, seed=0):
    """ブロックが横にずれて色が割れながら入れ替わる"""
    rng = np.random.default_rng(seed + int(p * 30))
    out = (A if p < 0.5 else B).clone()
    k = math.sin(math.pi * p)
    nb = int(6 + 18 * k)
    for _ in range(nb):
        y0 = int(rng.integers(0, H - 8))
        h = int(rng.integers(6, max(8, int(H * 0.12 * k) + 8)))
        dx = int(rng.integers(-int(260 * k) - 1, int(260 * k) + 1))
        src = B if rng.random() < p else A
        out[:, y0:y0 + h] = torch.roll(src[:, y0:y0 + h], dx, dims=2)
    out = fx.chroma(18 * k, radial_mode=False)(out, 0)
    return out


def spin(A, B, p, turns=0.5):
    """回りながらぼけて入れ替わる"""
    if p < 0.5:
        q = ease("in3", p / 0.5)
        img = _zoom(A, 1 + 0.6 * q, rot=180 * turns * q)
        return fx.spin(60 * q)(img, 0)
    q = 1 - ease("out3", (p - 0.5) / 0.5)
    img = _zoom(B, 1 + 0.6 * q, rot=-180 * turns * q)
    return fx.spin(60 * q)(img, 0)


def defocus(A, B, p):
    """ぼけて溶けて、ぼけが晴れる"""
    s = 22 * math.sin(math.pi * p)
    k = ease("io2", p)
    return fx.gauss(A * (1 - k) + B * k, s)


_NOISE = None


def noise(A, B, p, soft=0.06):
    """雲の模様の明るい所から B が染み出す"""
    global _NOISE
    if _NOISE is None:
        g = torch.Generator(device=DEV).manual_seed(7)
        n = torch.rand((1, 1, 18, 32), device=DEV, generator=g)
        n = F.interpolate(n, size=(H, W), mode="bicubic", align_corners=False)[0, 0]
        n2 = torch.rand((1, 1, 72, 128), device=DEV, generator=g)
        n2 = F.interpolate(n2, size=(H, W), mode="bilinear", align_corners=False)[0, 0]
        n = n * 0.8 + n2 * 0.2
        _NOISE = (n - n.min()) / (n.max() - n.min())
    th = ease("io2", p) * (1 + soft * 2) - soft
    m = ((th - _NOISE) / soft + 0.5).clamp(0, 1)[None]
    return A * (1 - m) + B * m


def shutter(A, B, p):
    """上下から閉じて、開くと B"""
    xx, yy = _xy()
    if p < 0.5:
        k = ease("in3", p / 0.5)
        m = ((yy.abs() > 1 - k)).float()[None]
        return A * (1 - m)
    k = 1 - ease("out3", (p - 0.5) / 0.5)
    m = ((yy.abs() > 1 - k)).float()[None]
    return B * (1 - m)


def pop(A, B, p):
    """B が小さな所から跳ねて A の上へ広がる"""
    k = ease("outback2", p)
    if k <= 0.01:
        return A
    sB = _zoom(B, max(0.01, k), rot=(1 - min(1, k)) * -25)
    xx, yy = _xy()
    c, s = math.cos(math.radians((1 - min(1, k)) * -25)), math.sin(math.radians((1 - min(1, k)) * -25))
    asp = W / H
    u, v = xx * asp, yy
    u, v = (c * u + s * v) / k / asp, (-s * u + c * v) / k
    inside = ((u.abs() <= 1) & (v.abs() <= 1)).float()[None]
    return A * (1 - inside) + sB * inside


def split(A, B, p, n=4):
    """画面を縦の板に割り、板ごとに時間差で上下へ抜けて B"""
    xx, yy = _xy()
    col = torch.floor((xx + 1) / 2 * n)
    d = col / max(1, n - 1) * 0.4
    q = ((p - d) / 0.6).clamp(0, 1)
    k = q.clone()
    k = 1 - (1 - k) ** 3
    sgn = torch.where((col % 2) == 0, 1.0, -1.0)
    off = sgn * k * 2
    vA = yy - off
    Aw = fx._warp(A, xx, vA, "zeros")
    vB = yy - off + sgn * 2
    Bw = fx._warp(B, xx, vB, "zeros")
    return Aw + Bw


KINDS = {
    "cut": cut, "flash": flash, "dip": dip, "fade": fade, "zoom": zoom, "whip": whip, "push": push, "slide": slide,
    "iris": iris, "bars": bars, "blinds": blinds, "glitch": glitch, "spin": spin, "defocus": defocus, "noise": noise,
    "shutter": shutter, "pop": pop, "split": split,
}

# 切り替えの長さの目安（秒）。cut は 0
DUR = {"cut": 0.0, "flash": 0.2, "dip": 0.25, "fade": 0.35, "zoom": 0.3, "whip": 0.28, "push": 0.3, "slide": 0.3,
       "iris": 0.35, "bars": 0.35, "blinds": 0.3, "glitch": 0.2, "spin": 0.35, "defocus": 0.4, "noise": 0.45,
       "shutter": 0.3, "pop": 0.3, "split": 0.4}


def get(name, **kw):
    f = KINDS[name]
    if kw:
        return lambda A, B, p: f(A, B, p, **kw)
    return f
