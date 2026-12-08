# hum2midi（鼻歌を MML / MIDI に）

メトロノームに合わせて鼻歌を歌うと、拍に揃った dtm 形式の MML と MIDI にするページ。
ページは [demo/hum2midi.html](../../demo/hum2midi.html)（公開版は `https://onjmin.github.io/dtm/demo/hum2midi.html`、手元は `pnpm dev` の後 `http://localhost:40298/hum2midi.html`）。

解析は2通り。

| どこで | エンジン | 使えるとき |
| :--- | :--- | :--- |
| ブラウザの中 | YIN（信号処理） | いつでも（公開版も） |
| 同じ PC の中継サーバー（GPU） | FCPE・CREPE（音高）、Basic Pitch・SOME など MIDI を書き出すもの（音符） | ページを手元（localhost）で開き、`hum2midi-server` を動かしているとき |

形は NEUTRINO と同じ（[neutrino-sing.md](neutrino-sing.md)）: ブラウザで開いた手元の dtm のページが、`127.0.0.1` の中継サーバーを呼び、
中継サーバーが手元の Python（GPU）を動かす。録音はその PC の外へ出ない。

## 使い方

1. 設定: テンポ・拍子・カウントイン・録音する小節数・格子（8分・3連8分・16分・3連16分）。
2. 解析エンジン: 手元のサーバーが動いていれば自動で見つけて選ぶ（音高のエンジンを優先）。無ければブラウザ。
3. 初回だけ「遅れを測る」: クリックが8回鳴るので、5〜8回目に合わせて「タッ」と声を出すか手を叩く。中央値を「遅れの補正」に入れ、ブラウザに覚える。
   Bluetooth のイヤホンのように遅れが大きいときは必ず測る（自動の見積もりは 8分音符の半分弱までしか探さない）。
4. 「録音」を押し、カウントの後の1小節目から歌う。イヤホン推奨（スピーカーだとクリックを拾う）。
5. 結果の図（点＝声の高さ、細い枠＝モデルの音符、帯＝採譜した音符）を見て、エンジン・格子・声の高さ・移調・遅れを変えると録り直さずに解析し直す。
6. 下の dtm の DAW で直し、MML をコピー／保存、MIDI を保存する（DAW で直した内容が反映される）。

### 微分音

設定の「音律」で 12平均律のほかに 16・17・19・22・24（四分音）・31平均律とボーレン＝ピアースを選べる（DAW の音律と同じ選択肢）。

- 声の高さをその音律の一番近い段へ丸め、MML の頭に `#edo=31;` のように宣言を書く（音名の綴りは dtm の書き出しと同じ。31平均律なら `c#` は2段上）。
  DAW へもその音律のまま読み込まれる。MIDI は dtm の書き出しどおり、ずれの量ごとにチャンネルを分けたピッチベンドで書く。
- 「基準のずれ（セント）」: 全体に高め（＋）・低め（−）に歌ったときに、その分を引いてから丸める。「自動で見積もる」は声の高さが段からどちらへずれているかの平均で、
  12平均律向け（微分音を狙った音と、全体のずれの区別がつかないため。段の半分を超えるずれは分からない）。
- 段が細かいほど許される外れが小さい（31平均律は ±19 セント）。ビブラートは控えめに、音の頭をはっきり歌うと正確になる。
  息継ぎ・言い直しの無いまま1段（0.4 半音未満）だけ動く音は、ビブラートと区別できないので1音につながる。
- 音符を出すモデルは、GAME の csv の小数の高さ・MIDI のピッチベンドをそのまま使う。整数しか出さないモデル（ROSVOT・SOME）も「声の高さで音符を整える」（既定オン）で声から測り直すので微分音になる。

録音済みの音声ファイルからも作れる（「録音済みのファイルから作る」で、1小節目の頭の秒を指定）。

## 手元の GPU を使う（中継サーバー）

### 1. Python の環境を作る（Windows、RTX 50 系の例）

```bash
uv venv tmp/hum2midi/.venv --python 3.11
uv pip install --python tmp/hum2midi/.venv torch torchaudio --index-url https://download.pytorch.org/whl/cu128
uv pip install --python tmp/hum2midi/.venv torchfcpe torchcrepe soundfile numpy
```

- torch と torchaudio は**同じ配布元から一緒に**入れる（別々だと torchaudio が CUDA の版違いで読めない）。RTX 50 系（sm_120）に CUDA 12.8 版（`cu128`、torch 2.7 以降）を選ぶのは、PyTorch の開発者のフォーラムでの回答
  （「CUDA 12.8 版のバイナリはすべて Blackwell に対応、12.6 以前は sm_120 非対応の警告が出る」）に拠る。リリースノートでも実機でも確かめていない。
  入れた後に `python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_arch_list())"` で `sm_120` が並ぶかを見る。
