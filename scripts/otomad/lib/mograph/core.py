"""動きの部品の土台: イージング・キーフレーム・層・カメラ・ブレ・合成。

画面はどれも GPU の torch（0〜1 の float）。層は掛け済みアルファの (4, H, W) を返し、合成は層ごとの重ね方（normal・add・screen・multiply）で行う。

  cam = Camera(zoom=Track((0, 1), (2, 1.2, 'out3')))
  comp = Comp([Solid((1, .3, .6)), Image(tex(pil), pos=Track((0, (960, 1200)), (.3, (960, 540), 'outback')))], camera=cam)
  rgb = comp.render(t)                      # (3, H, W)

速く動く層は、1 コマの間（シャッター 180°）の変形を何回か描いて平均する（ブレ）。止まっている層は 1 回だけ描く。
"""

from __future__ import annotations

import math
from typing import Callable, Sequence

import numpy as np
import torch
import torch.nn.functional as F

DEV = torch.device("cuda" if torch.cuda.is_available() else "cpu")
W, H = 1920, 1080

# ---------------------------------------------------------------- イージング


def _back(x, s=1.70158):
    return x * x * ((s + 1) * x - s)


EASE: dict[str, Callable[[float], float]] = {
    "linear": lambda x: x,
    "in2": lambda x: x * x,
    "out2": lambda x: 1 - (1 - x) ** 2,
    "io2": lambda x: 2 * x * x if x < 0.5 else 1 - (-2 * x + 2) ** 2 / 2,
    "in3": lambda x: x**3,
    "out3": lambda x: 1 - (1 - x) ** 3,
    "io3": lambda x: 4 * x**3 if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2,
    "in4": lambda x: x**4,
    "out4": lambda x: 1 - (1 - x) ** 4,
    "io4": lambda x: 8 * x**4 if x < 0.5 else 1 - (-2 * x + 2) ** 4 / 2,
    "inexpo": lambda x: 0.0 if x <= 0 else 2 ** (10 * x - 10),
    "outexpo": lambda x: 1.0 if x >= 1 else 1 - 2 ** (-10 * x),
    "ioexpo": lambda x: 0.0 if x <= 0 else 1.0 if x >= 1 else (2 ** (20 * x - 10) / 2 if x < 0.5 else (2 - 2 ** (-20 * x + 10)) / 2),
    "inback": lambda x: _back(x),
    "outback": lambda x: 1 - _back(1 - x),
    "outback2": lambda x: 1 - _back(1 - x, 3.0),
    "outelastic": lambda x: 1.0 if x >= 1 else (0.0 if x <= 0 else 2 ** (-10 * x) * math.sin((x * 10 - 0.75) * (2 * math.pi) / 3) + 1),
    "hold": lambda x: 0.0,
}


def ease(name: str | Callable[[float], float], x: float) -> float:
    x = min(1.0, max(0.0, x))
    if callable(name):
        return name(x)
    if name.startswith("steps"):  # steps4: 4 段のコマ打ち
        n = int(name[5:] or 4)
        return math.floor(x * n) / n if x < 1 else 1.0
    return EASE[name](x)


# ---------------------------------------------------------------- キーフレーム


class Track:
    """(時刻, 値[, その区間へ入るイージング]) の並び。値は数か数の組。範囲の外は端の値のまま。"""

    def __init__(self, *keys):
        ks = []
        for k in keys:
            t, v = k[0], k[1]
            e = k[2] if len(k) > 2 else "out3"
            ks.append((float(t), np.asarray(v, dtype=np.float64), e))
        ks.sort(key=lambda k: k[0])
        self.keys = ks
        self.scalar = ks[0][1].ndim == 0

    def at(self, t: float):
        ks = self.keys
        if t <= ks[0][0]:
            v = ks[0][1]
        elif t >= ks[-1][0]:
            v = ks[-1][1]
        else:
            i = next(i for i in range(1, len(ks)) if t < ks[i][0])
            (t0, v0, _), (t1, v1, e) = ks[i - 1], ks[i]
            v = v0 + (v1 - v0) * ease(e, (t - t0) / (t1 - t0))
        return float(v) if self.scalar else tuple(float(x) for x in v)

    def shift(self, dt: float) -> "Track":
        return Track(*[(t + dt, v, e) for t, v, e in self.keys])


