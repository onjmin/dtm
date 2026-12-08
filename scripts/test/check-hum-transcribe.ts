/**
 * 鼻歌の採譜（hum2midi）のチェック。
 *
 * 正解の分かっている合成の鼻歌（ビブラート・音の出だしのしゃくり・雑音・同じ高さの言い直し・
 * 録音の遅れ）を作り、採譜した音符列が正解と一致するか、出した MML を dtm の parseMML に
 * 通すと同じ音符に戻るかを見る。実際の声での精度はここでは測れない。
 */

import Module from "node:module";
import { midiToUnits, unitsToMidi } from "../../src/audio/tuning";

// `src/mml/mml-parser.ts` は歌詞解析の先で歌唱合成エンジン @onjmin/koe（ブラウザ専用）を読む。
// ノート配置しか触らないので空のスタブへ（check-mml-chord.ts と同じ）。
type Loader = { _load: (request: string, ...rest: unknown[]) => unknown };
const loader = Module as unknown as Loader;
const load = loader._load;
loader._load = (request, ...rest) =>
	request === "@onjmin/koe"
		? { VoiceBank: class {}, Worldline: class {}, leadInFromEntry: () => 0 }
		: load(request, ...rest);

const {
	detectPitch,
	estimateLatency,
	estimateTuningOffset,
	estimateLatencyFromOnsets,
	humToMidi,
	humToMML,
	detectOnsets,
	midiFileToRawNotes,
	noteTableToRawNotes,
	parsePitchText,
	quantizeHumNotes,
	refineRawNotes,
	segmentHum,
	snapHumPitch,
	stepSemitones,
} =
	require("../../src/io/hum-transcribe") as typeof import("../../src/io/hum-transcribe");
const { parseMML } =
	require("../../src/mml/mml-parser") as typeof import("../../src/mml/mml-parser");
type HumNote = import("../../src/io/hum-transcribe").HumNote;

let failed = 0;
const check = (label: string, got: unknown, expect: unknown): void => {
	const a = JSON.stringify(got);
	const b = JSON.stringify(expect);
	const ok = a === b;
	if (!ok) failed++;
	console.log(`  ${ok ? "OK  " : "NG  "}${label}`);
	if (!ok) {
		console.log(`        実際: ${a}`);
		console.log(`        期待: ${b}`);
	}
};

const SR = 44100;
/** 再現できる乱数 */
let seed = 1;
const rand = (): number => {
	seed = (seed * 1103515245 + 12345) & 0x7fffffff;
	return seed / 0x7fffffff;
};

/** 正解（[開始ステップ, 長さステップ, MIDI]）。1拍=48、16分=12 */
type Ref = [number, number, number];

/**
 * 合成の鼻歌。各音は少し早め／遅めに歌い出し、出だしは下からしゃくり、ビブラート付き。
 * 音の終わりの手前で息継ぎ（無音）を入れる。
 */
const synth = (
	ref: Ref[],
	bpm: number,
	lead: number,
	latency: number,
	noise = 0.01,
): Float32Array => {
	const secPerStep = 60 / bpm / 48;
	const end = ref.reduce((m, [s, d]) => Math.max(m, s + d), 0);
	const total = lead + latency + end * secPerStep + 0.5;
	const out = new Float32Array(Math.ceil(total * SR));
	let phase = 0;
	for (const [s, d, midi] of ref) {
		const jitter = (rand() - 0.5) * 0.04; // ±20ms
		const t0 = lead + latency + s * secPerStep + jitter;
		// 息継ぎで少し手前で切る（50ms か、音の長さの2割の短い方）
		const t1 =
			lead +
			latency +
			(s + d) * secPerStep -
			Math.min(0.05, d * secPerStep * 0.2);
		const i0 = Math.max(0, Math.floor(t0 * SR));
		const i1 = Math.min(out.length, Math.floor(t1 * SR));
		for (let i = i0; i < i1; i++) {
			const t = i / SR - t0;
			// 下から 1.5 半音しゃくる（60ms か、音の長さの3割の短い方）
			const sc = Math.min(0.06, (t1 - t0) * 0.3);
			const scoop = t < sc ? -1.5 * (1 - t / sc) : 0;
			const vib = t > 0.2 ? 0.35 * Math.sin(2 * Math.PI * 5.5 * t) : 0;
			const hz = 440 * 2 ** ((midi + scoop + vib - 69) / 12);
			phase += (2 * Math.PI * hz) / SR;
			const env = Math.min(1, t / 0.02, (t1 - i / SR) / 0.02);
			// 鼻歌らしく倍音を少し
			out[i] =
				0.3 *
				env *
				(Math.sin(phase) +
					0.4 * Math.sin(2 * phase) +
					0.2 * Math.sin(3 * phase));
		}
	}
	for (let i = 0; i < out.length; i++) out[i] += noise * (rand() * 2 - 1);
	return out;
};

