import com.mojang.blaze3d.buffers.GpuBuffer;
import com.mojang.blaze3d.pipeline.RenderTarget;
import com.mojang.blaze3d.systems.RenderSystem;
import java.io.*;
import java.lang.reflect.Field;
import java.net.*;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import net.minecraft.client.*;
import net.minecraft.client.multiplayer.*;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.client.resources.sounds.*;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.*;
import net.minecraft.world.Difficulty;
import net.minecraft.world.entity.item.PrimedTnt;
import net.minecraft.world.level.*;
import net.minecraft.world.level.levelgen.WorldOptions;
import net.minecraft.world.level.levelgen.presets.WorldPresets;
import net.minecraft.world.phys.Vec3;
import org.lwjgl.glfw.GLFW;

// 台本（時刻つきの命令）どおりに遊び、画面を ffmpeg へ、鳴った音を jsonl へ書く。
// 命令は localhost:25599 に 1 行ずつ送る。「at 秒 命令」は録り始めからの秒で予約する。
public class McRec {
	static final int PORT = 25599, FPS = 30;
	static Minecraft mc;
	static final ConcurrentLinkedQueue<Object[]> inbox = new ConcurrentLinkedQueue<>();
	static final PriorityQueue<Ev> plan = new PriorityQueue<>(Comparator.comparingDouble(e -> e.t));
	record Ev(double t, int seq, String cmd) {}
	static int seq;
	static boolean started;
	static long t0; // 録り始め（nanoTime）
	static Process ff; static BlockingQueue<byte[]> out; static Thread writer; static int frame, W, H;
	static PrintWriter log; static volatile int pending;
	static final ArrayDeque<GpuBuffer> pool = new ArrayDeque<>();
	// 視線
	static double y0, p0, y1, p1, ls, ld; static boolean looking; static double[] at; static double aimEnd, aimK;
	// TNT
	static final List<double[]> drops = new ArrayList<>(); // t,x,y,z,spread,H,mode(0=自分の真上),fuse
	static final List<PrimedTnt> live = Collections.synchronizedList(new ArrayList<>());
	static final Random rnd = new Random(7);
	static boolean attack; static boolean hide;
	static boolean mlg, keepDead;
	static double[] f0, f1, dive; static double fs, fd, lastT; static volatile double boomY;

	public static long createWindow(int w, int h, CharSequence title, long mon, long share) {
		GLFW.glfwWindowHint(GLFW.GLFW_VISIBLE, 0);
		GLFW.glfwWindowHint(GLFW.GLFW_FOCUSED, 0);
		return GLFW.glfwCreateWindow(w, h, title, 0L, share);
	}
	static double now() { return (System.nanoTime() - t0) / 1e9; }

	public static void before() {
		try {
			mc = Minecraft.getInstance();
			long h = mc == null ? 0 : mc.getWindow().handle(); // 起動の途中で表示に戻されるので、見えたら隠す
			if (h != 0 && GLFW.glfwGetWindowAttrib(h, GLFW.GLFW_VISIBLE) == 1) { GLFW.glfwHideWindow(h); GLFW.glfwSetWindowCloseCallback(h, w -> GLFW.glfwSetWindowShouldClose(w, false)); }
			if (!started && mc != null && mc.isGameLoadFinished()) { started = true; start(); }
			if (!started) return;
			Object[] m;
			while ((m = inbox.poll()) != null) {
				String r; try { r = run((String) m[0]); } catch (Throwable t) { t.printStackTrace(); r = "ERR " + t; }
				((CompletableFuture<String>) m[1]).complete(r);
			}
			double t = now();
			while (!plan.isEmpty() && plan.peek().t <= t) { String c = plan.poll().cmd; try { run(c); } catch (Throwable e) { e.printStackTrace(); } }
			camera(t); tnt(t); bucket(); if (keepDead) { MinecraftServer s = mc.getSingleplayerServer(); if (s != null) s.execute(() -> { for (ServerPlayer sp : s.getPlayerList().getPlayers()) if (sp.deathTime > 1) sp.deathTime = 1; }); }
			if (mc.player != null && attack) { grab(true); mc.options.keyAttack.setDown(true); }
		} catch (Throwable t) { t.printStackTrace(); }
	}
	static void grab(boolean on) throws Exception { Field f = MouseHandler.class.getDeclaredField("mouseGrabbed"); f.setAccessible(true); f.setBoolean(mc.mouseHandler, on); }

