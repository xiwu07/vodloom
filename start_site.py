# -*- coding: utf-8 -*-
"""双击「启动站点.bat」时真正干活的部分：把 serve_site.py 拉起来，然后开浏览器。

为什么不能直接在 bat 里 `python serve_site.py`：
cmd 窗口一关，子进程跟着走；而且路径含中文，bat 默认 GBK 编码容易写坏。
这里的做法是——bat 只留 ASCII 的几行，中文路径和判断全交给 Python。

和 start_queue.py 的区别：那边起的是长跑转写，这边起的是网页服务，
所以多一步「端口已经在听就直接开浏览器，别起第二个」。
serve_site.py 开了 allow_reuse_address，两个进程能同时绑 8800——
起来两个不是"多一层保险"，而是改了代码却看不到效果，必须挡住。
"""
import os
import subprocess
import sys
import time

from config import CFG

ROOT = os.path.dirname(os.path.abspath(__file__))
PORT = 8800
HOME = CFG["files"]["index"]

# serve_site.py 要 import 本项目的模块（page_map / cloud_split / corrections_rules /
# task_probe），系统 python 不一定装得齐。按顺序试，第一个能 import 通的就用它。
# 优先用环境变量指定的解释器，其次当前的，最后退回 PATH 里的 python。
# 写死某个绝对路径在别的机器上一定不存在，而且报出来的错会是「找不到文件」，
# 看不出跟依赖有关。
CANDIDATES = [
    os.environ.get("VODLOOM_PYTHON") or "",
    sys.executable,
    "python",
]


def pick_python():
    for p in CANDIDATES:
        if not p or not os.path.exists(p):
            continue
        try:
            r = subprocess.run([p, "-c", "import page_map, cloud_split, corrections_rules"],
                               cwd=ROOT, capture_output=True, timeout=30)
        except Exception:
            continue
        if r.returncode == 0:
            return p
    return None


def listeners(port=PORT):
    """谁在听这个端口。返回 pid 集合（可能不止一个，正是要防的情况）。

    netstat 在中文 Windows 上输出 GBK。用 text=True 让它按 UTF-8 解，
    解码会在读取线程里抛 UnicodeDecodeError，stdout 直接变成 None，
    外面 `out.splitlines()` 就炸——第一次就是栽在这。
    所以拿原始字节自己解，解不开的字节替换掉，不影响我们要的那几列。
    """
    try:
        r = subprocess.run(["netstat", "-ano", "-p", "TCP"],
                           capture_output=True, timeout=20)
    except Exception:
        return set()
    text = (r.stdout or b"").decode("gbk", errors="replace")
    pids = set()
    for line in text.splitlines():
        parts = line.split()
        # TCP  127.0.0.1:8800  0.0.0.0:0  LISTENING  1234
        if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(":%d" % port):
            pids.add(parts[4])
    return pids


def open_browser(url):
    try:
        os.startfile(url)          # noqa: 只在 Windows 用，双击场景就是要它弹出来
    except Exception as e:
        print("没能自动打开浏览器（%s），手动访问：%s" % (e, url))


def lan_ip():
    """本机在局域网里的地址。拿不到就返回空串，不猜。"""
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


def token_hint():
    if os.environ.get("DIGEST_TOKEN", "").strip():
        return "接口 key：已启用（外部请求要带 Authorization: Bearer <DIGEST_TOKEN>）"
    return "接口 key：未设置——局域网只能看页面，/api/* 与 /mcp 一律 401"


def main():
    no_open = "--no-open" in sys.argv
    # --lan：绑 0.0.0.0，同 WiFi 的手机也能看。不给就只绑回环（默认，安全的那一侧）。
    lan = "--lan" in sys.argv
    url = "http://127.0.0.1:%d/%s" % (PORT, HOME)

    pids = listeners()
    if pids:
        print("站点已经在跑（pid %s），不重复启动。" % "、".join(sorted(pids)))
        print(url)
        print(token_hint())
        if not no_open:
            open_browser(url)
        return 0

    py = pick_python()
    if not py:
        print("找不到能跑 serve_site.py 的解释器（缺 page_map / cloud_split 等模块）。")
        print("改 start_site.py 顶部的 CANDIDATES，填一个装好依赖的 python.exe。")
        return 1

    logdir = os.path.join(ROOT, "logs")
    os.makedirs(logdir, exist_ok=True)
    out = open(os.path.join(logdir, "site.log"), "a", encoding="utf-8", errors="replace")
    # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP：关掉 cmd 窗口不影响它。
    flags = 0x00000008 | 0x00000200
    p = subprocess.Popen([py, "serve_site.py"] + (["--lan"] if lan else []), cwd=ROOT,
                         stdout=out, stderr=subprocess.STDOUT,
                         creationflags=flags, close_fds=True)

    # 起来要一两秒（要载入 classify.json、建线程池）。等到端口真的在听再说"已启动"，
    # 不要一 Popen 就报成功——那是这个项目栽过最多的假成功。
    for _ in range(40):
        time.sleep(0.5)
        live = listeners()
        if live:
            # 报实际在听的那个 pid，不是 Popen 拿到的那个：
            # venv 的 Scripts\python.exe 是 launcher，它会另起一个真解释器
            # （实测 Popen 得 29016，真正占端口的是 2600）。pid 报错了，
            # 以后想按 pid 杀进程就会杀空。
            print("已启动（pid %s）。关掉这个窗口不影响它。" % "、".join(sorted(live)))
            print(url)
            if lan:
                ip = lan_ip()
                if ip:
                    print("同 WiFi 用：http://%s:%d/%s" % (ip, PORT, HOME))
            print(token_hint())
            if not no_open:
                open_browser(url)
            return 0
        if p.poll() is not None:
            break

    print("启动失败，进程已退出。看 logs\\site.log 末尾：")
    print("  logs\\site.log")
    return 1


if __name__ == "__main__":
    sys.exit(main())
