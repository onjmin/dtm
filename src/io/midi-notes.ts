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
		kind: "on" | "off" | "tempo";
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
			} else {
				p += 2;
			}
		}
	}
	// 同じ tick ではテンポ → 消音 → 発音の順に処理する
	const order = { tempo: 0, off: 1, on: 2 };
	events.sort((a, b) => a.tick - b.tick || order[a.kind] - order[b.kind]);
	let usPerQuarter = 500000;
	let lastTick = 0;
	let sec = 0;
	const open = new Map<string, number>();
	const notes: RawHumNote[] = [];
	for (const e of events) {
		sec += ((e.tick - lastTick) * usPerQuarter) / 1e6 / division;
		lastTick = e.tick;
		if (e.kind === "tempo") {
			usPerQuarter = e.v;
			continue;
		}
		if (e.ch === 9) continue;
		const k = `${e.ch}:${e.key}`;
		const started = open.get(k);
		if (started !== undefined) {
			if (sec > started) notes.push({ start: started, end: sec, midi: e.key });
			open.delete(k);
		}
		if (e.kind === "on") open.set(k, sec);
	}
	return notes.sort((a, b) => a.start - b.start);
};
