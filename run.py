"""A股量化交易系统 - Streamlit入口"""
import atexit
import os
import subprocess
import sys

from app.runtime_utils import get_dual_stack_server_address, register_static_mimetypes

if __name__ == "__main__":
    register_static_mimetypes()
    try:
        from data.storage import init_db
        import scheduler as _scheduler

        init_db()
        _scheduler.start()
        atexit.register(_scheduler.stop)
    except Exception:
        pass
    listen_addr = os.getenv("STREAMLIT_SERVER_ADDRESS") or get_dual_stack_server_address()
    listen_port = os.getenv("STREAMLIT_SERVER_PORT", "8501")
    browser_addr = os.getenv("STREAMLIT_BROWSER_SERVER_ADDRESS", "127.0.0.1")
    print(f"🚀 启动 A股量化交易系统，请访问: http://localhost:{listen_port} 或 http://127.0.0.1:{listen_port}", flush=True)
    args = [
        "streamlit",
        "run",
        "app/main.py",
        "--server.address",
        listen_addr,
        "--server.port",
        listen_port,
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
        "--browser.serverAddress",
        browser_addr,
    ]
    try:
        from streamlit.web import cli as stcli

        sys.argv = args
        sys.exit(stcli.main())
    except ImportError:
        subprocess.run([sys.executable, "-m", *args])
