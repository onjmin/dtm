/**
 * 音律（平均律一般・ボーレン＝ピアース）と、ピッチの内部表現。
 *
 * ## 単位
 *
 * ノートのピッチは **1/5,286,864 オクターブの整数** で持つ。5,286,864 = 2⁴·3·11·17·19·31 で、
 * 12・16・17・19・22・24・31 平均律がどれも**誤差ゼロで同じ数直線に乗る**
 * （dtm 2.x の 1/372 オクターブの 14,212 倍。{@link LEGACY_UNITS_SCALE}）。
 *
 * 整数のままなので `a.pitchUnits === b.pitchUnits` の同値判定が全部生き残る
 * （重複判定・当たり判定・協調編集の (startStep, pitchUnits) キー）。MIDI 127 でも
 * 5.6e7 で、32bit のビット演算に入れても溢れない。
 *
 * オクターブを割らない音律（ボーレン＝ピアース＝3倍音の13等分）は1段を整数の units に
 * 丸めて持つ（誤差 0.0002 セント未満）。段はどの音律でも「units 0 から等間隔」に並ぶ。
 *
 * ## 音律は音声経路に入らない
 *
 * ピッチが絶対値なので、シーケンサも発音器も音律を知らなくてよい。音律は
 * 「格子・記譜・表示」だけに効く編集上の概念で、`RenderConfig.edo` に置く。
 */

declare const UNITS_BRAND: unique symbol;
declare const MIDI_BRAND: unique symbol;

/** ピッチ。1/{@link UNITS_PER_OCTAVE} オクターブの整数。 */
export type Units = number & { readonly [UNITS_BRAND]: true };
/** MIDIノート番号（半音）。0-127。SoundFont のゾーン選択やMIDI入出力で使う。 */
export type MidiNote = number & { readonly [MIDI_BRAND]: true };

/** 生の数値を units として扱う。単位が units であると確信できる箇所だけで使う。 */
export const units = (n: number): Units => n as Units;
/** 生の数値をMIDIノート番号として扱う。MIDI入出力の境界だけで使う。 */
export const midiNote = (n: number): MidiNote => n as MidiNote;

/** units 同士・units と生の差分の加算。結果も units。 */
export const addUnits = (a: Units, delta: number): Units =>
	(a + delta) as Units;

/** 1オクターブあたりの units。2⁴·3·11·17·19·31。 */
export const UNITS_PER_OCTAVE = 5_286_864;
/** dtm 2.x の単位（1/372 オクターブ）1つぶんの units。v2 のデータはこれを掛けて読む。 */
export const LEGACY_UNITS_SCALE = UNITS_PER_OCTAVE / 372; // 14212
/** 12平均律の1半音あたりの units。 */
export const UNITS_PER_SEMITONE = UNITS_PER_OCTAVE / 12; // 440572
/** 1 unit のセント値。 */
export const CENTS_PER_UNIT = 1200 / UNITS_PER_OCTAVE;

/** A4 (MIDI 69) の units。周波数計算の基準。 */
export const A4_UNITS = (69 * UNITS_PER_SEMITONE) as Units;
/** A4 の周波数(Hz)。 */
export const A4_HZ = 440;

/**
 * 曲の音律。数は「1オクターブの分割数」（N平均律）、`"bp"` はボーレン＝ピアース。
 * 使える値は {@link isSupportedTuning} が決める。
 */
export type Edo = number | "bp";
/** 既定の音律。宣言のない曲はすべてこれ（＝既存データは素通り）。 */
export const DEFAULT_EDO = 12;

/** 幹音の文字と、その並び。ボーレン＝ピアースだけ9文字（c d e f g h j a b）。 */
const LETTERS_7 = ["c", "d", "e", "f", "g", "a", "b"];
const LETTERS_BP = ["c", "d", "e", "f", "g", "h", "j", "a", "b"];

