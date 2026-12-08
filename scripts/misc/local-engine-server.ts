/**
 * 手元のエンジン（NEUTRINO・OpenUtau・Sinsy の歌声、hum2midi の採譜）を dtm から呼ぶ中継サーバーの共通部品。
 *
 * どの中継サーバーも同じ口を持つ:
 *   GET  /version            → エンジンの情報（JSON）
 *   GET  /singers            → [{"dir":"<フォルダ名>","name":"<表示名>"}, ...]
 *   POST /sing?model=<dir>   本文 MusicXML → audio/wav
 *
 * 安全のための決まり（2026-10-31 のセキュリティレビューで直したもの）:
 * - 127.0.0.1 でだけ待ち受ける。
 * - `Host` ヘッダーが手元のこのポートでない呼び出しは断る（DNS リバインディング）。
 * - Origin は localhost・::1・127.0.0.0/8 の数字表記だけ通す（`127.` で始まる公開ドメインを通さない）。
 *   `Origin: null`（sandbox 付きの iframe で公開サイトからも作れる）は `--allow-file-origin` のときだけ。
 * - 歌い手の名前は、インストール済みの一覧と完全一致だけ通す（パスの細工を防ぐ）。
 * - 外部プロセスはシェルを通さず、引数は配列で渡す。合成は1件ずつ。本文は 8MB まで。
 */

import { spawn } from "node:child_process";
import {
	createServer,
	type IncomingMessage,
	type ServerResponse,
} from "node:http";

const MAX_BODY = 8 * 1024 * 1024;

/** 手元を指すホスト名か。IPv4 は数字4つの完全一致で見る。 */
export const isLoopbackHost = (hostname: string): boolean => {
	const host = hostname.replace(/^\[|\]$/g, "").toLowerCase();
	return (
		host === "localhost" ||
		host === "::1" ||
		/^127(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}$/.test(host)
	);
};

/** コマンドライン引数の読み取り。 */
export const cliArgs = (argv = process.argv.slice(2)) => {
	const opt = (name: string): string | undefined => {
		const i = argv.indexOf(`--${name}`);
		return i >= 0 ? argv[i + 1] : undefined;
	};
	/** 整数の引数。NaN・Infinity・範囲外は既定値に戻す。 */
	const int = (name: string, def: number, min: number, max: number): number => {
		const v = Number(opt(name) ?? def);
		return Number.isInteger(v) && v >= min && v <= max ? v : def;
	};
	return { opt, int, has: (name: string) => argv.includes(`--${name}`) };
};

/** 外部プロセスを、シェルを通さずに動かす。0 以外で終わったらログの末尾つきで失敗。 */
export const runProcess = (
	cmd: string,
	cmdArgs: string[],
	options: { cwd?: string; env?: NodeJS.ProcessEnv } = {},
): Promise<string> =>
	new Promise((resolve, reject) => {
		const child = spawn(cmd, cmdArgs, {
			cwd: options.cwd,
			env: options.env,
			windowsHide: true,
			shell: false,
		});
		let log = "";
		const keep = (d: Buffer) => {
			log = (log + d).slice(-20000);
		};
		child.stdout.on("data", keep);
		child.stderr.on("data", keep);
		child.on("error", reject);
		child.on("close", (code) =>
			code === 0
				? resolve(log)
				: reject(
						new Error(`${cmd} が ${code} で終わりました\n${log.slice(-2000)}`),
					),
		);
	});

export type LocalEngineServerOptions = {
	/** ログの見出し（「NEUTRINO」など）。 */
	name: string;
	port: number;
	allowFileOrigin: boolean;
	/** /version で返す情報。 */
	info: Record<string, unknown>;
	listSingers: () => { dir: string; name: string }[];
	/** MusicXML を歌わせて WAV を返す。`model` は {@link listSingers} にある `dir` だけが来る。 */
	sing: (xml: string, model: string) => Promise<Buffer>;
};

/** 中継サーバーの1件の呼び出しに渡す道具。 */
export type LoopbackRequest = {
	req: IncomingMessage;
	res: ServerResponse;
	url: URL;
	/** 本文を読む（maxBytes を超えたら失敗）。 */
	readBody: (maxBytes?: number) => Promise<Buffer>;
	send: (status: number, body: string | Buffer, type?: string) => void;
};

export type LoopbackServerOptions = {
	/** ログの見出し。 */
	name: string;
	port: number;
	allowFileOrigin: boolean;
	/** Host・Origin・CORS・OPTIONS を通った呼び出しを処理する。例外は 500 にする。 */
	handle: (r: LoopbackRequest) => Promise<void> | void;
	/** 待ち受けを始めたとき。 */
	onListening?: () => void;
};

