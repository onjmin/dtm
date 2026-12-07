# hum2midi（鼻歌を MML / MIDI に）

メトロノームに合わせて鼻歌を歌うと、拍に揃った dtm 形式の MML と MIDI にするページ。
ページは [demo/hum2midi.html](../../demo/hum2midi.html)（公開版は `https://onjmin.github.io/dtm/demo/hum2midi.html`、手元は `pnpm dev` の後 `http://localhost:40298/hum2midi.html`）。
採譜の本体は [src/io/hum-transcribe.ts](../../src/io/hum-transcribe.ts) で、ライブラリからも使える。処理はブラウザの中だけで、録音はどこにも送らない。

## 使い方

1. テンポ・拍子・カウントイン・録音する小節数・格子（8分・3連8分・16分・3連16分）を決める。
2. 「録音」を押し、カウントの後の1小節目から歌う。イヤホン推奨（スピーカーだとクリックを拾う）。
3. 結果の図（点＝声の高さ、帯＝音符）を見て、格子・声の高さ・移調・遅れの補正を変えると録り直さずに解析し直す。
4. 下の dtm の DAW で直し、MML をコピー／保存、MIDI を保存する（DAW で直した内容が反映される）。

録音済みの音声ファイルからも作れる（「録音済みのファイルから作る」で、1小節目の頭の秒を指定）。

## ライブラリとして

```ts
import { detectPitch, segmentHum, estimateLatency, humToMML, humToMidi } from "@onjmin/dtm";

const frames = detectPitch(samples, sampleRate);              // 10ms ごとの音高（YIN）
const lat = estimateLatency(frames, bpm, startTime);           // 録音の遅れ（秒）の見積もり
const notes = segmentHum(frames, { bpm, startTime: startTime + lat, grid: 16 });
const mml = humToMML(notes, { bpm });                          // "@0 t100 v100 o4c8 d8 …;\n#end;"
const mid = humToMidi(notes, { bpm });                         // Blob（.mid）
```

MML の音価の綴りは `MMLCore.getMMLFromNotes` に任せているので、DAW の書き出しと同じ書式になる
（タイが無いので1音は最長1小節で切る）。

## 仕組みと限界

- 音高は YIN（16 kHz に間引き、10ms ごと）。前後と 9 半音以上離れた単発のフレームはオクターブ誤りとして直す。
- 格子の1マスごとに「声があるか（マスの半分以上）」「高さ（マスの後ろ寄り＝しゃくりの後の中央値）」を決め、
  同じ高さが続くマスを1音にする。格子点のまわりで音量が谷から 1.8 倍以上に立ち上がったら、同じ高さでも言い直しとして切る。
- ビブラートはマスの中央値で消える。しゃくりが次のマスまではみ出した1マスの音は、マスが 100ms 未満か、
  200ms 未満で中の高さが滑っているときだけ次の音へまとめる（E→F→E のような本物の1マスの音は残す）。
- 遅れは「録音の立ち上がりが8分の格子に一番よく乗るずれ」を ±250ms で探す。ブラウザの出力遅延（`outputLatency`）は先に足してある。
- 合成の鼻歌（ビブラート・しゃくり・雑音・±20ms の揺れ・遅れ）では BPM 70〜150 で全音一致（`scripts/test/check-hum-transcribe.ts`）。
  **実際の声での精度は測っていない。** 信号処理だけなので、息の多い声・子音・大きな雑音には弱い。
