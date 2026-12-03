"""音符 JSON → ピアプロスタジオ（初音ミク V4X Solid）で歌わせた wav。人の操作は要らない。

python scripts/misc/piapro/render.py song.json out.wav
  song.json = {"bpm": 120, "notes": [{"tick": 1920, "dur": 480, "midi": 69, "lyric": "ら"}]}
  480 tick/四分音符・4/4 固定。"ph"（発音記号）を省くと kana_ph.py で歌詞から付ける。

REAPER を Lua 付きで起動し、プラグイン画面を開いてから状態を入れ直して書き出す。
画面を開くまでエンジンが起きず、プロジェクト読み込み時の状態は捨てられるため（-renderproject だけだと無音）。
書き出し中の約15秒は REAPER とピアプロスタジオの画面が出る。
"""
import argparse
import base64
import json
import os
import struct
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import kana_ph  # noqa: E402
import ppsf_build  # noqa: E402

REAPER = r"C:\Program Files\REAPER (x64)\reaper.exe"
TPQ = 480
# ピアプロの出力はテンポによらず 44100/44000 倍に間延びする（等間隔の音で 1.00227、160 秒で 0.36 秒遅れた）。縮めて譜面の時刻に戻す
SHRINK = (440, 441)

LUA = r"""
local dir = [[%(dir)s]]
local log = io.open(dir .. "render_log.txt", "w")
reaper.Main_openProject("noprompt:" .. dir .. "job.rpp")
local tr = reaper.GetTrack(0, 0)
reaper.TrackFX_Show(tr, 0, 3)
local f = io.open(dir .. "job.b64", "r"); local b64 = f:read("a"); f:close()
local t0 = reaper.time_precise()
local stage = 0
local function step()
  local el = reaper.time_precise() - t0
  if stage == 0 and el > %(boot)g then
    log:write("set=", tostring(reaper.TrackFX_SetNamedConfigParm(tr, 0, "vst_chunk", b64)), "\n")
    stage = 1
  elseif stage == 1 and el > %(boot)g * 2 then
    local _, ch = reaper.TrackFX_GetNamedConfigParm(tr, 0, "vst_chunk")
    log:write("chunk_b64_len=", tostring(ch and #ch), "\n")
    reaper.Main_OnCommand(41824, 0)
    stage = 2
  elseif stage == 2 then
    log:write("done\n"); log:close()
    reaper.Main_OnCommand(40004, 0)
    return
  end
  reaper.defer(step)
end
reaper.defer(step)
"""


def make_rpp(ppsf, bpm, end_sec, out_wav):
    """reaper-base.rpp の VST 状態を ppsf に差し替え、テンポと書き出し範囲を入れる。"""
    lines = open(os.path.join(HERE, "reaper-base.rpp"), encoding="utf-8").read().split("\n")
    i = next(k for k, l in enumerate(lines) if l.strip().startswith("<VST") and "Piapro" in l)
    ind = lines[i + 1][: len(lines[i + 1]) - len(lines[i + 1].lstrip())]
    hdr = bytearray(base64.b64decode(lines[i + 1].strip()))
    assert hdr[4:8] == bytes.fromhex("ee5eedfe")
    struct.pack_into("<I", hdr, len(hdr) - 12, len(ppsf))  # 末尾12バイト = 状態の大きさ・1・0x00100000
    j = next(k for k in range(i + 1, len(lines)) if lines[k].strip() == "VkRBVw==")

    def wrap(b):
        s = base64.b64encode(b).decode()
        return [ind + s[k : k + 128] for k in range(0, len(s), 128)]

    lines = lines[: i + 1] + wrap(bytes(hdr)) + wrap(ppsf) + lines[j + 1 :]
    out = []
    for line in lines:
        s = line.strip()
        if s.startswith("RENDER_FILE "):
            line = '  RENDER_FILE "%s"' % out_wav
        elif s.startswith("RENDER_RANGE "):
            line = "  RENDER_RANGE 0 0 %.3f 0 1000" % end_sec
        elif line.startswith("  TEMPO "):
            line = "  TEMPO %g 4 4 0" % bpm
        out.append(line)
    return "\n".join(out)


def render(song, out_wav, boot=6.0, timeout=180):
    out_wav = os.path.abspath(out_wav)
    notes = kana_ph.fill_phonemes([dict(n) for n in song["notes"]])
    ppsf = ppsf_build.build(open(os.path.join(HERE, "template.ppsf"), "rb").read(), {**song, "notes": notes})
    end_tick = max(n["tick"] + n["dur"] for n in notes)
    end_sec = end_tick / TPQ * 60 / song["bpm"] + 1.0
    work = tempfile.mkdtemp(prefix="piapro_") + os.sep
    open(work + "job.b64", "w").write(base64.b64encode(ppsf).decode())
    open(work + "job.rpp", "w", encoding="utf-8", newline="\n").write(make_rpp(ppsf, song["bpm"], end_sec, out_wav))
    open(work + "job.lua", "w", encoding="utf-8").write(LUA % {"dir": work, "boot": boot})
    if os.path.exists(out_wav):
        os.remove(out_wav)
    proc = subprocess.Popen([REAPER, "-new", "-nosplash", work + "job.lua"])
    log = work + "render_log.txt"
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(1)
        if os.path.exists(log) and "done" in open(log).read():
            break
    else:
        sys.exit("REAPER did not finish; see " + log)
    # 長い書き出しの後、終了の命令（40004）で閉じずに残ることがある。残ると次の書き出しが全部止まるので、自分で起こした REAPER だけ閉じる
    try:
        proc.wait(20)
    except subprocess.TimeoutExpired:
        proc.terminate()
    unstretch(out_wav)
    print(open(log).read().strip())
    print("wrote", out_wav)


def unstretch(path):
    import soundfile as sf
    from scipy.signal import resample_poly

    sub = sf.info(path).subtype
    x, sr = sf.read(path, always_2d=True)
    sf.write(path, resample_poly(x, *SHRINK, axis=0), sr, subtype=sub)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("out")
    ap.add_argument("--boot", type=float, default=6.0, help="画面を開いてからエンジンが起きるまで待つ秒数")
    ap.add_argument("--tune", action="store_true", help="tune.py の調声を付けてから歌わせる（params の無い JSON 用）")
    ap.add_argument("--seed", type=int, default=1, help="調声のビブラートの揺らぎの種")
    ap.add_argument("--style", default="yuhi", help="調声の型（tune.STYLES）: yuhi=夕日坂の調声版、deco=DECO*27 のまっすぐな調声")
    a = ap.parse_args()
    song = json.load(open(a.song, encoding="utf-8"))
    if a.tune:
        import tune

        song = tune.tune(song, a.seed, style=a.style)
    render(song, a.out, boot=a.boot)
