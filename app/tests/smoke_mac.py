"""Does the packaged CodeMap.app work on this Mac? Run by build.sh --test and by GitHub Actions.

    app/.venv/bin/python app/tests/smoke_mac.py        (after build.sh)

Everything happens in a temporary folder used as the home folder: no real map, setting or AI connection is touched.
The app is started like Finder starts it (bare PATH), with a small made-up Unity project.
"""
from __future__ import annotations

import http.client
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR))
import mac_update  # noqa: E402

BUNDLE = APP_DIR / "dist" / "CodeMap.app"
BARE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
GUID = "0123456789abcdef0123456789abcdef"
failed: list[str] = []


def check(ok, what: str, more: str = "") -> bool:
    print(("✓ " if ok else "✗ ") + what + (f"\n    {more.strip()[-1500:]}" if more and not ok else ""), flush=True)
    if not ok:
        failed.append(what)
    return bool(ok)


def make_project(folder: Path) -> Path:
    """Two scripts (Foo calls Bar), a prefab holding Foo, a csproj with Windows slashes, in a folder with a space
    and accents, inside a git repo."""
    p = folder / "Dự án thử" / "Game"
    (p / "Assets" / "Scripts").mkdir(parents=True)
    (p / "ProjectSettings").mkdir()
    (p / "ProjectSettings" / "ProjectSettings.asset").write_text("%YAML 1.1\n", encoding="utf-8")
    (p / "Assets" / "Scripts" / "Foo.cs").write_text(
        "public class Foo : UnityEngine.MonoBehaviour {\n    public void Start() { new Bar().Hit(3); }\n}\n", encoding="utf-8")
    (p / "Assets" / "Scripts" / "Foo.cs.meta").write_text(f"fileFormatVersion: 2\nguid: {GUID}\n", encoding="utf-8")
    (p / "Assets" / "Scripts" / "Bar.cs").write_text(
        "public class Bar {\n    public int Hit(int n) { return n; }\n}\n"
        "namespace UnityEngine { public class MonoBehaviour { } }\n", encoding="utf-8")
    (p / "Assets" / "Thing.prefab").write_text(
        "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!1 &100\nGameObject:\n  m_Component:\n  - component: {fileID: 200}\n"
        "  m_Name: Thing\n--- !u!114 &200\nMonoBehaviour:\n  m_GameObject: {fileID: 100}\n"
        f"  m_Script: {{fileID: 11500000, guid: {GUID}, type: 3}}\n", encoding="utf-8")
    (p / "Assembly-CSharp.csproj").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<Project ToolsVersion="4.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">\n'
        "  <PropertyGroup><AssemblyName>Assembly-CSharp</AssemblyName><LangVersion>9.0</LangVersion></PropertyGroup>\n"
        '  <ItemGroup><Compile Include="Assets\\Scripts\\Foo.cs" /><Compile Include="Assets\\Scripts\\Bar.cs" /></ItemGroup>\n'
        "</Project>\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(p.parent)], check=False)
    return p