const toRef = (notes: HumNote[]): Ref[] =>
	notes.map((n) => [n.startStep, n.durationSteps, n.midi]);

console.log("鼻歌の採譜");

// かえるの歌の頭 + 同じ高さの連打（言い直し） + 8分・16分・付点
const REF: Ref[] = [
	[0, 24, 60], // ド 8分
	[24, 24, 62],
	[48, 24, 64],
	[72, 24, 65],
	[96, 24, 64],
	[120, 24, 62],
	[144, 48, 60], // 4分
	[192, 36, 67], // 付点8分
	[228, 12, 67], // 16分（同じ高さの言い直し）
	[240, 24, 69],
	[264, 24, 67],
	[288, 96, 72], // 2分（高いド）
];

{
	const bpm = 100;
	const lead = 2.4; // カウントイン 1小節（4拍 × 0.6s）
	const audio = synth(REF, bpm, lead, 0);
	const frames = detectPitch(audio, SR);
	const notes = segmentHum(frames, { bpm, startTime: lead, grid: 16 });
	check("BPM100・16分格子で正解どおり", toRef(notes), REF);

	const mml = humToMML(notes, { bpm });
	console.log(`        MML: ${mml.replace(/\n/g, " ")}`);
	check(
		"MML は @0 … と #end; の並び",
		/^@0 t100 v100 .+;\n#end;$/.test(mml),
		true,
	);
	const parsed = parseMML(mml);
	check(
		"MML を parseMML に通すと同じ音符",
		parsed.placements.map((p) => [
			p.startStep,
			p.durationSteps,
			Math.round(unitsToMidi(p.pitchUnits)),
		]),
		REF,
	);
	check("MML の BPM", parsed.bpm, 100);

	const midi = humToMidi(notes, { bpm });
	check("MIDI のヘッダ", midi.size > 30, true);
}

{
	// 録音が 80ms 遅れている。補正なしでも半マス以内なので崩れないが、推定で ~0.08 が出るか
	const bpm = 120;
	const lead = 2.0;
	const audio = synth(REF, bpm, lead, 0.08);
	const frames = detectPitch(audio, SR);
	const lat = estimateLatency(frames, bpm, lead);
	check("遅延の推定（80ms ±25ms）", Math.abs(lat - 0.08) <= 0.025, true);
	const notes = segmentHum(frames, { bpm, startTime: lead + lat, grid: 16 });
	check("遅延補正後に正解どおり", toRef(notes), REF);
}

{
	// 低い声（男声域）・8分格子
	const LOW: Ref[] = REF.filter(([s, d]) => s % 24 === 0 && d % 24 === 0).map(
		([s, d, m]) => [s, d, m - 12],
	);
	const bpm = 90;
	const lead = (60 / bpm) * 4;
	const audio = synth(LOW, bpm, lead, 0, 0.02);
	const notes = segmentHum(detectPitch(audio, SR), {
		bpm,
		startTime: lead,
		grid: 8,
	});
	check("男声域・8分格子", toRef(notes), LOW);
}

