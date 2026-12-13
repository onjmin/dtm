"""絵コンテの検査。Shot に書いた覚え書き（歌詞の行・ネタ・構図・切り替え・書体・素材）を項目ごとに確かめる。

数を目標に寄せる物差しではない。「無いもの」「続けて同じもの」を拾うための一覧。
目安は手本（OTOMAD_DOCS/research/darin-dance-mv-gap.md）の読み: カットはほぼ 1 小節ごと、切り替えは十数種を続けずに、
書体は語ごとに替える、構図は続けて同じにしない、歌詞の 1 行に 1 つのネタ。

  print(audit(shots, bpm=152))
  open("storyboard.md", "w").write(to_markdown(shots))     # 作品の台帳に貼る
"""

from __future__ import annotations

from collections import Counter


def audit(shots, bpm: float, beats_per_bar: int = 4, lines=None) -> str:
    bar = 60.0 / bpm * beats_per_bar
    out = []
    ok = lambda b: "OK " if b else "要見直し"  # noqa: E731
    dur = shots[-1].end - shots[0].start if shots else 0.0
    lens = [s.end - s.start for s in shots]
    long = [(i, s) for i, s in enumerate(shots) if s.end - s.start > 2.05 * bar]
    out.append(f"カット {len(shots)} 本 / {dur:.1f} 秒（1 小節 {bar:.2f} 秒、平均 {sum(lens) / max(1, len(lens)) / bar:.2f} 小節）")
    out.append(f"[{ok(not long)}] 2 小節より長いカット: " + (", ".join(f"#{i} {s.start:.1f}-{s.end:.1f}s" for i, s in long) or "無し"))

    nogag = [i for i, s in enumerate(shots) if not s.gag.strip()]
    out.append(f"[{ok(not nogag)}] ネタが書かれていないカット: " + (", ".join(f"#{i}" for i in nogag) or "無し"))
    if lines is not None:
        covered = {s.line for s in shots if s.line}
        miss = [ln for ln in lines if ln not in covered]
        out.append(f"[{ok(not miss)}] カットの無い歌詞の行: " + (" / ".join(miss) or "無し"))

    rep_layout = [i for i in range(1, len(shots)) if shots[i].layout and shots[i].layout == shots[i - 1].layout]
    lay = Counter(s.layout for s in shots if s.layout)
    out.append(f"[{ok(not rep_layout)}] 続けて同じ構図: " + (", ".join(f"#{i - 1}-#{i} {shots[i].layout}" for i in rep_layout) or "無し")
               + f"（構図 {len(lay)} 種: " + ", ".join(f"{k}×{v}" for k, v in lay.most_common()) + "）")

    tr = [s.trans for s in shots[1:]]
    rep_tr = [i for i in range(2, len(shots)) if shots[i].trans != "cut" and shots[i].trans == shots[i - 1].trans]
    kinds = Counter(tr)
    out.append(f"[{ok(not rep_tr)}] 続けて同じ切り替え: " + (", ".join(f"#{i} {shots[i].trans}" for i in rep_tr) or "無し")
               + f"（{len(kinds)} 種: " + ", ".join(f"{k}×{v}" for k, v in kinds.most_common()) + "）")

    fonts = Counter(f for s in shots for f in s.fonts)
    out.append(f"[{ok(len(fonts) >= min(5, len(shots)))}] 書体 {len(fonts)} 種: " + ", ".join(f"{k}×{v}" for k, v in fonts.most_common()))
    rep_font = [i for i in range(1, len(shots)) if shots[i].fonts and tuple(shots[i].fonts) == tuple(shots[i - 1].fonts)]
    out.append(f"[{ok(not rep_font)}] 続けて同じ書体の組: " + (", ".join(f"#{i}" for i in rep_font) or "無し"))

    src = Counter(x for s in shots for x in s.sources)
    out.append(f"[{ok(len(src) >= 3)}] 素材 {len(src)} 種: " + ", ".join(f"{k}×{v}" for k, v in src.most_common()))
    return "\n".join(out)


def to_markdown(shots) -> str:
    rows = ["| # | 時刻 | 歌詞 | ネタ | 構図 | 入り | 書体 | 素材 |", "|---|---|---|---|---|---|---|---|"]
    for i, s in enumerate(shots):
        rows.append(f"| {i} | {s.start:.2f}–{s.end:.2f} | {s.line} | {s.gag} | {s.layout} | {s.trans} | {' '.join(s.fonts)} | {' '.join(s.sources)} |")
    return "\n".join(rows) + "\n"
