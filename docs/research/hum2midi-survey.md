# 鼻歌の MIDI 化の調べ物（hum2midi）

2026-12-07。hum2midi を作る前の2つのセッションで分かったことの記録。どちらのセッションも作業場所（コンテナ）が消えたので、ここに写す。

## 既存のもの

- **prosalmontech/hanauta-melody**（Hugging Face Space）: メトロノーム・クオンタイズ・MIDI と楽譜の書き出しと、構想がほぼ同じ。
  ソースを読んだ結果、**純粋な信号処理**（ニューラルモデル不使用）。`app.py` の流れは
  `librosa.pyin`（声域で C2〜C7／F3〜C6／C2〜G4 を切り替え）→ `librosa.onset.onset_detect` で区切る →
  区間内で確信度 0.8 超のフレームの平均を半音へ丸める（0.1 秒以下は捨てる）→ BPM で開始と長さを丸めるだけ。
  カウントインや録音遅延の補正は無い。`hanauta-melody.py` に CREPE 版が残るが公開アプリは使っていない（CREPE から pYIN へ切り替えた跡）。
  区切りが音量の立ち上がりだけなので、レガートで高さだけ変わる所は1音にまとまり、息の揺れで余計な音が出やすい。
- wanderwildwood/hanauta（GitHub、携帯電話向け）: チューナーのコード流用の信号処理。別物。
- 同名で紛らわしいもの: Hum2MIDI（iPad アプリ）、Humming Note、HumTrack、Hum On!。

## 精度比較の下ごしらえ（hum2midi-bench、未公開・消失）

前のセッションで比較用の道具（pYIN・Basic Pitch・SOME・GAME・ROSVOT・VocalParse をモデルごとの Python 環境で動かし、
HumTrans 公式指標・mir_eval・メロディだけの指標で採点）を作ったが、GitHub に上げる前にコンテナごと消えた。分かったこと:

1. **HumTrans の正解 MIDI は楽譜の時間軸で、録音と時刻が揃っていない。** 公式指標で VOCANO 1.8% でもメロディは 77% 合っていた。
   正解の時間軸を推定に合わせてから採点すると 0.71。論文の低い数値は時刻ずれの影響が大きいとみられる。
2. **Basic Pitch は1音を細切れにする**（合成データで出力音数が正解の 2.7 倍。ビブラートで鳴り直す）。
3. **GAME**（SOME の後継、2026 年公開、MIT）は雑音に強く ONNX へ書き出せるので、ブラウザで動かす候補。

SOME・GAME・ROSVOT・VocalParse は GPU と重みが無く、実際の変換は未確認。

## 採った案

メトロノームに合わせて歌ってもらう設計にすると、テンポ推定・小節の頭・リズムの崩れ・細切れの多くが要らなくなる
（BPM はユーザーが決め、拍の格子に吸着させ、格子より短い揺れは1音にまとめる）。

最初の版からフル構成にする（2026-12-08 に方針変更）: ブラウザ内の YIN に加え、NEUTRINO と同じく手元の中継サーバーから GPU のモデルを呼ぶ
（[guide/hum2midi.md](../guide/hum2midi.md)）。

- 音高のモデルは **FCPE（torchfcpe）と CREPE（torchcrepe）**。どちらも PyPI にあり重みが同梱なので、入れるだけで動く。
  メトロノーム前提だと区切りは格子が決めるので、要るのは「正確な音高と声の有無」で、音高のモデルが一番効く。
- 音符を出すモデル（Basic Pitch・SOME・GAME・ROSVOT）は「MIDI を書き出すコマンド」として設定で足す形にした。
  SOME・GAME・ROSVOT は GitHub にしか無く、このクラウド環境からは取れなかった（github.com は onjmin/dtm 以外が 403）ので、専用の口は作らず未確認の例だけ置く。
- Basic Pitch は TensorFlow と NumPy 1 を引き込み、torch の環境と同居できない。`resampy` が `pkg_resources` を読むので `setuptools<81` も要る。
- 採らなかった案: RMVPE（重みは HF にあるがモデルの定義が RVC の中にしか無い）、ブラウザで ONNX を動かす（GPU の PC があるなら中継サーバーの方が単純）。

## 次にやること（未着手）

- 実際の声の録音（正解付き）を集めて、YIN・FCPE・CREPE・Basic Pitch を測る。HumTrans を使うなら上の時刻ずれを先に解く。
- 手元の PC（RTX 5060 Ti）で CUDA と Windows・WSL の起動を確かめる。
- SOME・GAME・ROSVOT の推論スクリプトの引数を確かめて、設定の例を確かなものにする。