def request(port: int, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    con = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        con.request(method, path, json.dumps(body) if body is not None else None,
                    {"Content-Type": "application/json", **(headers or {})})
        r = con.getresponse()
        return r.status, json.loads(r.read() or b"{}")
    finally:
        con.close()


def main() -> int:
    if sys.platform != "darwin" or not BUNDLE.is_dir():
        print("Cần macOS và app/dist/CodeMap.app (chạy build.sh trước).")
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="codemap-smoke-")).resolve()
    home = tmp / "home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": BARE_PATH, "TMPDIR": os.environ.get("TMPDIR", "/tmp"), "SHELL": "/bin/zsh",
           "USER": os.environ.get("USER", "me"), "PYTHONIOENCODING": "utf-8", "LANG": "en_US.UTF-8"}
    cli = str(BUNDLE / "Contents" / "MacOS" / "codemap-cli")

    def run(*args, stdin: str | None = None, timeout: int = 180) -> tuple[int, str]:
        r = subprocess.run([cli, *args], env=env, cwd=str(home), capture_output=True, encoding="utf-8", errors="replace",
                           timeout=timeout, input=stdin or "")
        return r.returncode, r.stdout + r.stderr

    app = None
    try:
        info = plistlib.loads((BUNDLE / "Contents" / "Info.plist").read_bytes())
        check(info["CFBundleExecutable"] == "CodeMap" and not info.get("LSBackgroundOnly"), "Info.plist: app có cửa sổ")

        # ---- command line: C# reader, Unity wiring, lookups
        project = make_project(tmp)
        rc, out = run("doctor", "--project", str(project))
        check("có sẵn trong app" in out, "doctor", out)
        rc, out = run("build", "--project", str(project))
        check(rc == 0, "dựng bản đồ", out)
        rc, out = run("build", "--project", str(project))
        check(rc == 0 and "Không có gì đổi" in out, "dựng lại: không có gì đổi", out)
        rc, out = run("usages", "--project", str(project), "Bar.Hit")
        check(rc == 0 and "Foo.cs:2" in out, "tra chỗ dùng của Bar.Hit", out)
        rc, out = run("node", "--project", str(project), "Foo")
        check(rc == 0 and "Thing.prefab" in out, "prefab gắn script Foo", out)

        # ---- MCP server, as Claude Code / Codex start it
        ask = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                   "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1"}}},
               {"jsonrpc": "2.0", "method": "notifications/initialized"},
               {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        rc, out = run("mcp", stdin="".join(json.dumps(x) + "\n" for x in ask))
        check('"map_usages"' in out and '"app_show"' in out, "MCP: danh sách công cụ", out)

        # ---- the window
        (home / ".iw-code-map-app.json").write_text(json.dumps({"recent": [str(project)]}), encoding="utf-8")
        log = open(tmp / "app.log", "wb")
        app = subprocess.Popen([str(BUNDLE / "Contents" / "MacOS" / "CodeMap")], env=env, cwd="/", stdout=log, stderr=log,
                               stdin=subprocess.DEVNULL)
        live = home / ".iw-code-map-live" / f"{app.pid}.json"
        state, win, end = {}, None, time.time() + 90
        while time.time() < end and app.poll() is None:
            if win is None and live.is_file():
                win = json.loads(live.read_text(encoding="utf-8"))
            if win:
                _, state = request(win["port"], "POST", "/api/ui", {"action": "info"}, {"X-CodeMap-Key": win["key"]})
                if state.get("page"):
                    break
            time.sleep(0.5)
        said = (tmp / "app.log").read_text(encoding="utf-8", errors="replace")
        check(bool(win), "app mở server", said)
        check(bool(state.get("page")), "cửa sổ tải xong trang", f"{state}\n{said}")
        check(state.get("project") == str(project) and state.get("hasMap"), "app mở lại project lần trước", str(state))
        if state.get("page"):
            # asks the page to fly to Foo on the whole-project map: it answers "Quanh một nút" when that map is not drawn
            _, r = request(win["port"], "POST", "/api/ui", {"action": "show", "args": {"id": "T:Foo", "view": "overview", "who": "smoke"}},
                           {"X-CodeMap-Key": win["key"]})
            drawn = r.get("ok") and "Toàn cảnh" in r.get("text", "")
            probe = subprocess.run([sys.executable, str(Path(__file__).with_name("webgl_probe.py"))], capture_output=True,
                                   encoding="utf-8", errors="replace", timeout=120).stdout.strip()
            print("  WebGL trên máy này:", probe or "không đo được")
            if drawn or not probe.startswith("no "):
                check(drawn, "vẽ được Toàn cảnh", str(r))
            else:
                check(r.get("ok"), "máy không có WebGL: vẫn xem được Quanh một nút", str(r))
        shot = os.environ.get("SMOKE_SCREENSHOT")
        if shot:
            time.sleep(4)
            subprocess.run(["/usr/sbin/screencapture", "-x", shot], check=False)
        if win:
            _, upd = request(win["port"], "GET", "/api/app-update?force=1")
            if upd.get("enabled"):       # only a build with --update-repo checks
                err = upd.get("checkError", "")
                check("Không nối được" not in err, "hỏi GitHub về bản mới", str(upd))
                print("  bản mới nhất trên GitHub:", upd.get("latest") or err)
            rc, out = run("home", str(tmp / "elsewhere"))
            check(rc != 0 and "đang mở bản đồ" in out, "không chuyển bản đồ khi app đang mở", out)

        # ---- quit like Cmd+Q: the app must tidy up behind itself
        r = subprocess.run(["/usr/bin/osascript", "-e", f'tell application "{BUNDLE}" to quit'], capture_output=True,
                           encoding="utf-8", timeout=60)
        if r.returncode == 0:
            try:
                app.wait(20)
            except subprocess.TimeoutExpired:
                pass
            check(app.poll() is not None, "app thoát khi bấm Quit")
            check(not live.exists(), "app dọn dẹp khi thoát")
        else:
            print("  (bỏ qua thử Quit: macOS không cho điều khiển app)", r.stderr.strip()[-200:])

        # ---- update: the .dmg replaces an installed copy
        dmgs = sorted((APP_DIR / "dist").glob(f"CodeMap-{info['CFBundleShortVersionString']}-mac-*.dmg"))
        if dmgs:
            place = tmp / "Applications"
            place.mkdir()
            installed = place / "CodeMap.app"
            subprocess.run(["/usr/bin/ditto", str(BUNDLE), str(installed)], check=True)
            (installed / "Contents" / "Resources" / "old.txt").write_text("old", encoding="utf-8")
            dmg = tmp / "update" / dmgs[0].name
            dmg.parent.mkdir()
            shutil.copy(dmgs[0], dmg)
            gone = subprocess.Popen(["/usr/bin/true"])
            gone.wait()
            inst = mac_update.MacInstaller(installed, True, opener="/bin/echo")
            check(inst.blocked() == "", "cập nhật: thư mục ghi được", inst.blocked())
            cmd = inst.prepare(dmg, info["CFBundleShortVersionString"])
            cmd[2] = str(gone.pid)       # the "running app" the script waits for: one that has quit
            r = subprocess.run(cmd, capture_output=True, encoding="utf-8", timeout=120)
            fresh = not (installed / "Contents" / "Resources" / "old.txt").exists()
            check(r.returncode == 0 and str(installed) in r.stdout and fresh, "cập nhật: thay app bằng bản trong .dmg",
                  r.stdout + r.stderr)
            check(sorted(x.name for x in place.iterdir()) == ["CodeMap.app"], "cập nhật: không để lại thư mục thừa",
                  str(list(place.iterdir())))
            r = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(installed)],
                               capture_output=True, encoding="utf-8")
            check(r.returncode == 0, "cập nhật: chữ ký còn nguyên", r.stderr)
            try:
                inst.prepare(dmg, "9.9.9")
                check(False, "cập nhật: từ chối bản sai số")
            except RuntimeError:
                check(installed.is_dir() and len(list(place.iterdir())) == 1, "cập nhật: từ chối bản sai số")
        else:
            print("  (không có .dmg: bỏ qua thử cập nhật)")
    finally:
        if app and app.poll() is None:
            app.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'ĐẠT' if not failed else 'LỖI: ' + '; '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