/** 音律1つぶんの格子と記譜。{@link tuningOf} で引く。 */
export type Tuning = {
	id: Edo;
	/** 1周期（オクターブ。bp は3倍音）の段数。 */
	steps: number;
	/** 1段の units（整数）。 */
	stepUnits: number;
	/** 1周期の units。`steps * stepUnits`。 */
	periodUnits: number;
	/** 幹音の文字 → 周期内の段。 */
	naturals: Record<string, number>;
	/** `#` / `-` 1つあたりの段数。16平均律のように負になる音律もある。 */
	chroma: number;
	/** `+` / `_` 1つあたりの段数。12平均律だけ `#` と同じ（従来の綴り）、ほかは1。 */
	micro: number;
	/** 五度の段数。五度圏を持たない音律（bp）は null。 */
	fifth: number | null;
	/** MML の `o4` の c が乗る段（units 0 からの通し番号）。 */
	o4Step: number;
	/** 周期内の段 → 綴り（幹音＋臨時記号。`o<n>` の直後に置けるもの）。 */
	names: string[];
};

/**
 * 12平均律の綴り（シャープは `+`。従来の書き出しと1文字も変えない）と、31平均律の綴り。
 * 31平均律は五度連鎖の伝統的綴りを基本に、重複臨時記号を要する度数だけ微分音記号を採る。
 * この2つは既存の曲の書き出しを変えないために表のまま持つ。ほかの音律は式で作る。
 */
const NAMES_12 = "c c+ d d+ e f f+ g g+ a a+ b".split(" ");
const NAMES_31 =
	"c c+ c# d- d_ d d+ d# e- e_ e f- e# f f+ f# g- g_ g g+ g# a- a_ a a+ a# b- b_ b b+ b#".split(
		" ",
	);

/**
 * 周期内の各段の綴りを作る。字数が最少のもの、同数なら `#`/`-` を `+`/`_` より先に採る。
 * 周期をまたぐ綴り（`c-` が前の周期へ落ちる等）は `o<n>` の直後に置けないので採らない。
 * `#` が音を下げる音律（chroma が負）では `#`/`-` を使わず、`+`/`_` だけで綴る。
 */
const buildNames = (
	steps: number,
	letters: string[],
	naturals: Record<string, number>,
	chroma: number,
): string[] => {
	const names: string[] = [];
	const maxC = chroma > 0 ? 2 : 0;
	for (let step = 0; step < steps; step++) {
		let best = "";
		let bestCost = Number.POSITIVE_INFINITY;
		for (const [i, letter] of letters.entries()) {
			const at = naturals[letter];
			const up = i + 1 < letters.length ? naturals[letters[i + 1]] : steps;
			const down = i > 0 ? naturals[letters[i - 1]] : -1;
			// 隣の幹音に届く・越える綴り（17平均律の e# が f より高い等）は採らない。
			if (step !== at && (step >= up || step <= down)) continue;
			for (let c = -maxC; c <= maxC; c++) {
				const m = step - at - c * chroma;
				const cost =
					(Math.abs(c) + Math.abs(m)) * 4 +
					Math.abs(m) +
					(c < 0 || m < 0 ? 0.5 : 0);
				if (cost >= bestCost) continue;
				bestCost = cost;
				best =
					letter +
					(c > 0 ? "#" : "-").repeat(Math.abs(c)) +
					(m > 0 ? "+" : "_").repeat(Math.abs(m));
			}
		}
		names.push(best);
	}
	return names;
};

/**
 * N平均律の格子と記譜を、五度の段数だけから組み立てる。
 *
 * 五度 = `round(N × log2(3/2))`、全音 = 五度×2 − N、全音階の半音 = N×3 − 五度×5、
 * `#` = 五度×7 − N×4。12 は `2 2 1 2 2 2 1`・`#`=1、31 は `5 5 3 5 5 5 3`・`#`=2 になり、
 * 表で持っていた頃の値と一致する。
 */