- FCPE と CREPE の重みはパッケージに入っているので、別に落とすものは無い。
- WSL の Python を使うときは、WSL の中で同じように入れて `--wsl` を付ける（Sinsy と同じ）。

### 2. 起動する

```bash
npx tsx scripts/misc/hum2midi-server.ts --python tmp/hum2midi/.venv/Scripts/python.exe --device cuda
```

既定は `http://127.0.0.1:50025`。`--port` で変える。`--device auto` なら GPU があれば使う。`--engines fcpe` で読むモデルを絞れる。
`pnpm engines` でまとめて起動するときは `engines.local.json` に書く（[engines.example.json](../../scripts/misc/engines.example.json) の `hum2midi`）。

### 3. 音符を出すモデルを足す（任意）

結果を `.mid`・`.csv`・`.txt` に書き出すコマンドなら何でも足せる。リポジトリ直下に `hum2midi.local.json`（git 管理外）を作り、`--config hum2midi.local.json` で渡す。
GAME・ROSVOT・Basic Pitch・SOME の例は [hum2midi.example.json](../../scripts/misc/hum2midi.example.json)（使わないものは消す）。

```json
{ "engines": [
  { "id": "basic_pitch", "name": "Basic Pitch", "cmd": ["tmp/hum2midi/bp-venv/Scripts/basic-pitch.exe", "{outdir}", "{input}"] }
] }
```

- `{input}` は送られた WAV（16 kHz・モノラル）、`{output}` は書き出してほしい MIDI のパス、`{outdir}` は作業フォルダ。
  `{output}` に書かないツールは、作業フォルダの下（サブフォルダも）の `.csv`・`.txt`・`.mid` の順で最初に見つかったものを読む。`"result": "midi/output.mid"` で決め打ちもできる。
- `.csv`・`.txt` は「頭・終わり（秒）・高さ」の表（GAME の書式。高さは数でも `C4+10` のような音名でもよい）。MIDI と違って小数の高さが残る。MIDI はピッチベンドも高さに入れる。
- 相対パスは設定ファイルの場所（`cwd` があればそこ）から読む。`"wsl": true` で WSL の中で動かす。

| モデル | 入れ方（例の置き場所） | 結果 | 確かめたこと（2026-12-08、クラウドの CPU） |
|---|---|---|---|
| **GAME**（openvpi、MIT。SOME の後継） | `tmp/hum2midi/GAME` に clone、その中の `.venv` に torch と `requirements.txt`、Releases の重み（`model.pt`・`config.yaml`・`lang_map.json`）を `ckpt/` へ | csv（小数の高さ） | 重みは GitHub の Releases にしか無く取れなかった。同じ構成の**乱数の重み**で `infer.py extract … --output-formats csv --pitch-format number` → 中継サーバー → ページまで通ることを確認（精度は未確認） |
| **ROSVOT**（ACL 2024、MIT） | `tmp/hum2midi/ROSVOT` に clone、README の Google Drive の `checkpoints.zip` を直下に展開、`tmp/hum2midi/rosvot-venv` に torch と `librosa tqdm matplotlib pyyaml pretty_midi pyworld` | MIDI（整数の高さ） | 本物の重みで動作。本家は GPU 決め打ちなので dtm の [`hum2midi_rosvot.py`](../../scripts/misc/hum2midi_rosvot.py) から呼ぶ（GPU が無ければ CPU、1 本 7 秒ほど）。本家の試験環境は torch 2.1・CUDA 11.8。こちらでは CPU 版の torch 2.15 で動いた（GPU では未確認。RTX 50 系では上と同じ理由で torch 2.1 の CUDA 11.8 版は使えないとみられるので、新しい `cu128` の torch で動くかを手元で確かめる） |
| **Basic Pitch**（Spotify） | 別環境に `pip install basic-pitch "setuptools<81" "numpy<2"`（TensorFlow 2.14 は NumPy 2 で読めない。torch の環境と分ける） | MIDI（ピッチベンド付き） | 動作 |
| **SOME**（openvpi、GAME の前身） | `tmp/hum2midi/SOME` に clone、Releases の重み（v0.0.1 の `0918_…_fixmel.zip`）を `ckpt/model.ckpt` と `config.yaml` へ。`requirements.txt` の fairseq・gradio は推論に要らないので除き、`"librosa<0.10" "numpy<1.24"` で入れる | MIDI（整数の高さ） | 引数は `infer.py` のソースで確認。クラウドでは重みが取れず未実行、手元の Windows で動作（下の「確かめたこと」） |

