"""ミク V4X の 5 声アカペラの合いの手を、語と高さから作って重ねる。

python scripts/misc/piapro/acappella.py spec.json outdir [--no-render] [--hear]

spec.json:
  {"bpm": 130, "key": "D",               # 長調の主音（声部の度数をこの音階で数える）
   "phrases": [
     {"name": "サンキュー", "template": "nasal", "head": "さ", "tail": "きゅ", "root": 74},
     {"name": "自由に", "notes": [{"beat": 0, "len": 0.5, "kana": "ら", "midi": 72}, ...]}
   ]}
- template "nasal"（オ・オー型）: 頭の字 → 「ん」を 4 音（高い 3 音と、オクターブ近く下の 1 音）→ 拗音 → 伸ばし。
  head を省くか "" にすると頭の字なしで「ん」から始まる（重ねた時に頭が「さく」と聞こえて要らなかった、12-10）。
  root は頭の字の高さ（省いても同じ高さを基準に数える）。D5（74）以上にすると高い「ん」が「お」に、下の「ん」が「う」に、5 声の拗音が「じゅ」寄りに聞こえる。
  拍と高さの幅は、Suno の合いの手を採譜した形（5.25 拍）をそのまま使う。
- 声部: 主・3 度上・5 度上・3 度下（key の長音階で 2・4・−2 度）・オクターブ下。
- 出力: <声部>.json（render.py の譜面）・<声部>.wav（V4X）・<name>.wav（5 声を重ねたステレオ）・all.wav（全句を続けたもの）。
  重ね方: 声部ごとに頭を ±8〜18 ms ずらし、音量 0/−3/−6/−3/−6 dB、左右に振る。
- --hear: 重ねた句をひらがな音声認識に聞かせて、何と聞こえるかを出す（transformers と CUDA が要る）。
"""
import argparse
import json
import os
import subprocess
import sys

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
TPQ = 480
NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
MAJOR = [0, 2, 4, 5, 7, 9, 11]
# 声部: (名前, 度数の動き（None はオクターブ下）, 頭のずれ ms, 音量 dB, 左右, 調声の種, GEN)
VOICES = [("main", 0, 0, 0, 0.0, 21, 45), ("h3", 2, 12, -3, -0.5, 23, 64), ("h5", 4, -8, -6, 0.5, 24, 105),
          ("l3", -2, 18, -3, 0.3, 25, 40), ("oct", None, -15, -6, -0.3, 26, 40)]
# オ・オー型: (拍, 長さ, 頭からの半音, 字)。字の "H" は頭の字、"T" は拗音。
# 低い「ん」は拗音まで休みなしでつなぐ。16 分で切ると拗音が「ち」になり、「んじょ／んじゃ」は 12 回中 0 回、つなぐと 16 回中 16 回（12-10）
NASAL = [(0.0, 0.25, 0, "H"), (0.75, 0.25, 0, "ん"), (1.75, 0.25, 4, "ん"), (2.25, 0.75, 5, "ん"), (3.25, 0.5, -8, "ん"),
         (3.75, 0.25, -4, "T"), (4.0, 0.25, -3, "ー"), (4.25, 0.25, -5, "ー"), (4.5, 0.75, -5, "ー")]
GAP = 8  # 句と句のあいだの拍


def expand(ph):
    if "notes" in ph:
        return [dict(n) for n in ph["notes"]]
    if ph.get("template") != "nasal":
        raise ValueError(f"template が分からない: {ph.get('template')}")
    r = ph["root"]
    ns = [{"beat": b, "len": ln, "midi": r + d, "kana": {"H": ph.get("head"), "T": ph["tail"]}.get(k, k)} for b, ln, d, k in NASAL]
    if not ph.get("head"):  # 頭の字なし: 「ん」から始める
        ns = [dict(n, beat=n["beat"] - ns[1]["beat"]) for n in ns[1:]]
    return ns


def shift(midi, steps, key):
    """長音階で steps 度動かす。音階の外の音は、すぐ下の音階の音から数えて同じ半音だけずらす。"""
    pcs = {(key + x) % 12 for x in MAJOR}
    ladder = [m for m in range(128) if m % 12 in pcs]
    base = max(m for m in ladder if m <= midi)
    return ladder[ladder.index(base) + steps] + (midi - base)


def voice_notes(notes, steps, key):
    out = []
    for n in notes:
        m = n["midi"] - 12 if steps is None else shift(n["midi"], steps, key)
        out.append(dict(n, midi=m))
    return out


