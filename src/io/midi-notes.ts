/**
 * 標準 MIDI ファイルを「秒の音符」にする小さな読み取り（hum2midi 用）。
 * 依存を持たないので、Node の中継サーバー（scripts/misc/hum2midi-server.ts）からも読める。
 */

/** 音符を出すモデル（Basic Pitch・SOME・GAME・ROSVOT など）の1音。時刻は録音の先頭からの秒。 */
export type RawHumNote = {
	start: number;
	end: number;
	/** MIDI ノート番号（小数可） */
	midi: number;
};

/**
 * 標準 MIDI ファイル（.mid）から音符を秒で取り出す（テンポの変化を反映、ドラムの ch10 は除く）。
 * ピッチベンド（感度は RPN 0,0、既定 ±2 半音）を読み、音の高さは鳴っている間のベンドの平均を足した小数にする
 * （微分音の MIDI・Basic Pitch のベンド付きの出力も読める）。
 * 音符を出すモデル（Basic Pitch・SOME・GAME・ROSVOT など）の出力を {@link quantizeHumNotes} へ渡す用。
 */
export const midiFileToRawNotes = (bytes: Uint8Array): RawHumNote[] => {
	const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
	const str = (o: number) => String.fromCharCode(...bytes.subarray(o, o + 4));
	if (bytes.length < 14 || str(0) !== "MThd")
		throw new Error("MIDI ファイルではありません");
	const headLen = view.getUint32(4);
	const nTracks = view.getUint16(10);
	const division = view.getUint16(12);
	if (division & 0x8000) throw new Error("SMPTE 時間の MIDI には未対応です");

	type Ev = {
		tick: number;
		kind: "on" | "off" | "tempo" | "cc" | "bend";
		key: number;
		ch: number;
		v: number;
	};
	const events: Ev[] = [];
	let pos = 8 + headLen;
	for (let t = 0; t < nTracks && pos + 8 <= bytes.length; t++) {
		if (str(pos) !== "MTrk") break;
		const len = view.getUint32(pos + 4);
		let p = pos + 8;
		const end = Math.min(bytes.length, p + len);
		pos = p + len;
		let tick = 0;
		let status = 0;
		const vlq = (): number => {
			let v = 0;
			for (let k = 0; k < 4 && p < end; k++) {
				const b = bytes[p++];
				v = (v << 7) | (b & 0x7f);
				if (!(b & 0x80)) break;
			}
			return v;
		};
		while (p < end) {
			tick += vlq();
			let b = bytes[p];
			if (b & 0x80) {
				status = b;
				p++;
			} else b = status; // ランニングステータス
			const type = status & 0xf0;
			const ch = status & 0x0f;
			if (status === 0xff) {
				const meta = bytes[p++];
				const l = vlq();
				if (meta === 0x51 && l === 3)
					events.push({
						tick,
						kind: "tempo",
						key: 0,
						ch: 0,
						v: (bytes[p] << 16) | (bytes[p + 1] << 8) | bytes[p + 2],
					});
				p += l;
				if (meta === 0x2f) break;
			} else if (status === 0xf0 || status === 0xf7) {
				p += vlq();
			} else if (type === 0x80 || type === 0x90) {
				const key = bytes[p++];
				const vel = bytes[p++];
				events.push({
					tick,
					kind: type === 0x90 && vel > 0 ? "on" : "off",
					key,
					ch,
					v: vel,
				});
			} else if (type === 0xc0 || type === 0xd0) {
				p += 1;
			} else if (type === 0xe0) {
				const v = (bytes[p] | (bytes[p + 1] << 7)) - 8192;
				p += 2;
				events.push({ tick, kind: "bend", key: 0, ch, v });
			} else if (type === 0xb0) {
				events.push({ tick, kind: "cc", key: bytes[p], ch, v: bytes[p + 1] });
				p += 2;
			} else {
				p += 2;
			}
		}
	}
	// 同じ tick ではテンポ → 設定（CC・ベンド）→ 消音 → 発音の順に処理する
	const order = { tempo: 0, cc: 1, bend: 2, off: 3, on: 4 };
	events.sort((a, b) => a.tick - b.tick || order[a.kind] - order[b.kind]);
	let usPerQuarter = 500000;
	let lastTick = 0;
	let sec = 0;
	// チャンネルごとのピッチベンド（半音）と、その感度（RPN 0,0。既定 ±2 半音）
	const bend = new Array(16).fill(0);
	const range = new Array(16).fill(2);
	const rpn = Array.from({ length: 16 }, () => [127, 127]);
	/** 鳴っている音。高さはベンドを時間で重みづけた平均（ビブラートを均す） */
	type Open = {
		start: number;
		key: number;
		ch: number;
		lastT: number;
		acc: number;
	};
	const open = new Map<string, Open>();
	const settle = (o: Open) => {
		o.acc += bend[o.ch] * (sec - o.lastT);
		o.lastT = sec;
	};
	const notes: RawHumNote[] = [];
	for (const e of events) {
		sec += ((e.tick - lastTick) * usPerQuarter) / 1e6 / division;
		lastTick = e.tick;
		if (e.kind === "tempo") {
			usPerQuarter = e.v;
			continue;
		}
		if (e.ch === 9) continue;
		if (e.kind === "cc") {
			if (e.key === 101) rpn[e.ch][0] = e.v;
			else if (e.key === 100) rpn[e.ch][1] = e.v;
			else if (e.key === 6 && rpn[e.ch][0] === 0 && rpn[e.ch][1] === 0)
				range[e.ch] = e.v;
			else if (e.key === 38 && rpn[e.ch][0] === 0 && rpn[e.ch][1] === 0)
				range[e.ch] = Math.floor(range[e.ch]) + e.v / 100;
			continue;
		}
		if (e.kind === "bend") {
			for (const o of open.values()) if (o.ch === e.ch) settle(o);
			bend[e.ch] = (e.v / 8192) * range[e.ch];
			continue;
		}
		const k = `${e.ch}:${e.key}`;
		const o = open.get(k);
		if (o) {
			settle(o);
			const dur = sec - o.start;
			if (dur > 0)
				notes.push({ start: o.start, end: sec, midi: o.key + o.acc / dur });
			open.delete(k);
		}
		if (e.kind === "on")
			open.set(k, { start: sec, key: e.key, ch: e.ch, lastT: sec, acc: 0 });
	}
	return notes.sort((a, b) => a.start - b.start);
};

