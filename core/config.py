"""全局配置加载

本模块加载 .env 文件中的配置项，并为每个配置提供默认值。
所有其他模块通过 `from core.config import XXX` 获取配置。

设计原则：
  1. 集中管理：所有配置在此统一加载，避免散落在各模块
  2. 默认兜底：每个配置都有合理的默认值，.env 缺失时能正常运行
  3. 路径自动解析：基于项目根目录(PROJECT_ROOT)解析所有相对路径
"""
import os                    # 环境变量读取
from pathlib import Path     # 跨平台路径处理
from dotenv import load_dotenv  # .env 文件加载

# ============================================================
# 项目根目录
#   自动定位：当前文件 (core/config.py) 的父目录的父目录
#   即: E:/wxf/claude/quant-trading/
#   所有相对路径基于此解析
# ============================================================
PROJECT_ROOT = Path(__file__).parent.parent.resolve()

# 加载项目根目录下的 .env 文件（环境变量覆盖）
load_dotenv(PROJECT_ROOT / ".env")

# ============================================================
# 数据库配置
# ============================================================
_db_path_env = os.getenv("DB_PATH", "data/quant.db")
DB_PATH = Path(_db_path_env) if Path(_db_path_env).is_absolute() else (PROJECT_ROOT / _db_path_env)
# SQLite 数据库文件路径，默认: <PROJECT_ROOT>/data/quant.db（支持绝对路径如 /app/storage/quant.db）

SQLITE_TIMEOUT = float(os.getenv("SQLITE_TIMEOUT", "30.0"))
# SQLite 连接与锁等待超时（秒），多容器并发 WAL 写入时建议 30s

# ============================================================
# Tushare Pro 数据源配置
# ============================================================
TUSHARE_TOKEN = os.getenv("TUSHARE_TOKEN", "")
# Tushare Pro API Token（可选）
# 在 https://tushare.pro 注册获取
# 为空时不使用 Tushare 数据源

TUSHARE_RATE_LIMIT = float(os.getenv("TUSHARE_RATE_LIMIT", "0.35"))
# Tushare 免费用户限频：1 次/秒，每次调用前休眠 0.35s
# 付费用户可调小此值以加快数据获取

# ============================================================
# TickFlow 数据源配置
# ============================================================
TICKFLOW_API_KEY = os.getenv("TICKFLOW_API_KEY", "")
# TickFlow API Key（可选）
# 在 https://tickflow.org 控制台生成
# 为空时不使用 TickFlow 数据源

TICKFLOW_BASE_URL = os.getenv("TICKFLOW_BASE_URL", "https://api.tickflow.org")
# TickFlow 服务地址
# 完整服务: https://api.tickflow.org（需 API Key）
# 免费服务: https://free-api.tickflow.org（无需 Key，仅历史日K）

# ============================================================
# 数据获取配置
# ============================================================
DATA_START_DATE = os.getenv("DATA_START_DATE", "20210701")
# 数据起始日期（YYYYMMDD）
# 首次初始化/增量更新时的最早日期，默认 2021-07-01

# ============================================================
# 回测交易费用参数
#   基于 A 股实际收费标准
# ============================================================
COMMISSION_RATE = float(os.getenv("COMMISSION_RATE", "0.00025"))
# 券商佣金费率（默认万2.5）

MIN_COMMISSION = float(os.getenv("MIN_COMMISSION", "5.0"))
# 最低佣金（元），A股默认最低5元

STAMP_TAX_RATE = float(os.getenv("STAMP_TAX_RATE", "0.0005"))
# 印花税率（默认万5，卖出时收取）

TRANSFER_FEE_RATE = float(os.getenv("TRANSFER_FEE_RATE", "0.00001"))
# 过户费率（默认万0.1）

# ============================================================
# 滑点模型（模拟成交价与实时价的偏差）
# ============================================================
SLIPPAGE_RATE = float(os.getenv("SLIPPAGE_RATE", "0.001"))
# 滑点比率（按成交金额的千分之一）
# 买入时价格上浮，卖出时价格下浮

