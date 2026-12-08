/**
 * 鼻歌の採譜（hum2midi）。メトロノームに合わせて歌った録音を、拍の格子に乗った単旋律にする。
 *
 * テンポ・小節の頭はユーザーが決める（BPM 入力＋カウントイン）ので、推定はしない。
 * やることは3つだけ:
 *
 * 1. {@link detectPitch}: 音高の検出（YIN。16 kHz へ間引いて 10 ms ごと）。
 * 2. {@link segmentHum}: 格子の1マスごとに「声があるか・何の高さか」を決め、同じ高さが続く
 *    マスを1音にまとめる。同じ高さでも音量の立ち上がりがあれば言い直しとして切る。
 *    格子より短い揺れ（ビブラート・しゃくり）はここで消える。
 * 3. {@link humToMML}: dtm の MML（`@0 t120 v100 …;` + `#end;`）にする。音価の綴りは
 *    {@link MMLCore} にそのまま任せるので、DAW の書き出しと同じ書式になる。
 *
 * MIDI は {@link exportMIDI} に {@link HumNote} から作った Note を渡せば書ける（{@link humToMidi}）。
 *
 * **微分音**: `edo` に dtm の音律（24・31 平均律、`"bp"` など。`#edo=` と同じ値）を渡すと、
 * その音律の最寄りの段へ丸め、MML に `#edo=` を書く。同じ音かどうかは「段の半分」で見る。
 * MIDI は dtm の書き出しと同じくピッチベンドで微分音を表す。
 */

import {
	DEFAULT_EDO,
	type Edo,
	midiToUnits,
	snapToTuning,
	tuningOf,
	UNITS_PER_SEMITONE,
	type Units,
	unitsToMidi,
} from "../audio/tuning";
import { MMLCore } from "../mml/mml-core";
import type { Note } from "../types";
import {
	DEFAULT_STEPS_PER_BAR,
	KEY_COUNT,
	MML_END_MARKER,
	PITCH_RANGE_START,
} from "../types";
import { exportMIDI } from "./midi-io";
import type { RawHumNote } from "./midi-notes";

export {
	midiFileToRawNotes,
	noteTableToRawNotes,
	parsePitchText,
	type RawHumNote,
} from "./midi-notes";

/** 1拍のステップ数（dtm 共通）。 */
const STEPS_PER_BEAT = 48;

/** 音高検出の1フレーム。 */
export type PitchFrame = {
	/** 録音の先頭からの秒。フレームの中心。 */
	time: number;
	/** MIDI ノート番号（小数）。声が無いフレームは null。 */
	midi: number | null;
	/** 音量（RMS）。 */
	rms: number;
};

export type DetectPitchOptions = {
	/** 下限（Hz）。既定 65（C2） */
	minHz?: number;
	/** 上限（Hz）。既定 1000（B5 付近） */
	maxHz?: number;
	/** フレーム間隔（秒）。既定 0.01 */
	hop?: number;
	/** YIN の閾値。小さいほど厳しい。既定 0.2 */
	threshold?: number;
	/** 声とみなす最小音量（最大 RMS に対する比）。既定 0.06 */
	silenceRatio?: number;
};

/** 解析用に間引く先のサンプリング周波数の目安。 */
const TARGET_RATE = 16000;

/** 箱型の低域通過で間引く。factor が 1 ならそのまま返す。 */
const decimate = (x: Float32Array, factor: number): Float32Array => {
	if (factor <= 1) return x;
	const n = Math.floor(x.length / factor);
	const y = new Float32Array(n);
	for (let i = 0; i < n; i++) {
		let s = 0;
		const o = i * factor;
		for (let k = 0; k < factor; k++) s += x[o + k];
		y[i] = s / factor;
	}
	return y;
};

const median = (xs: number[]): number => {
	const s = [...xs].sort((a, b) => a - b);
	const m = s.length >> 1;
	return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};

/**
 * 音の高さの代表値: 上下 20% を落とした平均。しゃくりの名残りには中央値と同じく強く、
 * ビブラートは（周期を跨ぐほど長い音なら）真ん中に寄る。中央値だと揺れの端に引っ張られる。
 */