{
	// 移調
	const bpm = 120;
	const lead = 2;
	const audio = synth(REF.slice(0, 3), bpm, lead, 0);
	const notes = segmentHum(detectPitch(audio, SR), {
		bpm,
		startTime: lead,
		transpose: -2,
	});
	check(
		"移調 -2",
		notes.map((n) => n.midi),
		[58, 60, 62],
	);
}

{
	// 無音だけなら音符なし
	const notes = segmentHum(detectPitch(new Float32Array(SR * 3), SR), {
		bpm: 120,
		startTime: 1,
	});
	check("無音は音符なし", notes, []);
	check("音符なしの MML", humToMML([], { bpm: 120 }), "@0 t120 v100;\n#end;");
}

{
	// 音符を出すモデルの結果を格子へ（BPM120・16分 = 0.125s、1小節目の頭 = 2.0s）
	const at = (cell: number) => 2.0 + cell * 0.125;
	const raw = [
		{ start: at(0) - 0.02, end: at(2) - 0.04, midi: 60.2 }, // 少し早い頭・息継ぎで早い終わり → 8分
		{ start: at(2) + 0.03, end: at(4), midi: 61.6 }, // 遅れた頭 → 62
		{ start: at(4) + 0.01, end: at(4) + 0.03, midi: 70 }, // 20ms の切れ端は捨てる
		{ start: at(4), end: at(8) + 0.05, midi: 64 },
		{ start: at(4) + 0.01, end: at(4) + 0.2, midi: 65 }, // 同じマスで短い方は捨てる
		{ start: at(7), end: at(9), midi: 67 }, // 前の音をここで切る
		{ start: at(10), end: at(50), midi: 69 }, // 1小節（16マス）で止める
		{ start: 1.0, end: 1.5, midi: 72 }, // カウントイン中は捨てる
	];
	check(
		"モデルの音符を格子へ",
		quantizeHumNotes(raw, { bpm: 120, startTime: 2.0 }).map((n) => [
			n.startStep,
			n.durationSteps,
			n.midi,
		]),
		[
			[0, 24, 60],
			[24, 24, 62],
			[48, 36, 64],
			[84, 24, 67],
			[120, 192, 69],
		],
	);
	check(
		"8分格子・移調",
		quantizeHumNotes(raw.slice(0, 2), {
			bpm: 120,
			startTime: 2.0,
			grid: 8,
			transpose: 12,
		}).map((n) => [n.startStep, n.durationSteps, n.midi]),
		[
			[0, 24, 72],
			[24, 24, 74],
		],
	);
	// 立ち上がりからの遅れ: 8分(0.25s)ごとに 60ms 遅れて歌った
	const onsets = Array.from({ length: 12 }, (_, i) => 2.0 + i * 0.25 + 0.06);
	check(
		"立ち上がりから遅れを見積もる（60ms ±5ms）",
		Math.abs(estimateLatencyFromOnsets(onsets, 120, 2.0) - 0.06) <= 0.005,
		true,
	);
	// 探す幅は 8分の 0.45 倍まで（BPM120 なら 112ms）: 200ms 遅れは -50ms に化けるので、較正で埋める前提
	check(
		"8分の半分を超える遅れは探さない",
		Math.abs(
			estimateLatencyFromOnsets(
				onsets.map((t) => t + 0.14),
				120,
				2.0,
			),
		) <= 0.115,
		true,
	);
}

/** 終わったら結果を出す非同期の確認 */
const pending: Promise<void>[] = [];