const NOTE_LETTER: Record<string, number> = {
	c: 0,
	d: 2,
	e: 4,
	f: 5,
	g: 7,
	a: 9,
	b: 11,
};

/**
 * 高さの表記を小数の MIDI ノート番号にする。数（`60.27`）か、音名（`C4`・`C#4+27`・`Eb3-12`。
 * 末尾の ±数はセント、オクターブは C4 = 60）。読めなければ null。
 */
export const parsePitchText = (text: string): number | null => {
	const t = text.trim();
	if (/^-?\d+(\.\d+)?$/.test(t)) return Number(t);
	const m = /^([A-Ga-g])([#♯b♭]*)(-?\d+)([+-]\d+(?:\.\d+)?)?$/.exec(t);
	if (!m) return null;
	let pc = NOTE_LETTER[m[1].toLowerCase()];
	for (const c of m[2]) pc += c === "#" || c === "♯" ? 1 : -1;
	return (Number(m[3]) + 1) * 12 + pc + (m[4] ? Number(m[4]) / 100 : 0);
};

/**
 * 「頭・終わり（秒）・高さ」の表（GAME の `--output-formats csv`・`txt` の書式）を秒の音符にする。
 * csv は見出し `onset,offset,pitch`（列の順は見出しに従う）、txt は見出し無しのタブ区切り「頭 終わり 高さ」。
 * 高さは数でも音名（`C4+10` など）でもよい。MIDI と違って小数の高さがそのまま残るので、微分音の採譜に向く。
 */
export const noteTableToRawNotes = (text: string): RawHumNote[] => {
	const lines = text
		.replace(/^﻿/, "")
		.split(/\r?\n/)
		.map((l) => l.trim())
		.filter((l) => l.length > 0);
	if (lines.length === 0) return [];
	const split = (l: string) => l.split(/[,\t]|\s+/).map((c) => c.trim());
	let cols = { start: 0, end: 1, pitch: 2 };
	const head = split(lines[0]).map((c) => c.toLowerCase());
	const hasHead = head.some(
		(c) => /^[a-z_]+$/.test(c) && parsePitchText(c) === null,
	);
	if (hasHead) {
		const find = (names: string[]) => head.findIndex((c) => names.includes(c));
		cols = {
			// GAME（onset,offset,pitch）と Basic Pitch の --save-note-events（start_time_s,end_time_s,pitch_midi,…）
			start: find(["onset", "start", "begin", "start_time_s", "start_time"]),
			end: find(["offset", "end", "end_time_s", "end_time"]),
			pitch: find(["pitch", "note", "midi", "pitch_midi"]),
		};
		if (cols.start < 0 || cols.end < 0 || cols.pitch < 0)
			throw new Error(`表の見出しが読めません: ${lines[0]}`);
	}
	const notes: RawHumNote[] = [];
	for (const l of lines.slice(hasHead ? 1 : 0)) {
		const c = split(l);
		const start = Number(c[cols.start]);
		const end = Number(c[cols.end]);
		const midi = parsePitchText(c[cols.pitch] ?? "");
		// 休符（rest）や壊れた行は飛ばす
		if (!Number.isFinite(start) || !Number.isFinite(end) || midi === null)
			continue;
		if (end <= start) continue;
		notes.push({ start, end, midi });
	}
	return notes.sort((a, b) => a.start - b.start);
};