const centerOf = (xs: number[]): number => {
	if (xs.length < 5) return median(xs);
	const s = [...xs].sort((a, b) => a - b);
	const k = Math.floor(s.length * 0.2);
	const mid = s.slice(k, s.length - k);
	return mid.reduce((a, b) => a + b, 0) / mid.length;
};

/**
 * 時間順の高さの列の代表値。頭の、代表値から SCOOP_TRIM（半音）より離れた続き（しゃくり・ずり上げの
 * 名残り）を落としてから {@link centerOf} を取る。速い曲の短い音ではしゃくりが音の大きな割合を占める。
 */
const SCOOP_TRIM = 0.25;
const noteCenter = (xs: number[]): number => {
	if (xs.length === 0) return Number.NaN;
	// 残りの中央値から離れた頭を落とし、中央値を測り直す（落とすものが無くなるまで）
	let k = 0;
	for (;;) {
		const ref = median(xs.slice(k));
		let j = k;
		while (j < xs.length - 1 && Math.abs(xs[j] - ref) > SCOOP_TRIM) j++;
		if (j === k) break;
		k = j;
	}
	return centerOf(xs.slice(k));
};

/**
 * YIN で音高を求める。モノラルの PCM（-1〜1）を受ける。
 * オクターブ誤り（前後と 12 半音ずれた単発のフレーム）は近傍の中央値に寄せて直す。
 */
export const detectPitch = (
	samples: Float32Array,
	sampleRate: number,
	options: DetectPitchOptions = {},
): PitchFrame[] => {
	const minHz = options.minHz ?? 65;
	const maxHz = options.maxHz ?? 1000;
	const hop = options.hop ?? 0.01;
	const threshold = options.threshold ?? 0.2;
	const silenceRatio = options.silenceRatio ?? 0.06;

	const factor = Math.max(1, Math.floor(sampleRate / TARGET_RATE));
	const x = decimate(samples, factor);
	const sr = sampleRate / factor;
	const maxTau = Math.min(Math.ceil(sr / minHz), 2048);
	const minTau = Math.max(2, Math.floor(sr / maxHz));
	const win = Math.max(maxTau + 2, Math.round(sr * 0.032));
	const hopN = Math.max(1, Math.round(sr * hop));
	const d = new Float32Array(maxTau + 1);

	const raw: { time: number; midi: number | null; rms: number }[] = [];
	for (let start = 0; start + win + maxTau < x.length; start += hopN) {
		let e = 0;
		for (let i = 0; i < win; i++) e += x[start + i] * x[start + i];
		const rms = Math.sqrt(e / win);

		// 差分関数と累積平均正規化
		d[0] = 1;
		let running = 0;
		let found = -1;
		for (let tau = 1; tau <= maxTau; tau++) {
			let s = 0;
			for (let i = 0; i < win; i++) {
				const diff = x[start + i] - x[start + i + tau];
				s += diff * diff;
			}
			running += s;
			d[tau] = running > 0 ? (s * tau) / running : 1;
		}
		for (let tau = minTau; tau <= maxTau; tau++) {
			if (d[tau] < threshold) {
				while (tau + 1 <= maxTau && d[tau + 1] < d[tau]) tau++;
				found = tau;
				break;
			}
		}
		let midi: number | null = null;
		if (found > 0) {
			// 放物線補間
			const a = d[found - 1];
			const b = d[found];
			const c = found + 1 <= maxTau ? d[found + 1] : b;
			const den = a - 2 * b + c;
			const t = den !== 0 ? found + (a - c) / (2 * den) : found;
			const hz = sr / t;
			if (hz >= minHz && hz <= maxHz) midi = 69 + 12 * Math.log2(hz / 440);
		}
		raw.push({ time: (start + win / 2) / sr, midi, rms });
	}

	const maxRms = raw.reduce((m, f) => Math.max(m, f.rms), 0);
	const gate = Math.max(maxRms * silenceRatio, 1e-4);
	const frames: PitchFrame[] = raw.map((f) => ({
		time: f.time,
		midi: f.rms >= gate ? f.midi : null,
		rms: f.rms,
	}));

	// オクターブ誤りの修正: 近傍 ±7 フレームの声の中央値から 9 半音以上離れたら 12 の倍数で寄せる
	const R = 7;
	const fixed = frames.map((f, i) => {
		if (f.midi === null) return f;
		const near: number[] = [];
		for (
			let k = Math.max(0, i - R);
			k <= Math.min(frames.length - 1, i + R);
			k++
		) {
			const m = frames[k].midi;
			if (m !== null) near.push(m);
		}
		if (near.length < 5) return f;
		const med = median(near);
		const diff = f.midi - med;
		if (Math.abs(diff) < 9) return f;
		return { ...f, midi: f.midi - 12 * Math.round(diff / 12) };
	});
	return fixed;
};

