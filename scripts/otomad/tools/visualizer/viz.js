// 白黒のピアノロール型ビジュアライザー。画面は時刻 t だけで決まる（draw(t)）ので、再生にも、1コマずつの書き出し（render.mjs）にも同じ絵が出る。
// 入力: 同じフォルダの song.json {title, midi, audio, fig:{src,cut,w,y}} か、画面から選んだファイル。midi の代わりに midi64（base64）でもよい（.mid を配れない置き場所用）。
{
const $ = (id) => document.getElementById(id), cv = $("cv"), g = cv.getContext("2d"), au = $("au");
const PX = 391, RIGHT = 1306, SPEED = 217, SEMI = 11.6; // 再生線の x、ロールの右端、1秒の幅、半音の高さ
const FIFTHS = ["C", "G", "D", "A", "E", "B", "F♯", "C♯", "G♯", "D♯", "A♯", "F"], place = (pc) => (pc * 7) % 12;
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const S = { title: "", notes: [], tempo: [[0, 120]], c4: 570, dur: 1, L: null, R: null, sr: 44100, fig: null };

// ---- MIDI ----
function parseMidi(buf) {
	const d = new DataView(buf), u8 = new Uint8Array(buf);
	if (d.getUint32(0) !== 0x4d546864) throw new Error("MIDI ファイルではありません");
	const div = d.getUint16(12), raw = [], tempo = [];
	let p = 8 + d.getUint32(4);
	while (p + 8 <= u8.length) {
		const id = d.getUint32(p), end = p + 8 + d.getUint32(p + 4);
		p += 8;
		if (id !== 0x4d54726b) { p = end; continue; }
		const vl = () => { let v = 0, b; do { b = u8[p++]; v = v * 128 + (b & 127); } while (b & 128); return v; };
		let tick = 0, st = 0;
		const on = new Map();
		while (p < end) {
			tick += vl();
			if (u8[p] & 128) st = u8[p++];
			if (st === 0xff) {
				const ty = u8[p++], n = vl();
				if (ty === 0x51) tempo.push([tick, (u8[p] << 16) | (u8[p + 1] << 8) | u8[p + 2]]);
				p += n;
			} else if (st === 0xf0 || st === 0xf7) { p += vl(); }
			else {
				const k = st >> 4, ch = st & 15, a = u8[p++], v = k === 12 || k === 13 ? 0 : u8[p++], key = ch * 128 + a;
				if (k === 9 && v) { if (!on.has(key)) on.set(key, []); on.get(key).push(tick); }
				else if (k === 8 || k === 9) { const s = on.get(key)?.shift(); if (s != null && ch !== 9) raw.push([s, tick, a]); } // 9 = 太鼓は音の高さが無いので外す
			}
		}
		p = end;
	}
	tempo.sort((a, b) => a[0] - b[0]);
	if (!tempo.length || tempo[0][0] > 0) tempo.unshift([0, 500000]);
	const map = []; let sec = 0;
	tempo.forEach(([tk, us], i) => { if (i) sec += ((tk - tempo[i - 1][0]) / div) * tempo[i - 1][1] / 1e6; map.push([tk, us, sec]); });
	const at = (tk) => { let i = map.length - 1; while (i && map[i][0] > tk) i--; return map[i][2] + ((tk - map[i][0]) / div) * map[i][1] / 1e6; };
	const notes = raw.map(([a, b, m]) => ({ a: at(a), b: at(b), m }));
	return { notes, tempo: map.map(([, us, s]) => [s, 6e7 / us]) };
}
function setNotes({ notes, tempo }) {
	notes.sort((x, y) => x.m - y.m || x.a - y.a);
	const out = []; // 同じ高さで同時に鳴る音（重ねた楽器）は1本にまとめる
	for (const n of notes) { const q = out.at(-1); if (q && q.m === n.m && n.a - q.a < 0.04) q.b = Math.max(q.b, n.b); else out.push({ ...n }); }
	const lo = Math.min(...out.map((n) => n.m)), hi = Math.max(...out.map((n) => n.m));
	S.semi = Math.min(SEMI, 806 / Math.max(1, hi - lo));
	S.c4 = clamp(570, 110 + (hi - 60) * S.semi, 916 + (lo - 60) * S.semi);
	S.notes = out.sort((x, y) => x.a - y.a); S.tempo = tempo; S.longest = Math.max(...out.map((n) => n.b - n.a));
	S.dur = Math.max(S.audioDur || 0, ...out.map((n) => n.b));
}

// ---- 音声の解析（FFT） ----
const FF = {};
function fft(N) {
	return FF[N] ??= (() => {
		const re = new Float32Array(N), im = new Float32Array(N), rev = new Uint32Array(N), cs = new Float32Array(N / 2), sn = new Float32Array(N / 2), win = new Float32Array(N), mag = new Float32Array(N / 2), lg = Math.log2(N);
		for (let i = 0; i < N; i++) { rev[i] = (rev[i >> 1] >> 1) | ((i & 1) << (lg - 1)); win[i] = (0.5 - 0.5 * Math.cos((2 * Math.PI * i) / N)) * 2 / N; }
		for (let i = 0; i < N / 2; i++) { cs[i] = Math.cos((2 * Math.PI * i) / N); sn[i] = -Math.sin((2 * Math.PI * i) / N); }
		return (center) => {
			const s = Math.round(center - N / 2);
			for (let i = 0; i < N; i++) { const k = s + i; re[rev[i]] = k >= 0 && k < S.L.length ? (S.L[k] + S.R[k]) * win[i] : 0; }
			im.fill(0);
			for (let h = 1, st = N / 2; h < N; h *= 2, st /= 2) for (let i = 0; i < N; i += 2 * h) for (let j = i, k = 0; j < i + h; j++, k += st) {
				const q = j + h, tr = re[q] * cs[k] - im[q] * sn[k], ti = re[q] * sn[k] + im[q] * cs[k];
				re[q] = re[j] - tr; im[q] = im[j] - ti; re[j] += tr; im[j] += ti;
			}
			for (let i = 0; i < N / 2; i++) mag[i] = Math.hypot(re[i], im[i]);
			return mag;
		};
	})();
}
function band(mag, f0, f1, N) { // f0〜f1 のいちばん強い所（dB）
	const a = (f0 * N) / S.sr, b = (f1 * N) / S.sr;
	if (b - a < 1) { const c = (a + b) / 2, i = Math.floor(c), w = c - i; return 20 * Math.log10((mag[i] || 0) * (1 - w) + (mag[i + 1] || 0) * w + 1e-7); }
	let m = 0; for (let i = Math.ceil(a); i <= b && i < mag.length; i++) if (mag[i] > m) m = mag[i];
	return 20 * Math.log10(m + 1e-7);
}
const ROWS = 36, RPS = 30, NP = 170, hzAt = (u) => 20 * 2 ** ((u * RIGHT - 16) / 144.3), rows = new Map();
function row(i) {
	if (rows.has(i)) return rows.get(i);
	const r = new Float32Array(NP);
	if (i >= 0 && S.L) { const N = 4096, m = fft(N)((i / RPS) * S.sr); for (let k = 0; k < NP; k++) { const f = hzAt(k / (NP - 1)); r[k] = clamp((band(m, f * 0.985, f * 1.015, N) + 3 * Math.log2(f / 1000) + 66) / 54); } }
	rows.set(i, r); if (rows.size > 400) rows.delete(rows.keys().next().value);
	return r;
}

// ---- 絵 ----
const line = (x0, y0, x1, y1, c, w = 2) => { g.strokeStyle = c; g.lineWidth = w; g.beginPath(); g.moveTo(x0, y0); g.lineTo(x1, y1); g.stroke(); };
const gray = (v) => { const n = Math.round(clamp(v) * 255); return `rgb(${n},${n},${n})`; };
function bar(x0, x1, y, h) { const c = h / 2; g.moveTo(x0, y); g.lineTo(x0 + c, y - c); g.lineTo(x1 - c, y - c); g.lineTo(x1, y); g.lineTo(x1 - c, y + c); g.lineTo(x0 + c, y + c); g.closePath(); }
const bpmAt = (t) => { let b = S.tempo[0][1]; for (const [s, v] of S.tempo) if (s <= t) b = v; return b; };

function drawRoll(t) {
	for (let o = -4; o <= 5; o++) { const y = S.c4 - o * 12 * S.semi; if (y > 90 && y < 925) line(0, y, RIGHT, y, o ? "#f0f0f0" : "#d9d9d9"); }
	drawFig();
	const kinds = [[], [], []], t0 = t - PX / SPEED - S.longest, t1 = t + (RIGHT - PX) / SPEED;
	for (const n of S.notes) { if (n.a > t1) break; if (n.a < t0 || n.b < t - PX / SPEED) continue; kinds[n.b <= t ? 0 : n.a <= t ? 2 : 1].push(n); }
	g.save(); g.beginPath(); g.rect(0, 84, RIGHT, 846); g.clip();
	["rgba(0,0,0,.15)", "#3a3a3a", "#000"].forEach((c, k) => {
		g.fillStyle = c; g.beginPath();
		for (const n of kinds[k]) { const x0 = PX + (n.a - t) * SPEED, x1 = Math.max(x0 + 8, PX + (n.b - t) * SPEED - 2); bar(x0, x1, S.c4 - (n.m - 60) * S.semi, k === 2 ? 8 : 7); }
		g.fill();
	});
	g.restore();
	line(PX, 84, PX, 930, "#a8a8a8", 2.5);
	return kinds[2];
}
function drawFig() { // 再生線の後ろから覗く絵。cut = 絵の幅のどこを再生線に合わせるか、w = 絵の幅、y = 上端
	const f = S.fig; if (!f) return;
	const c = S.figCfg ?? { cut: 1, w: Math.min(380, (640 * f.width) / f.height) }, h = (c.w * f.height) / f.width;
	g.save(); g.beginPath(); g.rect(0, 84, PX, 846); g.clip();
	g.drawImage(f, PX - c.cut * c.w, c.y ?? 540 - h / 2, c.w, h);
	g.restore();
}
function sharp(x, y, c) { for (const d of [-2.6, 2.6]) { line(x + d, y - 8.5 - d * 0.4, x + d, y + 8.5 - d * 0.4, c, 1.5); line(x - 5.5, y + d * 1.2 + 1.6, x + 5.5, y + d * 1.2 - 1.6, c, 2.4); } }
const CX = 1625, CY = 507, CR = 261;
function drawCircle(t) {
	line(1317, 80, 1317, 1057, "#f2f2f2");
	g.strokeStyle = "#dedede"; g.lineWidth = 3; g.beginPath(); g.arc(CX, CY, CR, 0, 7); g.stroke();
	const lv = new Array(12).fill(0); // 1 = 鳴っている、鳴り終わると 0.85 秒で薄れる
	for (const n of S.notes) { if (n.a > t) break; const p = place(((n.m % 12) + 12) % 12), v = n.b > t ? 1 : 0.86 * (1 - (t - n.b) / 0.85); if (v > lv[p]) lv[p] = v; }
	const pt = (i, r) => [CX + r * Math.sin((i * Math.PI) / 6), CY - r * Math.cos((i * Math.PI) / 6)];
	// 音の強さの渦: 内側から1周で1オクターブ、並びは外の輪と同じ五度圏
	if (S.L) {
		const N = 8192, mag = fft(N)(t * S.sr), db = [];
		for (let o = 0; o < 5; o++) for (let p = 0; p < 12; p++) { const m = 36 + o * 12 + ((p * 7) % 12), f = 440 * 2 ** ((m - 69) / 12); db.push(band(mag, f * 0.98, f * 1.02, N) + 3 * (m - 60) / 12); }
		const top = Math.max(...db), R = (i) => 34.6 + (28.4 * i) / 12, lev = db.map((d) => (top < -110 ? 0 : clamp(1 + (d - top) / 34)));
		for (let i = 0; i < 60; i++) { const a = pt(i, R(i)), b = pt(i + 1, R(i + 1)); line(...a, ...b, gray(0.86 - 0.5 * ((lev[i] + (lev[i + 1] ?? lev[i])) / 2)), 1.5); }
		for (let i = 0; i < 60; i++) if (lev[i] > 0.06) { const h = 15 * lev[i]; line(...pt(i, R(i) - h), ...pt(i, R(i) + h), "#111", 2.6); }
	}
	const on = lv.map((v, i) => (v === 1 ? i : -1)).filter((i) => i >= 0);
	if (on.length > 1) { g.strokeStyle = "#444"; g.lineWidth = 1.6; g.beginPath(); for (const i of on) g.lineTo(...pt(i, CR)); g.closePath(); g.stroke(); }
	g.textAlign = "center"; g.textBaseline = "middle"; g.font = '300 25px "M PLUS 1",sans-serif';
	lv.forEach((v, i) => {
		const [x, y] = pt(i, CR), lit = v > 0.18;
		g.beginPath(); g.arc(x, y, lit ? 29 : 27.5, 0, 7); g.fillStyle = lit ? gray(1 - v) : "#fff"; g.fill();
		if (!lit) { g.strokeStyle = "#b0b0b0"; g.lineWidth = 3; g.stroke(); }
		g.fillStyle = lit ? "#e8e8e8" : "#b0b0b0"; const [a, b] = FIFTHS[i];
		g.fillText(a, x - (b ? 6 : 0), y + 1); if (b) sharp(x + 10, y - 1, g.fillStyle);
	});
}
function drawSpectrum(t) {
	line(0, 948, RIGHT, 948, "#ececec");
	for (let i = 0; i < 8; i++) line(160 + i * 144.3, 953, 160 + i * 144.3, 1053, "#cfcfcf", 1.5);
	const f = t * RPS, i0 = Math.floor(f), fr = f - i0;
	for (let k = ROWS - 1; k >= 0; k--) {
		const d = (k + fr) / ROWS, r = row(i0 - k), e = 1 - (1 - d) ** 1.15, xl = 306 * d, xr = RIGHT - 285 * d, yl = 1032 - 64 * e, yr = 1043 - 75 * e, amp = 28 * (1 - 0.7 * d);
		g.strokeStyle = gray(0.2 + 0.7 * d ** 0.7); g.lineWidth = 1.5; g.beginPath();
		for (let q = 0; q < NP; q++) { const u = q / (NP - 1), edge = Math.min(1, u * 9, (1 - u) * 6); g[q ? "lineTo" : "moveTo"](xl + (xr - xl) * u, yl + (yr - yl) * u - r[q] * amp * edge); }
		g.stroke();
	}
}
function drawKeys(t, act) {
	line(1317, 948, 1920, 948, "#ececec"); line(1813, 948, 1813, 1057, "#ececec");
	const x = 1334, w = 464, y = 952, h = 60, on = new Set(act.map((n) => n.m % 12)), W = [0, 2, 4, 5, 7, 9, 11], B = [[1, 0.098], [3, 0.241], [6, 0.528], [8, 0.671], [10, 0.816]];
	g.fillStyle = "#fff"; g.fillRect(x, y, w, h);
	W.forEach((p, i) => { if (on.has(p)) { g.fillStyle = "#969696"; g.fillRect(x + (w * i) / 7, y, w / 7, h); } });
	for (let i = 1; i < 7; i++) if (!on.has(W[i - 1]) || !on.has(W[i])) line(x + (w * i) / 7, y, x + (w * i) / 7, y + h, "#a0a0a0");
	for (const [p, u] of B) { g.fillStyle = on.has(p) ? "#a9a9a9" : "#3c3c3c"; g.fillRect(x + w * u, y, w * 0.088, h * 0.59); }
	g.strokeStyle = "#a0a0a0"; g.lineWidth = 2; g.strokeRect(x, y, w, h);
	let lv = 0;
	if (S.L) { const n = Math.round(S.sr * 0.05), s = Math.round(t * S.sr) - n; let e = 0; for (let i = Math.max(0, s); i < Math.min(S.L.length, s + n); i++) e += S.L[i] ** 2 + S.R[i] ** 2; lv = clamp((10 * Math.log10(e / n / 2 + 1e-9) + 36) / 27); }
	for (const [c, k] of [["#e6e6e6", 1], ["#222", lv]]) if (k > 0.01) { g.fillStyle = c; g.beginPath(); g.roundRect(x, 1035, w * k, 10, 4); g.fill(); }
}
function drawScope(t) {
	const x = 1866, y = 1002, r = 47;
	g.strokeStyle = "#eeeeee"; g.lineWidth = 1.5; g.beginPath(); g.arc(x, y, r, 0, 7); g.stroke(); line(x - r, y, x + r, y, "#eee", 1.5); line(x, y - r, x, y + r, "#eee", 1.5);
	g.font = '400 11px "M PLUS 1 Code",monospace'; g.fillStyle = "#bbb"; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText("L", x - 41, y - 38); g.fillText("R", x + 41, y - 38);
	if (!S.L) return;
	const n = 420, st = 3, s = Math.round(t * S.sr) - n * st; let mx = 0.05;
	const P = []; for (let i = 0; i < n; i++) { const k = s + i * st, l = S.L[k] || 0, q = S.R[k] || 0, a = q - l, b = -(l + q); P.push([a, b]); mx = Math.max(mx, Math.hypot(a, b)); }
	g.lineWidth = 1.2; g.lineJoin = "round";
	for (let c = 0; c < 6; c++) { g.strokeStyle = `rgba(0,0,0,${0.12 + 0.15 * c})`; g.beginPath(); for (let i = (c * n) / 6; i < Math.min(n, ((c + 1) * n) / 6 + 1); i++) g.lineTo(x + (P[i][0] / mx) * r, y + (P[i][1] / mx) * r); g.stroke(); }
}
function draw(t) {
	g.setTransform(cv.width / 1920, 0, 0, cv.height / 1080, 0, 0);
	g.fillStyle = "#fff"; g.fillRect(0, 0, 1920, 1080); g.lineJoin = "miter";
	g.textBaseline = "middle"; g.textAlign = "left"; g.fillStyle = "#6a6a6a"; g.font = '300 27px "M PLUS 1",sans-serif'; g.fillText(S.title, 30, 38);
	g.textAlign = "right"; g.fillStyle = "#a0a0a0"; g.font = '400 16px "M PLUS 1 Code",monospace'; g.fillText(`BPM = ${bpmAt(t).toFixed(1)}`, 1890, 39);
	const act = drawRoll(t); drawCircle(t); drawSpectrum(t); drawKeys(t, act); drawScope(t);
}

// ---- 読み込みと再生 ----
async function setAudio(buf) {
	const a = await new OfflineAudioContext(2, 1, 44100).decodeAudioData(buf);
	S.L = a.getChannelData(0); S.R = a.numberOfChannels > 1 ? a.getChannelData(1) : S.L; S.sr = a.sampleRate; S.audioDur = a.duration; S.dur = a.duration; rows.clear();
}
const img = (src) => new Promise((r, j) => { const i = new Image(); i.onload = () => r(i); i.onerror = () => j(new Error("絵を読めませんでした")); i.src = src; });
let clock = 0, last = 0, dirty = true;
const mm = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
function tick(now) {
	const dt = (now - last) / 1000, ct = au.currentTime; last = now;
	if (!au.paused) { clock += dt; const e = ct - clock; clock = Math.abs(e) > 0.08 ? ct : clock + e * 0.06; dirty = true; } else if (clock !== ct) { clock = ct; dirty = true; } // audio の時計は粗いので、間を実時間で埋める
	if (dirty) { draw(clock); $("seek").value = clock; $("time").textContent = `${mm(clock)} / ${mm(S.dur)}`; dirty = false; }
	requestAnimationFrame(tick);
}
const fit = new ResizeObserver(() => { const w = Math.min(1920, Math.round(cv.clientWidth * devicePixelRatio)); if (w && w !== cv.width) { cv.width = w; cv.height = Math.round((w * 9) / 16); dirty = true; } }); // 見えている大きさより細かくは描かない
const toggle = () => (au.paused ? au.play().catch(() => { $("msg").textContent = "音声を再生できませんでした。"; }) : au.pause());
au.onplay = () => { $("play").textContent = "止める"; }; au.onpause = () => { $("play").textContent = "再生"; };
$("play").onclick = toggle; cv.onclick = toggle; $("seek").oninput = (e) => { au.currentTime = +e.target.value; };
$("full").onclick = () => (document.fullscreenElement ? document.exitFullscreen() : $("stage").requestFullscreen?.().catch(() => {}));
addEventListener("keydown", (e) => { if (/^(INPUT|BUTTON)$/.test(e.target.tagName)) return; if (e.code === "Space") { e.preventDefault(); toggle(); } if (e.code === "ArrowRight") au.currentTime += 5; if (e.code === "ArrowLeft") au.currentTime -= 5; });
const pick = (id, fn) => { $(id).onchange = async (e) => { const f = e.target.files[0]; if (!f) return; try { await fn(f); $("seek").max = S.dur; $("msg").textContent = `${f.name} を入れました。`; } catch (x) { $("msg").textContent = `${f.name}: ${x.message}`; } dirty = true; }; };
pick("fm", async (f) => { const m = parseMidi(await f.arrayBuffer()); if (!m.notes.length) throw new Error("音符がありません"); S.title = f.name.replace(/\.midi?$/i, ""); setNotes(m); });
pick("fa", async (f) => { au.pause(); await setAudio(await f.arrayBuffer()); au.src = URL.createObjectURL(f); });
pick("fi", async (f) => { S.fig = await img(URL.createObjectURL(f)); S.figCfg = null; });

window.ready = (async () => {
	const q = new URLSearchParams(location.search), c = await (await fetch("song.json")).json(), ab = async (u) => (await fetch(u)).arrayBuffer();
	S.title = c.title; S.figCfg = c.fig; if (c.fig) S.fig = await img(c.fig.src);
	setNotes(parseMidi(c.midi64 ? Uint8Array.from(atob(c.midi64), (x) => x.charCodeAt(0)).buffer : await ab(c.midi)));
	if (!q.has("render")) { au.src = c.audio; $("seek").max = S.dur; fit.observe(cv); requestAnimationFrame(tick); }
	await Promise.all([setAudio(await ab(c.audio)), document.fonts.load('300 25px "M PLUS 1"', `${c.title}C♯0`), document.fonts.load('400 16px "M PLUS 1 Code"', "BPM = 0.L")]);
	$("seek").max = S.dur; dirty = true;
	return S.dur;
})();
window.viz = { draw, S, cv };
}
