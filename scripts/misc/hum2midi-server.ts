/**
 * hum2midi の中継サーバー。手元の GPU で鼻歌の音高・音符を取り出し、ブラウザの hum2midi へ返す。
 *
 *   npx tsx scripts/misc/hum2midi-server.ts --python <torch を入れた python> [--wsl] [--device cuda|cpu|auto]
 *       [--engines fcpe,crepe] [--config hum2midi.local.json] [--port 50025] [--allow-file-origin]
 *
 * 2種類のエンジンを持つ:
 * - **音高（frames）**: scripts/misc/hum2midi_worker.py を常駐させ、FCPE・CREPE で 10ms ごとの音高を出す。
 *   モデルは起動時に1回だけ読む。格子への吸着はブラウザ側（segmentHum）で行う。
 * - **音符（notes）**: `--config` の JSON に書いた外部コマンド（Basic Pitch・SOME・GAME・ROSVOT など、
 *   MIDI を書き出すもの）を1回ずつ動かし、出来た MIDI を秒の音符にして返す。格子への吸着はブラウザ側（quantizeHumNotes）。
 *
 * 口:
 *   GET  /version                       → {"engine":"hum2midi","device":...,"engines":[{"id","name","kind"}]}
 *   POST /transcribe?engine=<id>[&fmin=&fmax=]  本文 WAV → frames なら {"kind":"frames","hop","frames":[[秒,MIDI|null,RMS]]}
 *                                                       notes なら {"kind":"notes","notes":[[頭秒,終わり秒,MIDI]]}
 *
 * 安全のための決まりは local-engine-server.ts（127.0.0.1 だけ・Host と Origin の確認）。
 * 外部コマンドは設定ファイルに書いた配列をシェルを通さずに動かす。ブラウザから渡せるのはエンジンの id（一覧と完全一致）と
 * 音声だけ。解析は1件ずつ。
 */