**声の高さで音符を整える**（ページの設定、既定オン）: 音符を出すモデルの結果を、ブラウザで測った声の高さ（YIN）で直してから格子に乗せる。

- 頭: ±80ms 以内に声の立ち上がりがあればそこへ（ROSVOT は音符を隙間なく並べ、息継ぎを次の音の頭に含めるので、そのままだと頭が早く出て遅れの見積もりと格子がずれる）。
- 終わり: 声が止まった所で切る（最後の音の余韻まで音符にするモデルがある）。
- 高さ: 音律が 12平均律以外のときだけ、声の高さで測り直す（ROSVOT・SOME は整数の高さしか出さないので、そのままでは微分音にならない）。モデルの高さから 0.75 半音より離れたら声の取り違えとみてモデルの方を使う。
- 「同じ高さの切れ目をつなぐ」（Basic Pitch の細切れ対策）は、声の立ち上がりがある所（言い直し）ではつながない。

合成の鼻歌（BPM 70〜150・遅れ 0／60ms の 20 本、12平均律と 31平均律）で、完全一致の本数と、合った音の数（全 230 音）:

| | そのまま | 声で整える |
|---|---|---|
| ROSVOT | 1/20 本・180 音 | 16/20 本・223 音（残りは速い 16分の言い直しを ROSVOT 自身が出していない） |
| Basic Pitch（つなぐ） | 0/20 本・95 音 | 3/20 本・193 音 |
| （参考）ブラウザの YIN | 12平均律・31平均律とも全一致（「微分音」の節） | |

### 中継サーバーの口と安全のための決まり

```
GET  /version                                → {"engine":"hum2midi","device":"cuda","engines":[{"id","name","kind":"frames|notes"}]}
POST /transcribe?engine=<id>[&fmin=&fmax=]   本文 WAV（64MB まで）
     → 音高: {"kind":"frames","hop":0.01,"frames":[[秒, MIDI|null, RMS], ...]}
     → 音符: {"kind":"notes","notes":[[頭秒, 終わり秒, MIDI], ...]}
```

- NEUTRINO などと同じ共通部品（`scripts/misc/local-engine-server.ts` の `startLoopbackServer`）: 127.0.0.1 でだけ待ち受け、
  Host が手元のこのポートでない呼び出し（DNS リバインディング）と、手元以外の Origin（`Origin: null` は `--allow-file-origin` のときだけ）を断る。
- ブラウザから渡せるのはエンジンの id（一覧と完全一致）・音域の数字・WAV だけ。外部コマンドは設定ファイルの配列をシェルを通さずに動かす。解析は1件ずつ。
- 作業フォルダは呼び出しごとに乱数の名前で作る（`mkdtemp`、自分だけが読み書きできる）。決まった名前だと、共有の `/tmp`（Linux・WSL）で他の利用者が先に置いたフォルダや symlink に書かされる。
- 同時に受け付けるのは 4 件まで（WAV を 64MB まで抱えるので）。それを超えると 429。
- **外から取った重みは `torch.load(…, weights_only=True)` で読む**: GAME・SOME は [`hum2midi_safe_run.py`](../../scripts/misc/hum2midi_safe_run.py) 経由、ROSVOT は `hum2midi_rosvot.py` の中で固定する。
  `weights_only=False` の `torch.load` は重みのファイルの pickle を実行するので、細工した重みで任意のコードが動く。torch 2.6 から既定は `True` だが、
  ROSVOT の本家の試験環境の torch 2.1 では `False`、環境変数 `TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD` でも `False` になる。
  2026-12-08 に、`os.system` を仕込んだ重みを作り、直接読むとコードが動き、この入口経由では `UnpicklingError` で止まることを ROSVOT と GAME で確かめた（本物の重みはどちらもこのまま読める）。
- 守れないもの（使う人が信頼して入れるもの）: 外部コマンドの設定ファイル（書いたコマンドがそのまま動く）と、clone したモデルのコード。`weights_only` が守るのは重みのファイルだけ。
- 手元の Origin（`localhost`・`127.0.0.1` のどのポートでも）を通すのは NEUTRINO などと同じ決まり。同じ PC の別のアプリが手元で開いたページからも呼べる。
  失敗したときの応答には外部コマンドのログの末尾（パスを含みうる）が入る。
- 音高のモデルは `scripts/misc/hum2midi_worker.py` を常駐させ、起動時に1回だけ読む（2回目からの解析が速い）。ワーカーが落ちたら次の呼び出しで起動し直す。

## ライブラリとして