# --- 流动性约束与冲击成本（默认关闭，保持既有回测基线） ---
MAX_PARTICIPATION_RATE = float(os.getenv("MAX_PARTICIPATION_RATE", "0"))
# 单笔下单量上限占「信号日成交量」的比例（0 = 不限制）。
# 设为 0.1 即单笔最多吃当日成交量的 10%，可避免小盘股上「10万本金买2万股、
# 日成交仅5千股」这种必然无法成交的假回测。开启后历史收益会下降，需重跑基线。

SLIPPAGE_IMPACT_K = float(os.getenv("SLIPPAGE_IMPACT_K", "0"))
# 平方根冲击成本系数：额外滑点 = k * 日波动率 * sqrt(下单量/ADV)。
# 默认 0 表示只用固定千 1 滑点；建议从 0.5~1.0 开始灰度。

MAX_IMPACT_PCT = float(os.getenv("MAX_IMPACT_PCT", "0.02"))
# 冲击成本带来的额外滑点上限（默认 2%），防止极端参与率下成本失控。

# ============================================================
# 默认回测参数
# ============================================================
DEFAULT_CAPITAL = float(os.getenv("DEFAULT_CAPITAL", "100000"))
# 回测默认初始资金（元），默认 10万

# ============================================================
# 定时调度任务配置
#   SCHEDULER_ENABLED: 是否启用定时更新（默认开启）
#   SCHEDULER_HOUR:    每日执行的小时（默认 15:10，收盘后）
#   SCHEDULER_MINUTE:  执行的分钟（默认 10）
# ============================================================
SCHEDULER_ENABLED = os.getenv("SCHEDULER_ENABLED", "true").lower() == "true"
# 字符串转布尔： "true"/"1"→True, 其他→False

SCHEDULER_HOUR = int(os.getenv("SCHEDULER_HOUR", "15"))
# 定时任务小时（24小时制，默认 15点）

SCHEDULER_MINUTE = int(os.getenv("SCHEDULER_MINUTE", "35"))
# 定时任务分钟（默认 35分，避开收盘后各大免费数据源未结算滞后窗口）

PRICE_ALERT_INTERVAL_MINUTES = max(1, int(os.getenv("PRICE_ALERT_INTERVAL_MINUTES", "5")))
# 盘中自选股/指数价位提醒轮询间隔（分钟，默认 5 分钟）

PRICE_ALERT_DEFAULT_COOLDOWN_DAYS = max(0, int(os.getenv("PRICE_ALERT_DEFAULT_COOLDOWN_DAYS", "3")))
# 同一价位档位触发后的默认冷却交易日数（默认 3 天；once 模式触发一次后自动暂停）

# ============================================================
# 日志目录管理
# ============================================================
_log_dir_env = os.getenv("LOG_DIR", "logs")
LOG_DIR = Path(_log_dir_env) if Path(_log_dir_env).is_absolute() else (PROJECT_ROOT / _log_dir_env)
# 日志文件存放目录，默认 <PROJECT_ROOT>/logs/（支持绝对路径如 /app/logs）

LOG_DIR.mkdir(parents=True, exist_ok=True)
# 自动创建日志目录（如果不存在）

# ============================================================
# 扫描器配置（原 scanner.py 硬编码）
# ============================================================
SCANNER_CACHE_THRESHOLD = float(os.getenv("SCANNER_CACHE_THRESHOLD", "0.9"))
# 缓存命中阈值：已扫描股票数达到总量的此比例时跳过全量扫描

SCANNER_MIN_DATA_DAYS = int(os.getenv("SCANNER_MIN_DATA_DAYS", "60"))
# 最少数据天数：少于此天数的股票跳过扫描

SCANNER_PARALLEL_WORKERS = int(os.getenv("SCANNER_PARALLEL_WORKERS", "0"))
# 并行扫描进程数（0=自动检测CPU核心数）

