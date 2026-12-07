"""歌声 stem を短い窓ごとに書き起こし、どの行をどこで歌うか（塊の位置・間奏・繰り返し）を読む。

全体を一度に書き起こすと、繰り返しや間奏で同じ語を吐き続けて崩れるので、窓を半分ずつずらして当てる。
python asr_window.py <vocals.wav> <開始秒> <終了秒> <窓の秒数> > win.txt
"""
import sys

import librosa
import torch
from transformers import pipeline

src, a, b, w = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
y, sr = librosa.load(src, sr=16000, mono=True)
asr = pipeline("automatic-speech-recognition", model="openai/whisper-medium",
               device=0 if torch.cuda.is_available() else -1)
t = a
while t < b:
    seg = y[int(t * sr):int((t + w) * sr)]
    r = asr({"raw": seg, "sampling_rate": sr}, generate_kwargs={"language": "japanese", "task": "transcribe"})
    sys.stdout.buffer.write(f"{t:7.2f} {r['text']}\n".encode("utf-8"))
    t += w / 2