/** 採譜結果の1音（格子単位ではなく dtm のステップ単位）。 */
export type HumNote = {
	/** 曲頭（1小節目の頭）からのステップ（1拍 = 48）。 */
	startStep: number;
	durationSteps: number;
	/** 高さ（units）。音律の段に丸めた厳密な値。省略時は midi から作る。 */
	pitchUnits?: Units;
	/** MIDI ノート番号。12平均律なら整数、微分音なら小数（pitchUnits と同じ高さ）。 */
	midi: number;
};

/** 高さの丸め方（{@link segmentHum}・{@link quantizeHumNotes} 共通）。 */
export type HumTuningOptions = {
	/** 音律（`#edo=` と同じ。12・16・17・19・22・24・31…・`"bp"`）。既定 12 */
	edo?: Edo;
	/** 移調（半音。小数可）。丸める前に足す。既定 0 */
	transpose?: number;
	/**
	 * 歌い手の基準の高さのずれ（セント）。正なら「高めに歌っている」ので、その分を引いてから丸める。
	 * {@link estimateTuningOffset} で見積もれる。既定 0
	 */
	centsOffset?: number;
};

/** 小数の MIDI ノート番号を音律の段へ丸める。 */
export const snapHumPitch = (
	midi: number,
	options: HumTuningOptions = {},
): { pitchUnits: Units; midi: number } => {
	const m = midi + (options.transpose ?? 0) - (options.centsOffset ?? 0) / 100;
	const pitchUnits = snapToTuning(midiToUnits(m), options.edo ?? DEFAULT_EDO);
	return { pitchUnits, midi: unitsToMidi(pitchUnits) };
};

/** その音律の1段が何半音か（12平均律は 1、31平均律は約 0.387）。 */
export const stepSemitones = (edo: Edo = DEFAULT_EDO): number =>
	tuningOf(edo).stepUnits / UNITS_PER_SEMITONE;

/**
 * 歌い手の基準の高さのずれ（セント）を見積もる。声の高さが音律の段からどちらへずれているかの
 * 円周上の平均（段の幅で一周）。段の半分より大きいずれは見分けられない。
 * 微分音を狙って歌った曲では、狙った段そのものとずれの区別がつかないので、主に12平均律向け。
 */
export const estimateTuningOffset = (
	pitches: number[],
	edo: Edo = DEFAULT_EDO,
): number => {
	const step = stepSemitones(edo);
	let c = 0;
	let s = 0;
	for (const p of pitches) {
		const ph = (2 * Math.PI * p) / step;
		c += Math.cos(ph);
		s += Math.sin(ph);
	}
	if (pitches.length === 0 || Math.hypot(c, s) < 1e-9) return 0;
	const off = (Math.atan2(s, c) / (2 * Math.PI)) * step * 100;
	return Math.round(off * 10) / 10;
};

export type SegmentOptions = HumTuningOptions & {
	bpm: number;
	/** 1小節目の頭が録音の何秒目か（カウントインの後。遅延補正込み）。 */
	startTime: number;
	/** 格子の細かさ（1小節を何分割するか）。8・12（3連8分）・16・24（3連16分）。既定 16 */
	grid?: number;
	/** 1小節の拍数。既定 4 */
	beatsPerBar?: number;
	/** 1マスだけのしゃくり（マスが 100ms 未満か、200ms 未満でマスの中の高さが滑っている）を次の音へまとめる。既定 true */
	smooth?: boolean;
	/** 同じ高さの言い直しとみなす音量の立ち上がりの比。既定 1.8 */
	onsetRatio?: number;
};

/** マスを格子点のどれだけ手前（マスに対する比）から測るか。 */
const EARLY = 0.2;
/** 高さを測り始める位置（マスの頭からの比）。格子点の 0.2 マス後ろ。 */
const STABLE_FROM = 0.4;
/**
 * 立ち上がりの無いまま高さが変わったとみなす最小の幅（半音）。ビブラートの揺れがマスの中央値に
 * 残る分より大きくする。12平均律では段の半分（0.5）の方が広いので効かない。
 * 31平均律などでは、息継ぎ無しに1段だけ動く音はつながって1音になる（言い直せば分かれる）。
 */
