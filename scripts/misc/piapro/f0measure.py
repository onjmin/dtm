"""譜面なしで歌声 wav の音高の動きを測る（手本の録音と自分の書き出しを同じ物差しで）。
python -I f0measure.py a.wav b.wav ...
平らな所（台）を音符とみなし、台と台の移り・句頭・ビブラートを見る。"""
import sys

import librosa
import numpy as np
import soundfile as sf

HOP = 128


def f0(path):
    x, sr = sf.read(path, always_2d=True)
    x = librosa.resample(x.mean(1), orig_sr=sr, target_sr=22050)
    sr = 22050
    f, v, _ = librosa.pyin(x, fmin=180, fmax=1100, sr=sr, frame_length=1024, hop_length=HOP)
    m = 12 * np.log2(f / 440) + 69
    m[~v] = np.nan
    return m, HOP / sr * 1000  # 半音, 1フレームの ms


def plateaus(m, fms, tol=0.35, min_ms=70):
    """近い高さが min_ms 以上続く区間（台）。中央値の高さと始終フレーム。"""
    out, i, n = [], 0, len(m)
    while i < n:
        if np.isnan(m[i]):
            i += 1
            continue
        j = i
        while j + 1 < n and not np.isnan(m[j + 1]) and abs(m[j + 1] - np.median(m[i:j + 1])) < tol:
            j += 1
        if (j - i + 1) * fms >= min_ms:
            out.append((i, j, float(np.median(m[i:j + 1]))))
            i = j + 1
        else:
            i += 1
    return out


def measure(path):
    m, fms = f0(path)
    P = plateaus(m, fms)
    R = {k: [] for k in ["trans_ms_step", "trans_ms_leap", "onset_depth", "onset_ms", "onset_scoop_rate",
                         "vib_pp", "vib_rate", "vib_has", "flat_sd", "overshoot", "release_fall"]}
    for k, (a, b, h) in enumerate(P):
        prev = P[k - 1] if k else None
        gap_nan = prev is not None and np.isnan(m[prev[1] + 1:a]).any()
        # 移り: 前の台の終わりから今の台の始まりまで（声が続いている時だけ）
        if prev and not gap_nan and a - prev[1] < 40:
            iv = h - prev[2]
            if abs(iv) >= 0.7:
                R["trans_ms_leap" if abs(iv) >= 2.5 else "trans_ms_step"].append((a - prev[1]) * fms)
                seg = m[a:min(b + 1, a + int(80 / fms))]
                R["overshoot"].append(np.sign(iv) * (np.nanmax(seg * np.sign(iv)) * np.sign(iv) - h))
        # 句頭（前が無声）: 声の出だしから台までの深さと時間
        if k == 0 or gap_nan or a - (prev[1] if prev else 0) >= 40:
            s = a
            while s > 0 and not np.isnan(m[s - 1]) and a - s < 40:
                s -= 1
            head = m[s:a]
            d = float(np.nanmin(head) - h) if len(head) else 0.0
            R["onset_depth"].append(min(d, 0))
            R["onset_ms"].append((a - s) * fms)
            R["onset_scoop_rate"].append(float(d < -0.3))
            # 句末: 台の後で声が切れるまで下がるか
        if k + 1 >= len(P) or np.isnan(m[b + 1:P[k + 1][0]]).any():
            e = b
            while e + 1 < len(m) and not np.isnan(m[e + 1]) and e - b < 40:
                e += 1
            if e > b + 2:
                R["release_fall"].append(float(np.nanmin(m[b:e + 1]) - h))
        x = m[a:b + 1]
        dur = len(x) * fms
        if dur >= 400:
            w = max(3, int(170 / fms))
            xt = x - np.convolve(x, np.ones(w) / w, "same")
            xt = xt[w:-w]
            if len(xt) > 10:
                pp = np.ptp(xt) * 100
                R["vib_has"].append(float(pp > 40))
                R["flat_sd"].append(np.std(xt) * 100)
                if pp > 40:
                    R["vib_pp"].append(pp)
                    R["vib_rate"].append(np.sum(np.diff(np.sign(xt)) != 0) / 2 / (len(xt) * fms / 1000))
    R["notes_per_s"] = [len(P) / (np.sum(~np.isnan(m)) * fms / 1000)]
    return {k: (float(np.median(v)) if v else float("nan"), len(v)) for k, v in R.items()}


if __name__ == "__main__":
    res = {p: measure(p) for p in sys.argv[1:]}
    names = list(res)
    print("".ljust(18) + "".join(n.replace("\\", "/").split("/")[-1][-14:].rjust(15) for n in names))
    for k in res[names[0]]:
        print(k.ljust(18) + "".join("%9.2f(%4d)" % res[n][k] for n in names))
