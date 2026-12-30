"""从数据库里取排队的项目来跑，可以几个一起跑。运行：python -m app.worker"""
import os
import signal
import threading
import time

from app import db, projects, settings

IDLE_S = 1
stopping, busy = threading.Event(), set()


def say(pid: str, text: str) -> None:
    print(f"[{pid}] {text}", flush=True)


def work() -> None:
    while not stopping.is_set():
        p = db.take_next()
        if p is None:
            time.sleep(IDLE_S)
            continue
        busy.add(p["id"])
        say(p["id"], "开始")
        try:
            p = projects.run(p["id"], lambda text: say(p["id"], text))
        except Exception as e:                  # 连状态都没写成，多半是数据库或硬盘有问题。别让它带倒别的项目
            say(p["id"], f"没跑成：{type(e).__name__} {e}")
        else:
            say(p["id"], {"done": "做完了", "needs_confirm": f"停在 {projects.waiting_for(p)}，等确认"}.get(p["status"], f"出错：{p['error']}"))
        if not stopping.is_set():
            busy.discard(p["id"])


def main() -> None:
    if projects.working():
        return print("已经有一个在跑了，不用再开")
    db.moved()
    if lost := db.requeue_interrupted():
        print(f"上次有 {lost} 个项目跑到一半断了，接着做", flush=True)
    (settings.DATA / "worker.pid").write_text(str(os.getpid()))
    count = settings.load().app["worker"]["projects"]
    for _ in range(count):
        threading.Thread(target=work, daemon=True).start()
    calls = [getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)]
    for x in calls:                             # 被别的程序叫停、窗口被关掉，都跟按 Ctrl+C 一样收尾
        signal.signal(x, signal.default_int_handler)
    print(f"在等任务，最多 {count} 个项目一起做。按 Ctrl+C 停下", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        for x in calls:                         # 按 Ctrl+C 时，窗口和启动程序会各叫停一次，收尾只做一遍
            signal.signal(x, signal.SIG_IGN)
        stopping.set()
        time.sleep(1)                           # 等被打断的那几步把状态写完，再统一改回排队，下次启动接着做
        for pid in busy:
            db.change_project(pid, status="queued", error=None)
        print("\n停下了" + (f"，{len(busy)} 个没做完的下次接着做" if busy else ""))


if __name__ == "__main__":
    main()
