"""
hum2midi から ROSVOT（https://github.com/RickyL-2000/ROSVOT、MIT）を呼ぶための入口。

    python hum2midi_rosvot.py --rosvot <ROSVOT を置いた場所> [--device auto|cuda|cpu] <入力.wav> <出力フォルダ>

ROSVOT の inference/rosvot.py をそのまま動かし、<出力フォルダ>/midi/output.mid を書く
（hum2midi-server は作業フォルダの下の .mid を探して読む）。
本家は GPU（cuda:0）決め打ちなので、GPU が無い・--device cpu のときは CPU に向け直す。
重み（checkpoints/rosvot・rwbd・rmvpe）は ROSVOT の README の Google Drive の zip を ROSVOT の直下に展開しておく。
"""

import argparse
import os
import sys


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rosvot", required=True, help="ROSVOT のリポジトリの場所")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    ap.add_argument("--thr", default="0.85", help="音符の境目の閾値（本家の既定 0.85）")
    ap.add_argument("wav")
    ap.add_argument("outdir")
    a = ap.parse_args()

    root = os.path.abspath(a.rosvot)
    wav = os.path.abspath(a.wav)
    outdir = os.path.abspath(a.outdir)
    # 重みと設定のパス（checkpoints/...）は ROSVOT の直下から読む
    os.chdir(root)
    sys.path.insert(0, root)

    import torch

    # 重みは Google Drive の zip から取ったもの。torch.load は既定で pickle を実行でき（torch 2.6 より前の既定、
    # ROSVOT の本家の試験環境は torch 2.1）、細工した重みで任意のコードが動く。torch の版や
    # TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD に関わらず、テンソルと基本の型だけを読む weights_only=True に固定する
    _load = torch.load

    def safe_load(*args, **kwargs):
        kwargs["weights_only"] = True
        return _load(*args, **kwargs)

    torch.load = safe_load

    use_cuda = a.device == "cuda" or (a.device == "auto" and torch.cuda.is_available())

    import inference.rosvot as R

    if not use_cuda:
        cpu = torch.device("cpu")

        class _Torch:
            """rosvot.py の中の torch.device("cuda:0") だけ CPU にする。"""

            def __getattr__(self, name):
                return getattr(torch, name)

            @staticmethod
            def device(*args, **kwargs):
                return cpu

        def move_to_cpu(batch, gpu_id=0):
            if callable(getattr(batch, "to", None)):
                return batch.to(cpu)
            if isinstance(batch, (list, tuple)):
                return type(batch)(move_to_cpu(x) for x in batch)
            if isinstance(batch, dict):
                return {k: move_to_cpu(v) for k, v in batch.items()}
            return batch

        R.torch = _Torch()
        R.move_to_cuda = move_to_cpu

    sys.argv = [
        "rosvot.py",
        "-o", outdir,
        "-p", wav,
        "--thr", a.thr,
        "--no_save_every_npy",
        "--no_save_final_npy",
        "--sync_saving",
    ]
    R.RosvotInfer().run()


if __name__ == "__main__":
    main()