const VIBRATO_SEMITONES = 0.4;
/** 1マスだけ前の音から外れた音をビブラートとみなす幅（半音）。 */
const VIBRATO_MERGE = 0.75;
/** マスの中でこれだけ（半音）動いていたら滑りとみなす。 */
const GLIDE_SEMITONES = 0.6;

type Cell = {
	/** 声のあるフレームの中央値（小数 MIDI）。声が無ければ null */
	pitch: number | null;
	/** 声のあるフレームの高さ（まとめ直し用） */
	voiced: number[];
	/** マスの頭に音量の立ち上がりがあるか */
	onset: boolean;
	/** マスの中で高さが滑っている（しゃくり・ずり上げの途中） */
	glide: boolean;
};

/**
 * 格子に吸着させて音符にする。
 */
export const segmentHum = (
	frames: PitchFrame[],
	options: SegmentOptions,
): HumNote[] => {
	const grid = options.grid ?? 16;
	const beatsPerBar = options.beatsPerBar ?? 4;
	const smooth = options.smooth ?? true;
	const onsetRatio = options.onsetRatio ?? 1.8;
	// 同じ音とみなす幅: 音律の1段の半分（12平均律なら半音の半分）。ただし細かい音律でも
	// ビブラートの揺れ（マスの中央値で残る分）で音が割れないよう、VIBRATO_SEMITONES より狭くはしない
	const sameWithin = Math.max(
		stepSemitones(options.edo) / 2,
		VIBRATO_SEMITONES,
	);
	const stepsPerBar = STEPS_PER_BEAT * beatsPerBar;
	// 格子は「4/4 の1小節を grid 分割」を音価として扱う（3/4 でも 16 なら16分音符）
	const cellSteps = DEFAULT_STEPS_PER_BAR / grid;
	const secPerStep = 60 / options.bpm / STEPS_PER_BEAT;
	const cellSec = cellSteps * secPerStep;
	if (frames.length === 0) return [];
	const hop = frames.length > 1 ? frames[1].time - frames[0].time : 0.01;
	const lastTime = frames[frames.length - 1].time;
	const nCells = Math.floor((lastTime - options.startTime) / cellSec);
	if (nCells <= 0) return [];

	const frameIndex = (t: number): number =>
		Math.max(
			0,
			Math.min(frames.length, Math.round((t - frames[0].time) / hop)),
		);

	const cells: Cell[] = [];
	for (let c = 0; c < nCells; c++) {
		// マスは格子点の少し手前から測る（歌い出しが早めになる癖と、マス内の後半＝音の終わりの
		// 息継ぎを両方吸収する。半マス手前にすると前の音と半分ずつ混ざる）
		const t0 = options.startTime + (c - EARLY) * cellSec;
		const t1 = t0 + cellSec;
		const i0 = frameIndex(t0);
		const i1 = frameIndex(t1);
		// 声の有無はマス全体で、高さはマスの後ろ寄り（しゃくりの後の安定した部分）で決める
		const iStable = frameIndex(t0 + STABLE_FROM * cellSec);
		const voiced: number[] = [];
		let n = 0;
		let nVoiced = 0;
		for (let i = i0; i < i1; i++) {
			n++;
			const m = frames[i].midi;
			if (m === null) continue;
			nVoiced++;
			if (i >= iStable) voiced.push(m);
		}
		const pitch =
			n > 0 && nVoiced / n >= 0.5 && voiced.length > 0
				? noteCenter(voiced)
				: null;
		// 立ち上がり: 格子点のまわりの谷（-0.4〜+0.1 マス）の最小音量に対して、
		// その後（-0.1〜+0.5 マス）の最大音量が onsetRatio 倍以上か。
		// 言い直しの息継ぎは格子点の直前〜直後に来るので、谷はそこを挟んで探す。
		const grid0 = options.startTime + c * cellSec;
		const f0 = frameIndex(grid0 - 0.4 * cellSec);
		const f1 = frameIndex(grid0 + 0.1 * cellSec);
		const p0 = frameIndex(grid0 - 0.1 * cellSec);
		const p1 = frameIndex(grid0 + 0.5 * cellSec);
		let floor = Number.POSITIVE_INFINITY;
		let floorAt = f0;
		for (let i = f0; i < f1 && i < frames.length; i++) {
			if (frames[i].rms < floor) {
				floor = frames[i].rms;
				floorAt = i;
			}
		}
		let peak = 0;
		for (let i = Math.max(p0, floorAt); i < p1 && i < frames.length; i++)
			peak = Math.max(peak, frames[i].rms);
		const onset = Number.isFinite(floor) && peak > floor * onsetRatio;
		// 滑り: 声のあるフレームの前寄り1/3と後ろ寄り1/3の中央値の差
		let glide = false;
		const all: number[] = [];
		for (let i = i0; i < i1; i++) {
			const m = frames[i].midi;
			if (m !== null) all.push(m);
		}
		if (all.length >= 6) {
			const k = Math.floor(all.length / 3);
			glide =
				Math.abs(median(all.slice(-k)) - median(all.slice(0, k))) >=
				GLIDE_SEMITONES;
		}
		cells.push({ pitch, voiced, onset, glide });
	}

	// 同じ高さのマスをまとめる
	type Run = { start: number; len: number; voiced: number[]; pitch: number };
	const runs: Run[] = [];
	let cur: Run | null = null;
	for (let c = 0; c < cells.length; c++) {
		const cell = cells[c];
		if (cell.pitch === null) {
			cur = null;
			continue;
		}
		if (
			cur &&
			Math.abs(cell.pitch - cur.pitch) < sameWithin &&
			!cell.onset &&
			// 1音は1小節（付点全音符は綴れるが、拍頭から歌い直しの区別がつかない）まで
			(cur.len + 1) * cellSteps <= stepsPerBar
		) {
			cur.len++;
			cur.voiced.push(...cell.voiced);
			cur.pitch = noteCenter(cur.voiced);
			continue;
		}
		cur = { start: c, len: 1, voiced: [...cell.voiced], pitch: cell.pitch };
		runs.push(cur);
	}

	// 細かい音律（段が半音より狭い）では、立ち上がりの無い1マスだけの小さな上下（VIBRATO_MERGE 未満）は
	// ビブラートの山・谷がマスに残ったものとして前の音へ戻す。12平均律では sameWithin（0.5）で既に
	// つながっているので、この幅で別れた音は無い（E→F→E の半音の往復は残る）。
	for (let i = 1; i < runs.length; i++) {
		const r = runs[i];
		const prev = runs[i - 1];
		if (
			r.len === 1 &&
			!cells[r.start].onset &&
			prev.start + prev.len === r.start &&
			Math.abs(r.pitch - prev.pitch) < VIBRATO_MERGE &&
			(prev.len + 1) * cellSteps <= stepsPerBar
		) {
			prev.len++;
			runs.splice(i, 1);
			// 揺れの後に同じ高さへ戻っていれば、そこも同じ音
			const next = runs[i];
			if (
				next &&
				next.start === prev.start + prev.len &&
				!cells[next.start].onset &&
				Math.abs(next.pitch - prev.pitch) < sameWithin &&
				(prev.len + next.len) * cellSteps <= stepsPerBar
			) {
				prev.len += next.len;
				prev.voiced.push(...next.voiced);
				prev.pitch = noteCenter(prev.voiced);
				runs.splice(i, 1);
			}
			i--;
		}
	}

	// 1マスだけの音が「マスが 100ms 未満」か「マスが 200ms 未満で、中で高さが滑っている」なら、しゃくりが
	// マスに収まりきらずに出た音なので、すぐ後に続く近い高さの音へ吸収する。
	// ビブラートはマスの中央値で消えているので、ここでは扱わない（E→F→E のような
	// 隣の音への1マスの往復は、滑っていなければ本物の音として残す）。
	if (smooth) {
		for (let i = 0; i + 1 < runs.length; i++) {
			const r = runs[i];
			const next = runs[i + 1];
			if (
				r.len === 1 &&
				(cellSec < 0.1 || (cellSec < 0.2 && cells[r.start].glide)) &&
				next.start === r.start + 1 &&
				next.len >= (cellSec < 0.1 ? 2 : 1) &&
				!cells[next.start].onset &&
				Math.abs(next.pitch - r.pitch) <= 2.25
			) {
				next.start = r.start;
				next.len++;
				runs.splice(i, 1);
				i--;
			}
		}
	}

	return runs.map((r) => ({
		startStep: r.start * cellSteps,
		durationSteps: r.len * cellSteps,
		...snapHumPitch(r.pitch, options),
	}));
};

