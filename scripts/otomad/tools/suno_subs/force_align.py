"""歌声 stem にかなの歌詞を強制アラインメントし、行ごとの歌い出しと歌い終わりを JSON に書く。

wav2vec2 ひらがな CTC（vumichien/wav2vec2-large-xlsr-japanese-hiragana）＋ torchaudio.functional.forced_align。
Suno は行を繰り返したり詰めたりするので、曲ごとの plan.json で区間を区切って当てる。

python force_align.py <vocals.wav> <align-kana.txt> <plan.json> <out.json>

align-kana.txt: 1 行 1 歌詞（かな。カタカナはひらがなに直して使う）。空行と「[」で始まる行は飛ばす。
plan.json:
  {"plan": [[開始秒, 終了秒, [行番号, ...]], ...],   行番号は 1 始まり。2 回歌う行は 2 回並べる（終わりだけ延びる）
   "fix_start": {"32": 141.0}}                       声が切れ目なく続いて歌い出しが遅れて取れる行を、耳で聞いた時刻で固定
"""
import json
import sys

import librosa
import torch
import torchaudio.functional as F
from transformers import Wav2Vec2ForCTC, Wav2Vec2Processor

voc, lyr, plan_path, dst = sys.argv[1:5]
MODEL = "vumichien/wav2vec2-large-xlsr-japanese-hiragana"
proc = Wav2Vec2Processor.from_pretrained(MODEL)
model = Wav2Vec2ForCTC.from_pretrained(MODEL).cuda().eval()
vocab = proc.tokenizer.get_vocab()
blank = vocab["[PAD]"]


def hira(s):
    s = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)
    return "".join(c for c in s if c in vocab and c not in ("[PAD]", "[UNK]", "|"))


lines = [l.strip() for l in open(lyr, encoding="utf-8") if l.strip() and not l.startswith("[")]
cfg = json.load(open(plan_path, encoding="utf-8"))
y, sr = librosa.load(voc, sr=16000, mono=True)

# 全体の emission（20 ms/フレーム）。20 秒ずつ前後 1 秒の余白をつけて計算してつなぐ
with torch.no_grad():
    em = []
    step = 20 * sr
    for a in range(0, len(y), step):
        seg = y[max(0, a - sr):a + step + sr]
        x = proc(seg, sampling_rate=sr, return_tensors="pt").input_values.cuda()
        lp = torch.log_softmax(model(x).logits[0], -1).cpu()
        fr = lp.shape[0] / (len(seg) / sr)
        lo = int(round((a - max(0, a - sr)) / sr * fr))
        em.append(lp[lo:lo + int(round(min(step, len(y) - a) / sr * fr))])
    em = torch.cat(em)
FPS = em.shape[0] / (len(y) / sr)


def align(t0, t1, idxs):
    """区間 [t0, t1] に行 idxs（0 始まり、繰り返し可）をこの順に並べ、各行の (歌い出し, 歌い終わり) を返す。"""
    f0, f1 = int(t0 * FPS), int(t1 * FPS)
    toks, owner = [], []
    for k, i in enumerate(idxs):
        h = hira(lines[i])
        toks += [vocab[c] for c in h]
        owner += [k] * len(h)
    ali, _ = F.forced_align(em[f0:f1].unsqueeze(0), torch.tensor([toks], dtype=torch.int32), blank=blank)
    ali = ali[0].numpy()
    starts, ends = {}, {}
    ti, prev = -1, blank
    for f, tok in enumerate(ali):
        if tok != blank and (tok != prev or prev == blank):
            ti += 1
            starts.setdefault(owner[ti], f)
        if tok != blank:
            ends[owner[ti]] = f
        prev = tok
    return [(t0 + starts[k] / FPS, t0 + ends[k] / FPS) for k in range(len(idxs))]


res = {}
for t0, t1, ids in cfg["plan"]:
    for i, (a, b) in zip(ids, align(t0, t1, [i - 1 for i in ids])):
        res[i] = (a, b) if i not in res else (res[i][0], b)  # 繰り返しは終わりだけ延ばす
for i, t in cfg.get("fix_start", {}).items():
    res[int(i)] = (t, res[int(i)][1])
missing = [i for i in range(1, len(lines) + 1) if i not in res]
if missing:
    print("plan に無い行:", missing, file=sys.stderr)
rows = [{"line": i, "start": round(res[i][0], 2), "end": round(res[i][1], 2), "text": lines[i - 1]} for i in sorted(res)]
json.dump(rows, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
for r in rows:
    sys.stdout.buffer.write(f'{r["line"]:2d} {r["start"]:7.2f} {r["end"]:7.2f} {r["text"][:30]}\n'.encode("utf-8"))
