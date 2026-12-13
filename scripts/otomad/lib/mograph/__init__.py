"""モーショングラフィックスの部品（GPU の torch）。MV 型の動画を作品のスクリプトで毎回書き直さないための土台。

  core        イージング・Track・層（Image・Frames・Solid・Fn・Group）・カメラ・合成
  fx          層と画面の効果（ぼかし・放射・色のずれ・光・ふち・網点・色の寄せ・粒…）
  texture     地と質感（水玉・縞・格子・放射・雲・粒・光の漏れ）
  text        書体の一覧・字ごとの出方・塗り・縦書き
  transitions 場面の切り替え 18 種
  puppet      部品の人形（瞬き・口・拍）と 1 枚絵の揺らし
  audio       拍の格子・音の頭・声の大きさ
  timeline    カットの並び（絵コンテ）・書き出し・一覧
  storyboard  絵コンテの検査（使い回し・切り替えの種・書体の数・カットの長さ）

使い方と決まりは OTOMAD_DOCS/techniques/mograph-mv.md。
"""

from . import audio, fx, storyboard, texture, transitions  # noqa: F401
from .core import (EASE, DEV, H, W, Camera, Comp, Fn, Frames, Group, Image, Layer, Solid, Tex, Track, add, composite,  # noqa: F401
                   ease, pulse, shake, tex, to_uint8, val, wobble)
from .puppet import Breathe, Puppet, blink_times  # noqa: F401
from .text import FONTS, Style, Text, available, font, subtitle  # noqa: F401
from .timeline import Shot, Timeline, render, sheet, still  # noqa: F401