const buildEdo = (n: number): Tuning => {
	const fifth = Math.round(n * Math.log2(1.5));
	const whole = 2 * fifth - n;
	const limma = 3 * n - 5 * fifth;
	const chroma = 7 * fifth - 4 * n;
	const naturals: Record<string, number> = {};
	let at = 0;
	for (const [i, letter] of ["c", "d", "e", "f", "g", "a", "b"].entries()) {
		naturals[letter] = at;
		at += i === 2 ? limma : whole;
	}
	const stepUnits = UNITS_PER_OCTAVE / n;
	return {
		id: n,
		steps: n,
		stepUnits,
		periodUnits: UNITS_PER_OCTAVE,
		naturals,
		chroma,
		micro: n === 12 ? chroma : 1,
		fifth,
		o4Step: 5 * n,
		names:
			n === 12
				? NAMES_12
				: n === 31
					? NAMES_31
					: buildNames(n, LETTERS_7, naturals, chroma),
	};
};

/**
 * ボーレン＝ピアース。3倍音（トリターヴ）を13等分し、1段は約146.3セント。
 * 幹音はラムダ旋法の9音（c d e f g h j a b）、`#` は1段。`o4` の c は中央ドの最寄りの段
 * （1.6セント低い）。オクターブが無いので、`o` は1トリターヴごとに進む。
 */
const buildBp = (): Tuning => {
	const steps = 13;
	const stepUnits = Math.round((UNITS_PER_OCTAVE * Math.log2(3)) / steps);
	const naturals = { c: 0, d: 2, e: 3, f: 4, g: 6, h: 7, j: 9, a: 10, b: 12 };
	return {
		id: "bp",
		steps,
		stepUnits,
		periodUnits: steps * stepUnits,
		naturals,
		chroma: 1,
		micro: 1,
		fifth: null,
		o4Step: Math.round((5 * UNITS_PER_OCTAVE) / stepUnits),
		names: buildNames(steps, LETTERS_BP, naturals, 1),
	};
};

/**
 * 使える音律か。平均律は「units を割り切る・全音と半音がどちらも正」のものだけ
 * （12 16 17 19 22 24 31 33 34 38 44 48 51 57 62 66 68）。
 */
export const isSupportedTuning = (id: unknown): id is Edo => {
	if (id === "bp") return true;
	if (typeof id !== "number" || !Number.isInteger(id)) return false;
	if (id < 12 || id > 72 || UNITS_PER_OCTAVE % id !== 0) return false;
	const fifth = Math.round(id * Math.log2(1.5));
	return 2 * fifth - id > 0 && 3 * id - 5 * fifth > 0;
};

/** 画面の選択肢に出す音律（{@link isSupportedTuning} を満たすもののうち、よく使うもの）。 */
export const TUNING_CHOICES: Edo[] = [12, 16, 17, 19, 22, 24, 31, "bp"];

/** 画面に出す音律の名前。 */
export const tuningLabel = (id: Edo): string =>
	id === "bp" ? "ボーレン＝ピアース" : `${id}平均律`;

/** `#edo=` の値や画面の値を音律へ。使えない値は既定（12平均律）。 */
export const normalizeEdo = (v: unknown): Edo => {
	if (typeof v === "string") {
		if (v.toLowerCase() === "bp") return "bp";
		const n = Number.parseInt(v, 10);
		return isSupportedTuning(n) ? n : DEFAULT_EDO;
	}
	return isSupportedTuning(v) ? v : DEFAULT_EDO;
};

/**
 * 五度圏で綴れる音律へ。自動作曲と和音は五度圏から音を決めるので、五度圏を持たない
 * 音律（bp）は12平均律で作り、置くときに格子へ丸める（{@link snapToTuning}）。
 */
export const fifthEdo = (v: unknown): number => {
	const id = normalizeEdo(v);
	return typeof id === "number" ? id : DEFAULT_EDO;
};

const TUNINGS = new Map<Edo, Tuning>();
/** 音律の格子と記譜。使えない値は12平均律として引く。 */
export const tuningOf = (id: unknown): Tuning => {
	const key = normalizeEdo(id);
	let t = TUNINGS.get(key);
	if (!t) {
		t = key === "bp" ? buildBp() : buildEdo(key);
		TUNINGS.set(key, t);
	}
	return t;
};