import { type ChildProcess, spawn } from "node:child_process";
import {
	existsSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	rmSync,
	writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { isAbsolute, join, resolve } from "node:path";
import {
	midiFileToRawNotes,
	noteTableToRawNotes,
} from "../../src/io/midi-notes";
import {
	cliArgs,
	runProcess,
	startLoopbackServer,
} from "./local-engine-server";

const args = cliArgs();
const python = args.opt("python");
const useWsl = args.has("wsl");
const device = args.opt("device") ?? "auto";
const workerEngines = args.opt("engines") ?? "fcpe,crepe";
const configPath = args.opt("config");
const port = args.int("port", 50025, 1024, 65535);
const workerScript = resolve(__dirname, "hum2midi_worker.py");
/** WAV は 64MB まで（16kHz・16bit なら 30 分ほど）。 */
const MAX_WAV = 64 * 1024 * 1024;

/** Windows のパスを WSL から見たパスへ（C:\a\b → /mnt/c/a/b）。 */
const toWsl = (p: string): string =>
	p
		.replace(/^([A-Za-z]):[\\/]/, (_, d: string) => `/mnt/${d.toLowerCase()}/`)
		.replace(/\\/g, "/");

type EngineInfo = { id: string; name: string; kind: "frames" | "notes" };

// ── 外部コマンド（音符を出すモデル）──

type ExternalEngine = {
	id: string;
	name: string;
	/** 実行するコマンドと引数。{input}=WAV、{output}=書き出す MIDI、{outdir}=作業フォルダ に置き換える */
	cmd: string[];
	/** 作業ディレクトリ（相対なら設定ファイルの場所から） */
	cwd?: string;
	/** WSL の中で動かす（パスを /mnt/c/... へ直して `wsl -e` で呼ぶ） */
	wsl?: boolean;
	/**
	 * 結果のファイル（作業フォルダ {outdir} からの相対パス）。省略時は {output} か、作業フォルダの下（サブフォルダも）の
	 * .csv・.txt（「頭 終わり 高さ」の表。GAME の書式、小数の高さが残る）・.mid の順で最初に見つかったもの
	 */
	result?: string;
};

const externals: ExternalEngine[] = [];
if (configPath) {
	const abs = resolve(configPath);
	const conf = JSON.parse(readFileSync(abs, "utf8")) as {
		engines?: ExternalEngine[];
	};
	for (const e of conf.engines ?? []) {
		if (
			typeof e.id !== "string" ||
			!/^[\w-]+$/.test(e.id) ||
			!Array.isArray(e.cmd) ||
			e.cmd.length === 0
		) {
			console.error(
				`設定の engines に読めないものがあります: ${JSON.stringify(e)}`,
			);
			continue;
		}
		const cwd = e.cwd ? resolve(abs, "..", e.cwd) : undefined;
		// 相対で書いたプログラムのパス（tmp/.../python.exe など）は cwd（無ければ設定ファイルの場所）から読む。
		// Windows と Linux で spawn の解決のしかたが違うので、ここで絶対パスにしておく。
		const [prog, ...rest] = e.cmd;
		const cmd =
			!e.wsl && /[\\/]/.test(prog) && !isAbsolute(prog)
				? [resolve(cwd ?? resolve(abs, ".."), prog), ...rest]
				: e.cmd;
		externals.push({ ...e, cmd, name: e.name || e.id, cwd });
	}
}

const runExternal = async (e: ExternalEngine, wav: string, dir: string) => {
	const output = join(dir, "out.mid");
	const conv = (p: string) => (e.wsl ? toWsl(p) : p);
	const argv = e.cmd.map((a) =>
		a
			.replaceAll("{input}", conv(wav))
			.replaceAll("{output}", conv(output))
			.replaceAll("{outdir}", conv(dir)),
	);
	if (e.wsl)
		await runProcess("wsl", [
			...(e.cwd ? ["--cd", toWsl(e.cwd)] : []),
			"-e",
			...argv,
		]);
	else await runProcess(argv[0], argv.slice(1), { cwd: e.cwd });
	const file = e.result
		? join(dir, e.result)
		: existsSync(output)
			? output
			: findResult(dir);
	if (!file || !existsSync(file))
		throw new Error(`${e.id} が結果（.mid・.csv・.txt）を書き出しませんでした`);
	return /\.midi?$/i.test(file)
		? midiFileToRawNotes(new Uint8Array(readFileSync(file)))
		: noteTableToRawNotes(readFileSync(file, "utf8"));
};

/**
 * {output} に書かないツールの結果を作業フォルダの下から探す（Basic Pitch は <名前>_basic_pitch.mid、
 * ROSVOT は midi/output.mid、GAME は <名前>.csv）。小数の高さが残る表（.csv・.txt）を MIDI より先に使う。
 */
const findResult = (dir: string): string | undefined => {
	const files: string[] = [];
	const walk = (d: string, depth: number) => {
		for (const ent of readdirSync(d, { withFileTypes: true })) {
			const p = join(d, ent.name);
			if (ent.isDirectory()) {
				if (depth < 3) walk(p, depth + 1);
			} else files.push(p);
		}
	};
	walk(dir, 0);
	for (const re of [/\.csv$/i, /\.txt$/i, /\.midi?$/i]) {
		const hit = files.filter((f) => re.test(f)).sort()[0];
		if (hit) return hit;
	}
	return undefined;
};

// ── 常駐ワーカー（音高を出すモデル）──

type Pending = { resolve: (v: unknown) => void; reject: (e: Error) => void };
let worker: ChildProcess | null = null;
let workerReady: Promise<{ device: string; engines: EngineInfo[] }> | null =
	null;
const pending = new Map<number, Pending>();
let reqId = 0;

const startWorker = () => {
	if (!python) return null;
	const workerArgs = [
		useWsl ? toWsl(workerScript) : workerScript,
		"--device",
		device,
		"--engines",
		workerEngines,
	];
	const child = useWsl
		? spawn("wsl", ["-e", python, ...workerArgs], { windowsHide: true })
		: spawn(python, workerArgs, { windowsHide: true });
	worker = child;
	let rest = "";
	let onReady: ((v: { device: string; engines: EngineInfo[] }) => void) | null =
		null;
	let onFail: ((e: Error) => void) | null = null;
	const ready = new Promise<{ device: string; engines: EngineInfo[] }>(
		(res, rej) => {
			onReady = res;
			onFail = rej;
		},
	);
	child.stdout?.setEncoding("utf8");
	child.stdout?.on("data", (chunk: string) => {
		const lines = (rest + chunk).split(/\r?\n/);
		rest = lines.pop() ?? "";
		for (const line of lines) {
			if (!line.trim()) continue;
			let msg: Record<string, unknown>;
			try {
				msg = JSON.parse(line);
			} catch {
				console.log(`[worker] ${line}`);
				continue;
			}
			if (msg.ready) {
				const engines = (msg.engines as { id: string; name: string }[]).map(
					(e) => ({ ...e, kind: "frames" as const }),
				);
				onReady?.({ device: String(msg.device), engines });
				continue;
			}
			const p = pending.get(msg.id as number);
			if (!p) continue;
			pending.delete(msg.id as number);
			if (msg.error) p.reject(new Error(String(msg.error)));
			else p.resolve(msg);
		}
	});
	child.stderr?.setEncoding("utf8");
	child.stderr?.on("data", (d: string) =>
		process.stderr.write(`[worker] ${d}`),
	);
	const fail = (why: string) => {
		onFail?.(new Error(why));
		for (const p of pending.values()) p.reject(new Error(why));
		pending.clear();
		if (worker === child) {
			worker = null;
			workerReady = null;
		}
	};
	child.on("error", (e) => fail(`ワーカーを起動できません: ${e.message}`));
	child.on("exit", (code) => fail(`ワーカーが終わりました（${code}）`));
	return ready;
};

const getWorker = () => {
	if (!python) return null;
	if (!workerReady) workerReady = startWorker();
	return workerReady;
};

const askWorker = (msg: Record<string, unknown>) =>
	new Promise((res, rej) => {
		const id = ++reqId;
		pending.set(id, { resolve: res, reject: rej });
		worker?.stdin?.write(`${JSON.stringify({ ...msg, id })}\n`);
	});

// ── エンジンの一覧 ──

const listEngines = async (): Promise<{
	device: string;
	engines: EngineInfo[];
}> => {
	let device = "-";
	let engines: EngineInfo[] = [];
	const w = getWorker();
	if (w) {
		try {
			const info = await w;
			device = info.device;
			engines = info.engines;
		} catch (e) {
			console.error((e as Error).message);
		}
	}
	return {
		device,
		engines: [
			...engines,
			...externals.map((e) => ({
				id: e.id,
				name: e.name,
				kind: "notes" as const,
			})),
		],
	};
};

// ── 解析（1件ずつ）──

let queue: Promise<unknown> = Promise.resolve();
const queued = <T>(job: () => Promise<T>): Promise<T> => {
	const p = queue.catch(() => {}).then(job);
	queue = p;
	return p;
};
/** 受け付けた（本文の読み込み中・順番待ち・解析中の）呼び出しの数。WAV を 64MB まで抱えるので数を絞る。 */
let accepted = 0;
const MAX_ACCEPTED = 4;

const transcribe = async (
	engine: string,
	wav: Buffer,
	fmin: number,
	fmax: number,
): Promise<unknown> => {
	// 作業フォルダは呼び出しごとに乱数の名前で新しく作る（mkdtemp は自分だけ読み書きできる 0700）。
	// 決まった名前だと、共有の /tmp（Linux・WSL）で他の利用者が先に作ったフォルダや symlink に書かされる
	const dir = mkdtempSync(join(tmpdir(), "dtm-hum2midi-"));
	const input = join(dir, "input.wav");
	try {
		writeFileSync(input, wav);
		const ext = externals.find((e) => e.id === engine);
		if (ext) {
			const notes = await runExternal(ext, input, dir);
			return {
				kind: "notes",
				notes: notes.map((n) => [
					+n.start.toFixed(4),
					+n.end.toFixed(4),
					n.midi,
				]),
			};
		}
		await getWorker();
		const r = (await askWorker({
			engine,
			wav: useWsl ? toWsl(input) : input,
			fmin,
			fmax,
		})) as { hop: number; frames: unknown[] };
		return { kind: "frames", hop: r.hop, frames: r.frames };
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
};

const num = (v: string | null, def: number, lo: number, hi: number) => {
	const x = Number(v ?? def);
	return Number.isFinite(x) && x >= lo && x <= hi ? x : def;
};

if (!python && externals.length === 0) {
	console.error(
		"--python（FCPE・CREPE を入れた Python）か --config（音符を出す外部コマンド）を指定してください。",
	);
	process.exit(2);
}

startLoopbackServer({
	name: `hum2midi${useWsl ? "（WSL）" : ""}`,
	port,
	allowFileOrigin: args.has("allow-file-origin"),
	onListening: async () => {
		const { device: d, engines } = await listEngines();
		console.log(`デバイス: ${d}`);
		console.log(
			`エンジン: ${engines.map((e) => `${e.id}(${e.kind})`).join(", ") || "なし"}`,
		);
	},
	handle: async ({ req, url, readBody, send }) => {
		if (req.method === "GET" && url.pathname === "/version") {
			const { device: d, engines } = await listEngines();
			return send(
				200,
				JSON.stringify({ engine: "hum2midi", device: d, engines }),
				"application/json",
			);
		}
		if (req.method === "POST" && url.pathname === "/transcribe") {
			const engine = url.searchParams.get("engine") ?? "";
			const { engines } = await listEngines();
			if (!engines.some((e) => e.id === engine))
				return send(404, "そのエンジンはありません");
			if (accepted >= MAX_ACCEPTED)
				return send(
					429,
					"解析が混んでいます。少し待ってからやり直してください",
				);
			accepted++;
			try {
				const wav = await readBody(MAX_WAV);
				if (wav.length < 44 || wav.toString("ascii", 0, 4) !== "RIFF")
					return send(400, "WAV を送ってください");
				const fmin = num(url.searchParams.get("fmin"), 65, 30, 2000);
				const fmax = num(url.searchParams.get("fmax"), 1000, 60, 3000);
				const t = Date.now();
				try {
					const out = await queued(() => transcribe(engine, wav, fmin, fmax));
					console.log(
						`${new Date().toLocaleTimeString()} ${engine} ${((Date.now() - t) / 1000).toFixed(1)}s`,
					);
					return send(200, JSON.stringify(out), "application/json");
				} catch (err) {
					console.error(err);
					return send(500, `解析できませんでした: ${(err as Error).message}`);
				}
			} finally {
				accepted--;
			}
		}
		send(404, "not found");
	},
});

const stop = () => {
	worker?.kill();
	process.exit(0);
};
process.on("SIGINT", stop);
process.on("SIGTERM", stop);
