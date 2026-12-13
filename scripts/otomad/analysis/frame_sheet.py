"""動画を 1 秒 N コマで並べ、手本と自作を同じ尺で上下に見比べる一覧を作る。カットの時刻とカットの長さも数える。

  python -I frame_sheet.py out.png ref.mp4@12.0 ours.mp4@0 --dur 15 --fps 10 --sec 3

動画のあとの @秒 はその動画の見始め。--sec 秒ずつの帯を動画の数だけ縦に重ね、帯を --dur 秒ぶん並べる。
平均の動きの量では差が見えないので、目で 1 コマずつ読むための道具。
"""

from __future__ import annotations

import argparse
import subprocess

import numpy as np
from PIL import Image, ImageDraw


def frames(path, start, dur, fps, w, h):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", path,
                          "-vf", f"fps={fps},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)


def cuts(path, start, dur, fps=30, th=0.35):
    """色の分布が大きく変わったコマ（絵の入れ替え）の時刻"""
    v = frames(path, start, dur, fps, 128, 72).astype(np.float32)
    if len(v) < 3:
        return []
    hist = np.stack([np.concatenate([np.histogram(f[..., c], 16, (0, 256))[0] for c in range(3)]) for f in v]).astype(np.float32)
    hist /= hist.sum(1, keepdims=True)
    d = np.abs(np.diff(hist, axis=0)).sum(1)
    idx = np.where((d > th) & (d >= np.roll(d, 1)) & (d >= np.roll(d, -1)))[0] + 1
    return [float(i) / fps for i in idx]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("videos", nargs="+", help="path[@開始秒]")
    ap.add_argument("--dur", type=float, default=12.0)
    ap.add_argument("--fps", type=float, default=10.0)
    ap.add_argument("--sec", type=float, default=3.0, help="1 本の帯の秒数")
    ap.add_argument("--cell", type=int, default=160, help="1 コマの幅")
    a = ap.parse_args()

    vids = []
    for s in a.videos:
        p, _, st = s.rpartition("@") if "@" in s else (s, "", "0")
        vids.append((p, float(st)))
    cw = a.cell
    ch = int(cw * 9 / 16)
    per = int(round(a.sec * a.fps))
    bands = int(np.ceil(a.dur / a.sec))
    lab = 16
    allf = [frames(p, st, a.dur, a.fps, cw, ch) for p, st in vids]
    rowh = ch + lab
    W = per * cw + 60
    Hh = bands * (len(vids) * rowh + 8)
    im = Image.new("RGB", (W, Hh), (16, 16, 16))
    dr = ImageDraw.Draw(im)
    for b in range(bands):
        for vi, ((p, st), fr) in enumerate(zip(vids, allf)):
            y = b * (len(vids) * rowh + 8) + vi * rowh
            dr.text((2, y + ch // 2 - 6), f"#{vi}", fill=(255, 200, 80) if vi == 0 else (120, 200, 255))
            for k in range(per):
                i = b * per + k
                if i >= len(fr):
                    break
                im.paste(Image.fromarray(fr[i]), (60 + k * cw, y))
                if k % int(a.fps) == 0:
                    dr.text((60 + k * cw + 2, y + ch + 1), f"{st + i / a.fps:.1f}", fill=(190, 190, 190))
    im.save(a.out)
    print("一覧", a.out, f"{W}x{Hh}")
    for vi, (p, st) in enumerate(vids):
        c = cuts(p, st, a.dur)
        lens = np.diff([0.0] + c + [a.dur])
        print(f"#{vi} {p}@{st}: カット {len(c)} 回（毎分 {len(c) / a.dur * 60:.0f}）"
              f"  カットの長さ 中央 {np.median(lens):.2f}s 最長 {lens.max():.2f}s")
        print("   ", " ".join(f"{st + x:.2f}" for x in c))


if __name__ == "__main__":
    main()
