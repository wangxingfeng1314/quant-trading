"""Docker 与跨平台部署改造回归测试"""
import json
import os
import time
from pathlib import Path

import pytest


def test_core_config_docker_settings():
    """验证 SQLITE_TIMEOUT 与 LOG_DIR 配置存在且有效"""
    from core import config

    assert isinstance(config.SQLITE_TIMEOUT, float)
    assert config.SQLITE_TIMEOUT >= 5.0
    assert isinstance(config.LOG_DIR, Path)
    assert config.LOG_DIR.exists()
    assert isinstance(config.DB_PATH, Path)


def test_update_lock_cross_container_not_stolen_and_expires(tmp_path, monkeypatch):
    """不同容器 hostname 的近期锁即使在本容器查不到 PID 也不得抢占；超时后才回收"""
    import data.storage as st

    nested_lock = tmp_path / "nested_storage" / ".update.lock"
    monkeypatch.setattr(st, "_LOCK_FILE", nested_lock)
    monkeypatch.setattr(st, "_LOCK_OWNER_META", None)

    # 1. 模拟另一台容器持有的近期锁（PID 在本容器不存在，但 hostname 不同且未超时）
    nested_lock.parent.mkdir(parents=True, exist_ok=True)
    nested_lock.mkdir()
    st._write_lock_meta(
        nested_lock,
        {
            "pid": 99999999,
            "hostname": "other-container-id",
            "created_at": time.time(),
            "owner_token": "remote-token",
        },
    )

    assert st.acquire_update_lock(timeout=1, max_stale_seconds=600) is False
    assert nested_lock.exists(), "跨容器未超时锁不得被误判为死锁强删"

    # 2. 当该跨容器锁已超过 max_stale_seconds，应自动回收并成功接管
    st._write_lock_meta(
        nested_lock,
        {
            "pid": 99999999,
            "hostname": "other-container-id",
            "created_at": time.time() - 120,
            "owner_token": "remote-token",
        },
    )
    assert st.acquire_update_lock(timeout=2, max_stale_seconds=10) is True
    try:
        meta = json.loads((nested_lock / "lock_info.json").read_text(encoding="utf-8"))
        assert meta["pid"] == os.getpid()
        assert "hostname" in meta
    finally:
        st.release_update_lock()
    assert not nested_lock.exists()


def test_update_lock_same_host_dead_pid_recovered_and_creates_parent(tmp_path, monkeypatch):
    """同主机死 PID 立即回收，且锁目录的父目录不存在时能自动创建"""
    import socket

    import data.storage as st

    missing_parent_lock = tmp_path / "fresh_vol" / "sub" / ".update.lock"
    monkeypatch.setattr(st, "_LOCK_FILE", missing_parent_lock)
    monkeypatch.setattr(st, "_LOCK_OWNER_META", None)

    # 首次在父目录不存在时直接获取锁，应自动 mkdir 父目录并成功
    assert st.acquire_update_lock(timeout=1) is True
    st.release_update_lock()
    assert not missing_parent_lock.exists()

    # 同主机下的死 PID（尚未达到 max_stale_seconds）也应立即回收
    missing_parent_lock.mkdir()
    st._write_lock_meta(
        missing_parent_lock,
        {
            "pid": 99999999,
            "hostname": socket.gethostname(),
            "created_at": time.time(),
            "owner_token": "dead-local-token",
        },
    )
    assert st.acquire_update_lock(timeout=2, max_stale_seconds=600) is True
    st.release_update_lock()
    assert not missing_parent_lock.exists()


def test_scheduler_heartbeat_and_healthcheck(tmp_path, monkeypatch):
    """验证调度器心跳读写与 check_health 各种状态判定"""
    import scheduler.service as svc

    db_file = tmp_path / "storage" / "quant.db"
    monkeypatch.setattr(svc, "DB_PATH", db_file)

    # 未生成心跳文件 -> False
    assert svc.read_heartbeat() is None
    assert svc.check_health() is False

    # running 且新鲜 -> True
    hb_path = svc.write_heartbeat("running", next_run_time="2026-12-08 15:10:00+08:00")
    assert hb_path.exists()
    meta = svc.read_heartbeat()
    assert meta["status"] == "running"
    assert meta["next_run_time"] == "2026-12-08 15:10:00+08:00"
    assert svc.check_health(max_age_seconds=180) is True

    # disabled 且新鲜 -> True（允许禁用调度器时容器仍健康）
    svc.write_heartbeat("disabled")
    assert svc.check_health(max_age_seconds=180) is True

    # stopped -> False
    svc.write_heartbeat("stopped")
    assert svc.check_health(max_age_seconds=180) is False

    # 过期心跳 -> False
    svc.write_heartbeat("running")
    stale = json.loads(hb_path.read_text(encoding="utf-8"))
    stale["updated_at"] = time.time() - 600
    hb_path.write_text(json.dumps(stale), encoding="utf-8")
    assert svc.check_health(max_age_seconds=180) is False