def to_song(phrases, bpm):
    ns, starts, beat = [], [], 4.0
    for notes in phrases:
        starts.append(beat)
        for n in notes:
            q = {"tick": int(round((beat + n["beat"]) * TPQ)), "dur": int(round(n["len"] * TPQ)), "midi": int(n["midi"]), "lyric": n["kana"]}
            if "ph" in n:
                q["ph"] = n["ph"]
            ns.append(q)
        beat += max(n["beat"] + n["len"] for n in notes) + GAP
    return {"bpm": bpm, "notes": ns}, starts


def stack(out, voices, sec0, sec1, sr):
    y = None
    for name, _, ms, db, pan, _, _ in voices:
        x, r = sf.read(os.path.join(out, f"{name}.wav"), always_2d=True)
        assert r == sr
        x = x.mean(1)
        a = max(0, int((sec0 - 0.3 - ms / 1000) * sr))
        x = x[a:int((sec1 + 0.6) * sr)] * 10 ** (db / 20)
        if y is None:
            y = np.zeros((len(x) + int(0.05 * sr), 2))
        at = int(0.02 * sr + ms / 1000 * sr) if ms >= 0 else int(0.02 * sr)
        x = x[:len(y) - at]
        y[at:at + len(x), 0] += x * np.sqrt(1 - pan)
        y[at:at + len(x), 1] += x * np.sqrt(1 + pan)
    return y / max(1e-9, np.abs(y).max()) * 0.7


def hear(y, sr):
    import librosa
    import torch
    from transformers import Wav2Vec2ForCTC, Wav2Vec2Processor
    model_id = "vumichien/wav2vec2-large-xlsr-japanese-hiragana"
    if not hasattr(hear, "m"):
        hear.p = Wav2Vec2Processor.from_pretrained(model_id)
        hear.m = Wav2Vec2ForCTC.from_pretrained(model_id).cuda().eval()
    v = {i: k for k, i in hear.p.tokenizer.get_vocab().items()}
    z = librosa.resample(y.mean(1), orig_sr=sr, target_sr=16000)
    with torch.no_grad():
        best = hear.m(hear.p(z, sampling_rate=16000, return_tensors="pt").input_values.cuda()).logits[0].argmax(-1).cpu().numpy()
    s, last = [], None
    for k in best:
        if k != last and k != hear.p.tokenizer.pad_token_id:
            s.append("・" if v[k] == "|" else v[k])
        last = k
    return "".join(s).strip("・")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("out")
    ap.add_argument("--no-render", action="store_true", help="譜面だけ書く（書き出し済みの wav で重ね直すときも）")
    ap.add_argument("--hear", action="store_true")
    a = ap.parse_args()
    spec = json.load(open(a.spec, encoding="utf-8"))
    key = NAMES.index(spec.get("key", "C"))
    bpm = spec.get("bpm", 120)
    os.makedirs(a.out, exist_ok=True)
    phrases = [expand(p) for p in spec["phrases"]]
    starts = None
    for name, steps, _, _, _, seed, gen in VOICES:
        song, starts = to_song([voice_notes(p, steps, key) for p in phrases], bpm)
        path = os.path.join(a.out, f"{name}.json")
        json.dump(song, open(path, "w", encoding="utf-8"), ensure_ascii=False)
        if not a.no_render:
            wav = os.path.join(a.out, f"{name}.wav")
            subprocess.run([sys.executable, "-I", os.path.join(HERE, "render.py"), path, wav, "--tune", "--style", "deco",
                            "--seed", str(seed), "--gen", str(gen)], check=True)
    sr = sf.info(os.path.join(a.out, "main.wav")).samplerate
    spb = 60 / bpm
    allv = []
    for p, notes, b0 in zip(spec["phrases"], phrases, starts):
        s0, s1 = b0 * spb, (b0 + max(n["beat"] + n["len"] for n in notes)) * spb
        y = stack(a.out, VOICES, s0, s1, sr)
        sf.write(os.path.join(a.out, f"{p['name']}.wav"), y.astype(np.float32), sr, subtype="FLOAT")
        allv += [y, np.zeros((int(0.6 * sr), 2))]
        if a.hear:
            print(f"{p['name']}: {hear(y, sr)}")
    sf.write(os.path.join(a.out, "all.wav"), np.concatenate(allv).astype(np.float32), sr, subtype="FLOAT")
    print("書いた:", a.out)


if __name__ == "__main__":
    main()