```ts
import {
	detectPitch, segmentHum, estimateLatency, estimateTuningOffset, // 音高 → 格子
	quantizeHumNotes, estimateLatencyFromOnsets, midiFileToRawNotes, // 音符 → 格子
	noteTableToRawNotes, refineRawNotes, detectOnsets,            // GAME の表・声で整える
	humToMML, humToMidi,
} from "@onjmin/dtm";

const frames = detectPitch(samples, sampleRate);             // 10ms ごとの音高（YIN）
const lat = estimateLatency(frames, bpm, startTime);          // 録音の遅れ（秒）の見積もり
const notes = segmentHum(frames, { bpm, startTime: startTime + lat, grid: 16 });
const mml = humToMML(notes, { bpm });                         // "@0 t100 v100 o4c8 d8 …;\n#end;"
const mid = humToMidi(notes, { bpm });                        // Blob（.mid）

// 微分音: 音律と基準のずれ（セント）を渡す。音符は pitchUnits（dtm の高さ）と小数の midi を持つ
const cents = estimateTuningOffset(frames.flatMap((f) => (f.midi === null ? [] : [f.midi]))); // 12平均律向け
const n31 = segmentHum(frames, { bpm, startTime, edo: 31, centsOffset: 0 });
const mml31 = humToMML(n31, { bpm, edo: 31 });                // "#edo=31;\n@0 t100 v100 o4c8 c#8 …;\n#end;"
```

MML の音価の綴りは `MMLCore.getMMLFromNotes` に任せているので、DAW の書き出しと同じ書式になる
（タイが無いので1音は最長1小節で切る）。

## 仕組みと限界

- 音高（YIN・FCPE・CREPE）: 格子の1マスごとに「声があるか（マスの半分以上）」「高さ（マスの後ろ寄り＝しゃくりの後の中央値）」を決め、
  同じ高さが続くマスを1音にする。格子点のまわりで音量が谷から 1.8 倍以上に立ち上がったら、同じ高さでも言い直しとして切る。
  音の高さは、頭のしゃくりの名残り（残りの中央値から 0.25 半音より離れた頭）を落とし、上下 20% を除いた平均（ビブラートの真ん中に寄る）。
  1マスだけ前の音から 0.75 半音未満外れた音は、ビブラートの山・谷として前の音へ戻す（12平均律では元々つながる幅なので効かない）。しゃくりが次のマスまではみ出した1マスの音は、マスが 100ms 未満か、
  200ms 未満で中の高さが滑っているときだけ次の音へまとめる（E→F→E のような本物の1マスの音は残す）。
- 音符（GAME・ROSVOT・Basic Pitch など）: 声の高さで整えてから（上の「声の高さで音符を整える」）、頭は 0.2 マス早めに歌う癖を見込んで、頭と終わりを最寄りの格子点へ丸める。同じマスで始まる音は長い方を残し、次の音の頭で前を切る。
- 遅れ: 較正の値（または出力の遅れ `outputLatency`）を足してから、立ち上がりが8分の格子に一番よく乗るずれを 8分音符の 0.45 倍（最大 250ms）の幅で探す。
- 確かめたこと（2026-12-08、このリポジトリのクラウド環境・CPU）: 合成の鼻歌（ビブラート・しゃくり・雑音・±20ms の揺れ・遅れ）で
  YIN は BPM 70〜150 の各8本（遅れ 0〜100ms・乱数違い）の 40 本すべて全音一致（使い捨ての試験。代表的な場合は `scripts/test/check-hum-transcribe.ts` に入れた）。同じ録音を中継サーバー経由で FCPE・CREPE にかけても全音一致、
  Basic Pitch は同じ高さの言い直し（付点8分＋16分）を隙間なく出すので1音につながった。ページから録音・ファイル・4エンジン・較正を動かしてエラーなし。
  微分音（同じ日）: BPM 70〜150 の各4本で、ビブラート ±20・±35 セントなら 12・24・31平均律とも全音一致（各 36/36）。
  ±50 セントでは 12平均律 34/36（以前の中央値の方式は 28/36）、24平均律 9/36、31平均律 13/36 で、細かい音律では大きなビブラートは見分けられない。
  31平均律の MIDI をピッチベンドごと読み戻して同じ高さ、ページで 31平均律の音声ファイルから `#edo=31` の MML が出て DAW に読み込まれることを確かめた。
  2026-12-08 に Windows・RTX 4060 Ti（torch 2.11 の cu128）で6エンジンとも中継サーバーから動いた（GAME は large）。合成の8音の鼻歌で GAME・ROSVOT・SOME は全音一致、Basic Pitch は倍音の高い音を足す。
  音符を出すモデルは呼ぶたびに重みを読むので1回 15〜40 秒かかる。
  **WSL での起動、実際の声での精度は確かめていない。**