/** 声の立ち上がり（音量が直前の 2.2 倍以上に上がった、声のあるフレーム）の時刻。80ms 以内は1つにまとめる。 */
export const detectOnsets = (frames: PitchFrame[]): number[] => {
	const onsets: number[] = [];
	for (let i = 3; i < frames.length; i++) {
		const before = Math.min(frames[i - 3].rms, frames[i - 2].rms);
		if (
			frames[i].midi !== null &&
			frames[i].rms > before * 2.2 &&
			frames[i].rms > 1e-3
		) {
			if (
				onsets.length === 0 ||
				frames[i].time - onsets[onsets.length - 1] > 0.08
			)
				onsets.push(frames[i].time);
		}
	}
	return onsets;
};

/**
 * 立ち上がりの時刻と格子（8分）のずれから、遅れ（秒）を見積もる。
 * 正の値は「録音が遅れている」＝ startTime にその分を足すと合う。
 *
 * 探す幅は既定で 8分音符の 0.45 倍（最大 250ms）まで。それより広いと、まるまる 8分ずれた所でも
 * 同じだけよく乗ってしまい区別できない。大きな遅れ（Bluetooth のイヤホンなど）は先に較正で埋めておく。
 */
export const estimateLatencyFromOnsets = (
	onsets: number[],
	bpm: number,
	startTime: number,
	range?: number,
): number => {
	const period = 60 / bpm / 2;
	const r = range ?? Math.min(0.25, period * 0.45);
	const after = onsets.filter((t) => t > startTime - r);
	if (after.length < 3) return 0;
	let best = 0;
	let bestScore = Number.NEGATIVE_INFINITY;
	for (let off = -r; off <= r + 1e-9; off += 0.005) {
		let score = 0;
		for (const t of after) {
			const ph = (t - startTime - off) / period;
			const dist = (ph - Math.round(ph)) * period;
			score += Math.exp(-(dist * dist) / (2 * 0.025 * 0.025));
		}
		// 補正なしを僅かに優先（同点なら小さい補正）
		score -= Math.abs(off) * 0.5;
		if (score > bestScore) {
			bestScore = score;
			best = off;
		}
	}
	return Math.round(best * 1000) / 1000;
};

