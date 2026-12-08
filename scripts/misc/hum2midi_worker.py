"""hum2midi の音高検出ワーカー（手元の GPU で動かす）。

hum2midi-server.ts が子プロセスとして起動し、標準入出力で1行1つの JSON をやりとりする。
モデルは起動時に1回だけ読むので、2回目からの解析は速い。

    python hum2midi_worker.py [--device cuda|cpu|auto] [--engines fcpe,crepe]

起動すると {"ready": true, "device": ..., "engines": [{"id","name"}...]} を1行出す。
要求  {"id": 1, "engine": "fcpe", "wav": "<WAV のパス>"}
応答  {"id": 1, "hop": 0.01, "frames": [[秒, MIDI ノート番号(小数) または null, RMS], ...]}
失敗  {"id": 1, "error": "..."}

エンジン（どれも重みはパッケージに同梱。入っているものだけ使える）:
- fcpe:  torchfcpe（FCPE。RVC・DDSP-SVC の音高抽出。速く、歌声に強い）
- crepe: torchcrepe の full（Viterbi で滑らかにし、periodicity で声の有無を決める）

標準出力は応答だけに使う。ライブラリの表示は標準エラーへ逃がす。
"""

import argparse
import json
import math
import sys
import traceback

import numpy as np
import soundfile as sf
import torch

HOP = 0.01  # 秒
SR = 16000

_stdout = sys.stdout
sys.stdout = sys.stderr  # print を使うライブラリの出力で応答の行を壊さない


def reply(obj):
    _stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    _stdout.flush()


def load_wav(path):
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    x = x.mean(axis=1)
    if sr != SR:
        import torchaudio.functional as AF

        x = AF.resample(torch.from_numpy(x), sr, SR).numpy()
    return np.ascontiguousarray(x, dtype=np.float32)


def rms_frames(x, n):
    """HOP ごと、32ms 窓の RMS（フレームの中心が i*HOP）。"""
    hop = int(SR * HOP)
    half = int(SR * 0.016)
    pad = np.pad(x, (half, half))
    out = np.empty(n, dtype=np.float32)
    for i in range(n):
        seg = pad[i * hop : i * hop + 2 * half]
        out[i] = math.sqrt(float(np.mean(seg * seg))) if len(seg) else 0.0
    return out


def hz_to_midi(hz):
    return 69.0 + 12.0 * math.log2(hz / 440.0)


class Fcpe:
    id = "fcpe"
    name = "FCPE"

    def __init__(self, device):
        from torchfcpe import spawn_bundled_infer_model

        self.device = device
        self.model = spawn_bundled_infer_model(device=device)

    def __call__(self, x, fmin, fmax):
        a = torch.from_numpy(x)[None, :, None].to(self.device)
        n = int(len(x) / (SR * HOP)) + 1
        with torch.no_grad():
            f0 = self.model.infer(
                a,
                sr=SR,
                decoder_mode="local_argmax",
                threshold=0.006,
                f0_min=fmin,
                f0_max=fmax,
                interp_uv=False,
                output_interp_target_length=n,
            )
        f0 = f0.squeeze().float().cpu().numpy()
        return [hz_to_midi(f) if fmin <= f <= fmax else None for f in f0]


class Crepe:
    id = "crepe"
    name = "CREPE (full)"

    def __init__(self, device):
        import torchcrepe

        self.tc = torchcrepe
        self.device = device

    def __call__(self, x, fmin, fmax):
        tc = self.tc
        a = torch.from_numpy(x)[None].to(self.device)
        with torch.no_grad():
            f0, per = tc.predict(
                a,
                SR,
                hop_length=int(SR * HOP),
                fmin=fmin,
                fmax=fmax,
                model="full",
                decoder=tc.decode.viterbi,
                return_periodicity=True,
                batch_size=1024,
                device=self.device,
            )
        per = tc.filter.median(per, 3)
        f0 = f0.squeeze(0).cpu().numpy()
        per = per.squeeze(0).cpu().numpy()
        return [hz_to_midi(f) if p >= 0.4 and fmin <= f <= fmax else None for f, p in zip(f0, per)]


ENGINES = {"fcpe": Fcpe, "crepe": Crepe}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="auto")
    ap.add_argument("--engines", default="fcpe,crepe")
    args = ap.parse_args()
    device = args.device
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"

    engines = {}
    for key in args.engines.split(","):
        key = key.strip()
        if key not in ENGINES:
            continue
        try:
            engines[key] = ENGINES[key](device)
        except Exception as e:  # 入っていないエンジンは飛ばす
            print(f"[hum2midi] {key} を読めません: {e}", file=sys.stderr)
    reply(
        {
            "ready": True,
            "device": device,
            "engines": [{"id": e.id, "name": e.name} for e in engines.values()],
        }
    )

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = {}
        try:
            req = json.loads(line)
            eng = engines.get(req.get("engine"))
            if eng is None:
                raise ValueError(f"エンジン {req.get('engine')} は使えません")
            x = load_wav(req["wav"])
            fmin = float(req.get("fmin", 65))
            fmax = float(req.get("fmax", 1000))
            midi = eng(x, fmin, fmax)
            rms = rms_frames(x, len(midi))
            frames = [
                [round(i * HOP, 4), None if m is None else round(m, 3), round(float(r), 5)]
                for i, (m, r) in enumerate(zip(midi, rms))
            ]
            reply({"id": req.get("id"), "hop": HOP, "frames": frames})
        except Exception as e:
            traceback.print_exc()
            reply({"id": req.get("id"), "error": str(e)})


if __name__ == "__main__":
    main()
