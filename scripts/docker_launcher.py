"""Docker 容器统一启动入口（支持单容器一体化运行与 Compose 拆分运行）

当 EMBEDDED_SCHEDULER=true（默认，用于 `docker run` 单容器一键部署）时：
  在同一个容器内同时启动调度服务（python -m scheduler.service）与 Streamlit Web，
  并负责信号转发（SIGTERM/SIGINT）及子进程退出联动。

当 EMBEDDED_SCHEDULER=false（用于 docker-compose.yml 的 web 服务，调度由独立
scheduler 容器承担）时：
  直接 exec Streamlit，作为主进程运行。
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def should_embed_scheduler() -> bool:
    """判断是否在当前容器内同时拉起定时调度子进程"""
    val = os.getenv("EMBEDDED_SCHEDULER", "true").strip().lower()
    return val not in ("0", "false", "no", "")


def ensure_pythonpath() -> str:
    """确保 PROJECT_ROOT 位于 PYTHONPATH 中，避免 streamlit run 子进程找不到 app 包"""
    root_str = str(PROJECT_ROOT)
    current = os.environ.get("PYTHONPATH", "")
    parts = [p for p in current.split(os.pathsep) if p] if current else []
    if root_str not in parts:
        parts.insert(0, root_str)
    updated = os.pathsep.join(parts)
    os.environ["PYTHONPATH"] = updated
    return updated


def build_streamlit_cmd() -> list[str]:
    """构造 Streamlit 启动命令（支持通过环境变量覆盖端口与监听地址）"""
    port = os.getenv("STREAMLIT_SERVER_PORT", "8501").strip() or "8501"
    addr = os.getenv("STREAMLIT_SERVER_ADDRESS", "0.0.0.0").strip() or "0.0.0.0"
    return [
        "streamlit",
        "run",
        "app/main.py",
        f"--server.address={addr}",
        f"--server.port={port}",
        "--server.headless=true",
        "--browser.gatherUsageStats=false",
    ]


def _terminate_process(proc: subprocess.Popen, timeout: float = 10.0) -> None:
    """优雅终止子进程，超时后强制结束"""
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.2)
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def main() -> int:
    os.chdir(PROJECT_ROOT)
    ensure_pythonpath()
    streamlit_cmd = build_streamlit_cmd()

    if not should_embed_scheduler():
        if os.name == "posix":
            os.execvp(streamlit_cmd[0], streamlit_cmd)
        return subprocess.call(streamlit_cmd)

    sched_proc = subprocess.Popen([sys.executable, "-m", "scheduler.service"])
    web_proc = subprocess.Popen(streamlit_cmd)

    shutting_down = False

    def _handle_signal(signum, frame):
        nonlocal shutting_down
        shutting_down = True
        for proc in (web_proc, sched_proc):
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        while True:
            web_rc = web_proc.poll()
            sched_rc = sched_proc.poll()

            if web_rc is not None:
                _terminate_process(sched_proc)
                return web_rc

            if sched_rc is not None:
                _terminate_process(web_proc)
                return sched_rc if sched_rc != 0 else (0 if shutting_down else 1)

            time.sleep(0.5)
    finally:
        _terminate_process(web_proc)
        _terminate_process(sched_proc)


if __name__ == "__main__":
    sys.exit(main())
