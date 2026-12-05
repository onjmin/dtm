/**
 * 音律（`src/audio/tuning.ts`）の検算。
 *
 * 平均律は五度の段数から式で組み立てる。12・31平均律は表で持っていた頃の値と一致すること、
 * 新しい音律（16 17 19 22 24・ボーレン＝ピアース）は MML の綴り→音高→綴りが往復することを確かめる。
 *
 *   npx tsx scripts/test/check-tuning.ts
 */

import Module from "node:module";

// mml-parser は歌詞解析の先で @onjmin/koe（ブラウザ専用）を読むので空のスタブへ。
type Loader = { _load: (request: string, ...rest: unknown[]) => unknown };
const loader = Module as unknown as Loader;
const load = loader._load;
loader._load = (request, ...rest) =>
	request === "@onjmin/koe"
		? { VoiceBank: class {}, Worldline: class {}, leadInFromEntry: () => 0 }
		: load(request, ...rest);

import {
	type Edo,
	fifthToStep,
	isSupportedTuning,
	LEGACY_UNITS_SCALE,
	normalizeEdo,
	PITCH_ENCODING_VERSION,
	pitchV2ToUnits,
	semitoneToStep,
	snapToTuning,
	TUNING_CHOICES,
	tuningOf,
	UNITS_PER_OCTAVE,
	UNITS_PER_SEMITONE,
	unitsToHz,
	unitsToPitchV2,
	unitsToSpelling,
} from "../../src/audio/tuning";
import { buildChordPlacements } from "../../src/chord/chords";
import type { CoreEventHandlers, Note, RenderConfig } from "../../src/types";
import { keyCountFor, unitsPerRow } from "../../src/types";

const { MMLCore } =
	require("../../src/mml/mml-core") as typeof import("../../src/mml/mml-core");
const { formatMmlMeta, parseMML, parseMmlMeta } =
	require("../../src/mml/mml-parser") as typeof import("../../src/mml/mml-parser");

let failed = 0;
const check = (label: string, got: unknown, expect: unknown): void => {
	const a = JSON.stringify(got);
	const b = JSON.stringify(expect);
	if (a === b) {
		console.log(`  ok   ${label}`);
		return;
	}
	console.error(`  NG   ${label}\n       実際: ${a}\n       期待: ${b}`);
	failed++;
};
const cents = (u: number): number => (u / UNITS_PER_OCTAVE) * 1200;

console.log("■ 単位");
check("1オクターブ = 372 × 14212", UNITS_PER_OCTAVE, 372 * 14212);
check("旧単位の倍率", LEGACY_UNITS_SCALE, 14212);
check("ピッチ表現は v3", PITCH_ENCODING_VERSION, 3);
check("v2 の A4（2139）→ v3 → v2", unitsToPitchV2(pitchV2ToUnits(2139)), 2139);
check("A4 は 440Hz", unitsToHz(pitchV2ToUnits(2139)), 440);
check("MIDI 127 が 32bit に収まる", 127 * UNITS_PER_SEMITONE < 2 ** 31, true);

console.log("■ 表で持っていた頃と同じ値（12・31平均律）");
check("12 の幹音", tuningOf(12).naturals, {
	c: 0,
	d: 2,
	e: 4,
	f: 5,
	g: 7,
	a: 9,
	b: 11,
});
check("31 の幹音", tuningOf(31).naturals, {
	c: 0,
	d: 5,
	e: 10,
	f: 13,
	g: 18,
	a: 23,
	b: 28,
});
check("# の段数（12, 31）", [tuningOf(12).chroma, tuningOf(31).chroma], [1, 2]);
check(
	"+ の段数（12 は # と同じ、31 は1）",
	[tuningOf(12).micro, tuningOf(31).micro],
	[1, 1],
);
check(
	"五度の段数（12, 31）",
	[tuningOf(12).fifth, tuningOf(31).fifth],
	[7, 18],
);
check(
	"31 の半音の既定の綴り",
	[...Array(12).keys()].map((s) => semitoneToStep(s, 31)),
	[0, 3, 5, 8, 10, 13, 16, 18, 21, 23, 26, 28],
);
check(
	"12 の半音はそのまま",
	[...Array(12).keys()].map((s) => semitoneToStep(s, 12)),
	[...Array(12).keys()],
);
check("12 の行数は 128", keyCountFor(12), 128);

console.log("■ 式で作る音律");
const expectEdo: [number, number, number, number][] = [
	// 分割数, 五度, 全音, # の段数
	[16, 9, 2, -1],
	[17, 10, 3, 2],
	[19, 11, 3, 1],
	[22, 13, 4, 3],
	[24, 14, 4, 2],
];
for (const [n, fifth, whole, chroma] of expectEdo) {
	const t = tuningOf(n);
	check(
		`${n}平均律: 五度 ${fifth}・全音 ${whole}・# ${chroma}`,
		[t.fifth, t.naturals.d, t.chroma, t.stepUnits * n],
		[fifth, whole, chroma, UNITS_PER_OCTAVE],
	);
}
check(
	"17平均律の短3度は 282 セント・5度は 706 セント",
	[
		Math.round(cents(fifthToStep(-3, 17) * tuningOf(17).stepUnits)),
		Math.round(cents(fifthToStep(1, 17) * tuningOf(17).stepUnits)),
	],
	[282, 706],
);
check(
	"17平均律は C# が Db より高い",
	fifthToStep(7, 17) > fifthToStep(-5, 17),
	true,
);
check(
	"使えない値（13・15・53・小数・文字）は 12 へ",
	[13, 15, 53, 12.5, "x", undefined].map((v) => normalizeEdo(v)),
	[12, 12, 12, 12, 12, 12],
);
check(
	"選択肢はどれも使える",
	TUNING_CHOICES.every((t) => isSupportedTuning(t)),
	true,
);

