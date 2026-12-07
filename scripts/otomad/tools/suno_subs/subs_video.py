"""一枚絵に、歌詞の字幕を行ごとに切り替えて載せた動画を書き出す。

行の出入りは force_align.py の結果に合わせる。歌い出す前には出さない。
python subs_video.py <絵.jpg> <曲.mp3> <subs.txt> <fa.json> <出力.mp4>

subs.txt: 画面に出す字幕、1 行 1 歌詞（align-kana.txt と同じ順・同じ行数）。空行と「[」「#」で始まる行は飛ばす。
出力先のフォルダに lyrics.ass も書く。出力の mp4 がプレーヤーで開かれていると上書きできないので別名で出す。
"""
import io
import json
import os
import subprocess
import sys

IMG, AUDIO, SUBS, ALIGN, OUT = sys.argv[1:6]


def probe_dur(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    return float(r.stdout.strip())


def ts(t):
    h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def main():
    dur = probe_dur(AUDIO)
    lines = [l.strip() for l in io.open(SUBS, encoding="utf-8") if l.strip() and not l.startswith(("[", "#"))]
    al = {r["line"]: r for r in json.load(open(ALIGN, encoding="utf-8"))}
    assert len(lines) == max(al), (len(lines), max(al))
    ass = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1920", "PlayResY: 1080", "WrapStyle: 2", "",
           "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
           # 下敷きの半透明の帯（字の形に合わせた箱）
           "Style: Box,BIZ UDPゴシック,70,&HFF000000,&HFF000000,&H50000000,&H50000000,-1,0,0,0,100,100,2,0,3,22,0,2,30,30,60,1",
           "Style: Lyric,BIZ UDPゴシック,70,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,2,0,1,4,0,2,30,30,60,1",
           "", "[Events]",
           "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for i, text in enumerate(lines, 1):
        a = al[i]["start"] - 0.05
        nxt = al[i + 1]["start"] - 0.05 if i + 1 in al else dur
        # 次の行まで間奏が空くときは、歌い終わりの少しあとで消す
        b = min(nxt, al[i]["end"] + 0.6) if nxt - al[i]["end"] > 1.5 else nxt
        if i == len(lines):
            b = min(al[i]["end"] + 4.0, dur)  # 最後の行の繰り返しぶん
        # 1 行に収まらない長い行は字を小さくする（全角1字≒70px、画面幅 1920 から余白を引いた 1800px に収める）
        units = sum(0.55 if ord(c) < 0x80 else 1.0 for c in text)
        fs = min(70, int(1800 / units / 1.03))
        tag = "" if fs >= 70 else "{\\fs%d}" % fs
        for st, layer in (("Box", 0), ("Lyric", 1)):
            ass.append(f"Dialogue: {layer},{ts(a)},{ts(b)},{st},,0,0,0,,{tag}{text}")
    out_dir = os.path.dirname(os.path.abspath(OUT))
    io.open(os.path.join(out_dir, "lyrics.ass"), "w", encoding="utf-8-sig", newline="\n").write("\n".join(ass) + "\n")

    # ass フィルタは Windows のドライブ文字を読めないので、出力先で相対パスにする
    cmd = ["ffmpeg", "-y", "-loglevel", "info", "-loop", "1", "-framerate", "30", "-i", os.path.abspath(IMG),
           "-i", os.path.abspath(AUDIO),
           "-vf", "scale=1920:1080:flags=lanczos,ass=lyrics.ass,format=yuv420p",
           "-map", "0:v", "-map", "1:a", "-t", str(dur),
           "-c:v", "h264_nvenc", "-preset", "p5", "-cq", "20", "-b:v", "0", "-g", "60",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", os.path.basename(OUT)]
    r = subprocess.run(cmd, cwd=out_dir, capture_output=True, text=True, encoding="utf-8", errors="replace")
    for l in r.stderr.splitlines():
        if "fontselect" in l or "Error" in l or "denied" in l:
            print(l)
    print("exit", r.returncode)
    sys.exit(r.returncode)


if __name__ == "__main__":
    main()
