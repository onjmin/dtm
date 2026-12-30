"""Minecraft 26.2 を窓なし・無音で起こし、McRec（src/）を差し込む。.minecraft は読むだけ。
使い方: python launch.py <作業フォルダ>  （ゲームの保存先は <作業フォルダ>/game）"""
import json, os, subprocess, sys
from pathlib import Path
VER = "26.2"; HERE = Path(__file__).resolve().parent
MC = Path(os.environ["APPDATA"]) / ".minecraft"; JDK = Path(r"C:\Program Files\Java\jdk-25\bin")
work = Path(sys.argv[1]).resolve(); game = work / "game"; build = work / "agent"
def allowed(rules):
    ok = not rules
    for r in rules or []:
        o = r.get("os", {})
        if o.get("name", "windows") == "windows" and "arch" not in o: ok = r["action"] == "allow"
    return ok
d = json.loads((MC / f"versions/{VER}/{VER}.json").read_text(encoding="utf-8")); cp = []
for l in d["libraries"]:
    a = l.get("downloads", {}).get("artifact")
    if not a or not allowed(l.get("rules")): continue
    p = MC / "libraries" / a["path"]
    if not p.exists():
        alt = Path(str(p).replace("3.4.1-mojang-2.15.0.3", "3.4.1"))  # freetype だけ素の 3.4.1 で代える
        if alt.exists(): p = alt
        else: print("無い:", a["path"]); continue
    cp.append(str(p))
cp.append(str(MC / f"versions/{VER}/{VER}.jar"))
for x in (game, build): x.mkdir(parents=True, exist_ok=True)
subprocess.run([JDK / "javac", "-nowarn", "-encoding", "UTF-8", "-cp", ";".join(cp), "-d", build, *(HERE / "src").glob("*.java")], check=True)
(build / "m.txt").write_text("Premain-Class: Agent\nCan-Retransform-Classes: true\n")
jar = work / "mcrec.jar"; subprocess.run([JDK / "jar", "cfm", jar, build / "m.txt", "-C", build, "."], check=True)
nat = work / "natives"; nat.mkdir(exist_ok=True)
if not (game / "options.txt").exists():
    (game / "options.txt").write_text("\n".join(["lang:ja_jp", "guiScale:3", "renderDistance:16", "simulationDistance:12", "maxFps:120", "enableVsync:false", "pauseOnLostFocus:false", 'inactivityFpsLimit:"minimized"', "tutorialStep:none", "narrator:0", "onboardAccessibility:false", "skipMultiplayerWarning:true", "joinedFirstServer:true", "telemetryOptInExtra:false", "soundCategory_music:0.0", "fov:0.0", "bobView:true", "autoJump:true", 'resourcePacks:["vanilla","file/jikkyou"]']) + "\n", encoding="utf-8")
env = {**os.environ, "ALSOFT_DRIVERS": "null"}  # スピーカーに出さない
args = [JDK / "java", "-Xmx6G", f"-javaagent:{jar}", "--enable-native-access=ALL-UNNAMED", "--add-exports", "java.base/jdk.internal.misc=ALL-UNNAMED", f"-Dorg.lwjgl.system.SharedLibraryExtractPath={nat}", f"-Djna.tmpdir={nat}", f"-Dio.netty.native.workdir={nat}",
        "-cp", ";".join(cp), d["mainClass"], "--username", "Zundamon", "--version", VER, "--gameDir", game, "--assetsDir", MC / "assets", "--assetIndex", d["assetIndex"]["id"], "--uuid", "00000000000000000000000000000001", "--accessToken", "0", "--versionType", "release", "--width", "1920", "--height", "1080"]
(work / "args.txt").write_text("\n".join('"' + str(a).replace("\\", "\\\\") + '"' for a in args[1:]), encoding="utf-8")
sys.exit(subprocess.run([args[0], f"@{work / 'args.txt'}"], cwd=game, env=env).returncode)