console.log("■ ボーレン＝ピアース");
{
	const bp = tuningOf("bp");
	check(
		"13段で3倍音",
		[bp.steps, Math.round(cents(bp.periodUnits))],
		[13, 1902],
	);
	check(
		"1周期の誤差は 0.002 セント未満",
		Math.abs(cents(bp.periodUnits) - 1200 * Math.log2(3)) < 0.002,
		true,
	);
	check("綴り", bp.names.join(" "), "c c# d e f f# g h h# j a a# b");
	check(
		"o4 の c は中央ドから 2 セント以内",
		Math.abs(cents(bp.o4Step * bp.stepUnits - 60 * UNITS_PER_SEMITONE)) < 2,
		true,
	);
	const got = parseMML("#edo=bp @0 o4 c1 > c1;").placements;
	check(
		"o を1つ上げると3倍音",
		Math.round(
			(unitsToHz(got[1].pitchUnits) / unitsToHz(got[0].pitchUnits)) * 1e4,
		),
		3e4,
	);
}

console.log("■ MML の往復（綴り → 音高 → 綴り）");
const roundTrip = (edo: Edo): void => {
	const t = tuningOf(edo);
	const body = `o4 ${t.names.map((n) => `${n}4`).join(" ")}`;
	const header = edo === 12 ? "" : `#edo=${edo} `;
	const parsed = parseMML(`${header}@0 ${body};`);
	check(`${edo}: #edo= を読める`, parsed.meta.edo ?? 12, edo);
	const steps = parsed.placements.map(
		(p) => unitsToSpelling(p.pitchUnits, edo).step,
	);
	check(`${edo}: 全 ${t.steps} 段が順に並ぶ`, steps, [
		...Array(t.steps).keys(),
	]);
	check(
		`${edo}: どの音も格子の上`,
		parsed.placements.every(
			(p) => snapToTuning(p.pitchUnits, edo) === p.pitchUnits,
		),
		true,
	);
	const config: RenderConfig = {
		stepsPerBar: 192,
		keyCount: keyCountFor(edo),
		pitchRangeStart: 0,
		unitsPerRow: unitsPerRow(edo),
		keyHeight: 12,
		stepWidth: 2,
		edo,
	};
	const handlers: CoreEventHandlers = {
		onMMLGenerated: () => {},
		onNotesChanged: () => {},
	};
	const core = new MMLCore(handlers, 100, () => config);
	const notes: Note[] = parsed.placements.map((p, id) => ({
		id,
		startStep: p.startStep,
		durationSteps: p.durationSteps,
		pitchUnits: p.pitchUnits,
	}));
	const written = core.getMMLFromNotes(notes, 120, 100);
	const again = parseMML(`${header}@0 ${written};`).placements;
	check(
		`${edo}: 書き出し→読み込みで同じ音高`,
		again.map((p) => p.pitchUnits),
		notes.map((n) => n.pitchUnits),
	);
	check(
		`${edo}: 1音の綴りは3文字以内`,
		t.names.every((n) => n.length <= 3),
		true,
	);
};
for (const edo of TUNING_CHOICES) roundTrip(edo);

console.log("■ 宣言の読み書き");
check("#edo=17 を書き戻せる", formatMmlMeta({ edo: 17 }, " "), "#edo=17");
check("#edo=bp を書き戻せる", formatMmlMeta({ edo: "bp" }, " "), "#edo=bp");
check("#edo=12 は書かない", formatMmlMeta({ edo: 12 }, " "), "");
check("#edo=BP も読める", parseMmlMeta("#edo=BP;").edo, "bp");
check("#edo=13 は無視", parseMmlMeta("#edo=13;").edo, undefined);

console.log("■ 和音");
for (const edo of [16, 17, 19, 22, 24] as const) {
	const t = tuningOf(edo);
	const ps = buildChordPlacements({
		chordStr: "Am",
		edo,
		patternType: "block",
		rootShift: 0,
		bpm: 120,
		stepsPerBar: 192,
	});
	const rel = [...new Set(ps.map((p) => p.pitchUnits))]
		.sort((a, b) => a - b)
		.map((u) => Math.round(u / t.stepUnits));
	check(
		`${edo}: Am は 根音・短3度・5度（五度圏どおり）`,
		rel.map((s) => (((s - rel[0]) % edo) + edo) % edo).sort((a, b) => a - b),
		[0, fifthToStep(-3, edo), fifthToStep(1, edo)].sort((a, b) => a - b),
	);
}
{
	const ps = buildChordPlacements({
		chordStr: "Am",
		edo: "bp",
		patternType: "block",
		rootShift: 0,
		bpm: 120,
		stepsPerBar: 192,
	});
	check(
		"bp: 和音は格子へ丸めて置く",
		ps.length > 0 &&
			ps.every((p) => snapToTuning(p.pitchUnits, "bp") === p.pitchUnits),
		true,
	);
}

if (failed > 0) {
	console.error(`\n${failed} 件が期待と違う`);
	process.exit(1);
}
console.log("\nすべて一致");
