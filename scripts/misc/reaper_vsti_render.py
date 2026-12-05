"""音符 JSON → 手元の VST 音源（REAPER に登録済みのもの）で鳴らした wav。人の操作は要らない。

python scripts/misc/reaper_vsti_render.py song.json out.wav --fx "Ample Bass P Lite (Ample Sound)"
  song.json = {"bpm": 120, "notes": [{"tick": 0, "dur": 240, "midi": 40, "vel": 100}]}
  480 tick/四分音符・4/4 固定。0 tick が wav の 0 秒。
  "params": {"<パラメーター名>": 0〜1} で音源のつまみを正規化値で入れられる（名前は --dump-params で一覧）。

--fx は REAPER の reaper-vstplugins64.ini に載る名前（VST2/VST3 どちらでも、TrackFX_AddByName が引く）。
REAPER は同時に2つ動かすと壊れるので、ピアプロの書き出しと並ぶときは --lock で同じ鍵ディレクトリを取る。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REAPER = r"C:\Program Files\REAPER (x64)\reaper.exe"
BASE_RPP = os.path.join(HERE, "piapro", "reaper-base.rpp")
TPQ = 480

LUA = r"""
local dir = [[%(dir)s]]
local log = io.open(dir .. "render_log.txt", "w")
reaper.Main_openProject("noprompt:" .. dir .. "job.rpp")
local tr = reaper.GetTrack(0, 0)
local fx = reaper.TrackFX_AddByName(tr, [[%(fx)s]], false, -1)
log:write("fx=", tostring(fx), "\n")
if fx < 0 then log:write("fail: plugin not found\ndone\n"); log:close(); reaper.Main_OnCommand(40004, 0); return end
local _, fxname = reaper.TrackFX_GetFXName(tr, fx, "")
log:write("fxname=", fxname, "\n")
if %(show)s then reaper.TrackFX_Show(tr, fx, 3) end
local np = reaper.TrackFX_GetNumParams(tr, fx)
for line in io.lines(dir .. "params.txt") do
  local v, name = line:match("^(%%S+) (.+)$")
  local hit = false
  for p = 0, np - 1 do
    local _, pn = reaper.TrackFX_GetParamName(tr, fx, p, "")
    if pn == name then reaper.TrackFX_SetParamNormalized(tr, fx, p, tonumber(v)); hit = true end
  end
  log:write("param ", name, "=", v, hit and "" or " (not found)", "\n")
end
if %(dump)s then
  for p = 0, np - 1 do
    local _, pn = reaper.TrackFX_GetParamName(tr, fx, p, "")
    local _, fv = reaper.TrackFX_GetFormattedParamValue(tr, fx, p, "")
    log:write("P ", p, "\t", pn, "\t", string.format("%%.4f", reaper.TrackFX_GetParamNormalized(tr, fx, p)), "\t", fv, "\n")
  end
end
local item = reaper.CreateNewMIDIItemInProj(tr, 0, %(end_qn)g, true)
local take = reaper.GetActiveTake(item)
local n = 0
for line in io.lines(dir .. "notes.txt") do
  local a, b, m, v = line:match("^(%%S+) (%%S+) (%%S+) (%%S+)$")
  local p0 = reaper.MIDI_GetPPQPosFromProjQN(take, tonumber(a))
  local p1 = reaper.MIDI_GetPPQPosFromProjQN(take, tonumber(b))
  reaper.MIDI_InsertNote(take, false, false, p0, p1, 0, tonumber(m), tonumber(v), true)
  n = n + 1
end
reaper.MIDI_Sort(take)
log:write("notes=", n, "\n")
local t0 = reaper.time_precise()
local function step()
  if reaper.time_precise() - t0 < %(boot)g then reaper.defer(step); return end
  reaper.Main_OnCommand(41824, 0)
  log:write("done\n"); log:close()
  reaper.Main_OnCommand(40004, 0)
