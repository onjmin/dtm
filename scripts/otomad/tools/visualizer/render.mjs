// ビジュアライザーを mp4 に書き出す（コマ落ちなし。画面は時刻だけで決まるので、区間に分けて並列に描く）。
//   node scripts/otomad/tools/visualizer/render.mjs <song.json のあるフォルダ> <出力.mp4> [--fps 60] [--jobs 4] [--size 1920x1080] [--from 0] [--to 秒]
//   node … <フォルダ> <出力フォルダ> --stills 8,60.5      … 指定した秒のコマだけ PNG で
//   node … <フォルダ> --serve [--port 8123]              … ブラウザで見るだけ
// しくみ: 手元のサーバーが viz.js と曲のファイルを配り、ヘッドレスの Chrome が1コマずつ描いて送り返す。それを ffmpeg に流す。
import { spawn, spawnSync } from "node:child_process";
import { createServer } from "node:http";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, extname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const argv = process.argv.slice(2), opt = (n, d) => { const i = argv.indexOf(`--${n}`); return i < 0 ? d : argv[i + 1]; };
const here = dirname(fileURLToPath(import.meta.url)), dir = resolve(argv[0]), out = argv[1] && !argv[1].startsWith("--") ? resolve(argv[1]) : null;
const FPS = +opt("fps", 60), [W, H] = opt("size", "1920x1080").split("x").map(Number), stills = opt("stills", null)?.split(",").map(Number);
const song = JSON.parse(readFileSync(join(dir, "song.json"), "utf8")), audio = join(dir, song.audio);
const probe = () => +spawnSync("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", audio], { encoding: "utf8" }).stdout;
const chrome = ["C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"].find(existsSync);
const TYPE = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".json": "application/json", ".png": "image/png", ".mp3": "audio/mpeg", ".mid": "audio/midi" };
const work = join(tmpdir(), `viz-${process.pid}`), segs = [];

// ページの中で動く描き手。終わったら /done を呼ぶ
const DRIVER = `<script>(async()=>{const q=new URLSearchParams(location.search),post=(u,b)=>fetch(u,{method:"POST",body:b}).then(r=>{if(!r.ok)throw 0});try{await ready;viz.cv.width=+q.get("w");viz.cv.height=+q.get("h");const ts=JSON.parse(q.get("ts")),png=q.has("png");for(let i=0;i<ts[1];i++){viz.draw(png?ts[2][i]:(ts[0]+i)/ts[2]);const b=await new Promise(r=>viz.cv.toBlob(r,png?"image/png":"image/jpeg",.96));await post("/frame/"+q.get("render")+"/"+i,b)}await post("/done/"+q.get("render"),"")}catch(e){await fetch("/fail",{method:"POST",body:String(e&&e.stack||e)})}})()</script>`;
const srv = createServer((q, r) => {
	const u = new URL(q.url, "http://x"), p = decodeURIComponent(u.pathname);
	if (q.method === "POST") {
		const b = []; q.on("data", (c) => b.push(c)); q.on("end", () => {
			const [, kind, s, i] = p.split("/"), body = Buffer.concat(b), end = () => r.end("ok");
			if (kind === "fail") { console.error("描画で失敗:", body.toString()); process.exit(1); }
			if (kind === "done") { end(); segs[s].done(); return; }
			if (stills) { writeFileSync(join(out, `t${String(stills[i]).padStart(6, "0")}.png`), body); return end(); }
			segs[s].n++; segs[s].ff.stdin.write(body) ? end() : segs[s].ff.stdin.once("drain", end);
		}); return;
	}
	const rel = normalize(p === "/" ? "/index.html" : p), f = [here, dir].map((d) => join(d, rel)).find(existsSync);
	if (!f) { r.statusCode = 404; return r.end(); }
	let b = readFileSync(f); if (rel.endsWith("index.html") && u.searchParams.has("render")) b = Buffer.concat([b, Buffer.from(DRIVER)]);
	r.setHeader("content-type", TYPE[extname(f)] ?? "application/octet-stream");
	const m = /bytes=(\d+)-(\d*)/.exec(q.headers.range ?? "");
	if (m) { const a = +m[1], e = m[2] ? +m[2] : b.length - 1; r.statusCode = 206; r.setHeader("content-range", `bytes ${a}-${e}/${b.length}`); b = b.subarray(a, e + 1); }
	r.setHeader("accept-ranges", "bytes"); r.end(b);
});
await new Promise((r) => srv.listen(+opt("port", 0), "127.0.0.1", r));
const base = `http://127.0.0.1:${srv.address().port}/`;
if (argv.includes("--serve")) console.log(base);
else {
	const kids = []; process.on("exit", () => { for (const k of kids) try { k.kill(); } catch {} });
	mkdirSync(work, { recursive: true });
	const open = (i, ts) => { const k = spawn(chrome, ["--headless=new", "--no-first-run", "--disable-background-timer-throttling", "--disable-renderer-backgrounding", `--user-data-dir=${join(work, `p${i}`)}`, "--remote-debugging-port=0", `${base}?render=${i}&w=${W}&h=${H}${stills ? "&png" : ""}&ts=${encodeURIComponent(JSON.stringify(ts))}`], { stdio: "ignore" }); kids.push(k); return k; };
	const t0 = Date.now();
	if (stills) { mkdirSync(out, { recursive: true }); await new Promise((done) => { segs[0] = { done }; open(0, [0, stills.length, stills]); }); }
	else {
		const from = +opt("from", 0), to = +opt("to", 0) || probe(), a0 = Math.round(from * FPS), n = Math.floor(to * FPS) - a0, J = Math.min(+opt("jobs", 4), n);
		mkdirSync(dirname(out), { recursive: true });
		await Promise.all(Array.from({ length: J }, (_, i) => new Promise((ok, ng) => {
			const a = Math.round((n * i) / J), b = Math.round((n * (i + 1)) / J), file = join(work, `s${i}.mp4`);
			const ff = spawn("ffmpeg", ["-y", "-v", "error", "-f", "image2pipe", "-c:v", "mjpeg", "-framerate", String(FPS), "-i", "-", "-vf", "scale=in_range=pc:out_range=tv,format=yuv420p", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "32", "-b:v", "0", "-bf", "3", "-g", String(FPS * 2), file], { stdio: ["pipe", "ignore", "inherit"] });
			let k; segs[i] = { ff, n: 0, file, done: () => { k.kill(); ff.stdin.end(); } };
			ff.on("close", (c) => (c || segs[i].n !== b - a ? ng(new Error(`区間 ${i}: ${segs[i].n}/${b - a} コマ`)) : ok()));
			k = open(i, [a0 + a, b - a, FPS]);
		})));
		writeFileSync(join(work, "l.txt"), segs.map((s) => `file '${s.file.replaceAll("\\", "/")}'`).join("\n"));
		const r = spawnSync("ffmpeg", ["-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", join(work, "l.txt"), "-ss", String(from), "-i", audio, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-shortest", "-movflags", "+faststart", out], { stdio: "inherit" });
		if (r.status) process.exit(1);
	}
	for (const k of kids) k.kill();
	console.log(out, `${((Date.now() - t0) / 1000).toFixed(0)} 秒`);
	await new Promise((r) => setTimeout(r, 800));
	try { rmSync(work, { recursive: true, force: true, maxRetries: 5 }); } catch {}
	process.exit(0);
}