def val(p, t):
    """層の値を時刻で引く: 定数・Track・関数 f(t) のどれでもよい"""
    if isinstance(p, Track):
        return p.at(t)
    if callable(p):
        return p(t)
    return p


def animated(p) -> bool:
    return isinstance(p, Track) or callable(p)


# ---------------------------------------------------------------- 拍に乗る動きの部品


def pulse(times: Sequence[float], amp: float = 1.0, tau: float = 0.12, attack: float = 0.0):
    """鳴った時刻ごとに amp まで跳ねて指数で戻る（ずっと 0 以上）。attack 秒で立ち上げると打ちの前のコマが濁らない"""
    ts = np.asarray(sorted(times), dtype=np.float64)

    def f(t):
        i = np.searchsorted(ts, t, side="right") - 1
        if i < 0:
            return 0.0
        d = t - ts[i]
        a = min(1.0, d / attack) if attack > 0 else 1.0
        return float(amp * a * math.exp(-max(0.0, d - attack) / tau))

    return f


def shake(times: Sequence[float], amp: float = 18.0, tau: float = 0.09, freq: float = 31.0, seed: int = 0):
    """打ちごとに揺れて減る (dx, dy)。最初のコマがいちばん強い"""
    ts = np.asarray(sorted(times), dtype=np.float64)
    rng = np.random.default_rng(seed)
    ph = rng.uniform(0, 2 * math.pi, (len(ts), 2))

    def f(t):
        i = np.searchsorted(ts, t, side="right") - 1
        if i < 0:
            return (0.0, 0.0)
        d = t - ts[i]
        k = amp * math.exp(-d / tau)
        return (k * math.sin(2 * math.pi * freq * d + ph[i, 0]), k * math.sin(2 * math.pi * freq * 1.13 * d + ph[i, 1]))

    return f


def wobble(amp: float, freq: float, phase: float = 0.0):
    return lambda t: amp * math.sin(2 * math.pi * freq * t + phase)


def add(*fs):
    """値を足し合わせる（数どうし・組どうし）"""

    def f(t):
        vs = [val(x, t) for x in fs]
        if isinstance(vs[0], tuple):
            return tuple(sum(c) for c in zip(*vs))
        return sum(vs)

    return f


# ---------------------------------------------------------------- 絵（GPU のテクスチャ）


class Tex:
    """掛け済みアルファの (4, h, w)。縮めて貼るときのために半分ずつの段を持つ"""

    def __init__(self, rgba: torch.Tensor, premult: bool = False):
        if not premult:
            a = rgba[3:4]
            rgba = torch.cat([rgba[:3] * a, a], 0)
        self.levels = [rgba.contiguous()]
        while min(self.levels[-1].shape[1:]) > 16:
            self.levels.append(F.avg_pool2d(self.levels[-1][None], 2, ceil_mode=True)[0])
        self.h, self.w = rgba.shape[1:]

    def level(self, scale: float) -> torch.Tensor:
        k = 0
        while k + 1 < len(self.levels) and scale * (2 ** (k + 1)) <= 1.0:
            k += 1
        return self.levels[k]


_tex_cache: dict = {}


def tex(img, key=None) -> Tex:
    """PIL 画像・(h, w, 3|4) の uint8 配列・(4|3, h, w) の 0〜1 テンソルを Tex に。同じ物は 1 回だけ GPU へ送る"""
    if isinstance(img, Tex):
        return img
    k = key if key is not None else id(img)
    hit = _tex_cache.get(k)
    if hit is not None and hit[0] is img:
        return hit[1]
    if isinstance(img, torch.Tensor):
        t = img.to(DEV, torch.float32)
        if t.shape[0] == 3:
            t = torch.cat([t, torch.ones_like(t[:1])], 0)
        T = Tex(t)
    else:
        a = np.asarray(img.convert("RGBA") if hasattr(img, "convert") else img)
        if a.ndim == 2:
            a = np.stack([a, a, a, np.full_like(a, 255)], -1)
        if a.shape[2] == 3:
            a = np.concatenate([a, np.full(a.shape[:2] + (1,), 255, a.dtype)], 2)
        T = Tex(torch.from_numpy(np.array(a, copy=True)).to(DEV).permute(2, 0, 1).float() / 255.0)
    _tex_cache[k] = (img, T)
    return T


def frame_zeros(h=None, w=None, c=4):
    return torch.zeros((c, h or H, w or W), device=DEV)


# ---------------------------------------------------------------- 変形


