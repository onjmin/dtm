"""カットの並び（絵コンテ）と書き出し。

Shot は 1 カット: 区間・場面（Comp）・入りの切り替え・絵コンテの覚え書き（歌詞の行・ネタ・構図・書体）。
Timeline は Shot を並べ、切り替えの間は前後の場面を両方描いて混ぜ、最後に全体の後処理（色・粒など）を掛ける。

  tl = Timeline([Shot(0, 1.6, comp1, gag="…", layout="center"), Shot(1.6, 3.2, comp2, trans="whip"), ...], post=[...])
  render(tl, "out.mp4", audio="song.wav")      # 60 fps を NVENC へ
  sheet(tl, "sheet.png", 0, 3, fps=10)          # 1 秒 10 コマの一覧（手本と並べる用）
"""

from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import torch

from . import transitions as TR
from .core import H, W, to_uint8


@dataclass
class Shot:
    start: float
    end: float
    comp: object  # .render(t, fps) -> (3, H, W)
    trans: str = "cut"  # このカットへ入る切り替え
    trans_dur: float | None = None
    trans_kw: dict = field(default_factory=dict)
    # 絵コンテの覚え書き（検査 storyboard.audit が読む）
    line: str = ""  # 歌詞の行
    gag: str = ""  # この行のネタを 1 文で
    layout: str = ""  # 構図の名前（center・split・grid・text・ui・closeup …）
    fonts: tuple = ()
    sources: tuple = ()  # 使った素材（人形・写真・3D・UI…）


class Timeline:
    def __init__(self, shots, post=(), bg=(0, 0, 0)):
        self.shots = sorted(shots, key=lambda s: s.start)
        self.post = list(post)
        self.bg = bg

    @property
    def duration(self):
        return self.shots[-1].end if self.shots else 0.0

    def _at(self, t):
        for i, s in enumerate(self.shots):
            if s.start <= t < s.end:
                return i
        return None

    def render(self, t, fps=60):
        i = self._at(t)
        if i is None:
            img = torch.zeros((3, H, W), device="cuda" if torch.cuda.is_available() else "cpu")
            img += torch.tensor(self.bg, device=img.device).view(3, 1, 1)
        else:
            s = self.shots[i]
            img = None
            # このカットへ入る切り替えの後半か、次のカットへ出る切り替えの前半
            for a, b in ((i - 1, i), (i, i + 1)):
                if not (0 <= a and b < len(self.shots)):
                    continue
                nb = self.shots[b]
                d = nb.trans_dur if nb.trans_dur is not None else TR.DUR.get(nb.trans, 0.3)
                if d <= 0:
                    continue
                c = nb.start
                if c - d / 2 <= t < c + d / 2:
                    p = (t - (c - d / 2)) / d
                    A = self.shots[a].comp.render(t, fps)
                    B = nb.comp.render(t, fps)
                    img = TR.get(nb.trans, **nb.trans_kw)(A, B, p)
                    break
            if img is None:
                img = s.comp.render(t, fps)
        for f in self.post:
            img = f(img, t)
        return img.clamp(0, 1)


def _scene_render(scene, t, fps):
    return scene.render(t, fps) if hasattr(scene, "render") else scene(t)


def render(scene, out, t0=0.0, t1=None, fps=60, audio=None, q=19, audio_offset=None, log_every=2.0):
    """scene（Timeline か Comp）を mp4 に。audio を渡すと t0 から切り出して付ける"""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from venc import venc

    t1 = t1 if t1 is not None else scene.duration
    n = int(round((t1 - t0) * fps))
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-"]
    if audio:
        cmd += ["-ss", f"{audio_offset if audio_offset is not None else t0:.3f}", "-t", f"{t1 - t0:.3f}", "-i", str(audio),
                "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "256k"]
    cmd += venc(q) + ["-pix_fmt", "yuv420p"] + (["-shortest"] if audio else ["-an"]) + [str(out)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    t_start, last = time.time(), time.time()
    with torch.no_grad():
        for k in range(n):
            t = t0 + k / fps
            p.stdin.write(to_uint8(_scene_render(scene, t, fps)).tobytes())
            if time.time() - last > log_every:
                el = time.time() - t_start
                print(f"  {k + 1}/{n} コマ  {el:.0f}s  残り {el / (k + 1) * (n - k - 1):.0f}s", flush=True)
                last = time.time()
    p.stdin.close()
    p.wait()
    print(f"書き出し {out}  {n} コマ  {time.time() - t_start:.1f}s")
    return out


def still(scene, t, out, fps=60):
    from PIL import Image as PImage

    with torch.no_grad():
        PImage.fromarray(to_uint8(_scene_render(scene, t, fps))).save(out)
    return out


def sheet(scene, out, t0, t1, fps=10, cols=10, cell_w=192, label=True):
    """t0〜t1 を 1 秒 fps コマで並べた一覧（cols コマで 1 行）"""
    from PIL import Image as PImage
    from PIL import ImageDraw

    ts = list(np.arange(t0, t1, 1 / fps))
    cell_h = int(cell_w * H / W)
    rows = (len(ts) + cols - 1) // cols
    im = PImage.new("RGB", (cols * cell_w, rows * (cell_h + (14 if label else 0))), (20, 20, 20))
    dr = ImageDraw.Draw(im)
    with torch.no_grad():
        for i, t in enumerate(ts):
            fr = PImage.fromarray(to_uint8(_scene_render(scene, float(t), 60))).resize((cell_w, cell_h), PImage.BILINEAR)
            x, y = (i % cols) * cell_w, (i // cols) * (cell_h + (14 if label else 0))
            im.paste(fr, (x, y))
            if label:
                dr.text((x + 2, y + cell_h), f"{t:.1f}", fill=(200, 200, 200))
    im.save(out)
    return out
