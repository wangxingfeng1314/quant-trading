"""A股量化交易系统 - 定时调度独立服务入口

用法:
    python -m scheduler.service                # 前台运行（按 Ctrl+C 停止）
    python -m scheduler.service --healthcheck  # Docker 健康检查（0=健康，1=异常）
"""
import argparse
import json
import logging
import logging.handlers
import os
import signal
import socket
import sys
import time
from datetime import datetime
from pathlib import Path

# 确保项目根目录在 sys.path 中
PROJECT_ROOT = Path(__file__).parent.parent.resolve()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import (  # noqa: E402
    DB_PATH,
    LOG_DIR,
    SCHEDULER_ENABLED,
    SCHEDULER_HOUR,
    SCHEDULER_MINUTE,
)

# 日志配置
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.handlers.RotatingFileHandler(
            LOG_DIR / "scheduler_service.log",
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        ),
    ],
)
logger = logging.getLogger("scheduler_service")

_HEARTBEAT_INTERVAL_SECONDS = 60
_DEFAULT_MAX_JOB_SECONDS = 1800


def get_max_job_seconds() -> int:
    """单次定时任务允许的最大持续秒数（超时判定卡死，触发容器自愈重启）。"""
    raw = os.getenv("SCHEDULER_MAX_JOB_SECONDS", "").strip()
    if raw:
        try:
            return max(60, int(raw))
        except ValueError:
            pass
    return _DEFAULT_MAX_JOB_SECONDS


def is_job_stalled(elapsed_seconds: float, max_job_seconds: int | None = None) -> bool:
    """判断定时任务是否已超时卡死。"""
    limit = _DEFAULT_MAX_JOB_SECONDS if max_job_seconds is None else max_job_seconds
    return elapsed_seconds > float(limit)


def get_heartbeat_path() -> Path:
    """获取调度器心跳文件路径（与数据库同目录，便于多容器共享）"""
    return DB_PATH.parent / ".scheduler_heartbeat.json"


def write_heartbeat(status: str, next_run_time: str | None = None) -> Path:
    """原子写入调度器心跳状态（供 Docker HEALTHCHECK 与 Web UI 读取）"""
    hb_path = get_heartbeat_path()
    hb_path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    payload = {
        "status": status,
        "pid": os.getpid(),
        "hostname": socket.gethostname(),
        "updated_at": now,
        "updated_str": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
        "schedule": f"{SCHEDULER_HOUR:02d}:{SCHEDULER_MINUTE:02d}",
        "next_run_time": next_run_time,
    }
    tmp_path = hb_path.parent / f".scheduler_heartbeat.{os.getpid()}.tmp"
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(str(tmp_path), str(hb_path))
    return hb_path


def read_heartbeat() -> dict | None:
    """读取调度器心跳状态；文件缺失或损坏时返回 None"""
    hb_path = get_heartbeat_path()
    if not hb_path.exists():
        return None
    try:
        data = json.loads(hb_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def check_health(max_age_seconds: int = 180) -> bool:
    """检查调度服务是否健康（心跳新鲜且状态为 running 或 disabled）"""
    meta = read_heartbeat()
    if not meta:
        return False
    if meta.get("status") not in ("running", "disabled"):
        return False
    try:
        age = time.time() - float(meta.get("updated_at", 0))
    except (TypeError, ValueError):
        return False
    return age <= max_age_seconds


def _extract_next_run_time(status_info: dict) -> str | None:
    jobs = status_info.get("jobs") or []
    for j in jobs:
        if j.get("id") == "daily_data_update":
            return j.get("next_run_time")
    return jobs[0].get("next_run_time") if jobs else None


def main(argv=None):
    parser = argparse.ArgumentParser(description="A股量化交易系统 - 定时调度服务")
    parser.add_argument(
        "--healthcheck",
        action="store_true",
        help="检查调度服务心跳是否健康（用于 Docker HEALTHCHECK）",
    )
    args = parser.parse_args(argv)
    if args.healthcheck:
        sys.exit(0 if check_health() else 1)

    from data.storage import init_db
    from scheduler import get_active_job_elapsed, get_status, start, stop

    init_db()

    # 注册优雅退出
    shutdown_flag = False

    def _signal_handler(signum, frame):
        nonlocal shutdown_flag
        if shutdown_flag:
            return
        shutdown_flag = True
        logger.info(f"收到信号 {signum}，正在停止调度器...")
        stop()
        try:
            write_heartbeat("stopped")
        except Exception:
            pass
        logger.info("调度器已停止，服务退出")

    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    # 启动调度器
    logger.info("=" * 50)
    logger.info("A股量化交易系统 - 定时调度服务")
    logger.info(f"数据更新时段: 每日 {SCHEDULER_HOUR:02d}:{SCHEDULER_MINUTE:02d}")
    logger.info("=" * 50)

    start()

    # 打印状态并写入初始心跳
    status = get_status()
    if status["running"]:
        logger.info("调度器运行中...")
        for j in status["jobs"]:
            logger.info(f"  [{j['id']}] {j['name']} | 下次执行: {j['next_run_time']}")
        hb_status = "running"
    elif not SCHEDULER_ENABLED:
        logger.info("调度器已禁用 (SCHEDULER_ENABLED=false)，保持心跳待命")
        hb_status = "disabled"
    else:
        logger.warning("调度器未启动 (启动失败)")
        hb_status = "error"

    next_run = _extract_next_run_time(status)
    write_heartbeat(hb_status, next_run_time=next_run)
    last_hb = time.monotonic()

    # 保持主进程运行并周期性刷新心跳
    max_job_seconds = get_max_job_seconds()
    try:
        while not shutdown_flag:
            time.sleep(10)
            elapsed = get_active_job_elapsed()
            if not shutdown_flag and is_job_stalled(elapsed, max_job_seconds):
                logger.error(
                    f"定时任务疑似卡死（已连续运行 {elapsed:.0f}s > {max_job_seconds}s），"
                    "标记心跳 stalled 并主动退出以触发容器自动重启恢复..."
                )
                try:
                    write_heartbeat("stalled", next_run_time=next_run)
                except Exception:
                    pass
                logging.shutdown()
                os._exit(2)
            if not shutdown_flag and (time.monotonic() - last_hb) >= _HEARTBEAT_INTERVAL_SECONDS:
                cur_status = get_status()
                cur_hb_status = (
                    "running"
                    if cur_status["running"]
                    else ("disabled" if not SCHEDULER_ENABLED else "error")
                )
                try:
                    write_heartbeat(cur_hb_status, next_run_time=_extract_next_run_time(cur_status))
                except Exception as exc:
                    logger.warning(f"写入调度器心跳失败: {exc}")
                last_hb = time.monotonic()
    except KeyboardInterrupt:
        pass
    finally:
        if not shutdown_flag:
            logger.info("正在停止调度器...")
            stop()
            try:
                write_heartbeat("stopped")
            except Exception:
                pass
            logger.info("调度器已停止，服务退出")


if __name__ == "__main__":
    main()