/** 音高フレームから遅れを見積もる（{@link detectOnsets} → {@link estimateLatencyFromOnsets}）。 */
export const estimateLatency = (
	frames: PitchFrame[],
	bpm: number,
	startTime: number,
	range?: number,
): number =>
	estimateLatencyFromOnsets(detectOnsets(frames), bpm, startTime, range);

/** 音符の頭と立ち上がりを同じとみなす幅（秒）。 */
const ONSET_NEAR = 0.08;

export type RefineRawNotesOptions = {
	/**
	 * 音の高さも声の高さ（フレーム）で測り直す。音符を出すモデルの多くは整数の高さしか出さないので、
	 * 微分音で採譜するときに使う。測り直した高さがモデルの高さから 0.75 半音より離れたら（声の高さの
	 * 取り違えとみなして）モデルの高さを残す。既定 false
	 */
	pitch?: boolean;
};

/**
 * モデルが出した音符（秒）を、声の高さのフレーム（{@link detectPitch} など）で整える。
 *
 * - 頭: 音符の頭から ±80ms 以内に声の立ち上がり（{@link detectOnsets}）があればそこへ、無ければ頭が声の無いところ
 *   （息継ぎ）にあるときだけ最初に声が出たフレームまで下げる。
 *   ROSVOT のように音符を隙間なく並べるモデルは、息継ぎを次の音の頭に含めるので、そのままだと
 *   頭が早く出て遅れの見積もりと格子への丸めがずれる。
 * - 終わり: 最後に声があったフレームの後で切る（余韻・残響まで音符に含めるモデルがある）。
 * - 高さ: options.pitch のとき（{@link RefineRawNotesOptions.pitch}）。
 *
 * 音符の中に声のフレームが無ければ、その音符は触らない。
 */
