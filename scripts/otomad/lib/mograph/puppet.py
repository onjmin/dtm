"""演じる絵: 部品で組んだ人形（瞬き・口・拍で弾む・テールの揺れ）と、1 枚絵を揺らす Breathe。

人形は部品の PNG を元の大きさのまま整数の画素でずらして組み、そのあと全体を大きく貼る（ドット絵の形は崩さない）。
全体の傾き・伸び縮み・跳ねは層の pos・scale・rot で付ける（scale に (sx, sy) を渡すと潰れと伸び）。

  kiriko = Puppet.kiriko_front(pos=(960, 1000), scale=12, beats=beat_times, mouth=env)
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image as PImage

from .core import DEV, Layer, Tex, tex, val


def _assets_root() -> Path:
    env = os.environ.get("PRIVATE_ASSETS")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for up in here.parents:
        if up.name == "dtm":
            return up.parent / "private-assets"
    return Path("private-assets")


def blink_times(t0, t1, seed=0, every=(2.2, 4.5)):
    rng = np.random.default_rng(seed)
    out, t = [], t0 + rng.uniform(0.3, 1.5)
    while t < t1:
        out.append(t)
        if rng.random() < 0.15:  # たまに 2 回続けて
            out.append(t + 0.22)
        t += rng.uniform(*every)
    return out


class Puppet(Layer):
    """部品の人形。parts は {名前: PIL}、order は重ねる順（奥から）、groups は一緒に動く部品の組。

    状態は関数で渡す（どれも t → 値）:
      eyes(t) → 'open'|'half'|'closed'|'happy'（None で瞬きの自動）
      mouth(t) → 0〜1 の開き（声の大きさ）か 'close'|'smile'|'open'|'wide'
      bob(t) → 頭の上下の画素（整数に丸める）、body(t) → 体の上下、tail(t) → テールの左右、arms(t) → 腕の上げ（画素）
    """

    def __init__(self, parts: dict, order: list, *, eyes=None, mouth=None, bob=None, body=None, tail=None, arms=None,
                 blinks=(), heads=("ribbon", "hair_back", "head", "eyes", "mouth", "hair"), arm_names=("arm_l", "arm_r"),
                 tail_name="tail", anchor_px=(32, 60), **kw):
        kw.setdefault("sampling", "nearest")
        super().__init__(**kw)
        self.parts = {k: np.asarray(v.convert("RGBA"), np.uint8) for k, v in parts.items()}
        self.order = order
        self.eyes, self.mouth, self.bob, self.body, self.tail, self.arms = eyes, mouth, bob, body, tail, arms
        self.blinks = sorted(blinks)
        self.heads, self.arm_names, self.tail_name = set(heads), set(arm_names), tail_name
        h, w = next(iter(self.parts.values())).shape[:2]
        self.size = (w, h)
        self.anchor = (anchor_px[0] / w, anchor_px[1] / h)
        self._cache: dict = {}

    @classmethod
    def kiriko_front(cls, root=None, **kw):
        d = Path(root) if root else _assets_root() / "kiriko-front" / "parts"
        names = ["tail", "ribbon", "hair_back", "legs", "boot_l", "boot_r", "inner", "skirt", "jacket", "arm_l", "arm_r", "head"]
        parts = {n: PImage.open(d / f"{n}.png") for n in names + ["hair"]}
        for e in ("open", "half", "closed", "happy"):
            parts[f"eyes_{e}"] = PImage.open(d / f"eyes_{e}.png")
        for m in ("close", "smile", "open", "wide"):
            parts[f"mouth_{m}"] = PImage.open(d / f"mouth_{m}.png")
        order = names + ["eyes", "mouth", "hair"]
        return cls(parts, order, **kw)

    def _eye(self, t):
        if self.eyes is not None:
            e = val(self.eyes, t)
            if e:
                return e
        for b in self.blinks:
            d = t - b
            if 0 <= d < 0.05:
                return "half"
            if 0.05 <= d < 0.12:
                return "closed"
            if 0.12 <= d < 0.16:
                return "half"
        return "open"

    def _mouth(self, t):
        if self.mouth is None:
            return "close"
        m = val(self.mouth, t)
        if isinstance(m, str):
            return m
        return "close" if m < 0.15 else "open" if m < 0.6 else "wide"

    def state(self, t):
        r = lambda f: int(round(val(f, t))) if f is not None else 0  # noqa: E731
        return (self._eye(t), self._mouth(t), r(self.bob), r(self.body), r(self.tail), r(self.arms))

    def compose(self, st) -> np.ndarray:
        eye, mouth, bob, body, tail, arms = st
        w, h = self.size
        out = np.zeros((h, w, 4), np.float32)
        for name in self.order:
            key = {"eyes": f"eyes_{eye}", "mouth": f"mouth_{mouth}"}.get(name, name)
            src = self.parts.get(key)
            if src is None:
                continue
            dy = body
            dx = 0
            if name in self.heads:
                dy += bob
            if name in self.arm_names:
                dy -= arms
            if name == self.tail_name:
                dx += tail
            a = np.roll(np.roll(src.astype(np.float32) / 255.0, dy, 0), dx, 1)
            al = a[..., 3:4]
            out[..., :3] = a[..., :3] * al + out[..., :3] * (1 - al)
            out[..., 3:4] = al + out[..., 3:4] * (1 - al)
        return out

    def source(self, t):
        st = self.state(t)
        T = self._cache.get(st)
        if T is None:
            a = self.compose(st)
            rgb = a[..., :3] / np.maximum(a[..., 3:4], 1e-4)
            T = tex(torch.from_numpy(np.dstack([rgb, a[..., 3:4]])).permute(2, 0, 1).contiguous(), key=("puppet", id(self), st))
            self._cache[st] = T
        return T


class Breathe(Layer):
    """1 枚絵を生き物のように揺らす（下を留めて上ほど左右に揺れ、胸のあたりが呼吸で膨らむ）。

    sway(t) は上の端の左右のずれ（絵の幅に対する割合）、breath(t) は膨らみ（0〜0.03 くらい）、
    pivot は留める所（絵の中の割合、既定は下の真ん中）、chest は膨らむ所。
    """

    def __init__(self, img, sway=0.0, breath=0.0, pivot=(0.5, 1.0), chest=(0.5, 0.55), **kw):
        super().__init__(**kw)
        self.img = tex(img)
        self.sway, self.breath, self.pivot, self.chest = sway, breath, pivot, chest

    def source(self, t):
        s, b = val(self.sway, t), val(self.breath, t)
        if abs(s) < 1e-4 and abs(b) < 1e-4:
            return self.img
        T = self.img
        src = T.levels[0]
        h, w = src.shape[1:]
        ys = (torch.arange(h, device=DEV, dtype=torch.float32) + 0.5) / h
        xs = (torch.arange(w, device=DEV, dtype=torch.float32) + 0.5) / w
        yy, xx = torch.meshgrid(ys, xs, indexing="ij")
        up = ((self.pivot[1] - yy) / max(1e-3, self.pivot[1])).clamp(0, 1)
        u = xx - s * up**1.6
        cx, cy = self.chest
        d2 = ((xx - cx) / 0.35) ** 2 + ((yy - cy) / 0.25) ** 2
        bump = torch.exp(-d2)
        u = cx + (u - cx) * (1 - b * bump)
        v = cy + (yy - cy) * (1 - b * 0.6 * bump)
        g = torch.stack([u * 2 - 1, v * 2 - 1], -1)[None]
        out = F.grid_sample(src[None], g, mode="bilinear", padding_mode="zeros", align_corners=False)[0]
        return Tex(out, premult=True)