	static void camera(double t) {
		LocalPlayer p = mc.player; if (p == null) return; double dt = Math.min(0.1, t - lastT); lastT = t;
		if (f1 != null) { double u = fd <= 0 ? 1 : Math.min(1, (t - fs) / fd), s = u * u * (3 - 2 * u); double[] c = new double[5]; for (int i = 0; i < 5; i++) c[i] = f0[i] + (f1[i] - f0[i]) * s; pos(p, c[0], c[1], c[2]); set(p, c[3], c[4]); if (u >= 1) f1 = null; return; }
		if (dive != null) { double y = p.getY(), ty = boomY + dive[2]; if (ty < y) y += (ty - y) * Math.min(1, dt * 2.2); pos(p, dive[0], y, dive[1]); }
		if (at != null) { // 目標へなめらかに寄せ続ける
			Vec3 e = p.getEyePosition(); double dx = at[0] - e.x, dy = at[1] - e.y, dz = at[2] - e.z;
			double ty = Math.toDegrees(Math.atan2(dz, dx)) - 90, tp = -Math.toDegrees(Math.atan2(dy, Math.hypot(dx, dz)));
			double k = Math.min(1, aimK); double cy = p.getYRot(), d = ((ty - cy) % 360 + 540) % 360 - 180;
			set(p, cy + d * k, p.getXRot() + (tp - p.getXRot()) * k); if (t > aimEnd) at = null; return;
		}
		if (!looking) return;
		double u = ld <= 0 ? 1 : Math.min(1, (t - ls) / ld), s = u * u * (3 - 2 * u);
		set(p, y0 + (y1 - y0) * s, p0 + (p1 - p0) * s); if (u >= 1) looking = false;
	}
	static void pos(LocalPlayer p, double x, double y, double z) { p.setPos(x, y, z); p.xo = p.xOld = x; p.yo = p.yOld = y; p.zo = p.zOld = z; p.setDeltaMovement(Vec3.ZERO); }
	static void set(LocalPlayer p, double y, double x) { p.setYRot((float) y); p.setXRot((float) x); p.yRotO = (float) y; p.xRotO = (float) x; p.yHeadRot = (float) y; }

	static void note(String k, double x, double y, double z) { PrintWriter l = log; if (ff != null && l != null) synchronized (l) { l.printf(Locale.ROOT, "{\"%s\":%.4f,\"x\":%.2f,\"y\":%.2f,\"z\":%.2f}%n", k, now(), x, y, z); } }
	// 落ちながら地面の手前で手の物（水バケツ）を使う
	static void bucket() throws Exception {
		LocalPlayer p = mc.player; if (!mlg || p == null || p.getDeltaMovement().y > -0.5) return;
		var h = p.level().clip(new ClipContext(p.getEyePosition(), p.getEyePosition().add(0, -4.6 + p.getDeltaMovement().y * 0.2, 0), ClipContext.Block.OUTLINE, ClipContext.Fluid.NONE, p));
		if (h.getType() == net.minecraft.world.phys.HitResult.Type.MISS) return;
		set(p, p.getYRot(), 90); mc.gameMode.useItem(p, net.minecraft.world.InteractionHand.MAIN_HAND); p.swing(net.minecraft.world.InteractionHand.MAIN_HAND); mlg = false;
	}
	static void tnt(double t) {
		MinecraftServer s = mc.getSingleplayerServer(); if (s == null) return;
		for (Iterator<double[]> i = drops.iterator(); i.hasNext();) {
			double[] d = i.next(); if (d[0] > t) continue; i.remove();
			s.execute(() -> {
				ServerLevel lv = s.overworld(); double x = d[1], y = d[2], z = d[3];
				if (d[6] == 0) { ServerPlayer sp = s.getPlayerList().getPlayers().get(0); x = sp.getX(); y = sp.getY(); z = sp.getZ(); }
				PrimedTnt e = new PrimedTnt(lv, x + (rnd.nextDouble() * 2 - 1) * d[4], y + d[5], z + (rnd.nextDouble() * 2 - 1) * d[4], null);
				e.setDeltaMovement(0, 0, 0); e.setFuse(600); lv.addFreshEntity(e); live.add(e); note("spawn", x, y + d[5], z);
			});
		}
		s.execute(() -> { synchronized (live) { for (Iterator<PrimedTnt> i = live.iterator(); i.hasNext();) { PrimedTnt e = i.next(); if (e.isRemoved()) { boomY = e.getY(); i.remove(); if (e.getRemovalReason() == net.minecraft.world.entity.Entity.RemovalReason.DISCARDED) note("boom", e.getX(), e.getY(), e.getZ()); } else if ((e.onGround() || e.isInWater()) && e.getFuse() > 4) e.setFuse(4); } } });
	}

