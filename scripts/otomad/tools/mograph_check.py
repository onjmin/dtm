"""lib/mograph の部品を全部 1 回ずつ描いて、一覧の画像を出す（部品を直したあとの確かめ用）。

  python -I scripts/otomad/tools/mograph_check.py      → tmp/otomad/_mograph_check/{transitions,parts}.png

切り替え 18 種を 5 つの進み具合で、地・効果・字の出方・縦書き・組の回転・人形・1 枚絵の揺らしを並べる。
どれかが例外を出したら止まる。1 コマの描く時間も出す。
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = next(p for p in HERE.parents if p.name == "dtm")
sys.path.insert(0, str(HERE.parents[1] / "lib"))
import paths  # noqa: E402

import torch  # noqa: E402
from PIL import Image as PImage  # noqa: E402
from PIL import ImageDraw  # noqa: E402

import mograph as M  # noqa: E402
from mograph import fx  # noqa: E402
from mograph import texture as TX  # noqa: E402
from mograph import transitions as TR  # noqa: E402

OUT = paths.OUT / "_mograph_check"


def thumb(img, w=320):
    return PImage.fromarray(M.to_uint8(img)).resize((w, w * 9 // 16))


def grid(ims, cols, w=320):
    h = w * 9 // 16
    g = PImage.new("RGB", (cols * w, ((len(ims) + cols - 1) // cols) * h), (24, 24, 24))
    for k, im in enumerate(ims):
        g.paste(thumb(im, w), ((k % cols) * w, (k // cols) * h))
    return g


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    print("書体:", M.available())
    A = M.Comp([TX.sunburst((0.9, 0.3, 0.55), (1, 0.45, 0.65), rays=20), M.Text("A", font="gothic_heavy", size=300, start=-1, enter="type")]).render(0)
    B = M.Comp([TX.grid((0.12, 0.12, 0.15), (0.4, 0.4, 0.5), spacing=80, perspective=(420, 30000)),
                M.Text("B", font="mincho", size=300, start=-1, enter="type")]).render(0)
    ps = [0.15, 0.35, 0.5, 0.65, 0.85]
    rows = []
    for n in TR.KINDS:
        rows += [TR.get(n)(A, B, p) for p in ps]
    sheet = grid(rows, len(ps), 192)
    d = ImageDraw.Draw(sheet)
    for i, n in enumerate(TR.KINDS):
        d.text((4, i * 108 + 4), n, fill=(255, 255, 0))
    sheet.save(OUT / "transitions.png")

    base = TX.gradient([(0, (1, 0.3, 0.6)), (1, (0.2, 0.1, 0.3))])
    ims = [M.Comp([L]).render(1.0) for L in (TX.dots((0.9,) * 3, (0.8,) * 3), TX.stripes((0.2,) * 3, (0.3,) * 3), base,
                                             TX.clouds((0.1, 0.1, 0.15), (0.5, 0.4, 0.6)), TX.leak(), TX.particles(30))]
    b = M.Comp([base]).render(0)
    for f in (fx.halftone(12, 0.5), fx.posterize(4), fx.mosaic(24), fx.scanlines(), fx.spin(30), fx.radial(0.2), fx.directional(80, 30),
              fx.blur(10), fx.glow(20, 0.8, 0.5), fx.chroma(10), fx.tint((1, 0.4, 0.7), 1, "replace"), fx.flash(0.5),
              fx.crop((300, 200, 1500, 900)), fx.grade([(0, (0.1, 0.1, 0.1)), (1, (1, 1, 1))], keep_hue=0.9)):
        ims.append(f(b, 0.5))
    pic = PImage.new("RGBA", (400, 600), (0, 0, 0, 0))
    dr = ImageDraw.Draw(pic)
    dr.ellipse((50, 50, 350, 350), fill=(240, 200, 220, 255))
    dr.rectangle((120, 330, 280, 600), fill=(90, 70, 120, 255))
    beats = M.audio.beat_grid(120, 0, 0, 4)
    layers = [TX.grid((0.1, 0.1, 0.14), (0.2, 0.2, 0.26), 60),
              M.Breathe(pic, sway=M.wobble(0.05, 0.5), breath=M.wobble(0.03, 0.3), pos=(300, 800), anchor=(0.5, 1), fx=[fx.shadow(), fx.stroke(6, (1, 1, 1))]),
              M.Text("縦書きのテスト、しゃっくり。", font="mincho", size=70, vertical=True, pos=(1700, 120), stagger=0.04, enter="drop", exit="fall", exit_at=1.5),
              M.Group([M.Text("まとめて回る", font="round", size=80, start=-1, enter="type")], rot=lambda t: t * 40)]
    for k, en in enumerate(("blur", "pop", "drop", "rise", "slam", "spin", "slide", "stamp", "glitch")):
        layers.append(M.Text(en, font="latin", size=60, pos=(900, 100 + 80 * k), start=0.5, stagger=0.03, enter=en, enter_dur=0.3))
    layers.append(M.Text("画面の外から流れる", font="gothic", size=90, pos=lambda t: (2400 - t * 1500, 980), start=0))
    try:
        layers.append(M.Puppet.kiriko_front(pos=(1400, 1000), scale=8, blinks=M.blink_times(0, 4), mouth=lambda t: abs(math.sin(t * 7)),
                                            bob=lambda t: -M.pulse(beats, 1, 0.15)(t)))
    except FileNotFoundError as e:
        print("人形の部品が無い（private-assets）:", e)
    comp = M.Comp(layers, camera=M.Camera(zoom=M.add(1.0, M.pulse(beats, 0.04, 0.12))))
    for t in (0.55, 0.62, 1.0, 1.7):
        ims.append(comp.render(t))
    grid(ims, 6).save(OUT / "parts.png")

    tl = M.Timeline([M.Shot(0, 1, comp), M.Shot(1, 2, M.Comp([base]), trans="whip")], post=[fx.chroma(2), fx.vignette(0.3), fx.grain(0.03)])
    with torch.no_grad():
        tl.render(0.5)
        t0 = time.time()
        for k in range(30):
            M.to_uint8(tl.render(0.5 + k / 60))
    print(f"1 コマ {(time.time() - t0) / 30:.3f} 秒（{torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU'}）")
    print("一覧:", OUT / "transitions.png", OUT / "parts.png")


if __name__ == "__main__":
    main()