def affine(pos, scale, rot, anchor_px, flip=(False, False)) -> np.ndarray:
    """絵の画素 → 画面の画素 の 3x3。anchor_px は絵の中の基準点（そこが pos に来る）"""
    sx, sy = (scale, scale) if not isinstance(scale, tuple) else scale
    if flip[0]:
        sx = -sx
    if flip[1]:
        sy = -sy
    c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    ax, ay = anchor_px
    A = np.array([[1, 0, -ax], [0, 1, -ay], [0, 0, 1]], np.float64)
    S = np.diag([sx, sy, 1.0])
    R = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], np.float64)
    T = np.array([[1, 0, pos[0]], [0, 1, pos[1]], [0, 0, 1]], np.float64)
    return T @ R @ S @ A


def sample_affine(src: Tex, M: np.ndarray, out: torch.Tensor, mode: str = "bilinear", tile: bool = False):
    """src を M（絵→画面 3x3）で out (4, H, W) の上へ「置く」（足すのでなく、範囲内を書き込む）"""
    Hh, Ww = out.shape[1:]
    if abs(np.linalg.det(M[:2, :2])) < 1e-9:  # 大きさ 0（出始め・消え終わり）
        return
    if tile:
        x0, y0, x1, y1 = 0, 0, Ww, Hh
    else:
        cs = M @ np.array([[0, src.w, 0, src.w], [0, 0, src.h, src.h], [1, 1, 1, 1]], np.float64)
        x0, y0 = max(0, int(math.floor(cs[0].min()))), max(0, int(math.floor(cs[1].min())))
        x1, y1 = min(Ww, int(math.ceil(cs[0].max()))), min(Hh, int(math.ceil(cs[1].max())))
        if x1 <= x0 or y1 <= y0:
            return
    Mi = np.linalg.inv(M)
    scale = math.sqrt(abs(np.linalg.det(M[:2, :2])))
    ys = torch.arange(y0, y1, device=DEV, dtype=torch.float32) + 0.5
    xs = torch.arange(x0, x1, device=DEV, dtype=torch.float32) + 0.5
    yy, xx = torch.meshgrid(ys, xs, indexing="ij")
    u = Mi[0, 0] * xx + Mi[0, 1] * yy + Mi[0, 2]
    v = Mi[1, 0] * xx + Mi[1, 1] * yy + Mi[1, 2]
    if tile:
        u = torch.remainder(u, src.w)
        v = torch.remainder(v, src.h)
    gx, gy = u / src.w * 2 - 1, v / src.h * 2 - 1
    lv = src.level(scale) if mode != "nearest" else src.levels[0]
    s = F.grid_sample(lv[None], torch.stack([gx, gy], -1)[None], mode=mode, padding_mode="zeros", align_corners=False)[0]
    out[:, y0:y1, x0:x1] = s


# ---------------------------------------------------------------- 層


class Layer:
    """層の共通部分。pos・scale・rot・opacity は定数・Track・関数のどれでもよい。

    anchor は絵の中の基準点（0〜1 の割合）。parallax はカメラの効き（0 で画面に貼り付く、1 で普通、1 より大きいと手前）。
    fx は層に掛ける効果（fx.py の関数）の並び。blend は normal・add・screen・multiply。
    """

    def __init__(self, *, start=-math.inf, end=math.inf, pos=(W / 2, H / 2), scale=1.0, rot=0.0, opacity=1.0,
                 anchor=(0.5, 0.5), blend="normal", parallax=1.0, fx=(), motion_blur=True, sampling="bilinear",
                 flip=(False, False), tile=False, name=""):
        self.start, self.end = start, end
        self.pos, self.scale, self.rot, self.opacity = pos, scale, rot, opacity
        self.anchor, self.blend, self.parallax = anchor, blend, parallax
        self.fx = list(fx)
        self.motion_blur, self.sampling, self.flip, self.tile, self.name = motion_blur, sampling, flip, tile, name

    def active(self, t):
        return self.start <= t < self.end

    # 子クラスが返す: その時刻の絵（Tex）
    def source(self, t) -> Tex | None:
        raise NotImplementedError

    def lt(self, t):
        """層の中の時刻（start からの経過）"""
        return t - (self.start if math.isfinite(self.start) else 0.0)

    def matrix(self, t, cam: "Camera | None", src: Tex) -> np.ndarray:
        sc = val(self.scale, t)
        M = affine(val(self.pos, t), sc, val(self.rot, t), (self.anchor[0] * src.w, self.anchor[1] * src.h), self.flip)
        if cam is not None:
            M = cam.matrix(t, self.parallax) @ M
        return M

    def render(self, t, cam, fps) -> torch.Tensor | None:
        if not self.active(t):
            return None
        op = val(self.opacity, t)
        if op <= 0.001:
            return None
        src = self.source(t)
        if src is None:
            return None
        out = frame_zeros()
        M0 = self.matrix(t, cam, src)
        n = 1
        if self.motion_blur and fps:
            dt = 0.5 / fps  # シャッター 180°
            Ma, Mb = self.matrix(t - dt / 2, cam, src), self.matrix(t + dt / 2, cam, src)
            pts = np.array([[0, src.w, 0, src.w, src.w / 2], [0, 0, src.h, src.h, src.h / 2], [1, 1, 1, 1, 1]], np.float64)
            disp = np.abs((Ma @ pts)[:2] - (Mb @ pts)[:2]).max()
            if disp > 2.0:
                n = int(min(24, max(3, math.ceil(disp / 2.5))))
        if n == 1:
            sample_affine(src, M0, out, self.sampling, self.tile)
        else:
            acc = frame_zeros()
            dt = 0.5 / fps
            for k in range(n):
                tk = t - dt / 2 + dt * k / (n - 1)
                out.zero_()
                sample_affine(src, self.matrix(tk, cam, src), out, self.sampling, self.tile)
                acc += out
            out = acc / n
        for f in self.fx:
            out = f(out, t)
        if op < 1:
            out = out * op
        return out


