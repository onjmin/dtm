# Scripts Directory

回帰テスト・曲の書き出しと棚・公開物のビルド補助だけを置く。一時的な測定は git 管理外の `scratch/` に使い捨てで書く。
代理指標でコーパスへ寄せる測定・点検の道具は削除した（git 履歴にある。理由は [docs/design/handover-compose.md](../docs/design/handover-compose.md) §2）。

耳コピ由来のデータ（`src/compose/compose-phrases.ts`・`compose-section-bank.ts`・`compose-skeletons.ts`）は git にもバンドルにも入れない。
`scripts/corpus/skeleton-data.ts` が手元にあれば読み、無ければ該当の検査は skip する。

## test/ — 回帰テスト

`pnpm test` が `package.json` に並べた `check-*.ts` を順に回す（最後に「全テスト成功！」）。黄金値・対照は `test/fixtures/`。
黄金値は意図しない変化の検出だけに使う。出力を意図して変えたときは取り直す。

| コマンド | 用途 |
| :--- | :--- |
| `npx tsx scripts/test/check-compose.ts --bless` | 自動作曲の黄金値の取り直し |
| `pnpm accomp:bless` | 伴奏主体モードの黄金値の取り直し |

## compose/ — 曲の書き出し

| ファイル名 | 役割 | コマンド例 |
| :--- | :--- | :--- |
| `export-samples.ts` | 生成曲を .mid（伴奏主体モードは .mml）で書き出す。`--app-seed` と `--compose` でアプリの曲を再現 | `npx tsx scripts/compose/export-samples.ts --app-seed 3842857959 --compose style:fb.v1:any:0` |
| `strata-compose.ts` | Strata（ローカル LLM）に界隈曲を作らせて棚へ置く。手順は [docs/guide/strata-compose.md](../docs/guide/strata-compose.md) | `npx tsx scripts/compose/strata-compose.ts new` |
| `ore-names.ts` | インスト曲の名前（岩石・鉱石の英名）。`song-shelf.ts`・`strata-compose.ts` が使う | — |

## misc/ — 棚・共有 URL・リリース補助