	static String run(String line) throws Exception {
		String[] a = line.trim().split(" +"); LocalPlayer p = mc.player;
		switch (a[0]) {
			case "at" -> { plan.add(new Ev(Double.parseDouble(a[1]), seq++, line.trim().split(" +", 3)[2])); return "ok"; }
			case "clear" -> { plan.clear(); drops.clear(); at = null; looking = false; attack = false; f1 = null; dive = null; KeyMapping.releaseAll(); return "ok"; }
			case "newworld" -> {
				var ls = new LevelSettings(a[1], GameType.SURVIVAL, new LevelSettings.DifficultySettings(Difficulty.NORMAL, false, false), true, WorldDataConfiguration.DEFAULT);
				mc.createWorldOpenFlows().createFreshLevel(a[1], ls, new WorldOptions(Long.parseLong(a[2]), true, false), WorldPresets::createNormalWorldDimensions, mc.gui.screen()); return "ok"; }
			case "openworld" -> { mc.createWorldOpenFlows().openWorld(a[1], () -> {}); return "ok"; }
			case "mc" -> { MinecraftServer s = mc.getSingleplayerServer(); String c = line.trim().substring(3);
				s.execute(() -> { ServerPlayer sp = s.getPlayerList().getPlayers().get(0); s.getCommands().performPrefixedCommand(s.createCommandSourceStack().withEntity(sp).withPosition(sp.position()).withRotation(sp.getRotationVector()).withLevel((ServerLevel) sp.level()), c); }); return "ok"; }
			case "look" -> { at = null; y0 = p.getYRot(); p0 = p.getXRot(); y1 = Double.parseDouble(a[1]); y1 = y0 + ((y1 - y0) % 360 + 540) % 360 - 180; p1 = Double.parseDouble(a[2]); ls = now(); ld = Double.parseDouble(a[3]); looking = true; return "ok"; }
			case "aim" -> { at = new double[] { Double.parseDouble(a[1]), Double.parseDouble(a[2]), Double.parseDouble(a[3]) }; aimK = Double.parseDouble(a[4]); aimEnd = now() + Double.parseDouble(a[5]); return "ok"; }
			case "key" -> { boolean on = a[2].equals("1"); KeyMapping k = switch (a[1]) { case "w" -> mc.options.keyUp; case "s" -> mc.options.keyDown; case "a" -> mc.options.keyLeft; case "d" -> mc.options.keyRight; case "jump" -> mc.options.keyJump; case "sprint" -> mc.options.keySprint; default -> mc.options.keyShift; }; k.setDown(on); return "ok"; }
			case "attack" -> { attack = a[1].equals("1"); if (!attack) mc.options.keyAttack.setDown(false); return "ok"; }
			case "use" -> { var m = Minecraft.class.getDeclaredMethod("startUseItem"); m.setAccessible(true); m.invoke(mc); return "ok"; }
			case "swing" -> { p.swing(net.minecraft.world.InteractionHand.MAIN_HAND); return "ok"; }
			case "slot" -> { p.getInventory().setSelectedSlot(Integer.parseInt(a[1])); return "ok"; }
			case "view" -> { mc.options.setCameraType(CameraType.values()[Integer.parseInt(a[1])]); return "ok"; }
			case "hud" -> { hide = a[1].equals("0"); if (mc.gui.hud.isHidden() != hide) mc.gui.hud.toggle(); return "ok"; }
			case "fov" -> { mc.options.fov().set(Integer.parseInt(a[1])); return "ok"; }
			case "respawn" -> { p.respawn(); mc.gui.setScreen(null); return "ok"; }
			case "close" -> { mc.gui.setScreen(null); return "ok"; }
			case "tnt" -> { // tnt 個数 秒 高さ 散らばり [x y z]
				int n = Integer.parseInt(a[1]); double dur = Double.parseDouble(a[2]), h = Double.parseDouble(a[3]), sp = Double.parseDouble(a[4]); boolean fix = a.length > 7; double b = now();
				for (int i = 0; i < n; i++) drops.add(new double[] { b + dur * i / Math.max(1, n), fix ? Double.parseDouble(a[5]) : 0, fix ? Double.parseDouble(a[6]) : 0, fix ? Double.parseDouble(a[7]) : 0, sp, h, fix ? 1 : 0 });
				return "ok"; }
			case "rec" -> { rec(a[1]); return "ok"; }
			case "stop" -> { return stop(); }
			case "state" -> { return p == null ? "noplayer screen=" + mc.gui.screen() + " fps=" + mc.getFps() : String.format(Locale.ROOT, "pos %.2f %.2f %.2f rot %.1f %.1f hp %.1f screen=%s fps=%d t=%.2f tnt=%d plan=%d rec=%b", p.getX(), p.getY(), p.getZ(), p.getYRot(), p.getXRot(), p.getHealth(), mc.gui.screen() == null ? "-" : mc.gui.screen().getClass().getSimpleName(), mc.getFps(), now(), live.size(), plan.size(), ff != null); }
			case "zero" -> { t0 = System.nanoTime(); return "ok"; }
			case "surface" -> { // surface x z : 地面の高さとバイオーム
				ServerLevel lv = mc.getSingleplayerServer().overworld(); int x = Integer.parseInt(a[1]), z = Integer.parseInt(a[2]);
				return CompletableFuture.supplyAsync(() -> { int y = lv.getHeight(net.minecraft.world.level.levelgen.Heightmap.Types.MOTION_BLOCKING_NO_LEAVES, x, z); var bp = new net.minecraft.core.BlockPos(x, y - 1, z); return y + " " + lv.getBlockState(bp).getBlock() + " " + lv.getBiome(bp).unwrapKey().map(Object::toString).orElse("?"); }, lv.getServer()).get(20, TimeUnit.SECONDS); }
			case "ores" -> { // ores x z 半径 : ダイヤ鉱石の場所
				ServerLevel lv = mc.getSingleplayerServer().overworld(); int cx = Integer.parseInt(a[1]), cz = Integer.parseInt(a[2]), r = Integer.parseInt(a[3]);
				return CompletableFuture.supplyAsync(() -> { StringBuilder sb = new StringBuilder(); var q = new net.minecraft.core.BlockPos.MutableBlockPos();
					for (int x = cx - r; x <= cx + r; x++) for (int z = cz - r; z <= cz + r; z++) for (int y = -62; y < 16; y++) { String n = lv.getBlockState(q.set(x, y, z)).getBlock().toString(); if (n.contains("diamond_ore")) sb.append(x).append(',').append(y).append(',').append(z).append(' '); }
					return sb.toString(); }, lv.getServer()).get(60, TimeUnit.SECONDS); }
			case "column" -> { // column x z 半径 : 地面から岩盤までの水・溶岩・空洞の数
				ServerLevel lv = mc.getSingleplayerServer().overworld(); int cx = Integer.parseInt(a[1]), cz = Integer.parseInt(a[2]), r = Integer.parseInt(a[3]);
				return CompletableFuture.supplyAsync(() -> { int top = lv.getHeight(net.minecraft.world.level.levelgen.Heightmap.Types.OCEAN_FLOOR, cx, cz), w = 0, l = 0, air = 0, wy = -99, ly = -99; var q = new net.minecraft.core.BlockPos.MutableBlockPos();
					for (int y = -58; y < top; y++) for (int x = cx - r; x <= cx + r; x++) for (int z = cz - r; z <= cz + r; z++) { var b = lv.getBlockState(q.set(x, y, z)); if (b.isAir()) air++; else { String n = b.getBlock().toString(); if (n.contains("water")) { w++; wy = y; } else if (n.contains("lava")) { l++; ly = y; } } }
					return top + " water " + w + " maxy " + wy + " lava " + l + " maxy " + ly + " air " + air; }, lv.getServer()).get(60, TimeUnit.SECONDS); }
			case "fly" -> { // fly x y z yaw pitch 秒 : 観戦カメラの移動
				f0 = new double[] { p.getX(), p.getY(), p.getZ(), p.getYRot(), p.getXRot() }; f1 = new double[5]; for (int i = 0; i < 5; i++) f1[i] = Double.parseDouble(a[i + 1]); f1[3] = f0[3] + ((f1[3] - f0[3]) % 360 + 540) % 360 - 180; fs = now(); fd = Double.parseDouble(a[6]); at = null; looking = false; dive = null; return "ok"; }
			case "dive" -> { dive = new double[] { Double.parseDouble(a[1]), Double.parseDouble(a[2]), Double.parseDouble(a[3]) }; boomY = p.getY() - dive[2]; f1 = null; return "ok"; }
			case "leave" -> { if (mc.level != null) mc.disconnectWithSavingScreen(); return "ok"; }
			case "mlg" -> { mlg = a[1].equals("1"); return "ok"; }
			case "items" -> { // items x y z 半径 : 落ちている物
				ServerLevel lv = mc.getSingleplayerServer().overworld(); double x = Double.parseDouble(a[1]), y = Double.parseDouble(a[2]), z = Double.parseDouble(a[3]), q = Double.parseDouble(a[4]);
				return CompletableFuture.supplyAsync(() -> { StringBuilder sb = new StringBuilder(); for (var e : lv.getEntitiesOfClass(net.minecraft.world.entity.item.ItemEntity.class, new net.minecraft.world.phys.AABB(x - q, y - q, z - q, x + q, y + q, z + q))) { String n = e.getItem().toString(); if (n.contains(a.length > 5 ? a[5] : "")) sb.append(n).append(String.format(Locale.ROOT, "@%.1f,%.1f,%.1f ", e.getX(), e.getY(), e.getZ())); } return sb.toString(); }, lv.getServer()).get(20, TimeUnit.SECONDS); }
			case "keepdead" -> { keepDead = a[1].equals("1"); return "ok"; }
			case "score" -> { MinecraftServer s = mc.getSingleplayerServer(); s.execute(() -> s.getPlayerList().getPlayers().get(0).setScore(Integer.parseInt(a[1]))); return "ok"; }
			case "undive" -> { dive = null; return "ok"; }
			case "boom" -> { return "" + boomY; }
			case "shot" -> { Screenshot.takeScreenshot(mc.gameRenderer.mainRenderTarget(), im -> { try { im.writeToFile(Path.of(a[1])); } catch (IOException e) { e.printStackTrace(); } im.close(); }); return "ok"; }
			case "quit" -> { mc.stop(); return "ok"; }
		}
		return "unknown " + a[0];
	}