export const refineRawNotes = (
	raw: RawHumNote[],
	frames: PitchFrame[],
	options: RefineRawNotesOptions = {},
): RawHumNote[] => {
	if (frames.length === 0) return raw.map((n) => ({ ...n }));
	const onsets = detectOnsets(frames);
	const t0 = frames[0].time;
	const hop = frames.length > 1 ? frames[1].time - t0 : 0.01;
	return raw.map((n) => {
		const i0 = Math.max(0, Math.ceil((n.start - t0) / hop));
		const i1 = Math.min(frames.length, Math.ceil((n.end - t0) / hop));
		let first = -1;
		let last = -1;
		const pitches: number[] = [];
		for (let i = i0; i < i1; i++) {
			const m = frames[i].midi;
			if (m === null) continue;
			if (first < 0) first = i;
			last = i;
			pitches.push(m);
		}
		if (first < 0) return { ...n };
		// 頭: 近くに声の立ち上がりがあればそこ。無ければ、頭が声の無いところにあるときだけ最初に声が出た所へ
		let near: number | null = null;
		for (const t of onsets)
			if (
				Math.abs(t - n.start) <= ONSET_NEAR &&
				t < n.end &&
				(near === null || Math.abs(t - n.start) < Math.abs(near - n.start))
			)
				near = t;
		const start = near ?? Math.max(n.start, frames[first].time);
		const end = Math.max(start, Math.min(n.end, frames[last].time + hop));
		let midi = n.midi;
		if (options.pitch) {
			const c = noteCenter(pitches);
			if (Math.abs(c - n.midi) <= 0.75) midi = c;
		}
		return { start, end, midi };
	});
};

export type QuantizeNotesOptions = HumTuningOptions & {
	bpm: number;
	/** 1小節目の頭が録音の何秒目か（遅れの補正込み）。 */
	startTime: number;
	/** 格子（1小節を何分割するか）。既定 16 */
	grid?: number;
	/** 1小節の拍数。既定 4 */
	beatsPerBar?: number;
	/** これ（マスに対する比）より短い音は捨てる。既定 0.35 */
	minLength?: number;
	/**
	 * 同じ高さで隙間がこれ（秒）以下の音をつなぐ。既定 0.03。0 でつながない。
	 * Basic Pitch などはビブラートで1音を隙間なく細切れにするので、それを1音へ戻す
	 * （言い直しは息継ぎの隙間が空くので残る）。
	 */
	joinGap?: number;
	/**
	 * 声の立ち上がりの時刻（{@link detectOnsets}）。渡すと、音符の頭から ±ONSET_NEAR 秒以内に立ち上がりがあるとき
	 * （同じ高さの言い直し）は joinGap でつながない。隙間なく音符を並べるモデル（ROSVOT など）の言い直しを残す。
	 */
	onsets?: number[];
};

/**
 * モデルが出した音符を格子に吸着させ、単旋律にする。
 *
 * 同じ高さで隙間の無い細切れをつないでから（joinGap）、頭と終わりをそれぞれ最寄りの格子点へ丸め（頭は 0.2 マス早めに歌う癖を見込む）、
 * 長さが 0 マスになったものは1マスにする。同じマスで始まる音は長い方を残し、
 * 次の音の頭で前の音を切る。1音は最長1小節。
 */