| ファイル名 | 役割 | コマンド例 |
| :--- | :--- | :--- |
| `song-shelf.ts` | 作った曲の棚（`tmp/songs/`）。一覧 `tmp/songs/index.html`（ひな形 `song-shelf.html`）。下の手順 | `npx tsx scripts/misc/song-shelf.ts new --title 終末カタストロフ` |
| `shelf_links.py` | 4つの棚（曲・台詞作曲・台詞作曲の試作・BB劇場・音MADの動画）の左上に入れる、互いへのリンクの帯。Python の棚の build が読む（`song-shelf.ts` は同じものを TS で持つ）。リンクは相対パスで、file:// で開いたときに通る。まだ書き出されていない棚は灰色の文字 | — |
| `mml-embed-url.ts` | .mml を公開デモの埋め込み URL と編集画面の URL にする（組み立ては `embed-url.ts`） | `npx tsx scripts/misc/mml-embed-url.ts tmp/a.mml --json tmp/urls.json` |
| `voicevox-sing.ts` | 歌詞付き MML の1トラックを VOICEVOX の歌唱 API で歌わせ、歌声だけを WAV に書き出す（試作。伴奏は入らない）。VOICEVOX エンジンを先に起動しておく | `npx tsx scripts/misc/voicevox-sing.ts tmp/a.mml --track 0 --singer ずんだもん --out scratch/voicevox/sing.wav` |
| `neutrino-server.ts` | 手元の NEUTRINO を dtm から呼ぶ中継サーバー（試作）。`nt_` の声で歌わせるときに起動しておく。[docs/guide/neutrino-sing.md](../docs/guide/neutrino-sing.md) | `npx tsx scripts/misc/neutrino-server.ts --neutrino C:/NEUTRINO` |
| `openutau-server.ts` | 手元の OpenUtau（CLI つき）を dtm から呼ぶ中継サーバー（試作）。`ou_` の声（DiffSinger など）で歌わせるときに起動しておく。[docs/guide/openutau-sing.md](../docs/guide/openutau-sing.md) | `npx tsx scripts/misc/openutau-server.ts --openutau C:/OpenUtau` |
| `sinsy-server.ts` / `sinsy_synth.py` | 手元の Sinsy（pysinsy。WSL 可）を dtm から呼ぶ中継サーバー（試作）。`ss_` の声で歌わせるときに起動しておく。[docs/guide/sinsy-sing.md](../docs/guide/sinsy-sing.md) | `npx tsx scripts/misc/sinsy-server.ts --wsl --python /home/me/dtm-sinsy/bin/python` |
| `hum2midi-server.ts` / `hum2midi_worker.py` / `hum2midi_rosvot.py` / `hum2midi_safe_run.py` | hum2midi（鼻歌を MML / MIDI に）の中継サーバー。手元の GPU で FCPE・CREPE の音高や、GAME・ROSVOT・Basic Pitch・SOME など音符を出すモデルの結果（MIDI・GAME の csv）を出す。`hum2midi_rosvot.py` は ROSVOT を（GPU が無ければ CPU で）呼ぶ入口、`hum2midi_safe_run.py` は GAME・SOME の推論を重みを安全に読む設定（`weights_only=True`）で動かす入口。[docs/guide/hum2midi.md](../docs/guide/hum2midi.md) | `npx tsx scripts/misc/hum2midi-server.ts --python tmp/hum2midi/.venv/Scripts/python.exe --device cuda` |
| `piapro/render.py` | 音符 JSON（480 tick/四分音符・4/4）を手元のピアプロスタジオ（初音ミク V4X Solid）で歌わせ WAV にする。REAPER を Lua 付きで起動して無人で書き出す（約15秒画面が出る）。`ph` を省くと `kana_ph.py` が仮名から発音記号を付ける。状態の形式は `ppsf_read.py`／`ppsf_build.py`、`template.ppsf` は音符を抜いた空の状態。`--tune` で `tune.py` の調声（句頭のしゃくり・上行は遅れて着き下行は先に動く移り・PIT で描くビブラート・拍で起伏する DYN）を付ける。量は手本の調声済み VSQX（ミク V4X の日本語曲の調声版と調声なし版の組み）を `measure.py` で測り、同じ曲に付けた結果を手本の値に揃えた（ビブラート幅 34／手本 38 セント、跳躍の頭 −1.77／−1.75 半音など）。`--style deco` は DECO*27「ゴーストルール」のサビを採譜し、同じ譜面を歌わせて本人の音高に重ねて合わせた型: ビブラート・句頭のしゃくり・句末の下げなし。移りは次の音の頭より前（子音の間）に済ませ、3度以上の句の継ぎ目は 200ms かけて移り、短い同音の連続は前の音の終わりで 1.3 半音しゃくり上げる。エンジンは子音の分だけ早く次の高さへ切り替えるので、PIT の基準も 30ms 早める。音ごとの音高のずれの中央値は 10 セント（調声なしは 20）。`f0measure.py` は譜面なしで音高の動きを測る。書き出しは素の声なので、`vchain.py` で手本の歌声 stem の帯域に FIR で寄せ、圧縮・左右の重ね・薄い残響を足して仕上げる。DECO*27 の stem は句の切れ目で音が落ち切る（残響は薄い）ので、広がりは残響でなく左右の重ねで出し、付点ディレイは使わない。採点モデル（audiobox）は手本の調声版を調声なしより低く付けたので、調声の判定には使わない。母音消し・語尾の息（講座の技法、手本には無い）は `amt` の `devoice`・`tail` で入る。JSON に `params`（PIT・PBS・DYN・BRE・BRI など）と音符ごとの `vel`・`bend_dep`・`decay`・`accent`・`opening` を書けば手で調声もできる。実測: PIT は絶対 tick で次の点まで値を保つ、DYN 64→80 で +3.6 dB・→48 で −3.6 dB、エンジンのビブラートは深さの曲線が効かない、ブレスの音素 br1〜5 は無音 | `python scripts/misc/piapro/render.py --tune --style deco scripts/misc/piapro/example.json scratch/pps/example.wav` |
| `piapro/acappella.py` | ミク V4X の 5 声アカペラの合いの手を、語と高さ（または音符）から作って重ねる。声部は主・長音階で 3 度上・5 度上・3 度下・オクターブ下で、声部ごとに頭を ±8〜18 ms ずらし左右に振る。`template: "nasal"`（オ・オー型）は頭の字のあと「ん」を高い 3 音と低い 1 音に割り、拗音で締める形。D5 以上で 5 声に重ねると高い「ん」が「お」、低い「ん」が「う」、「きゅ」が「じゅ」寄りに聞こえる（字で「お」と書いても出ない）。`--hear` でひらがな音声認識の聞こえを出す | `python -I scripts/misc/piapro/acappella.py spec.json tmp/acappella/out --hear` |
| `piapro/worldfix.py` | ピアプロの書き出しの後で音高だけ描き直す（Melodyne の手直しの代わり）。WORLD で F0 だけ替えて合成し直し、音の境目の前後を速い S 字＋小さな行き過ぎに置き換える。子音で声が切れている所・測った高さが譜面と食い違う所は触らない。`--null` は F0 を替えずに通すだけの対照。仕上げの手順は [docs/guide/piapro-song-production.md](../docs/guide/piapro-song-production.md) | `python -I scripts/misc/piapro/worldfix.py in.wav song.json out.wav` |
| `reaper_vsti_render.py` | 音符 JSON（`tick`・`dur`・`midi`・`vel`、480 tick/四分音符・4/4）を REAPER に登録済みの VST 音源で鳴らし WAV にする。REAPER を Lua 付きで起動し、音源を名前で載せ MIDI アイテムを作って無人で書き出す。`params` で音源のつまみ（正規化値）、`--dump-params` で一覧、`--lock` でピアプロの書き出しと順番待ち。Ample Bass P Lite は MIDI 40 で開放 E（41.2Hz）が鳴り（譜面の高さは +12 で渡す）、39 以下は鳴らない。音の頭は標本ごとに 17〜35ms 遅れる | `python scripts/misc/reaper_vsti_render.py song.json out.wav --fx "Ample Bass P Lite (Ample Sound)"` |
| `local-engine-server.ts` | NEUTRINO・OpenUtau の中継サーバーの共通部品（口と、Host・Origin の確認など安全のための決まり） | — |
| `inject-csp.ts` | 公開デモの HTML へ CSP の `<meta>` を差し込む。gh-pages.yml が呼ぶ | `pnpm exec tsx scripts/misc/inject-csp.ts docs/demo/*.html` |
| `sync-version.ts` | `package.json` の版を `src/version.ts` 等へ写す（`pnpm version` が呼ぶ） | `pnpm patch` |
| `downscale-assets.py` | アセット画像を縮小する | `python scripts/misc/downscale-assets.py` |