	static void rec(String path) throws Exception {
		RenderTarget rt = mc.gameRenderer.mainRenderTarget(); W = rt.width; H = rt.height;
		log = new PrintWriter(new BufferedWriter(new FileWriter(path + ".jsonl", StandardCharsets.UTF_8)));
		ff = new ProcessBuilder("ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", W + "x" + H, "-r", "" + FPS, "-i", "-", "-vf", "vflip", "-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "17", "-b:v", "0", "-pix_fmt", "yuv420p", path + ".mp4").redirectError(new File(path + ".ff.log")).start();
		out = new ArrayBlockingQueue<>(40); OutputStream os = ff.getOutputStream(); final var q = out; final var pr = ff;
		writer = new Thread(() -> { try { byte[] b; while ((b = q.take()).length > 0) os.write(b); os.close(); pr.waitFor(); } catch (Exception e) { e.printStackTrace(); } }); writer.start();
		frame = 0; pending = 0; t0 = System.nanoTime();
	}
	static String stop() throws Exception {
		if (ff == null) return "norec"; var w = writer; var o = out; var l = log; ff = null; int n = frame;
		new Thread(() -> { try { Thread.sleep(400); o.put(new byte[0]); w.join(); l.close(); } catch (Exception e) { e.printStackTrace(); } }).start(); return "frames " + n;
	}
	public static void after() {
		if (ff == null) return;
		try {
			double t = now(); int want = (int) Math.floor(t * FPS); if (want < frame) return;
			RenderTarget rt = mc.gameRenderer.mainRenderTarget(); if (rt.width != W || rt.height != H) return;
			int rep = want - frame + 1; frame = want + 1; // 落ちたコマは同じ絵で埋めて時刻を守る
			long size = (long) W * H * 4; GpuBuffer b = pool.poll();
			if (b == null || b.size() != size) b = RenderSystem.getDevice().createBuffer(() -> "mcrec", GpuBuffer.USAGE_MAP_READ | GpuBuffer.USAGE_COPY_DST, size);
			final GpuBuffer buf = b; final var q = out;
			RenderSystem.getDevice().createCommandEncoder().copyTextureToBuffer(rt.getColorTexture(), buf, 0, () -> {
				byte[] d = new byte[(int) size]; try (var v = buf.map(true, false)) { v.data().get(0, d); } pool.add(buf);
				try { for (int i = 0; i < rep; i++) q.put(d); } catch (InterruptedException e) {}
			}, 0);
			LocalPlayer p = mc.player;
			if (p != null) { var c = mc.gameRenderer.mainCamera(); var cp = c.position(); synchronized (log) { log.printf(Locale.ROOT, "{\"f\":%d,\"t\":%.4f,\"rep\":%d,\"x\":%.3f,\"y\":%.3f,\"z\":%.3f,\"yaw\":%.2f,\"pitch\":%.2f,\"cx\":%.3f,\"cy\":%.3f,\"cz\":%.3f,\"hp\":%.1f}%n", frame - 1, t, rep, p.getX(), p.getY(), p.getZ(), p.getYRot(), p.getXRot(), cp.x, cp.y, cp.z, p.getHealth()); } }
		} catch (Throwable e) { e.printStackTrace(); }
	}
	static void start() throws Exception {
		t0 = System.nanoTime();
		mc.getSoundManager().addListener((s, w, r) -> { try { if (ff == null || s.getSound() == null) return; synchronized (log) { log.printf(Locale.ROOT, "{\"snd\":\"%s\",\"t\":%.4f,\"x\":%.2f,\"y\":%.2f,\"z\":%.2f,\"v\":%.3f,\"p\":%.3f,\"rel\":%b,\"att\":\"%s\",\"dist\":%d,\"src\":\"%s\",\"loop\":%b}%n", s.getSound().getPath(), now(), s.getX(), s.getY(), s.getZ(), s.getVolume(), s.getPitch(), s.isRelative(), s.getAttenuation(), s.getSound().getAttenuationDistance(), s.getSource(), s.isLooping()); } } catch (Throwable e) { e.printStackTrace(); } });
		Thread th = new Thread(() -> { try (ServerSocket ss = new ServerSocket(PORT, 5, InetAddress.getLoopbackAddress())) { System.out.println("MCREC READY"); while (true) { Socket s = ss.accept(); new Thread(() -> serve(s)).start(); } } catch (Exception e) { e.printStackTrace(); } });
		th.setDaemon(true); th.start();
	}
	static void serve(Socket s) {
		try (s; var in = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8)); var o = new PrintWriter(new OutputStreamWriter(s.getOutputStream(), StandardCharsets.UTF_8), true)) {
			String l; while ((l = in.readLine()) != null) { if (l.isBlank()) continue; var f = new CompletableFuture<String>(); inbox.add(new Object[] { l, f }); o.println(f.get(90, TimeUnit.SECONDS)); }
		} catch (Exception e) {}
	}
}
