"""歌声の仕上げ: 手本の歌声 stem の帯域の釣り合いに FIR で寄せ、圧縮・残響・左右の広がりを足す。
python scripts/misc/piapro/vchain.py 手本の歌声stem.wav in.wav out.wav [残響 0.04] [重ね 0.3]（stem は demucs などで分けた手本の歌声）"""
import sys, numpy as np, soundfile as sf, scipy.signal as ss
from pedalboard import Pedalboard, Compressor, Reverb, Delay, Limiter, Gain
WET = float(sys.argv[4]) if len(sys.argv) > 4 else 0.04  # 残響。DECO*27 の stem は句の切れ目が p5 で −22 dB まで落ちる＝薄い
DBL = float(sys.argv[5]) if len(sys.argv) > 5 else 0.3  # 左右の重ね（広がりは残響でなくこれで出す。stem の横 −12 dB に合う）
ref, sr = sf.read(sys.argv[1], always_2d=True)
x, sr2 = sf.read(sys.argv[2], always_2d=True); x = x.mean(1)
import librosa
if sr2 != sr: x = librosa.resample(x, orig_sr=sr2, target_sr=sr)
def ltas(y):
    f, P = ss.welch(y, sr, nperseg=8192); return f, P
f, Pr = ltas(ref.mean(1)); _, Px = ltas(x)
# 1/3 オクターブでならして比を取る
def smooth(P):
    out = np.empty_like(P)
    for i, fi in enumerate(f):
        sel = (f >= fi / 2**(1/6)) & (f <= fi * 2**(1/6)); out[i] = P[sel].mean() if sel.any() else P[i]
    return out
g = 10*np.log10(smooth(Pr)/smooth(Px)); g -= np.median(g[(f > 300) & (f < 2000)])
g[f < 200] = np.minimum(g[f < 200], 0); g[f < 90] = -24  # 低域は伴奏のにじみ。持ち上げず切る
g = np.clip(g, -12, 12)
fir = ss.firwin2(2047, f/(sr/2), 10**(g/20))
y = ss.fftconvolve(x, fir, "same")
import os
# 圧縮の強さは環境変数で（既定は今まで通り）。V4X の歌ってみた 6 曲は声のピーク差 2.5〜4.8 dB（12-05 実測）
board = Pedalboard([Compressor(threshold_db=float(os.environ.get("VCOMP_TH", -22)), ratio=float(os.environ.get("VCOMP_RATIO", 3)), attack_ms=5, release_ms=80)])
y = board(y.astype(np.float32), sr)
st = np.stack([y, y])
# 左右で少しずらした重ね（ダブル風）と残響
d = int(sr*0.013); st[0, d:] += DBL*y[:-d]; d2 = int(sr*0.021); st[1, d2:] += DBL*y[:-d2]
wet = Pedalboard([Reverb(room_size=0.3, damping=0.7, wet_level=1.0, dry_level=0, width=1.0)])(st.astype(np.float32), sr)  # 付点のディレイは隙間を埋めるので外した
out = st + WET*wet
out = Pedalboard([Limiter(threshold_db=-1)])(out.astype(np.float32)/np.abs(out).max()*0.8, sr)
sf.write(sys.argv[3], out.T, sr, subtype="FLOAT")
print("eq dB at 100,1k,3k,5k,8k,12k:", [round(float(np.interp(h, f, g)),1) for h in (100,1000,3000,5000,8000,12000)])