export const quantizeHumNotes = (
	raw: RawHumNote[],
	options: QuantizeNotesOptions,
): HumNote[] => {
	const grid = options.grid ?? 16;
	const beatsPerBar = options.beatsPerBar ?? 4;
	const minLength = options.minLength ?? 0.35;
	const stepsPerBar = STEPS_PER_BEAT * beatsPerBar;
	const cellSteps = DEFAULT_STEPS_PER_BAR / grid;
	const cellSec = cellSteps * (60 / options.bpm / STEPS_PER_BEAT);
	const maxCells = Math.max(1, Math.floor(stepsPerBar / cellSteps));

	const joinGap = options.joinGap ?? 0.03;
	const snapped = (m: number) => snapHumPitch(m, options).pitchUnits;
	const joined: RawHumNote[] = [];
	for (const n of [...raw].sort((a, b) => a.start - b.start)) {
		const last = joined[joined.length - 1];
		if (
			last &&
			joinGap > 0 &&
			snapped(last.midi) === snapped(n.midi) &&
			n.start - last.end <= joinGap &&
			n.start >= last.start &&
			!options.onsets?.some((t) => Math.abs(t - n.start) <= ONSET_NEAR)
		) {
			last.end = Math.max(last.end, n.end);
			continue;
		}
		joined.push({ ...n });
	}

	type Q = { start: number; len: number; raw: number; dur: number };
	const byStart = new Map<number, Q>();
	for (const n of joined) {
		const dur = n.end - n.start;
		if (!(dur >= minLength * cellSec)) continue;
		const a = Math.round((n.start - options.startTime) / cellSec + EARLY);
		const b = Math.round((n.end - options.startTime) / cellSec);
		if (a < 0) continue;
		const len = Math.min(maxCells, Math.max(1, b - a));
		const q: Q = { start: a, len, raw: n.midi, dur };
		const prev = byStart.get(a);
		if (!prev || prev.dur < dur) byStart.set(a, q);
	}
	const qs = [...byStart.values()].sort((x, y) => x.start - y.start);
	for (let i = 0; i + 1 < qs.length; i++)
		qs[i].len = Math.min(qs[i].len, qs[i + 1].start - qs[i].start);
	return qs.map((q) => ({
		startStep: q.start * cellSteps,
		durationSteps: q.len * cellSteps,
		...snapHumPitch(q.raw, options),
	}));
};

const toNotes = (notes: HumNote[]): Note[] =>
	notes.map((n, i) => ({
		id: i,
		startStep: n.startStep,
		durationSteps: n.durationSteps,
		pitchUnits: n.pitchUnits ?? midiToUnits(n.midi),
	}));

export type HumToMMLOptions = {
	bpm: number;
	/** 1小節の拍数。既定 4 */
	beatsPerBar?: number;
	/** トラック音量。既定 100 */
	volume?: number;
	/** 曲全体の楽器プリセット（`#inst=`）。省略時は書かない */
	inst?: string;
	/** 音律（`#edo=`）。12 以外なら宣言を書き、その音律の綴りで書く。既定 12 */
	edo?: Edo;
};

/**
 * dtm の MML にする。DAW の書き出しと同じく「宣言行; @0 …; #end;」の並び。
 */
export const humToMML = (
	notes: HumNote[],
	options: HumToMMLOptions,
): string => {
	const beatsPerBar = options.beatsPerBar ?? 4;
	const edo = options.edo ?? DEFAULT_EDO;
	const config = {
		edo,
		stepsPerBar: STEPS_PER_BEAT * beatsPerBar,
		keyCount: KEY_COUNT,
		pitchRangeStart: PITCH_RANGE_START,
		keyHeight: 20,
		stepWidth: 4,
	};
	const core = new MMLCore(
		{ onMMLGenerated: () => {}, onNotesChanged: () => {} },
		options.volume ?? 100,
		() => config,
	);
	const bpm = Math.round(options.bpm);
	const body = core
		.getMMLFromNotes(toNotes(notes), bpm, options.volume ?? 100)
		.trim();
	const meta: string[] = [];
	if (options.inst) meta.push(`#inst=${options.inst}`);
	if (edo !== DEFAULT_EDO) meta.push(`#edo=${edo}`);
	return [meta.join(" "), `@0 ${body}`, MML_END_MARKER]
		.filter((s) => s.length > 0)
		.join(";\n");
};

/** 標準 MIDI ファイル（.mid）にする。 */
export const humToMidi = (
	notes: HumNote[],
	options: { bpm: number; beatsPerBar?: number; program?: number },
): Blob =>
	exportMIDI({
		tracks: [{ notes: toNotes(notes), volume: 100, program: options.program }],
		bpm: options.bpm,
		stepsPerBar: STEPS_PER_BEAT * (options.beatsPerBar ?? 4),
	});

/** 録音から音符まで一度に。 */
export const transcribeHum = (
	samples: Float32Array,
	sampleRate: number,
	options: SegmentOptions & DetectPitchOptions,
): { frames: PitchFrame[]; notes: HumNote[] } => {
	const frames = detectPitch(samples, sampleRate, options);
	return { frames, notes: segmentHum(frames, options) };
};