console.log("微分音");
{
	// 31平均律: 段 = 12/31 半音。ド から 1段・2段… と上がる（12平均律では出せない高さ）
	const s31 = 12 / 31;
	const REF31: Ref[] = [
		[0, 24, 60],
		[24, 24, 60 + 2 * s31],
		[48, 24, 60 + 5 * s31],
		[72, 24, 60 + 7 * s31],
		[96, 48, 60 + 10 * s31],
		[144, 48, 60 + 13 * s31],
		[192, 48, 60 + 18 * s31],
		[240, 48, 60 + 21 * s31],
	];
	const r = (ref: Ref[]): Ref[] =>
		ref.map(([a, b, m]) => [a, b, +m.toFixed(3)]);
	const bpm = 100;
	const lead = 2.4;
	const frames = detectPitch(synth(REF31, bpm, lead, 0), SR);
	const n31 = segmentHum(frames, { bpm, startTime: lead, edo: 31 });
	check("31平均律で正解どおり", r(toRef(n31)), r(REF31));
	const n12 = segmentHum(frames, { bpm, startTime: lead });
	check(
		"12平均律なら整数に丸まる",
		n12.every((n) => Number.isInteger(n.midi)),
		true,
	);
	const mml31 = humToMML(n31, { bpm, edo: 31 });
	console.log(`        MML: ${mml31.replace(/\n/g, " ")}`);
	check("MML に #edo=31", /^#edo=31;\n@0 /.test(mml31), true);
	check(
		"31平均律の MML を parseMML に通すと同じ高さ",
		parseMML(mml31).placements.map((p) => [
			p.startStep,
			p.durationSteps,
			p.pitchUnits,
		]),
		n31.map((n) => [n.startStep, n.durationSteps, n.pitchUnits]),
	);
	check(
		"12平均律の MML に #edo は無い",
		humToMML(n12, { bpm }).includes("#edo"),
		false,
	);

	// MIDI（ピッチベンド付き）の往復
	const blob = humToMidi(n31, { bpm });
	pending.push(
		blob.arrayBuffer().then((buf) => {
			const raw = midiFileToRawNotes(new Uint8Array(buf));
			check(
				"31平均律の MIDI をベンド込みで読む",
				quantizeHumNotes(raw, { bpm, startTime: 0, edo: 31 }).map((n) => [
					n.startStep,
					n.durationSteps,
					n.pitchUnits,
				]),
				n31.map((n) => [n.startStep, n.durationSteps, n.pitchUnits]),
			);
		}),
	);

	// 24平均律（四分音）
	const REF24: Ref[] = [
		[0, 48, 64],
		[48, 48, 64.5],
		[96, 48, 65.5],
		[144, 48, 67],
	];
	const n24 = segmentHum(detectPitch(synth(REF24, bpm, lead, 0), SR), {
		bpm,
		startTime: lead,
		edo: 24,
	});
	check("24平均律（四分音）で正解どおり", toRef(n24), REF24);
	check(
		"24平均律の MML に #edo=24",
		humToMML(n24, { bpm, edo: 24 }).startsWith("#edo=24;"),
		true,
	);

	// 段の幅
	check("段の幅（12・24）", [stepSemitones(12), stepSemitones(24)], [1, 0.5]);
	// ボーレン＝ピアースは 3:1 を13分割（オクターブを越える）。丸めた結果は段の上にある
	const bp = snapHumPitch(62.3, { edo: "bp" });
	check(
		"bp に丸めるとその段（もう一度丸めても同じ）",
		snapHumPitch(bp.midi, { edo: "bp" }).pitchUnits,
		bp.pitchUnits,
	);
	check("bp の丸めは近い", Math.abs(bp.midi - 62.3) < 1, true);

	// 基準の高さのずれ: 30セント高く歌った12平均律の旋律
	const sharp = REF.map(([a, b, m]): Ref => [a, b, m + 0.3]);
	const fs = detectPitch(synth(sharp, bpm, lead, 0), SR);
	const voiced = fs.flatMap((f) => (f.midi === null ? [] : [f.midi]));
	const off = estimateTuningOffset(voiced);
	check("30セント高めを見積もる（±8）", Math.abs(off - 30) <= 8, true);
	// 40セント低く歌うと、補正なしではずれた音に丸まることがあるが、補正すれば正解
	const flat = REF.map(([a, b, m]): Ref => [a, b, m - 0.4]);
	const ff = detectPitch(synth(flat, bpm, lead, 0), SR);
	check(
		"40セント低めを centsOffset で直す",
		toRef(segmentHum(ff, { bpm, startTime: lead, centsOffset: -40 })),
		REF,
	);
	check(
		"snapHumPitch: 移調と基準のずれ",
		[
			snapHumPitch(60.2, { transpose: 12 }).midi,
			snapHumPitch(60.45, { centsOffset: 45 }).midi,
			snapHumPitch(60, { edo: 24, centsOffset: -25 }).pitchUnits,
		],
		[72, 60, midiToUnits(60.5)],
	);
}

console.log("音符を出すモデルの結果");
{
	// GAME の csv・txt（小数の高さ・音名）
	check(
		"高さの表記",
		[
			parsePitchText("60.27"),
			parsePitchText("C4+27"),
			parsePitchText("A#3-12"),
			parsePitchText("Eb3"),
			parsePitchText("C-1"),
			parsePitchText("rest"),
		].map((x) => (x === null ? null : +x.toFixed(2))),
		[60.27, 60.27, 57.88, 51, 0, null],
	);
	const csv =
		"onset,offset,pitch\n0.100,0.400,60.270\n0.400,0.700,D4-50\n0.700,0.800,rest\n";
	check(
		"GAME の csv",
		noteTableToRawNotes(csv).map((n) => [n.start, n.end, +n.midi.toFixed(2)]),
		[
			[0.1, 0.4, 60.27],
			[0.4, 0.7, 61.5],
		],
	);
	check(
		"GAME の txt（見出し無しのタブ区切り）",
		noteTableToRawNotes("0.100\t0.400\t60.270\n0.400\t0.700\t62\n").map(
			(n) => n.midi,
		),
		[60.27, 62],
	);
	check(
		"Basic Pitch の note events の csv",
		noteTableToRawNotes(
			"start_time_s,end_time_s,pitch_midi,velocity,pitch_bend\n0.5,0.9,64,80,0\n",
		).map((n) => [n.start, n.end, n.midi]),
		[[0.5, 0.9, 64]],
	);
	check(
		"列の順は見出しに従う",
		noteTableToRawNotes("pitch,onset,offset\n64,1,2\n").map((n) => [
			n.start,
			n.end,
			n.midi,
		]),
		[[1, 2, 64]],
	);

	// ROSVOT のような出力: 音符を隙間なく並べ、息継ぎを次の音の頭に含め、最後の音は余韻まで長く、高さは整数
	const bpm = 100;
	const lead = 2.4;
	const latency = 0.03;
	const secPerStep = 60 / bpm / 48;
	const audio = synth(REF, bpm, lead, latency);
	const frames = detectPitch(audio, SR);
	const at = (step: number) => lead + latency + step * secPerStep;
	const modelNotes = REF.map(([st, d, m], i) => ({
		// 前の音の息継ぎ（50ms）から始まる
		start: at(st) - (i === 0 ? 0 : 0.05),
		end: i + 1 < REF.length ? at(REF[i + 1][0]) - 0.05 : at(st + d) + 0.1,
		midi: m,
	}));
	const q = (raw: typeof modelNotes, onsets?: number[]) => {
		const est = estimateLatencyFromOnsets(
			raw.map((n) => n.start),
			bpm,
			lead,
		);
		return toRef(quantizeHumNotes(raw, { bpm, startTime: lead + est, onsets }));
	};
	const refined = refineRawNotes(modelNotes, frames);
	check(
		"声の立ち上がりで頭を合わせる（±25ms）",
		refined.every((n, i) => Math.abs(n.start - at(REF[i][0])) <= 0.025),
		true,
	);
	check(
		"余韻は声の終わりで切る",
		refined[refined.length - 1].end <
			modelNotes[modelNotes.length - 1].end - 0.05,
		true,
	);
	check("整えると格子に正しく乗る", q(refined, detectOnsets(frames)), REF);
	check(
		"言い直し（同じ高さで隙間なし）を立ち上がりで残す",
		q(refined, detectOnsets(frames)).filter((r) => r[2] === 67).length,
		3,
	);

	// 微分音: 整数しか出さないモデルでも、声で測り直せば 31平均律の段に乗る
	const s31 = 12 / 31;
	const R31: Ref[] = [
		[0, 48, 60],
		[48, 48, 60 + 2 * s31],
		[96, 48, 60 + 5 * s31],
		[144, 48, 60 + 7 * s31],
	];
	const f31 = detectPitch(synth(R31, bpm, lead, 0), SR);
	const m31 = R31.map(([st, d, m]) => ({
		start: lead + st * secPerStep,
		end: lead + (st + d) * secPerStep - 0.05,
		midi: Math.round(m),
	}));
	const toR = (ns: HumNote[]): Ref[] =>
		ns.map((n) => [n.startStep, n.durationSteps, +n.midi.toFixed(3)]);
	check(
		"整数の高さを声で測り直して 31平均律に",
		toR(
			quantizeHumNotes(refineRawNotes(m31, f31, { pitch: true }), {
				bpm,
				startTime: lead,
				edo: 31,
			}),
		),
		R31.map(([a, b, m]): Ref => [a, b, +m.toFixed(3)]),
	);
	check(
		"測り直さなければ整数のまま",
		quantizeHumNotes(refineRawNotes(m31, f31), {
			bpm,
			startTime: lead,
			edo: 31,
		}).map((n) => Math.round(n.midi * 1000) / 1000),
		m31.map(
			(n) => +(60 + Math.round(((n.midi - 60) * 31) / 12) * s31).toFixed(3),
		),
	);
	check(
		"モデルと 0.75 半音より離れた声の高さは使わない",
		refineRawNotes([{ start: lead, end: lead + 0.5, midi: 72 }], f31, {
			pitch: true,
		})[0].midi,
		72,
	);
}

{
	// MIDI の往復: dtm の書き出し → 秒の音符 → 格子 で元に戻る
	const notes = [
		{ startStep: 0, durationSteps: 24, midi: 60 },
		{ startStep: 24, durationSteps: 12, midi: 62 },
		{ startStep: 48, durationSteps: 96, midi: 67 },
	];
	const blob = humToMidi(notes, { bpm: 150 });
	const done = blob.arrayBuffer().then((buf) => {
		const raw = midiFileToRawNotes(new Uint8Array(buf));
		const sec = 60 / 150 / 48;
		check(
			"MIDI を秒で読む（BPM150）",
			raw.map((n) => [
				+(n.start / sec).toFixed(3),
				+(n.end / sec).toFixed(3),
				n.midi,
			]),
			[
				[0, 24, 60],
				[24, 36, 62],
				[48, 144, 67],
			],
		);
		check(
			"MIDI → 格子で元に戻る",
			quantizeHumNotes(raw, { bpm: 150, startTime: 0 }).map((n) => [
				n.startStep,
				n.durationSteps,
				n.midi,
			]),
			notes.map((n) => [n.startStep, n.durationSteps, n.midi]),
		);
		check(
			"MIDI でないものは失敗",
			(() => {
				try {
					midiFileToRawNotes(new Uint8Array([1, 2, 3]));
					return false;
				} catch {
					return true;
				}
			})(),
			true,
		);
	});
	pending.push(done);
}

const finish = (): void => {
	if (failed > 0) {
		console.log(`\n${failed} 件失敗`);
		process.exit(1);
	}
	console.log("\nすべて成功");
};

Promise.all(pending).then(finish);