# ============================================================
# 回测引擎配置（原 backtester.py 硬编码）
# ============================================================
BACKTEST_MIN_POSITION_PCT = float(os.getenv("BACKTEST_MIN_POSITION_PCT", "0.05"))
# 最低仓位比例（score=0 时）

BACKTEST_MAX_POSITION_PCT = float(os.getenv("BACKTEST_MAX_POSITION_PCT", "0.20"))
# 最高仓位比例（score=1 时）

BACKTEST_POSITION_STEP = BACKTEST_MAX_POSITION_PCT - BACKTEST_MIN_POSITION_PCT
# 仓位步进 = max - min（score 乘以此值加 min）

BACKTEST_BREAK_EVEN_PCT = float(os.getenv("BACKTEST_BREAK_EVEN_PCT", "0.001"))
# 保本出场判定阈值：|单笔已实现盈亏| / 成交金额 低于此比例即视为保本离场
# 默认 0.001（0.1%），约等于一次完整买卖来回的佣金+印花税+过户费成本
# 说明：该判定必须与成交金额挂钩，不能用固定元数（否则 10 万与 1000 万本金共用同一阈值）

BACKTEST_ST_CACHE_TTL = float(os.getenv("BACKTEST_ST_CACHE_TTL", "300"))
# ST 标记（{ts_code: is_st}）的进程内缓存有效期（秒）
# 网格搜索 N 个参数组合会重复建 N 次该字典，缓存后只建一次
# 设为 0 表示每次回测都重新解析（正确性优先，牺牲性能）

BACKTEST_BENCHMARK_CACHE_SIZE = int(os.getenv("BACKTEST_BENCHMARK_CACHE_SIZE", "32"))
# 基准指数日收益（{trade_date: ret}）的 LRU 缓存条数
# 同一区间反复回测（网格搜索/样本外验证）时命中缓存，省掉重复查询与 pct_change

BACKTEST_WALK_FORWARD_MIN_TRAIN_DAYS = int(os.getenv("BACKTEST_WALK_FORWARD_MIN_TRAIN_DAYS", "120"))
# 滚动样本外验证：单个训练窗口的最小交易日数（低于此值拒绝执行，避免参数在噪声上过拟合）

BACKTEST_WALK_FORWARD_MIN_TEST_DAYS = int(os.getenv("BACKTEST_WALK_FORWARD_MIN_TEST_DAYS", "20"))
# 滚动样本外验证：单个测试窗口的最小交易日数

BACKTEST_MONTE_CARLO_RUNS = int(os.getenv("BACKTEST_MONTE_CARLO_RUNS", "1000"))
# 交易序列蒙特卡洛重排次数（用于估计回撤与收益的分布区间）

BACKTEST_FAST_BAR_VIEW = os.getenv("BACKTEST_FAST_BAR_VIEW", "true").lower() not in ("0", "false", "no")
# 是否给策略传列式 numpy 视图（engine/bar_view.py）而非 pandas 切片。
# 开启后列访问不再反复构造 Series，实测回测提速约 3 倍；语义完全等价。
# 置为 false 可退回原生 DataFrame 路径，用于排查兼容性问题或做新旧对拍。

# ============================================================
# 数据源熔断配置（原 fetcher.py 硬编码）
# ============================================================
FETCHER_CIRCUIT_THRESHOLD = int(os.getenv("FETCHER_CIRCUIT_THRESHOLD", "20"))
# 连续失败次数阈值，达到后触发熔断

FETCHER_CIRCUIT_COOLDOWN = int(os.getenv("FETCHER_CIRCUIT_COOLDOWN", "300"))
# 熔断冷却时间（秒）

# ============================================================
# 应用安全配置
# ============================================================
APP_AUTH_ENABLED = os.getenv("APP_AUTH_ENABLED", "false").lower() == "true"
# 是否启用 Streamlit 应用登录认证（默认关闭，部署到公网时建议开启）