def test_scheduler_service_healthcheck_cli_exit_code(tmp_path, monkeypatch):
    """验证 python -m scheduler.service --healthcheck 的退出码行为"""
    import scheduler.service as svc

    monkeypatch.setattr(svc, "DB_PATH", tmp_path / "storage" / "quant.db")

    with pytest.raises(SystemExit) as exc_bad:
        svc.main(["--healthcheck"])
    assert exc_bad.value.code == 1

    svc.write_heartbeat("running")
    with pytest.raises(SystemExit) as exc_ok:
        svc.main(["--healthcheck"])
    assert exc_ok.value.code == 0


def test_sidebar_scheduler_caption_cross_platform(tmp_path, monkeypatch):
    """验证 Linux/Docker 下侧边栏定时任务文案读取心跳且不调用 schtasks"""
    import app.st_utils as st_utils
    import core.config as cfg
    import scheduler.service as svc

    monkeypatch.setattr(svc, "DB_PATH", tmp_path / "storage" / "quant.db")
    monkeypatch.setattr(st_utils, "_is_windows", lambda: False)
    monkeypatch.setattr(cfg, "SCHEDULER_ENABLED", True)

    def _forbid_subprocess(*args, **kwargs):
        raise AssertionError("Linux 下不应调用 schtasks")

    monkeypatch.setattr(st_utils.subprocess, "run", _forbid_subprocess)

    # 1. 无心跳且启用调度
    assert "调度服务未运行" in st_utils.get_scheduler_status_caption()

    # 2. 写入运行中心跳
    svc.write_heartbeat("running", next_run_time="2026-12-08 15:10:00+08:00")
    caption_running = st_utils.get_scheduler_status_caption()
    assert "运行中" in caption_running
    assert "12-08 15:10" in caption_running

    # 3. 写入禁用心跳
    svc.write_heartbeat("disabled")
    assert "已禁用" in st_utils.get_scheduler_status_caption()

    # 4. 无心跳且配置禁用
    svc.get_heartbeat_path().unlink()
    monkeypatch.setattr(cfg, "SCHEDULER_ENABLED", False)
    assert "已禁用" in st_utils.get_scheduler_status_caption()

    # 5. app/main.py 委托给 get_scheduler_status_caption
    main_src = Path("app/main.py").read_text(encoding="utf-8")
    assert "get_scheduler_status_caption" in main_src


def test_docker_launcher_config(monkeypatch):
    """验证单容器一体化启动器的环境变量解析与 Streamlit 命令构造"""
    import scripts.docker_launcher as launcher

    monkeypatch.delenv("EMBEDDED_SCHEDULER", raising=False)
    assert launcher.should_embed_scheduler() is True

    for falsy in ("false", "0", "no", ""):
        monkeypatch.setenv("EMBEDDED_SCHEDULER", falsy)
        assert launcher.should_embed_scheduler() is False

    monkeypatch.setenv("EMBEDDED_SCHEDULER", "true")
    assert launcher.should_embed_scheduler() is True

    monkeypatch.setenv("STREAMLIT_SERVER_PORT", "9000")
    monkeypatch.setenv("STREAMLIT_SERVER_ADDRESS", "127.0.0.1")
    cmd = launcher.build_streamlit_cmd()
    assert cmd[:3] == ["streamlit", "run", "app/main.py"]
    assert "--server.port=9000" in cmd
    assert "--server.address=127.0.0.1" in cmd

    monkeypatch.delenv("PYTHONPATH", raising=False)
    updated = launcher.ensure_pythonpath()
    assert str(launcher.PROJECT_ROOT) in updated.split(os.pathsep)
    assert os.environ["PYTHONPATH"] == updated
    # 重复调用不应产生重复路径
    assert launcher.ensure_pythonpath() == updated