class Image(Layer):
    """止まった絵 1 枚（PIL・配列・Tex）"""

    def __init__(self, img, **kw):
        super().__init__(**kw)
        self.img = tex(img)

    def source(self, t):
        return self.img


class Frames(Layer):
    """絵の並び（GB・3D の書き出し・コマ打ち）。frame は層の時刻 → 番号の関数か、fps の数"""

    def __init__(self, imgs: Sequence, frame=12.0, loop=True, **kw):
        super().__init__(**kw)
        self.imgs = list(imgs)
        self.frame, self.loop = frame, loop
        self._t = {}

    def source(self, t):
        lt = self.lt(t)
        i = int(self.frame(lt)) if callable(self.frame) else int(lt * self.frame)
        n = len(self.imgs)
        i = i % n if self.loop else min(max(i, 0), n - 1)
        if i not in self._t:
            self._t[i] = tex(self.imgs[i])
        return self._t[i]


class Solid(Layer):
    """一色の面。size を省くと画面いっぱい"""

    def __init__(self, rgb, size=None, **kw):
        kw.setdefault("motion_blur", False)
        super().__init__(**kw)
        self.rgb, self.size = rgb, size

    def source(self, t):
        c = val(self.rgb, t)
        w, h = self.size or (W, H)
        key = ("solid", tuple(round(x, 4) for x in c), w, h)
        hit = _tex_cache.get(key)
        if hit is None:
            T = Tex(torch.cat([torch.tensor(c, device=DEV, dtype=torch.float32).view(3, 1, 1).expand(3, 4, 4), torch.ones((1, 4, 4), device=DEV)], 0))
            T.w, T.h = w, h  # 4x4 を伸ばして貼る
            _tex_cache[key] = (key, T)
            return T
        return hit[1]


class Fn(Layer):
    """画面いっぱいの絵を関数 f(t) → (4, H, W) 掛け済みで描く層（地・粒・光の漏れなど）。変形はしない"""

    def __init__(self, f, **kw):
        kw.setdefault("motion_blur", False)
        super().__init__(**kw)
        self.f = f

    def render(self, t, cam, fps):
        if not self.active(t):
            return None
        op = val(self.opacity, t)
        if op <= 0.001:
            return None
        out = self.f(t)
        for f in self.fx:
            out = f(out, t)
        return out * op if op < 1 else out