APP_AUTH_PASSWORD = os.getenv("APP_AUTH_PASSWORD", "")
# 应用登录密码（至少 8 位）。AUTH_ENABLED=true 时**必须**显式设置，
# 不再提供任何硬编码默认口令；留空将拒绝启动。

APP_AUTH_PASSWORD_HASH = os.getenv("APP_AUTH_PASSWORD_HASH", "")
# 可选：PBKDF2-HMAC-SHA256 哈希口令，格式 iterations$salt_hex$hash_hex。
# 配置后优先使用哈希比对，避免明文口令落盘；不配置则回退 APP_AUTH_PASSWORD。

APP_AUTH_SESSION_TTL = int(os.getenv("APP_AUTH_SESSION_TTL", "28800"))
# 登录会话有效期（秒，默认 8 小时），超时需重新输入密码。

APP_AUTH_MAX_FAILS = int(os.getenv("APP_AUTH_MAX_FAILS", "5"))
# 连续失败次数达到该值后启用指数退避锁定。

# ============================================================
# 流动性与停牌风控配置（原 scanner.py 扩展）
# ============================================================
SCANNER_MIN_DAILY_AMOUNT = float(os.getenv("SCANNER_MIN_DAILY_AMOUNT", "0"))
# 最少日均成交额过滤（元，默认 0 不强滤，实盘建议 20000000-30000000）

SCANNER_FILTER_SUSPENDED = os.getenv("SCANNER_FILTER_SUSPENDED", "true").lower() == "true"
# 是否过滤最新交易日停牌/无成交量标的

SCANNER_MIN_BUY_SCORE = float(os.getenv("SCANNER_MIN_BUY_SCORE", "0.60"))
# 推送与实盘委托单买入最低可信度评分门槛（过滤空头下被降权后的弱鸡买入信号）

SCANNER_WHIPSAW_COOLDOWN_DAYS = int(os.getenv("SCANNER_WHIPSAW_COOLDOWN_DAYS", "3"))
# 同股跨日反手冷却交易日数（近 N 个交易日内刚触发过卖出，拦截单策略高价追回买单）

SCANNER_SELL_DEDUP_DAYS = int(os.getenv("SCANNER_SELL_DEDUP_DAYS", "2"))
# 同股滞后重复卖出冷却交易日数（高位落袋卖出后次日跌下来不再重复高分轰炸）

SCANNER_BEAR_BLOCK_TREND_BUY = os.getenv("SCANNER_BEAR_BLOCK_TREND_BUY", "true").lower() not in ("0", "false", "no")
# 大盘空头防守期是否与回测保持一致，硬拦截趋势追涨类买入信号（双均线/信号共振等）

# ============================================================
# 生产级日志分级轮转（Log Rotation）
# ============================================================
import logging
from logging.handlers import RotatingFileHandler

def setup_logging(name: str = "quant", level: int = logging.INFO, log_filename: str = "quant.log") -> logging.Logger:
    """初始化生产级日志轮转记录器

    - 自动挂载 RotatingFileHandler，单文件上限 20MB，保留 5 份历史归档
    - UTF-8 编码，统一输出格式
    """
    logger = logging.getLogger(name)
    logger.setLevel(level)

    # 避免重复挂载 handler
    file_handlers = [h for h in logger.handlers if isinstance(h, RotatingFileHandler)]
    if not file_handlers:
        log_file = LOG_DIR / log_filename
        rfh = RotatingFileHandler(
            str(log_file),
            maxBytes=20 * 1024 * 1024,  # 20MB
            backupCount=5,
            encoding="utf-8",
        )
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s - %(message)s")
        rfh.setFormatter(formatter)
        rfh.setLevel(level)
        logger.addHandler(rfh)

    return logger

# 默认配置全局日志记录器
default_logger = setup_logging()


def beijing_now():
    """返回北京时间 naive datetime（兼容 Linux/Docker 默认 UTC 系统时区）。"""
    from datetime import datetime, timedelta, timezone

    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    except Exception:
        return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)