/**
 * 手元専用の HTTP サーバー（安全のための決まりは冒頭のとおり）。
 * 歌声エンジンの口（{@link startLocalEngineServer}）も hum2midi もこれの上に乗る。
 */
export const startLoopbackServer = (o: LoopbackServerOptions): void => {
	const allowedOrigin = (origin: string | undefined): boolean => {
		// Origin の無い呼び出し（curl など）は通す。ブラウザの別サイトからの POST・CORS には必ず付く。
		if (origin === undefined) return true;
		if (origin === "null") return o.allowFileOrigin;
		try {
			return isLoopbackHost(new URL(origin).hostname);
		} catch {
			return false;
		}
	};
	const allowedHost = (host: string | undefined): boolean => {
		if (!host) return false;
		try {
			const u = new URL(`http://${host}`);
			return isLoopbackHost(u.hostname) && u.port === String(o.port);
		} catch {
			return false;
		}
	};

	const readBody = (
		req: IncomingMessage,
		maxBytes = MAX_BODY,
	): Promise<Buffer> =>
		new Promise((resolve, reject) => {
			const chunks: Buffer[] = [];
			let size = 0;
			req.on("data", (c: Buffer) => {
				size += c.length;
				if (size > maxBytes) {
					reject(new Error("本文が大きすぎます"));
					req.destroy();
					return;
				}
				chunks.push(c);
			});
			req.on("end", () => resolve(Buffer.concat(chunks)));
			req.on("error", reject);
		});

	const send = (
		res: ServerResponse,
		status: number,
		body: string | Buffer,
		type = "text/plain; charset=utf-8",
	) => {
		res.writeHead(status, {
			"Content-Type": type,
			"X-Content-Type-Options": "nosniff",
		});
		res.end(body);
	};

	createServer(async (req, res) => {
		const origin = req.headers.origin;
		if (!allowedHost(req.headers.host))
			return send(
				res,
				403,
				"Host が手元（127.0.0.1・localhost）ではありません",
			);
		if (!allowedOrigin(origin))
			return send(
				res,
				403,
				"このページからは使えません（手元で開いた dtm だけ）",
			);
		if (origin) {
			res.setHeader("Access-Control-Allow-Origin", origin);
			res.setHeader("Vary", "Origin");
			res.setHeader("Access-Control-Allow-Headers", "Content-Type");
			res.setHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
			// Chrome の Private Network Access にも答える（手元の Origin にだけ届く）
			res.setHeader("Access-Control-Allow-Private-Network", "true");
		}
		if (req.method === "OPTIONS") return send(res, 204, "");
		const url = new URL(req.url ?? "/", "http://127.0.0.1");
		try {
			await o.handle({
				req,
				res,
				url,
				readBody: (maxBytes) => readBody(req, maxBytes),
				send: (status, body, type) => send(res, status, body, type),
			});
		} catch (err) {
			console.error(err);
			if (!res.headersSent)
				send(res, 500, "処理できませんでした（サーバーのログを見てください）");
		}
	}).listen(o.port, "127.0.0.1", () => {
		console.log(`${o.name} 中継サーバー: http://127.0.0.1:${o.port}`);
		o.onListening?.();
	});
};

export const startLocalEngineServer = (o: LocalEngineServerOptions): void => {
	let queue: Promise<unknown> = Promise.resolve();
	const singQueued = (xml: string, model: string): Promise<Buffer> => {
		const job = queue.catch(() => {}).then(() => o.sing(xml, model));
		queue = job;
		return job;
	};

	startLoopbackServer({
		name: o.name,
		port: o.port,
		allowFileOrigin: o.allowFileOrigin,
		onListening: () =>
			console.log(
				`歌い手: ${o
					.listSingers()
					.map((s) => s.dir)
					.join(", ")}`,
			),
		handle: async ({ req, url, readBody, send }) => {
			if (req.method === "GET" && url.pathname === "/version")
				return send(200, JSON.stringify(o.info), "application/json");
			if (req.method === "GET" && url.pathname === "/singers")
				return send(200, JSON.stringify(o.listSingers()), "application/json");
			if (req.method === "POST" && url.pathname === "/sing") {
				const model = url.searchParams.get("model") ?? "";
				if (!o.listSingers().some((s) => s.dir === model))
					return send(404, "その歌い手は入っていません");
				const t = Date.now();
				try {
					const xml = (await readBody()).toString("utf8");
					const wav = await singQueued(xml, model);
					console.log(
						`${new Date().toLocaleTimeString()} ${model} ${((Date.now() - t) / 1000).toFixed(1)}s`,
					);
					return send(200, wav, "audio/wav");
				} catch (err) {
					console.error(err);
					return send(
						500,
						"合成できませんでした（サーバーのログを見てください）",
					);
				}
			}
			send(404, "not found");
		},
	});
};