/** その音律の1格子ステップが何 units か。 */
export const unitsPerStep = (edo: Edo): number => tuningOf(edo).stepUnits;

/** ピッチを、その音律の最寄りの段へ丸める。 */
export const snapToTuning = (u: number, edo: Edo): Units => {
	const s = tuningOf(edo).stepUnits;
	return (Math.round(u / s) * s) as Units;
};

/**
 * ピッチ → その音律での「`o` の番号」と「周期内の段」。段から外れた音は最寄りの段で読む。
 */
export const unitsToSpelling = (
	u: number,
	edo: Edo,
): { octave: number; step: number; name: string } => {
	const t = tuningOf(edo);
	const rel = Math.round(u / t.stepUnits) - t.o4Step;
	const period = Math.floor(rel / t.steps);
	const step = rel - period * t.steps;
	return { octave: 4 + period, step, name: t.names[step] };
};

/** MIDIノート番号 → units。 */
export const midiToUnits = (midi: MidiNote | number): Units =>
	(midi * UNITS_PER_SEMITONE) as Units;

/**
 * units → MIDIノート番号（小数）。
 * 歌声合成（koe）は Hz を受けるためこの小数値をそのまま渡してよい。
 * SoundFont のように整数ゾーンしか持たない発音器は {@link unitsToMidiDetune} を使う。
 */
export const unitsToMidi = (u: Units): number => u / UNITS_PER_SEMITONE;

/** units → 周波数(Hz)。 */
export const unitsToHz = (u: Units): number =>
	A4_HZ * 2 ** ((u - A4_UNITS) / UNITS_PER_OCTAVE);

/**
 * units → 「最寄りの整数MIDIノート番号 + セント補正」。
 *
 * SoundFont は音高ごとに整数キーでゾーンを持つため小数ピッチを直接鳴らせない。
 * 最寄りのゾーンを鳴らして残差を `AudioBufferSourceNode.detune` で補正する。
 * 31平均律での残差は最大 ±48.4 セントで、detune の可動域に十分収まる。
 */
export const unitsToMidiDetune = (
	u: Units,
): { midi: MidiNote; detuneCents: number } => {
	const midi = Math.round(u / UNITS_PER_SEMITONE) as MidiNote;
	return {
		midi,
		detuneCents: (u - midi * UNITS_PER_SEMITONE) * CENTS_PER_UNIT,
	};
};

// ============================================================
// 記譜（MMLの綴り ⇄ units）
// ============================================================

/** `#` / `-` 1つあたりの格子ステップ数（12平均律は1、31平均律は2）。 */
export const chromaticStep = (edo: Edo): number => tuningOf(edo).chroma;
/** 微分音記号 `+` / `_` 1つあたりの格子ステップ数（12平均律だけ `#` と同じ）。 */
export const microStep = (edo: Edo): number => tuningOf(edo).micro;

/** 幹音の文字か。7文字（c-b）に加え、ボーレン＝ピアースでは h と j も幹音。 */
export const isNaturalLetter = (ch: string, edo: Edo = DEFAULT_EDO): boolean =>
	Object.hasOwn(tuningOf(edo).naturals, ch);

/** 幹音の文字 → 周期内の格子ステップ。未知の文字は null。 */
export const naturalStep = (ch: string, edo: Edo): number | null =>
	tuningOf(edo).naturals[ch] ?? null;

/**
 * `o` の番号と、その c からの格子ステップ数から units を組み立てる。
 *
 * `octave` はMMLの `o` 指定（MIDI慣習で o4 の c が中央ド = MIDI 60）。
 * 臨時記号で周期を跨ぐ綴り（`b##` が次へ、`c--` が前へ）もそのまま加算されるので、
 * 段を 0〜steps-1 にクランプしてはいけない。
 */
export const octaveStepToUnits = (
	octave: number,
	stepsFromC: number,
	edo: Edo,
): Units => {
	const t = tuningOf(edo);
	return ((t.o4Step + (octave - 4) * t.steps + stepsFromC) *
		t.stepUnits) as Units;
};