def test_docker_artifacts_validity():
    """验证 Docker 部署所需文件完整、行尾为 LF 且配置无高危陷阱"""
    root = Path(".")
    required_files = [
        "Dockerfile",
        "docker-compose.yml",
        "docker-compose.build.yml",
        ".dockerignore",
        "docker/entrypoint.sh",
        "docker/Caddyfile",
        "deploy.sh",
        "install.sh",
        "scripts/docker_launcher.py",
        ".github/workflows/docker-publish.yml",
        ".gitattributes",
        "docs/DEPLOY_ORACLE_CLOUD.md",
    ]
    for rel in required_files:
        p = root / rel
        assert p.exists(), f"缺少部署文件: {rel}"

    # Linux 脚本与 Docker / Workflow 文件绝不能含 CRLF
    for lf_file in (
        "docker/entrypoint.sh",
        "deploy.sh",
        "install.sh",
        "Dockerfile",
        "docker-compose.yml",
        "docker-compose.build.yml",
        "docker/Caddyfile",
        ".dockerignore",
        ".github/workflows/docker-publish.yml",
    ):
        raw = (root / lf_file).read_bytes()
        assert b"\r\n" not in raw, f"{lf_file} 包含 CRLF，将导致 Linux 容器或脚本运行失败"

    compose_text = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "ghcr.io/wangxingfeng1314/quant-trading:latest" in compose_text
    assert 'EMBEDDED_SCHEDULER: "false"' in compose_text
    assert "\n    build:" not in compose_text, "docker-compose.yml 不应包含 build 段，以支持零克隆直接拉取"
    assert "./storage:/app/storage" in compose_text
    assert "./data:/app/data" not in compose_text, "严禁挂载 ./data:/app/data 覆盖代码包"
    assert "TZ: Asia/Shanghai" in compose_text
    assert "DB_PATH: /app/storage/quant.db" in compose_text
    assert "PYTHONPATH: /app" in compose_text
    assert '"python", "-m", "scheduler.service"' in compose_text

    dockerfile_text = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "EMBEDDED_SCHEDULER=true" in dockerfile_text
    assert "PYTHONPATH=/app" in dockerfile_text
    assert "scripts/docker_launcher.py" in dockerfile_text

    dockerignore_text = (root / ".dockerignore").read_text(encoding="utf-8")
    assert ".env" in dockerignore_text
    assert "*.db" in dockerignore_text

    readme_text = (root / "README.md").read_text(encoding="utf-8")
    assert "install.sh" in readme_text
    assert "docker run" in readme_text


def test_akshare_timeout_guard_injects_timeout(monkeypatch):
    """验证 call_akshare 对支持/不支持 timeout 参数的接口均能注入请求超时且兼容无参桩函数"""
    import requests
    import data.fetcher as fetcher

    seen_session_timeouts = []

    def _fake_request(self, method, url, *args, **kwargs):
        seen_session_timeouts.append(kwargs.get("timeout"))
        return "ok"

    monkeypatch.setattr(requests.Session, "request", _fake_request)
    monkeypatch.setattr(fetcher, "_REQUESTS_PATCHED", False)

    def _with_timeout(symbol, timeout=None):
        requests.Session().request("GET", f"https://example.com/{symbol}", timeout=timeout)
        return timeout

    def _without_timeout(symbol):
        requests.Session().request("GET", f"https://example.com/{symbol}")
        return "no-arg"

    assert fetcher.call_akshare(_with_timeout, "600036", timeout=12.0) == 12.0
    assert fetcher.call_akshare(_without_timeout, "510300", timeout=9.0) == "no-arg"
    assert fetcher.call_akshare(lambda: "zero-arg", timeout=9.0) == "zero-arg"
    assert seen_session_timeouts == [12.0, 9.0]


def test_baostock_eof_guard_and_socket_timeout(monkeypatch):
    """验证 baostock_session 强制给现有连接加超时且 EOF 时不会死循环"""
    import data.fetcher as fetcher
    import baostock as bs
    import baostock.common.context as bs_ctx
    import baostock.util.socketutil as sockutil

    class _DummySock:
        def __init__(self):
            self.timeout_val = None

        def settimeout(self, t):
            self.timeout_val = t

        def sendall(self, data):
            pass

        def recv(self, n):
            return b""  # 模拟对端半关闭立即返回 EOF

    dummy = _DummySock()
    monkeypatch.setattr(bs_ctx, "default_socket", dummy, raising=False)
    monkeypatch.setattr(fetcher, "_bs_eof_patched", False)
    monkeypatch.setattr(fetcher, "_bs_logged_in", True)
    monkeypatch.setattr(bs, "logout", lambda: None)

    with fetcher.baostock_session(timeout=17.5):
        assert dummy.timeout_val == 17.5
        # 若未打 EOF 防护补丁，此处 recv 返回 b"" 会无限死循环
        assert sockutil.send_msg("ping") is None


def test_scheduler_watchdog_stalled_detection(tmp_path, monkeypatch):
    """验证调度任务卡死计时、stalled 心跳判不健康以及异常退出后计时清零"""
    import scheduler
    import scheduler.service as svc

    monkeypatch.setattr(svc, "DB_PATH", tmp_path / "storage" / "quant.db")
    svc.write_heartbeat("stalled")
    assert svc.check_health(max_age_seconds=180) is False
    assert svc.is_job_stalled(1801.0, 1800) is True
    assert svc.is_job_stalled(120.0, 1800) is False

    import scripts.init_data as init_data
    import data.storage as storage

    monkeypatch.setattr(scheduler, "is_trading_weekday", lambda *a, **kw: True)
    monkeypatch.setattr(init_data, "run_update", lambda **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(storage, "update_lock", lambda **kw: _NullCtx())

    assert scheduler.get_active_job_elapsed() == 0.0
    scheduler.update_data_job()
    assert scheduler.get_active_job_elapsed() == 0.0


class _NullCtx:
    def __enter__(self):
        return True

    def __exit__(self, *args):
        return False