## speech-melody/ — 台詞イントネーション作曲

音MAD素材の台詞を16分格子へ伸縮・ピッチ補正し、手書きの伴奏に載せる（Python＋DAW での録音）。素材は `SPEECH_MATERIAL_DIR` で外から渡す。手順は [speech-melody/README.md](speech-melody/README.md)、動画まで作る流れと緩急・物語性の決まりは同 §8、既存曲のカバーは同 §9。

## otomad/ — 音MAD制作（曲と動画）

台詞イントネーション作曲の作品の build・動画・測定・メモ。曲ごとの build が他の曲の build を部品として読む作業場。場所は `lib/paths.py`（`.env` の `SPEECH_MATERIAL_DIR`・`OTOMAD_WORK`）で決まる。別PCでの再開手順は [otomad/README.md](otomad/README.md)。

---

## 曲を作って残す手順

先に [docs/design/handover-compose.md](../docs/design/handover-compose.md) の §0・§2 と流派の実測 [docs/research/kaiwai-lineages.md](../docs/research/kaiwai-lineages.md)（ゲームBGMは [docs/research/game-bgm-toby-fox.md](../docs/research/game-bgm-toby-fox.md)）を読む。
フォルダは `tmp/songs/<日本時間> - <モデル名> - <タイトル>/`。手順は1段ずつ書きためる。

1. `song-shelf.ts new [--title <タイトル>] [--model <モデル名>]` — フォルダと `meta.json`・`steps.md`・`notes.md` のひな形を作る。
   インストは `--title` を省くと未使用の鉱石名が付く。歌ものは鉱石名を使わない。界隈曲だけは海の生物に関係する語を含む名前を自分で付ける（ボカロ調など界隈曲でない歌ものには当てない）。
2. 段ごとに `song-shelf.ts step <曲> --did <やったこと> --saw <見たもの> --why <判断と理由> --ref <参考資料との照合>`。
3. 概要は `notes.md`（設計／確かめたこと／確かめていないこと／所有者に訊くこと）。作業用スクリプトは `scratch/`。
4. `song-shelf.ts publish <曲> song.mml --origin "4,5,7=auto;0=hand;8=derived" --key Gm --summary <一言> --with build.ts`
5. 所有者の評価を受けたら `song-shelf.ts verdict <曲> --verdict 使う --note <理由>`。

- **エージェントは一覧や公開デモのプレイヤーで再生ボタンを押さない**（スピーカーから鳴る）。
- **チャットへ MML 埋め込みの長い URL を貼らない**。`tmp/songs/index.html` や `notes.md` へのリンクで案内する。
- 公開版に無い機能を使う MML は、試聴の前にデプロイする。`#ver=` は今の版（`src/version.ts`）にする。
- 自動作曲の曲から小節を借りるときは、借りる小節の和音名と設計表の和音名を照合する。
- 手で組んだ MML はおまかせマスタリングの役割推定に掛かるので、`#t<n>inst=`・音量・`#t<n>comp=` を自分で書く（`src/ui/daw.ts` の `AUTO_ROLE_MIX`）。
- アプリの曲を seed から書き出すときは `export-samples.ts --app-seed`。