end
reaper.defer(step)
"""


def make_rpp(bpm, end_sec, out_wav):
    """reaper-base.rpp からピアプロの FX 欄を抜き、テンポと書き出し範囲を入れる。"""
    lines = open(BASE_RPP, encoding="utf-8").read().split("\n")
    i = next(k for k, l in enumerate(lines) if l.strip() == "<FXCHAIN")
    depth, j = 0, i
    while True:
        s = lines[j].strip()
        depth += s.startswith("<") - (s == ">")
        if depth == 0:
            break
        j += 1
    lines = lines[:i] + lines[j + 1 :]
    out = []
    for line in lines:
        s = line.strip()
        if s.startswith("RENDER_FILE "):
            line = '  RENDER_FILE "%s"' % out_wav
        elif s.startswith("RENDER_RANGE "):
            line = "  RENDER_RANGE 0 0 %.3f 0 1000" % end_sec
        elif line.startswith("  TEMPO "):
            line = "  TEMPO %g 4 4 0" % bpm
        elif s == "FX 1":
            continue
        out.append(line)
    return "\n".join(out)


class Lock:
    """mkdir で取る鍵（scratch/*/sec/pps_render.py と同じ形）。5分を超えた鍵は放置とみなす。"""

    def __init__(self, path, wait=900):
        self.path, self.wait = path, wait

    def __enter__(self):
        if not self.path:
            return self
        t0 = time.time()
        while True:
            try:
                os.mkdir(self.path)
                return self
            except FileExistsError:
                if time.time() - os.path.getmtime(self.path) > 300:
                    try:
                        os.rmdir(self.path)
                    except OSError:
                        pass
                if time.time() - t0 > self.wait:
                    sys.exit("REAPER の順番待ちが長すぎる: " + self.path)
                time.sleep(2)

    def __exit__(self, *a):
        if self.path:
            os.rmdir(self.path)


def render(song, out_wav, fx, boot=8.0, tail=2.0, show=False, dump=False, lock=None, timeout=600):
    out_wav = os.path.abspath(out_wav)
    notes = song["notes"]
    end_tick = max(n["tick"] + n["dur"] for n in notes)
    end_sec = end_tick / TPQ * 60 / song["bpm"] + tail
    work = tempfile.mkdtemp(prefix="vsti_") + os.sep
    with open(work + "notes.txt", "w", newline="\n") as f:
        for n in sorted(notes, key=lambda n: n["tick"]):
            f.write("%.6f %.6f %d %d\n" % (n["tick"] / TPQ, (n["tick"] + n["dur"]) / TPQ, n["midi"], n.get("vel", 100)))
    with open(work + "params.txt", "w", encoding="utf-8", newline="\n") as f:
        for k, v in song.get("params", {}).items():
            f.write("%g %s\n" % (v, k))
    open(work + "job.rpp", "w", encoding="utf-8", newline="\n").write(make_rpp(song["bpm"], end_sec, out_wav))
    lua = LUA % {"dir": work, "fx": fx, "boot": boot, "end_qn": end_tick / TPQ + 4,
                 "show": "true" if show else "false", "dump": "true" if dump else "false"}
    open(work + "job.lua", "w", encoding="utf-8").write(lua)
    if os.path.exists(out_wav):
        os.remove(out_wav)
    log = work + "render_log.txt"
    with Lock(lock):
        proc = subprocess.Popen([REAPER, "-new", "-nosplash", work + "job.lua"])
        t0 = time.time()
        while time.time() - t0 < timeout:
            time.sleep(1)
            if os.path.exists(log) and "done" in open(log, encoding="utf-8", errors="replace").read():
                break
        else:
            proc.terminate()
            sys.exit("REAPER did not finish; see " + log)
        # 終了の命令で閉じずに残ると次の書き出しが止まるので、自分で起こした REAPER だけ閉じる
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.terminate()
    text = open(log, encoding="utf-8", errors="replace").read().strip()
    print(text)
    if "fail:" in text or not os.path.exists(out_wav):
        sys.exit("render failed; work dir " + work)
    print("wrote", out_wav)
    return out_wav


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("out")
    ap.add_argument("--fx", required=True, help='REAPER に登録された音源名（例 "Ample Bass P Lite (Ample Sound)"）')
    ap.add_argument("--boot", type=float, default=8.0, help="音源を載せてから書き出すまで待つ秒数（標本の読み込み）")
    ap.add_argument("--tail", type=float, default=2.0, help="最後の音の後ろに足す秒数")
    ap.add_argument("--show", action="store_true", help="音源の画面を開いてから書き出す（画面を開くまで起きない音源用）")
    ap.add_argument("--dump-params", action="store_true", help="音源のパラメーター一覧をログに出す")
    ap.add_argument("--lock", help="REAPER の順番待ちの鍵ディレクトリ（ピアプロの書き出しと同じものを渡す）")
    a = ap.parse_args()
    render(json.load(open(a.song, encoding="utf-8")), a.out, a.fx, a.boot, a.tail, a.show, a.dump_params, a.lock)
