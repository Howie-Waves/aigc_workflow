"""Windows 上用它把后端、干活的程序、网页一次开好，由 Windows启动.bat 调用。Mac 上用的是 启动.command，两边做的事一样，改一个要改另一个。"""
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser

import httpx

from app import settings

API, WEB = int(os.environ.get("API_PORT", 8000)), int(os.environ.get("WEB_PORT", 5173))
PAGE = f"http://127.0.0.1:{WEB}"
LOGS = settings.DATA / "logs"
QUIET = {"HYPERFRAMES_NO_TELEMETRY": "1", "DO_NOT_TRACK": "1"}


def main() -> None:
    print("\nAI 电商视频，正在打开……", flush=True)
    if answers():
        print("已经开着了。")
        return show()
    for tool in ("node", "npm", "ffmpeg"):
        if not shutil.which(tool):
            sys.exit(f"这台电脑还没装 {tool}。先双击 {settings.INSTALLER}")
    for port in (API, WEB):
        if taken(port):
            sys.exit(f"{port} 这个端口被别的程序占着。可能是上次没关干净，重启电脑再试。")
    LOGS.mkdir(parents=True, exist_ok=True)
    if not (settings.ROOT / ".env").exists():
        shutil.copy(settings.ROOT / ".env.example", settings.ROOT / ".env")
        print(f"还没填配置。关掉这个窗口，双击 {settings.INSTALLER}，它会一步一步问你。")
    install()
    build()
    serve()


def answers() -> bool:
    try:
        return httpx.get(f"{PAGE}/api/health", timeout=2, trust_env=False).json().get("worker") is True
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def show() -> None:
    if not os.environ.get("NO_OPEN"):
        webbrowser.open(PAGE)


def taken(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def npm(*args: str, **more) -> subprocess.CompletedProcess:
    return subprocess.run([shutil.which("npm"), *args], **more)


def install() -> None:
    if not (settings.ROOT / "web/node_modules").exists():
        print("第一次用，装网页要用的东西，一两分钟……", flush=True)
        if npm("install", cwd=settings.ROOT / "web").returncode:
            sys.exit("没装上，看看网络，再双击一次。")
    # 动态字幕的工具。装不上也不要紧，会改用普通字幕
    editor = settings.ROOT / "editor"
    if not (editor / "node_modules").exists():
        print("第一次用，装做动态字幕要用的东西，几分钟……", flush=True)
        tool = editor / "node_modules/hyperframes/bin/hyperframes.mjs"
        if npm("install", cwd=editor).returncode or subprocess.run(["node", tool, "browser", "ensure"], env=os.environ | QUIET).returncode:
            print("没装上，先用普通字幕。想再装一次，就删掉 editor 里的 node_modules 文件夹再双击。")


def build() -> None:
    log = LOGS / "web.log"
    with log.open("wb") as f:
        code = npm("run", "build", cwd=settings.ROOT / "web", stdout=f, stderr=subprocess.STDOUT).returncode
    if code:
        print(log.read_text(encoding="utf-8", errors="replace")[-2000:])
        sys.exit("网页没打包成功，上面是原因。")


def serve() -> None:
    env = os.environ | {"PYTHONUTF8": "1", "API_TARGET": f"http://127.0.0.1:{API}"}
    with (LOGS / "api.log").open("ab") as api_log, (LOGS / "web.log").open("ab") as web_log:
        running = [
            subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(API), "--log-level", "warning"], cwd=settings.ROOT, env=env, stdout=api_log, stderr=subprocess.STDOUT),
            subprocess.Popen(["node", "node_modules/vite/bin/vite.js", "preview", "--port", str(WEB), "--strictPort"], cwd=settings.ROOT / "web", env=env, stdout=web_log, stderr=subprocess.STDOUT),
            worker := subprocess.Popen([sys.executable, "-m", "app.worker"], cwd=settings.ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace"),
        ]
        threading.Thread(target=echo, args=(worker,), daemon=True).start()
        try:
            for _ in range(120):
                if answers() or any(p.poll() is not None for p in running):
                    break
                time.sleep(0.5)
            if not answers():
                sys.exit("没开起来。原因在 data/logs 文件夹的 api.log、worker.log 和 web.log 里。")
            print(f"\n开好了：{PAGE}\n用的时候别关这个窗口。拍视频之前先去 AutoDL 开机，用完记得关机。\n下面是它正在做的事：\n", flush=True)
            show()
            while all(p.poll() is None for p in running):
                time.sleep(1)
            sys.exit("有一个程序自己停了。原因在 data/logs 文件夹的 api.log、worker.log 和 web.log 里。")
        except KeyboardInterrupt:
            print("\n正在停下……")
        finally:
            stop(running)


def echo(worker: subprocess.Popen) -> None:
    """干活的程序说的话，窗口里显示，也记下来。"""
    with (LOGS / "worker.log").open("a", encoding="utf-8") as f:
        for line in worker.stdout:
            print(line, end="", flush=True)
            f.write(line)
            f.flush()


def stop(running: list[subprocess.Popen]) -> None:
    """按 Ctrl+C 时它们自己也收到了，先等它们收尾，5 秒还不走的再关掉。"""
    until = time.time() + 5
    for p in running:
        try:
            p.wait(max(0.1, until - time.time()))
        except subprocess.TimeoutExpired:
            p.kill()


if __name__ == "__main__":
    main()