/** 音名・オクターブ・臨時記号から units を組み立てる。未知の文字は null。 */
export const spellingToUnits = (
	letter: string,
	octave: number,
	chromatic: number,
	micro: number,
	edo: Edo,
): number | null => {
	const t = tuningOf(edo);
	const step = t.naturals[letter];
	if (step === undefined) return null;
	return octaveStepToUnits(
		octave,
		step + chromatic * t.chroma + micro * t.micro,
		edo,
	);
};

/**
 * 五度圏インデックス（C=0, G=1, F=-1, C#=7, Db=-5）→ オクターブ内の格子ステップ。
 *
 * 五度圏で綴る音律はすべて「五度を何ステップとするか」だけで決まるため、
 * 綴りを持つ音（chord-parser の `rootFifth` / `noteFifths` など）はこの一本で
 * どの平均律へも正確に写せる。12平均律では C# と Db が同じ値に潰れ、
 * 31平均律では 2 と 3 に、17平均律では 2 と 1 に分かれる。
 */
export const fifthToStep = (fifthIndex: number, edo: number): number => {
	const t = tuningOf(edo);
	const n = fifthIndex * (t.fifth ?? 7);
	return ((n % t.steps) + t.steps) % t.steps;
};

/** 五度圏インデックス → オクターブ内の units。 */
export const fifthToUnits = (fifthIndex: number, edo: number): number =>
	fifthToStep(fifthIndex, edo) * unitsPerStep(edo);

/**
 * 12平均律の半音（0〜11）を綴る既定の五度圏インデックス。三全音は減5度側（G♭）。
 * 31平均律で `0 3 5 8 10 13 16 18 21 23 26 28` 段になる綴り（C D♭ D E♭ E F G♭ G A♭ A B♭ B）。
 */
const DEFAULT_FIFTH_BY_SEMITONE = [0, -5, 2, -3, 4, -1, -6, 1, -4, 3, -2, 5];

/** 12平均律の半音（0〜11）→ その音律のオクターブ内の格子ステップ。移調量と音階の変換に使う。 */
export const semitoneToStep = (semitone: number, edo: number): number =>
	fifthToStep(DEFAULT_FIFTH_BY_SEMITONE[((semitone % 12) + 12) % 12], edo);

// ============================================================
// 協調編集のピッチ表現バージョン
// ============================================================

/**
 * ピッチ表現のバージョン。
 *
 * - v1 … `pitch` が半音（MIDIノート番号）。dtm 1.x
 * - v2 … `pitchUnits` が 1/372オクターブ単位。dtm 2.x
 * - v3 … `pitchUnits` が 1/5,286,864オクターブ単位。dtm 3.x
 *
 * dtm 自身は通信路を持たず `onNotesPatch` / `applyPatch` のフックを出すだけなので、
 * バージョンの突き合わせは利用側アプリのハンドシェイクの責務になる。変換の知識だけを
 * ここに置く。v1→v2 は無損失だが、**v2→v1 は12平均律の曲でしか成立しない**
 * （31平均律を半音へ丸めると最大48.4セント動く）。v2⇄v3 は {@link LEGACY_UNITS_SCALE} の
 * 掛け算・割り算で、12平均律と31平均律の曲なら無損失。
 */
export const PITCH_ENCODING_VERSION = 3;

/** v2（1/372オクターブ）→ v3（units）。無損失。 */
export const pitchV2ToUnits = (pitch: number): Units =>
	(pitch * LEGACY_UNITS_SCALE) as Units;

/** v3（units）→ v2（1/372オクターブ）。12平均律と31平均律の曲でのみ無損失。 */
export const unitsToPitchV2 = (u: Units): number =>
	Math.round(u / LEGACY_UNITS_SCALE);

/** v1（半音）→ units。無損失。 */
export const pitchV1ToUnits = (pitch: number): Units =>
	(pitch * UNITS_PER_SEMITONE) as Units;

/** units → v1（半音）。12平均律の曲でのみ無損失。 */
export const unitsToPitchV1 = (u: Units): number =>
	Math.round(u / UNITS_PER_SEMITONE);
