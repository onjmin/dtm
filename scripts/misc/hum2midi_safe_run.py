"""
外から取った重みを読む Python のスクリプト（GAME・SOME の infer.py など）を、torch.load を
weights_only=True に固定して動かす入口（hum2midi の外部コマンド用）。

    python hum2midi_safe_run.py <スクリプト> [スクリプトの引数...]

torch.load は weights_only=False だと重みのファイルの pickle を実行するので、細工した重みで任意のコードが動く。
torch 2.6 から既定は True だが、それより前の torch や、環境変数 TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD があると False になる。
ここではスクリプトの中の torch.load の呼び出しすべてに weights_only=True を付ける
（テンソルと基本の型だけを読む。それ以外が入った重みは読めずに止まる）。
"""

import os
import runpy
import sys


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("使い方: python hum2midi_safe_run.py <スクリプト> [引数...]")
    script = os.path.abspath(sys.argv[1])

    import torch

    _load = torch.load

    def safe_load(*args, **kwargs):
        kwargs["weights_only"] = True
        return _load(*args, **kwargs)

    torch.load = safe_load

    # スクリプトを直接動かしたときと同じ argv と import の起点にする
    sys.argv = [script, *sys.argv[2:]]
    sys.path.insert(0, os.path.dirname(script))
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