class Group(Layer):
    """層をまとめて 1 枚にしてから、まとめて動かす（プリコンポーズ）。子は自分の時刻で動く"""

    def __init__(self, layers, camera=None, **kw):
        kw.setdefault("motion_blur", False)
        super().__init__(**kw)
        self.layers = list(layers)
        self.camera = camera

    def source(self, t):
        rgb = composite(self.layers, t, self.camera, fps=self._fps, bg=None)
        return Tex(rgb, premult=True)

    def render(self, t, cam, fps):
        self._fps = fps
        ident = (self.camera is None and not any(animated(p) for p in (self.pos, self.scale, self.rot))
                 and tuple(self.pos) == (W / 2, H / 2) and self.scale == 1 and self.rot == 0 and tuple(self.anchor) == (0.5, 0.5))
        if ident:  # 動かさない組は 1 枚にせず、子をそのままカメラで描く（速く、画面の外も切れない）
            if not self.active(t):
                return None
            op = val(self.opacity, t)
            if op <= 0.001:
                return None
            c = cam if cam is None or self.parallax == 1 else _ParCam(cam, self.parallax)
            out = composite(self.layers, t, c, fps=fps, bg=None)
            for f in self.fx:
                out = f(out, t)
            return out * op if op < 1 else out
        return super().render(t, cam, fps)


class _ParCam:
    """組の parallax を子へ掛けて渡すカメラ"""

    def __init__(self, cam, k):
        self.cam, self.k = cam, k

    def matrix(self, t, parallax=1.0):
        return self.cam.matrix(t, parallax * self.k)


# ---------------------------------------------------------------- カメラ


class Camera:
    """画面の真ん中を見るカメラ。pos は見る所（世界の座標）、zoom・rot、offset は揺れ（画面の画素）"""

    def __init__(self, pos=(W / 2, H / 2), zoom=1.0, rot=0.0, offset=(0.0, 0.0)):
        self.pos, self.zoom, self.rot, self.offset = pos, zoom, rot, offset

    def matrix(self, t, parallax=1.0) -> np.ndarray:
        p = parallax
        cx, cy = val(self.pos, t)
        z = val(self.zoom, t) ** p
        r = val(self.rot, t) * p
        ox, oy = val(self.offset, t)
        c, s = math.cos(math.radians(r)), math.sin(math.radians(r))
        T0 = np.array([[1, 0, -(W / 2 + (cx - W / 2) * p)], [0, 1, -(H / 2 + (cy - H / 2) * p)], [0, 0, 1]], np.float64)
        RS = np.array([[c * z, -s * z, 0], [s * z, c * z, 0], [0, 0, 1]], np.float64)
        T1 = np.array([[1, 0, W / 2 + ox * p], [0, 1, H / 2 + oy * p], [0, 0, 1]], np.float64)
        return T1 @ RS @ T0


# ---------------------------------------------------------------- 合成


def over(dst: torch.Tensor, src: torch.Tensor, mode: str = "normal") -> torch.Tensor:
    """dst (3|4, H, W) の上に掛け済みの src (4, H, W) を重ねる"""
    a = src[3:4]
    c = src[:3]
    if dst.shape[0] == 4:
        d, da = dst[:3], dst[3:4]
    else:
        d, da = dst, None
    if mode == "normal":
        r = c + d * (1 - a)
    elif mode == "add":
        r = d + c
    elif mode == "screen":
        r = d + c - d * c
    elif mode == "multiply":
        r = d * (1 - a) + d * c
    else:
        raise ValueError(mode)
    if da is None:
        return r
    return torch.cat([r, a + da * (1 - a)], 0)


def composite(layers, t, camera=None, fps=60, bg=(0, 0, 0)) -> torch.Tensor:
    """層を下から重ねる。bg=None なら透過の (4, H, W)、色なら (3, H, W)"""
    if bg is None:
        dst = frame_zeros()
    else:
        dst = torch.tensor(bg, device=DEV, dtype=torch.float32).view(3, 1, 1).expand(3, H, W).clone()
    for L in layers:
        s = L.render(t, camera, fps)
        if s is not None:
            dst = over(dst, s, L.blend)
    return dst


class Comp:
    """1 つの場面: 層・カメラ・地の色・場面全体の後処理"""

    def __init__(self, layers, camera=None, bg=(0, 0, 0), post=(), name=""):
        self.layers, self.camera, self.bg, self.post, self.name = list(layers), camera, bg, list(post), name

    def render(self, t, fps=60) -> torch.Tensor:
        img = composite(self.layers, t, self.camera, fps=fps, bg=self.bg)
        for f in self.post:
            img = f(img, t)
        return img.clamp(0, 1)


def to_uint8(img: torch.Tensor) -> np.ndarray:
    return (img.clamp(0, 1) * 255 + 0.5).to(torch.uint8).permute(1, 2, 0).contiguous().cpu().numpy()
