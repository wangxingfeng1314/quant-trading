"""数据获取 - 多数据源级联兜底

本模块负责从多个数据源获取A股数据，按优先级依次尝试：
  AKShare(主力) → TickFlow(备用) → Tushare Pro(备用) → Baostock(最后兜底)
所有数据源统一输出「前复权」价格，保证回测一致性。

优先级策略:
  日线数据:   AKShare(前复权,免费) → TickFlow(前复权,需Key) → Tushare(未复权+复权因子) → Baostock(前复权,免费)
  股票列表:   Tushare(含行业) → AKShare(无行业) → Baostock(无行业)
  指数成分股: AKShare → Baostock → Tushare

架构说明:
  熔断器和令牌桶已提取到 data/fetcher_circuit.py
  数据源 ABC 接口定义在 data/fetcher_base.py
  本模块负责具体实现和级联调度
"""
import time          # 休眠等待，用于API限速控制
import random        # 随机数，用于请求间隔抖动(避免集中触发限流)
import socket        # 网络请求超时保护
import inspect       # 运行时检查第三方函数签名（兼容测试桩）
import threading     # 线程锁（令牌桶与Baostock共享会话线程安全）
import logging       # 日志记录
import requests      # HTTP请求库（备用）
import io            # 字节流处理（备用）
from contextlib import contextmanager
import pandas as pd  # 数据处理核心库

# 从配置模块加载 Tushare Token（用于访问 Tushare Pro API）
from core.config import TUSHARE_TOKEN, TICKFLOW_API_KEY, TICKFLOW_BASE_URL
# 从提取的模块导入熔断器和令牌桶
from data.fetcher_circuit import CircuitBreaker, TokenBucket
# 从提取的模块导入统一列定义
from data.fetcher_base import DAILY_COLUMNS

# ============================================================
# AKShare 重试与超时配置
#   - 免费API有频率限制，批量请求时容易触发限流
#   - 通过指数退避重试 + 随机休眠来应对
#   - 所有 AKShare 请求强制附加超时，防止东财/新浪丢包导致线程永久挂起
# ============================================================
AKSHARE_MAX_RETRIES = 3        # 单只股票请求最大重试次数
AKSHARE_BASE_DELAY = 2.0       # 重试基础等待秒数(每次翻倍: 2s→4s→8s)
AKSHARE_BATCH_SLEEP = 0.5      # 每只股票首次请求前的最小休眠间隔
AKSHARE_REQUEST_TIMEOUT = 15.0 # 单次 AKShare HTTP 请求超时秒数

# 线程局部默认 HTTP 超时（仅作用于当前线程显式进入 requests_timeout_guard 的调用）
_LOCAL_REQUEST_TIMEOUT = threading.local()
_REQUESTS_PATCH_LOCK = threading.Lock()
_REQUESTS_PATCHED = False


def _ensure_requests_timeout_hook():
    """为 requests.Session.request 安装一次线程局部默认超时兜底。"""
    global _REQUESTS_PATCHED
    if _REQUESTS_PATCHED:
        return
    with _REQUESTS_PATCH_LOCK:
        if _REQUESTS_PATCHED:
            return
        orig_request = requests.Session.request

        def _timeout_aware_request(self, method, url, *args, **kwargs):
            if kwargs.get("timeout") is None:
                guarded = getattr(_LOCAL_REQUEST_TIMEOUT, "timeout", None)
                if guarded is not None:
                    kwargs["timeout"] = guarded
            return orig_request(self, method, url, *args, **kwargs)

        requests.Session.request = _timeout_aware_request
        _REQUESTS_PATCHED = True


@contextmanager
def requests_timeout_guard(timeout: float = AKSHARE_REQUEST_TIMEOUT):
    """在当前线程作用域内为未传 timeout 的 requests 请求强制注入默认超时。"""
    _ensure_requests_timeout_hook()
    prev = getattr(_LOCAL_REQUEST_TIMEOUT, "timeout", None)
    _LOCAL_REQUEST_TIMEOUT.timeout = float(timeout)
    try:
        yield
    finally:
        _LOCAL_REQUEST_TIMEOUT.timeout = prev


def call_akshare(fn, *args, timeout: float = AKSHARE_REQUEST_TIMEOUT, **kwargs):
    """安全调用 AKShare 接口：若签名支持 timeout 则显式传入，同时启用线程级 HTTP 超时兜底。"""
    call_kwargs = dict(kwargs)
    if "timeout" not in call_kwargs:
        try:
            params = inspect.signature(fn).parameters
            if "timeout" in params:
                call_kwargs["timeout"] = float(timeout)
        except (TypeError, ValueError):
            pass
    with requests_timeout_guard(timeout):
        return fn(*args, **call_kwargs)

# 初始化日志记录器（以当前模块名命名）
logger = logging.getLogger(__name__)

# ============================================================
# 熔断器实例（从 fetcher_circuit.py 创建）
# ============================================================
_akshare_breaker = CircuitBreaker("AKShare")
_tushare_bucket = TokenBucket(rate=0.35)  # Tushare 限频：0.35s/次

# 兼容旧代码的别名（内部函数委托给熔断器实例）
def _is_akshare_circuit_open() -> bool:
    """检查 AKShare 熔断是否已打开"""
    return _akshare_breaker.is_open()

def _akshare_success():
    """AKShare 请求成功后：重置计数"""
    _akshare_breaker.success()

def _akshare_failure():
    """AKShare 请求失败后：累计计数"""
    _akshare_breaker.failure()


# ============================================================
# Tushare Pro API 初始化与限频管理
# ============================================================

_pro = None  # Tushare Pro API 实例（全局单例，延迟初始化）


def _get_pro():
    """延迟初始化 Tushare Pro API（首次调用时创建，后续复用）"""
    global _pro                                    # 声明使用全局变量
    if _pro is None:                               # 未初始化时才创建
        if not TUSHARE_TOKEN or TUSHARE_TOKEN == "your_token_here":  # Token为空或占位符则报错
            raise ValueError("TUSHARE_TOKEN未配置")
        import tushare as ts                       # 延迟导入(避免未配置时影响其他功能)
        ts.set_token(TUSHARE_TOKEN)                # 设置 Token
        _pro = ts.pro_api()                        # 创建 API 实例
    return _pro                                    # 返回缓存的实例


def _rate_limit():
    """Tushare 免费用户限频：令牌桶算法，最多 1 次/秒

    相比固定休眠（time.sleep），令牌桶的优势：
      - 允许短时间突发请求（空闲时积累令牌）
      - 长期平均速率稳定在配置值
      - 付费用户调小间隔即可提速

    配置：TUSHARE_RATE_LIMIT（默认 0.35s，即约 2.85 QPS）
    """
    from core.config import TUSHARE_RATE_LIMIT

    if not hasattr(_rate_limit, "bucket"):
        _rate_limit.bucket = _TokenBucket(
            rate=1.0 / max(TUSHARE_RATE_LIMIT, 0.1),  # tokens/s
            burst=5,  # 最大突发请求数
        )
        _rate_limit.lock = threading.Lock()

    with _rate_limit.lock:
        _rate_limit.bucket.consume(1)


class _SlidingWindowRateLimiter:
    """线程安全的滑动窗口限频器（适配 TickFlow 等按分钟计额接口）。"""

    def __init__(self, max_calls: int = 9, window_seconds: float = 61.0):
        from collections import deque

        self.max_calls = max(1, int(max_calls))
        self.window_seconds = max(1.0, float(window_seconds))
        self._timestamps = deque()
        self._lock = threading.Lock()

    def acquire(self) -> float:
        """获取一个调用配额，超限时阻塞等待窗口滑出并返回实际等待秒数。"""
        waited = 0.0
        while True:
            with self._lock:
                now = time.monotonic()
                while self._timestamps and (now - self._timestamps[0]) >= self.window_seconds:
                    self._timestamps.popleft()
                if len(self._timestamps) < self.max_calls:
                    self._timestamps.append(now)
                    return waited
                wait = self.window_seconds - (now - self._timestamps[0]) + 0.2
            if wait > 5.0:
                logger.info(f"TickFlow 滑动窗口限频保护: 等待 {wait:.1f}s 后继续")
            time.sleep(max(0.05, wait))
            waited += max(0.05, wait)


def _get_tickflow_rpm() -> int:
    import os

    raw = os.getenv("TICKFLOW_RPM", "9").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 9


_tickflow_limiter = _SlidingWindowRateLimiter(max_calls=_get_tickflow_rpm(), window_seconds=61.0)


def _tickflow_rate_limit():
    """在每次 TickFlow HTTP 请求前获取滑动窗口配额，避免触发每分钟限流。"""
    _tickflow_limiter.acquire()


def _tickflow_retry_after(resp) -> float:
    """从 TickFlow 429 响应头解析 Retry-After（秒），安全裁剪到 [5, 62]s。"""
    raw = ""
    try:
        raw = str((getattr(resp, "headers", None) or {}).get("Retry-After", "")).strip()
    except Exception:
        raw = ""
    try:
        val = float(raw) if raw else 30.0
    except ValueError:
        val = 30.0
    return min(62.0, max(5.0, val))


class _TokenBucket:
    """令牌桶限速器

    以恒定速率向桶中添加令牌，每次调用消耗一个令牌。
    桶空时阻塞等待。支持短时突发。

    Args:
        rate: 令牌填充速率（tokens/秒）
        burst: 桶容量（最大突发请求数）
    """

    def __init__(self, rate: float, burst: int):
        self.rate = rate
        self.capacity = burst
        self.tokens = float(burst)
        self.last_refill = time.time()

    def _refill(self):
        """按时间流逝补充令牌"""
        now = time.time()
        elapsed = now - self.last_refill
        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
        self.last_refill = now

    def consume(self, count: int = 1):
        """消耗 count 个令牌，不足则等待"""
        while True:
            self._refill()
            if self.tokens >= count:
                self.tokens -= count
                return
            # 计算需要等待的时间
            deficit = count - self.tokens
            wait = deficit / self.rate if self.rate > 0 else 0.1
            time.sleep(min(wait, 0.5))  # 每次最多等 0.5s


# ============================================================
# 股票列表获取（含多源级联）
#   fetch_stock_list() 是外部入口
#   _fetch_stock_list_tickflow() / _fetch_stock_list_akshare() / _fetch_stock_list_baostock() 是内部实现
# ============================================================

def fetch_stock_list() -> pd.DataFrame:
    """获取A股股票列表，多源级联兜底

    优先级: Tushare(含行业) → TickFlow(含上市日期) → AKShare(无行业) → Baostock(无行业)
    统一返回列: ts_code, symbol, name, market, list_date, industry, is_st, delist_date
    """
    # ---------- 方案1: Tushare ----------
    # 优势: 含行业分类、上市日期等详细信息
    try:
        pro = _get_pro()                           # 获取 Tushare API 实例
        _rate_limit()                               # 限频控制
        df = pro.stock_basic(                       # 调用 Tushare 股票列表接口
            exchange="",                            # 全部交易所
            list_status="L",                        # L=上市, D=退市, P=暂停
            fields="ts_code,symbol,name,market,list_date,industry"  # 需要的字段
        )
        if df is not None and not df.empty:         # 有数据则处理并返回
            df["is_st"] = df["name"].str.contains(r"ST|\*ST", na=False).astype(int)  # 标记ST股票
            df["delist_date"] = ""                  # 上市股票无退市日期
            logger.info(f"股票列表: Tushare ✓ ({len(df)}只)")
            return df
    except Exception as e:                          # 失败则降级到下一个方案
        logger.warning(f"Tushare获取股票列表失败: {e}")

    # ---------- 方案2: TickFlow ----------
    # 优势: 含上市日期，无需Token，需 API Key
    df = _fetch_stock_list_tickflow()
    if not df.empty:
        return df

    # ---------- 方案3: AKShare ----------
    # 优势: 免费无需Token，但无行业信息
    df = _fetch_stock_list_akshare()
    if not df.empty:
        return df

    # ---------- 方案4: Baostock ----------
    # 兜底方案，完全免费无限频
    df = _fetch_stock_list_baostock()
    if not df.empty:
        return df

    # 所有方案均失败
    logger.error("所有数据源获取股票列表均失败")
    return pd.DataFrame()  # 返回空DataFrame


def _fetch_stock_list_tickflow() -> pd.DataFrame:
    """TickFlow获取A股股票列表（含上市日期，无行业）

    通过交易所标的列表接口按 SH/SZ/BJ 三个交易所分页获取，
    仅保留 type=stock（过滤 ETF/债券/指数等）。
    """
    from core.config import TICKFLOW_API_KEY, TICKFLOW_BASE_URL

    # 未配置 API Key 则跳过此数据源
    if not TICKFLOW_API_KEY or TICKFLOW_API_KEY == "your_key_here":
        return pd.DataFrame()

    try:
        all_rows = []
        # 沪深京三个交易所的股票
        for exchange in ("SH", "SZ", "BJ"):
            _tickflow_rate_limit()
            url = f"{TICKFLOW_BASE_URL.rstrip('/')}/v1/exchanges/{exchange}/instruments"
            resp = requests.get(
                url,
                params={"type": "stock"},
                headers={"x-api-key": TICKFLOW_API_KEY},
                timeout=(5, 10),
            )
            resp.raise_for_status()                 # 非 2xx 抛异常（含 429 限流）
            data = resp.json().get("data") or []    # 标的列表
            all_rows.extend(data)

        if not all_rows:
            return pd.DataFrame()

        df = pd.DataFrame(all_rows)                 # 全市场标的元数据

        # ---------- 字段映射：TickFlow → 系统标准列 ----------
        # ext 为市场扩展字段，含 listing_date（上市日期），可能为 None
        df["list_date"] = df["ext"].apply(
            lambda x: (x or {}).get("listing_date") or ""
        )
        df["ts_code"] = df["symbol"]                # "600000.SH"
        df["symbol"] = df["code"]                   # "600000"
        df["market"] = df["exchange"]               # "SH"/"SZ"/"BJ"
        df["name"] = df["name"].fillna("")          # 名称可能缺失
        df["industry"] = ""                         # TickFlow 不提供行业
        df["is_st"] = df["name"].str.contains(r"ST|\*ST", na=False).astype(int)
        df["delist_date"] = ""

        logger.info(f"股票列表: TickFlow ✓ ({len(df)}只)")
        return df[["ts_code", "symbol", "name", "market", "list_date",
                    "industry", "is_st", "delist_date"]]
    except Exception as e:
        logger.warning(f"TickFlow获取股票列表失败: {e}")
        return pd.DataFrame()


def _fetch_stock_list_akshare() -> pd.DataFrame:
    """AKShare获取A股股票列表（无需Token，推荐方案）"""
    try:
        import akshare as ak                         # 延迟导入
        df = call_akshare(ak.stock_info_a_code_name) # 从AKShare获取股票代码和名称
        df = df.rename(columns={"code": "symbol", "name": "name"})  # 列名统一
        # 根据代码前缀判断所属市场: 6/9开头→上海, 其余→深圳
        df["market"] = df["symbol"].apply(
            lambda x: "SH" if x.startswith(("6", "9")) else "SZ"
        )
        df["ts_code"] = df["symbol"] + "." + df["market"]  # 拼接标准代码格式: 000001.SZ
        df["list_date"] = ""                          # AKShare不提供上市日期
        df["industry"] = ""                           # AKShare不提供行业信息
        df["is_st"] = df["name"].str.contains(r"ST|\*ST", na=False).astype(int)  # 标记ST
        df["delist_date"] = ""                        # 无退市日期
        logger.info(f"股票列表: AKShare ✓ ({len(df)}只)")
        # 按标准列顺序返回
        return df[["ts_code", "symbol", "name", "market", "list_date",
                    "industry", "is_st", "delist_date"]]
    except Exception as e:
        logger.warning(f"AKShare获取股票列表失败: {e}")
        return pd.DataFrame()


def _fetch_stock_list_baostock() -> pd.DataFrame:
    """Baostock获取A股股票列表（最后兜底方案，复用已缓存的登录连接）"""
    try:
        import baostock as bs                         # 延迟导入
        with baostock_session(timeout=25.0):
            rs = bs.query_stock_basic()               # 查询股票基本信息
            rows = []
            # 逐行读取查询结果（Baostock使用游标方式）
            while rs.error_code == "0" and rs.next():
                rows.append(rs.get_row_data())
        if not rows:                                  # 无数据
            return pd.DataFrame()

        df = pd.DataFrame(rows, columns=rs.fields)    # 转DataFrame
        df = df[df["type"] == "1"]                    # type=1 表示股票（非指数）
        df = df[df["status"] == "1"]                  # status=1 表示上市
        df["symbol"] = df["code"].str.split(".").str[1]   # 从code提取symbol: "sz.000001"→"000001"
        df["market"] = df["code"].str.split(".").str[0].str.upper()  # 提取市场并转大写
        df["ts_code"] = df["symbol"] + "." + df["market"]  # 拼接标准代码
        df = df.rename(columns={"code_name": "name"}) # 列名统一
        df["list_date"] = df.get("ipoDate", "")        # 上市日期
        df["industry"] = ""                            # Baostock不提供行业
        df["is_st"] = df["name"].str.contains(r"ST|\*ST", na=False).astype(int)
        df["delist_date"] = ""
        logger.info(f"股票列表: Baostock ✓ ({len(df)}只)")
        return df[["ts_code", "symbol", "name", "market", "list_date",
                    "industry", "is_st", "delist_date"]]
    except Exception as e:
        logger.warning(f"Baostock获取股票列表失败: {e}")
        return pd.DataFrame()


# ============================================================
# ETF 列表获取（TickFlow 数据源）
#   ETF 日线复用 _fetch_daily_tickflow（symbol 格式一致，无需转换）
# ============================================================

def fetch_etf_list() -> pd.DataFrame:
    """获取 ETF 列表（从 TickFlow 拉取 SH/SZ/BJ 三市 ETF）

    返回列: ts_code, symbol, name, market, list_date
    与股票列表列结构对齐，便于页面统一展示。
    """
    from core.config import TICKFLOW_API_KEY, TICKFLOW_BASE_URL

    # 未配置 API Key 则跳过
    if not TICKFLOW_API_KEY or TICKFLOW_API_KEY == "your_key_here":
        logger.warning("未配置 TICKFLOW_API_KEY，无法获取 ETF 列表")
        return pd.DataFrame()

    try:
        all_rows = []
        for exchange in ("SH", "SZ", "BJ"):
            _tickflow_rate_limit()
            url = f"{TICKFLOW_BASE_URL.rstrip('/')}/v1/exchanges/{exchange}/instruments"
            resp = requests.get(
                url,
                params={"type": "etf"},
                headers={"x-api-key": TICKFLOW_API_KEY},
                timeout=(5, 10),
            )
            resp.raise_for_status()
            data = resp.json().get("data") or []
            all_rows.extend(data)

        if not all_rows:
            logger.warning("TickFlow ETF 列表为空")
            return pd.DataFrame()

        df = pd.DataFrame(all_rows)
        df["list_date"] = df["ext"].apply(
            lambda x: (x or {}).get("listing_date") or ""
        )
        df["ts_code"] = df["symbol"]
        df["symbol"] = df["code"]
        df["market"] = df["exchange"]
        df["name"] = df["name"].fillna("")

        logger.info(f"ETF列表: TickFlow ✓ ({len(df)}只)")
        return df[["ts_code", "symbol", "name", "market", "list_date"]]
    except Exception as e:
        logger.warning(f"TickFlow获取ETF列表失败: {e}")
        return pd.DataFrame()


def _fetch_etf_daily_akshare(ts_code: str, start_date: str,
                             end_date: str) -> pd.DataFrame:
    """AKShare 获取场内 ETF 前复权日线（fund_etf_hist_em）。"""
    try:
        import akshare as ak
        symbol = ts_code.split(".")[0]
        df = call_akshare(
            ak.fund_etf_hist_em,
            symbol=symbol,
            period="daily",
            start_date=start_date,
            end_date=end_date,
            adjust="qfq",
        )
        if df is None or df.empty:
            return pd.DataFrame()
        df = df.rename(columns={
            "日期": "trade_date", "开盘": "open", "最高": "high",
            "最低": "low", "收盘": "close", "成交量": "volume",
            "成交额": "amount", "涨跌幅": "pct_chg", "换手率": "turnover",
        })
        df["ts_code"] = ts_code
        df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y%m%d")
        df["adj_factor"] = 1.0
        for col in ("open", "high", "low", "close", "volume", "amount", "pct_chg", "turnover"):
            if col not in df.columns:
                df[col] = 0.0
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
        df = df[df["close"] > 0]
        if df.empty:
            return pd.DataFrame()
        logger.info(f"{ts_code} AKShare-ETF ✓ ({len(df)}条)")
        return df[DAILY_COLUMNS].sort_values("trade_date").reset_index(drop=True)
    except Exception as e:
        logger.debug(f"{ts_code} AKShare-ETF 失败: {e}")
        return pd.DataFrame()


def fetch_etf_daily(ts_code: str, start_date: str = "",
                    end_date: str = "", skip_tickflow: bool = False) -> pd.DataFrame:
    """获取单只 ETF 日线数据（前复权），三源级联兜底：

    TickFlow klines → Baostock (adjustflag=2) → AKShare (fund_etf_hist_em)

    参数:
        ts_code:    ETF代码 e.g. "510300.SH"
        start_date: 起始日期 "YYYYMMDD"（空=默认数据起始日）
        end_date:   结束日期 "YYYYMMDD"（空=今天）
        skip_tickflow: 是否跳过 TickFlow 直接走备用源（用于滞后/失败回补）

    返回:
        DAILY_COLUMNS 列结构的 DataFrame
    """
    from datetime import datetime
    if not start_date:
        from core.config import DATA_START_DATE
        start_date = DATA_START_DATE
    if not end_date:
        end_date = datetime.now().strftime("%Y%m%d")

    if not skip_tickflow:
        df = _fetch_daily_tickflow(ts_code, start_date, end_date)
        if not df.empty:
            return df

    df = _fetch_daily_baostock(ts_code, start_date, end_date)
    if not df.empty:
        return df

    if not _is_akshare_circuit_open():
        df = _fetch_etf_daily_akshare(ts_code, start_date, end_date)
        if not df.empty:
            _akshare_success()
            return df
        _akshare_failure()

    return pd.DataFrame()


def fetch_instrument_daily(ts_code: str, start_date: str,
                           end_date: str, skip_tickflow: bool = False) -> pd.DataFrame:
    """按标类型拉取日线：ETF 走 TickFlow/Baostock/AKShare，股票走多源级联

    参数:
        ts_code:       标的代码 e.g. "510300.SH"(ETF) 或 "000001.SZ"(股票)
        start_date:    起始日期 "YYYYMMDD"
        end_date:      结束日期 "YYYYMMDD"
        skip_tickflow: 是否跳过 TickFlow（用于收盘滞后时的备用源回补）

    返回:
        DAILY_COLUMNS 列结构的 DataFrame
    """
    from data.storage import get_etf_list
    etf_df = get_etf_list()
    is_etf = (not etf_df.empty and ts_code in set(etf_df["ts_code"])) or ts_code.startswith(("51", "58", "56", "15", "16"))
    if is_etf:
        res = fetch_etf_daily(ts_code, start_date, end_date, skip_tickflow=skip_tickflow)
        if not res.empty:
            return res
    return fetch_daily(ts_code, start_date, end_date, skip_tickflow=skip_tickflow)


# ============================================================
# 日线数据获取核心（含三源级联）
#   fetch_daily()                    — 外部统一入口
#   _fetch_daily_akshare()           — 主力数据源
#   _fetch_daily_tushare()           — 备用数据源
#   _fetch_daily_baostock()          — 最后兜底
# ============================================================

def fetch_daily(ts_code: str, start_date: str, end_date: str,
                skip_tickflow: bool = False) -> pd.DataFrame:
    """获取单只股票日线数据，多源级联兜底

    参数:
        ts_code:    股票代码，如 "000001.SZ" 或 "600519.SH"
        start_date: 起始日期 "YYYYMMDD"
        end_date:   结束日期 "YYYYMMDD"

    返回DataFrame列:
        DAILY_COLUMNS — ts_code, trade_date, open, high, low, close,
                        volume, amount, pct_chg, turnover, adj_factor

    优先级:
        TickFlow(前复权) → AKShare(前复权) → Tushare(未复权+复权因子) → Baostock(前复权)

    熔断保护:
        - 当 AKShare 连续失败 ≥20 次时自动熔断 300 秒
        - 避免 API 故障时对所有股票无意义重试
    """
    # ---------- 方案1: TickFlow（主力数据源）----------
    # 优势: 稳定易用的 RESTful API，直接返回前复权，需 API Key
    if not skip_tickflow:
        df = _fetch_daily_tickflow(ts_code, start_date, end_date)
        if not df.empty:
            return df

    # ---------- 方案2: AKShare（备用数据源）----------
    # 优势: 免费、直接返回前复权、数据更新及时
    if not _is_akshare_circuit_open():                   # 熔断未打开才尝试AKShare
        df = _fetch_daily_akshare(ts_code, start_date, end_date)
        if not df.empty:
            _akshare_success()                           # 成功：重置失败计数
            return df
        _akshare_failure()                               # 失败：累计计数
    else:
        logger.debug(f"{ts_code} AKShare 已熔断，跳过")

    # ---------- 方案3: Tushare（备用数据源）----------
    # 优势: 数据质量高，但需要Token且有频率限制
    # 注意: Tushare返回未复权数据，需要额外获取复权因子手动计算前复权
    df = _fetch_daily_tushare(ts_code, start_date, end_date)
    if not df.empty:
        return df

    # ---------- 方案4: Baostock（最后兜底）----------
    # 优势: 完全免费，无限频，但数据更新可能慢半天
    df = _fetch_daily_baostock(ts_code, start_date, end_date)
    if not df.empty:
        return df

    # 所有数据源均失败
    logger.warning(f"{ts_code} 所有数据源均失败 (TickFlow→AKShare→Tushare→Baostock)")
    return pd.DataFrame()


def _fetch_daily_akshare(ts_code: str, start_date: str,
                         end_date: str) -> pd.DataFrame:
    """AKShare获取日线数据（前复权）- 主力数据源

    AKShare是免费的Python量化库，数据来自东方财富，质量好、更新快。
    内置重试机制 + 指数退避，应对免费API限流。

    重试策略:
      第1次: 等待0.5s
      第2次: 等待2s + 随机0~1s
      第3次: 等待4s + 随机0~1s
    """
    import akshare as ak                          # 延迟导入（避免未安装时影响其他功能）
    symbol = ts_code.split(".")[0]                # 从 ts_code 提取纯数字代码: "000001.SZ"→"000001"

    # 尝试请求，最多 AKSHARE_MAX_RETRIES 次
    for attempt in range(1, AKSHARE_MAX_RETRIES + 1):
        try:
            # ---------- 请求前休眠（限速控制）----------
            if attempt > 1:
                # 重试时使用指数退避: 基延迟 × 2^(attempt-2) + 随机0~1s
                delay = AKSHARE_BASE_DELAY * (2 ** (attempt - 2)) + random.uniform(0, 1)
                logger.debug(f"{ts_code} AKShare 第{attempt}次重试，等待{delay:.1f}s")
                time.sleep(delay)
            else:
                # 首次请求只需最小间隔
                time.sleep(AKSHARE_BATCH_SLEEP)

            # ---------- 调用 AKShare API ----------
            # stock_zh_a_hist: 获取A股历史行情，数据源为东方财富
            df = call_akshare(
                ak.stock_zh_a_hist,
                symbol=symbol,                     # 股票代码（纯数字）
                period="daily",                    # 日线数据
                start_date=start_date,             # 起始日期 YYYYMMDD
                end_date=end_date,                 # 结束日期 YYYYMMDD
                adjust="qfq",                      # qfq=前复权, hfq=后复权, None=不复权
            )

            # ---------- 返回值为空则重试 ----------
            if df is None or df.empty:
                if attempt < AKSHARE_MAX_RETRIES:
                    continue                       # 还有重试次数，继续尝试
                return pd.DataFrame()              # 已用完重试次数，返回空

            # ---------- 列名翻译：中文 → 英文 ----------
            df = df.rename(columns={
                "日期": "trade_date", "开盘": "open", "最高": "high",
                "最低": "low", "收盘": "close", "成交量": "volume",
                "成交额": "amount", "涨跌幅": "pct_chg", "换手率": "turnover",
            })

            # ---------- 补充系统字段 ----------
            df["ts_code"] = ts_code                                  # 标记股票代码
            df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y%m%d")  # 统一日期格式
            df["adj_factor"] = 1.0                                   # 已前复权，复权因子=1

            logger.info(f"{ts_code} AKShare ✓ ({len(df)}条)")
            # 按统一列序输出、按日期升序排列
            return df[DAILY_COLUMNS].sort_values("trade_date").reset_index(drop=True)

        except Exception as e:
            # 捕获异常（网络超时、API错误等），打日志后重试
            logger.debug(f"{ts_code} AKShare第{attempt}次失败: {e}")
            if attempt < AKSHARE_MAX_RETRIES:
                continue                             # 还有重试次数，继续
            return pd.DataFrame()                    # 无重试次数了，返回空

    return pd.DataFrame()  # 所有重试均失败


def _fetch_daily_tushare(ts_code: str, start_date: str,
                         end_date: str) -> pd.DataFrame:
    """Tushare获取日线数据（未复权）+ 复权因子计算前复权

    处理流程:
      1. 获取未复权日线数据
      2. 获取对应区间的复权因子
      3. 用复权因子计算前复权价格
        前复权价 = 未复权价 × (当日复权因子 / 最新复权因子)

    注意：
      - Tushare免费用户限频 1次/秒
      - 如果拿不到复权因子则放弃此源（价格必须统一为前复权）
      - 内置 1 次自动重试（应对临时网络抖动）
    """
    MAX_TUSHARE_RETRIES = 2
    for attempt in range(1, MAX_TUSHARE_RETRIES + 1):
        try:
            pro = _get_pro()                             # 获取 Tushare API 实例
            _rate_limit()                                 # 限频 0.35s

            if attempt > 1:
                wait = 1.0 + random.uniform(0, 1)
                logger.debug(f"{ts_code} Tushare 第{attempt}次重试，等待{wait:.1f}s")
                time.sleep(wait)

            # ---------- 第一步：拉取未复权日线 ----------
            df = pro.daily(
                ts_code=ts_code,                         # 股票代码
                start_date=start_date,                   # 起始日期
                end_date=end_date,                       # 结束日期
                fields="ts_code,trade_date,open,high,low,close,vol,amount,pct_chg"  # 需要的字段
            )
            if df is None or df.empty:
                if attempt < MAX_TUSHARE_RETRIES:
                    continue
                return pd.DataFrame()                    # 无数据则跳过

            df = df.rename(columns={"vol": "volume"})    # 列名统一: vol → volume

            # ---------- 第二步：获取复权因子 ----------
            # 注意：免费用户 1 分钟只能调 1 次 adj_factor 接口
            try:
                adj_df = pro.adj_factor(
                    ts_code=ts_code,
                    start_date=start_date,
                    end_date=end_date
                )
                # 接口返回空 / 缺列 / 覆盖率不足都必须放弃此源：
                # 旧实现在「接口正常但返回空」时把 adj_factor 全填 1.0，
                # 未复权行情会被当作前复权写入，且不会降级到 Baostock。
                if adj_df is None or adj_df.empty or "adj_factor" not in adj_df.columns:
                    logger.warning(f"{ts_code} Tushare复权因子为空，放弃该源（禁止未复权价混入）")
                    return pd.DataFrame()
                adj_map = dict(zip(adj_df["trade_date"], adj_df["adj_factor"]))
                factors = pd.to_numeric(df["trade_date"].map(adj_map), errors="coerce")
                if factors.isna().any() or (factors <= 0).any():
                    logger.warning(f"{ts_code} Tushare复权因子覆盖率不足，放弃该源")
                    return pd.DataFrame()
                df["adj_factor"] = factors
            except Exception:
                # 限频导致拿不到复权因子 → 放弃此数据源
                # （宁可降级到 Baostock，也不用未复权价格）
                logger.debug(f"{ts_code} Tushare复权因子获取失败，跳过该源")
                return pd.DataFrame()

            df["turnover"] = 0.0                          # Tushare不直接提供换手率，置0

            # ---------- 第三步：计算前复权价格 ----------
            # 先按交易日升序排列，确保 iloc[-1] 严格对应最新交易日
            df = df.sort_values("trade_date").reset_index(drop=True)
            # 公式：前复权 = 未复权 × (当日复权因子 / 最新复权因子)
            latest_adj = df["adj_factor"].iloc[-1] if not df.empty else 1.0  # 取最新复权因子
            if latest_adj > 0:
                from engine.commission import price_decimals
                px_dec = price_decimals(ts_code)
                for col in ["open", "high", "low", "close"]:
                    df[col] = (df[col] * df["adj_factor"] / latest_adj).round(px_dec)  # 计算前复权并保留标的精度
                df["adj_factor"] = 1.0                    # 已前复权，复权因子置1

            logger.info(f"{ts_code} Tushare ✓ ({len(df)}条)")
            return df[DAILY_COLUMNS].reset_index(drop=True)

        except Exception as e:
            logger.debug(f"{ts_code} Tushare第{attempt}次失败: {e}")
            if attempt < MAX_TUSHARE_RETRIES:
                continue
            return pd.DataFrame()
    return pd.DataFrame()


# ============================================================
# TickFlow 数据源（备用，需 API Key）
#   官方文档: https://docs.tickflow.org
#   RESTful API: https://api.tickflow.org/v1/klines
#   鉴权: 请求头 x-api-key
#   返回: 紧凑列式数据（毫秒时间戳 + OHLCV + amount）
# ============================================================

def _fetch_daily_tickflow(ts_code: str, start_date: str,
                          end_date: str) -> pd.DataFrame:
    """TickFlow获取日线数据（前复权）- 备用数据源

    TickFlow 是稳定易用的行情数据服务，支持 A股/ETF/美股/港股。
    通过 x-api-key 请求头鉴权，period=1d + adjust=forward 返回前复权。

    注意：
      - symbol 格式与系统 ts_code 一致（"600519.SH"），无需转换
      - 时间参数需毫秒时间戳（Asia/Shanghai 时区）
      - 已前复权，adj_factor 置 1.0
      - 不返回换手率，置 0.0（与 Tushare 一致）
      - 超限流返回 429，按异常重试处理
    """
    from core.config import TICKFLOW_API_KEY, TICKFLOW_BASE_URL

    # 未配置 API Key 则跳过此数据源
    if not TICKFLOW_API_KEY or TICKFLOW_API_KEY == "your_key_here":
        return pd.DataFrame()

    MAX_TICKFLOW_RETRIES = 2
    for attempt in range(1, MAX_TICKFLOW_RETRIES + 1):
        try:
            if attempt > 1:
                wait = 1.0 + random.uniform(0, 1)
                logger.debug(f"{ts_code} TickFlow 第{attempt}次重试，等待{wait:.1f}s")
                time.sleep(wait)

            # ---------- 日期转毫秒时间戳 ----------
            # 系统日期 "20250101" → 毫秒（Asia/Shanghai UTC+8）
            from datetime import datetime, timezone, timedelta
            tz = timezone(timedelta(hours=8))                      # Asia/Shanghai
            start_ms = int(datetime.strptime(start_date, "%Y%m%d").replace(
                tzinfo=tz).timestamp() * 1000)                     # 起始日 00:00:00
            end_ms = int((datetime.strptime(end_date, "%Y%m%d")
                          + timedelta(days=1)).replace(
                              tzinfo=tz).timestamp() * 1000) - 1   # 结束日 23:59:59.999

            # ---------- 调用 TickFlow API ----------
            _tickflow_rate_limit()
            url = f"{TICKFLOW_BASE_URL.rstrip('/')}/v1/klines"
            resp = requests.get(
                url,
                params={
                    "symbol": ts_code,          # 与系统 ts_code 格式一致
                    "period": "1d",             # 日线
                    "count": 10000,             # 最大10000，覆盖完整历史（默认仅100）
                    "start_time": start_ms,
                    "end_time": end_ms,
                    "adjust": "forward",        # 前复权
                },
                headers={"x-api-key": TICKFLOW_API_KEY},
                timeout=(5, 10),
            )
            if getattr(resp, "status_code", 200) == 429 and attempt < MAX_TICKFLOW_RETRIES:
                wait_429 = _tickflow_retry_after(resp)
                logger.warning(f"{ts_code} TickFlow 触发 429 限流，等待 {wait_429:.1f}s 后重试")
                time.sleep(wait_429)
                continue
            resp.raise_for_status()             # 非 2xx 抛异常（含 429 限流）

            payload = resp.json()
            data = payload.get("data") or {}
            ts_list = data.get("timestamp") or []
            if not ts_list:
                if attempt < MAX_TICKFLOW_RETRIES:
                    continue                    # 偶发空数据则重试
                return pd.DataFrame()

            # ---------- 列式数据 → DataFrame ----------
            df = pd.DataFrame(data)
            df["trade_date"] = pd.to_datetime(
                df["timestamp"], unit="ms", utc=True
            ).dt.tz_convert("Asia/Shanghai").dt.strftime("%Y%m%d")  # 毫秒→YYYYMMDD

            # ---------- 补充系统字段 ----------
            df["ts_code"] = ts_code                                  # 标记股票代码
            df["pct_chg"] = (df["close"].pct_change() * 100).fillna(0.0)  # 计算涨跌幅
            df["turnover"] = 0.0                                     # TickFlow 无换手率
            df["adj_factor"] = 1.0                                   # 已前复权

            logger.info(f"{ts_code} TickFlow ✓ ({len(df)}条)")
            return df[DAILY_COLUMNS].sort_values("trade_date").reset_index(drop=True)

        except Exception as e:
            logger.debug(f"{ts_code} TickFlow第{attempt}次失败: {e}")
            if attempt < MAX_TICKFLOW_RETRIES:
                continue
            return pd.DataFrame()
    return pd.DataFrame()


# ============================================================
# Baostock 线程安全会话池管理
#   - Baostock 的 login() 是进程级全局 socket 状态，必须加锁序列化访问
#   - 共享会话不主动 logout()，防止估值通道与日线拉取通道互相踢下线
#   - 支持错误码 10001001 自动重登恢复与 socket 超时保护
# ============================================================

_BS_LOCK = threading.RLock()
_bs_logged_in = False  # 全局登录状态标记
_bs_eof_patched = False


def _patch_baostock_eof_guard():
    """修复 baostock SocketUtil.send_msg 在服务端半关闭返回 b'' 时死循环的问题。"""
    global _bs_eof_patched
    if _bs_eof_patched:
        return
    try:
        import zlib
        import baostock.common.contants as cons
        import baostock.common.context as context
        import baostock.util.socketutil as sockutil
    except Exception:
        return

    if getattr(sockutil.send_msg, "__name__", "") == "_safe_send_msg":
        _bs_eof_patched = True
        return

    def _safe_send_msg(msg):
        if hasattr(context, "default_socket"):
            default_socket = getattr(context, "default_socket")
            if default_socket is not None:
                try:
                    msg_wire = msg + "\n"
                    default_socket.sendall(bytes(msg_wire, encoding="utf-8"))
                    receive = b""
                    while True:
                        recv = default_socket.recv(8192)
                        if not recv:
                            raise ConnectionResetError("Baostock connection closed by peer (EOF)")
                        receive += recv
                        if receive[-13:] == b"<![CDATA[]]>\n":
                            break
                    head_bytes = receive[0:cons.MESSAGE_HEADER_LENGTH]
                    head_str = bytes.decode(head_bytes)
                    head_arr = head_str.split(cons.MESSAGE_SPLIT)
                    if head_arr[1] in cons.COMPRESSED_MESSAGE_TYPE_TUPLE:
                        head_inner_length = int(head_arr[2])
                        body_str = bytes.decode(
                            zlib.decompress(
                                receive[
                                    cons.MESSAGE_HEADER_LENGTH:cons.MESSAGE_HEADER_LENGTH + head_inner_length
                                ]
                            )
                        )
                        return head_str + body_str
                    return bytes.decode(receive)
                except Exception as ex:
                    logger.debug(f"Baostock socket 通信异常: {ex}")
                    return None
            return None
        return None

    sockutil.send_msg = _safe_send_msg
    _bs_eof_patched = True


def _apply_bs_socket_timeout(timeout: float | None):
    """若 baostock 全局连接存在，为其显式设置读写超时，防止复用无超时连接。"""
    if timeout is None or timeout <= 0:
        return
    try:
        import baostock.common.context as context
        sock = getattr(context, "default_socket", None)
        if sock is not None and hasattr(sock, "settimeout"):
            sock.settimeout(float(timeout))
    except Exception:
        pass


def reset_bs_session():
    """重置 Baostock 全局登录态（用于掉线重登或测试隔离）。"""
    global _bs_logged_in
    with _BS_LOCK:
        _bs_logged_in = False


def _ensure_bs_login():
    """确保 Baostock 已登录（线程安全复用连接，避免反复 login/logout 互踢）"""
    global _bs_logged_in                               # 声明使用全局状态
    with _BS_LOCK:
        _patch_baostock_eof_guard()
        if not _bs_logged_in:                              # 未登录时才执行登录
            import baostock as bs                          # 延迟导入
            lg = bs.login()                                # 登录 Baostock
            if getattr(lg, "error_code", "") == "0":       # 登录成功
                _bs_logged_in = True
                logger.info("Baostock 登录成功")
            else:
                raise ConnectionError(f"Baostock 登录失败: {getattr(lg, 'error_msg', '')}")
        return _bs_logged_in                               # 返回登录状态


@contextmanager
def baostock_session(timeout: float = 25.0):
    """串行化访问共享 Baostock 会话，设置并恢复默认 socket 超时；异常时重置登录态防脏连接残留。"""
    with _BS_LOCK:
        prev_timeout = socket.getdefaulttimeout()
        if timeout is not None and timeout > 0:
            socket.setdefaulttimeout(float(timeout))
        try:
            _apply_bs_socket_timeout(timeout)
            _ensure_bs_login()
            _apply_bs_socket_timeout(timeout)
            yield
        except Exception:
            try:
                import baostock as bs
                bs.logout()
            except Exception:
                pass
            reset_bs_session()
            raise
        finally:
            socket.setdefaulttimeout(prev_timeout)


def bs_query_rows(
    bs_code: str,
    fields: str,
    start_date: str,
    end_date: str,
    frequency: str = "d",
    adjustflag: str = None,
) -> tuple[list, list]:
    """统一 Baostock 历史查询封装（自动重登恢复 + socket 脏连接自愈）。"""
    import baostock as bs

    def _call():
        if adjustflag is not None:
            return bs.query_history_k_data_plus(
                bs_code, fields, start_date=start_date, end_date=end_date,
                frequency=frequency, adjustflag=adjustflag,
            )
        return bs.query_history_k_data_plus(
            bs_code, fields, start_date=start_date, end_date=end_date,
            frequency=frequency,
        )

    rs = _call()
    err = str(getattr(rs, "error_code", "") or "")
    if err != "0":
        if not err.startswith("1000"):
            try:
                bs.logout()
            except Exception:
                pass
        reset_bs_session()
        _ensure_bs_login()
        rs = _call()
        err = str(getattr(rs, "error_code", "") or "")
    if err != "0":
        return [], []

    rs_fields = list(getattr(rs, "fields", []) or [])
    rows = []
    while getattr(rs, "error_code", "") == "0" and rs.next():
        rows.append(rs.get_row_data())
    if str(getattr(rs, "error_code", "") or "") != "0":
        try:
            bs.logout()
        except Exception:
            pass
        reset_bs_session()
    return rs_fields, rows


def _fetch_daily_baostock(ts_code: str, start_date: str,
                          end_date: str) -> pd.DataFrame:
    """Baostock获取日线数据（前复权）- 兜底与ETF全覆盖渠道

    使用场景：
      - 股票在 TickFlow / AKShare / Tushare 失败时的兜底方案
      - ETF（51*/15*/56*/58*）在 TickFlow 缺失时的主力免费兜底
      - 线程安全复用共享登录连接，断线/超时自动重登恢复

    注意：
      - 数据更新可能比 AKShare 慢半天（T+1）
      - Baostock 的 adjustflag=2 返回前复权
      - 场内 ETF 净值最小变动单位 0.001 元，价格保留 3 位小数；股票保留 2 位
    """
    try:
        # ---------- 转换代码格式 ----------
        # AKShare/Tushare 格式: "000001.SZ"
        # Baostock 格式: "sz.000001"
        symbol = ts_code.split(".")[0]                 # 提取数字部分: "000001"
        market = ts_code.split(".")[1].lower()         # 提取市场并转小写: "sz"
        bs_code = f"{market}.{symbol}"                 # 拼接 Baostock 格式: "sz.000001"
        is_etf = ts_code.upper().startswith(("51", "56", "58", "15", "16"))

        # ---------- 日期格式转换 ----------
        # "20250101" → "2025-01-01"（Baostock 要求的格式）
        start = f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:8]}"
        end = f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:8]}"

        with baostock_session(timeout=25.0):
            fields, rows = bs_query_rows(
                bs_code,
                "date,open,high,low,close,volume,amount,turn,pctChg",
                start_date=start,
                end_date=end,
                frequency="d",
                adjustflag="2",
            )

        if not rows:
            return pd.DataFrame()                      # 无数据则返回空

        # ---------- 数据清洗 ----------
        cols = fields if len(fields) == len(rows[0]) else [
            "date", "open", "high", "low", "close", "volume", "amount", "turn", "pctChg"
        ]
        df = pd.DataFrame(rows, columns=cols)          # DataFrame化
        for col in ["open", "high", "low", "close", "volume", "amount", "turn", "pctChg"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")  # 字符串→数值（无效值变NaN）
        df = df.dropna(subset=["close"])               # 去除收盘价为空的记录
        df = df[df["close"] > 0]                       # 去除收盘价≤0的记录
        if df.empty:
            return pd.DataFrame()
        for col in ["volume", "amount", "turn", "pctChg"]:
            df[col] = df[col].fillna(0.0)

        # ---------- 价格精度标准化 ----------
        # 场内 ETF 按元/份报价需保留 3 位小数（如 1.255），A 股保留 2 位
        px_decimals = 3 if is_etf else 2
        for col in ["open", "high", "low", "close"]:
            df[col] = df[col].round(px_decimals)

        # ---------- 列名统一 ----------
        df["ts_code"] = ts_code                        # 标记股票代码
        df["trade_date"] = df["date"].str.replace("-", "")  # 日期格式统一: "2025-01-01"→"20250101"
        df = df.rename(columns={"turn": "turnover", "pctChg": "pct_chg"})  # 列名统一
        df["adj_factor"] = 1.0                         # 已前复权，复权因子=1

        logger.info(f"{ts_code} Baostock ✓ ({len(df)}条)")
        return df[DAILY_COLUMNS].sort_values("trade_date").reset_index(drop=True)

    except Exception as e:
        logger.debug(f"{ts_code} Baostock失败: {e}")
        return pd.DataFrame()

    # 所以重试已在外部 fetch_daily 级联兜底，Baostock 本身不实现重试
    # （它已经是最后一道防线，失败直接回到 fetch_daily 返回空）


# ============================================================
# 指数成分股获取（多源级联）
#   用于确定沪深300/中证500等指数的成分股名单
#   优先级: AKShare → Baostock → Tushare
# ============================================================

def fetch_index_components(index_code: str = "399300.SZ") -> list:
    """获取指数成分股列表，多源级联兜底

    参数:
        index_code: 指数代码，默认 "399300.SZ"（沪深300）
                   支持: 399300.SZ(沪深300), 000905.SH(中证500), 399006.SZ(创业板指)

    返回:
        ts_code 列表，如 ["000001.SZ", "600519.SH", ...]
    """
    # 方案1: AKShare（推荐，数据来自中证指数官网）
    codes = _fetch_index_components_akshare(index_code)
    if codes:
        return codes

    # 方案2: Baostock（免费无限频）
    codes = _fetch_index_components_baostock(index_code)
    if codes:
        return codes

    # 方案3: Tushare（需Token，最后兜底）
    try:
        pro = _get_pro()
        _rate_limit()
        df = pro.index_weight(index_code=index_code)  # 调用Tushare指数权重接口
        if df is not None and not df.empty:
            logger.info(f"指数成分股: Tushare ✓")
            return df["con_code"].unique().tolist()    # 返回成分股代码列表
    except Exception as e:
        logger.warning(f"Tushare获取指数成分股失败: {e}")

    return []  # 所有方案均失败


def _fetch_index_components_akshare(index_code: str) -> list:
    """AKShare获取指数成分股（数据来自中证指数官网 csindex.com.cn）"""
    try:
        import akshare as ak
        # ---------- 代码映射 ----------
        # AKShare 的 index_stock_cons_csindex 接受中证指数格式
        code_map = {
            "399300.SZ": "000300",   # 沪深300
            "000300.SH": "000300",   # 沪深300（沪市代码也映射到000300）
            "000905.SH": "000905",   # 中证500
            "399006.SZ": "399006",   # 创业板指
        }
        idx_code = code_map.get(index_code, "000300")  # 默认沪深300

        # ---------- 调用 AKShare ----------
        df = call_akshare(ak.index_stock_cons_csindex, symbol=idx_code)
        if df is not None and not df.empty:
            # AKShare 返回的列不固定，需要自动识别哪一列是6位股票代码
            code_col = None
            max_unique = 0
            for col in df.columns:
                vals = df[col].astype(str)
                if vals.str.match(r"^\d{6}$").all():          # 该列所有值都是6位数字
                    n_unique = vals.nunique()                  # 统计唯一值数量
                    if n_unique > max_unique:                  # 取唯一值最多的列（排除辅助列）
                        max_unique = n_unique
                        code_col = col

            if code_col:
                codes = df[code_col].astype(str).str.zfill(6).tolist()  # 前补零到6位
                # 添加市场后缀: 6/9开头→.SH, 其余→.SZ
                result = [f"{c}.SH" if c.startswith(("6", "9")) else f"{c}.SZ"
                          for c in codes]
                logger.info(f"指数成分股: AKShare ✓ ({len(result)}只)")
                return result
    except Exception as e:
        logger.debug(f"AKShare获取指数成分股失败: {e}")
    return []


def _fetch_index_components_baostock(index_code: str) -> list:
    """Baostock获取指数成分股（复用已缓存的登录连接）"""
    try:
        import baostock as bs
        # ---------- 代码映射 ----------
        code_map = {
            "399300.SZ": "sh.000300",   # 沪深300
            "000300.SH": "sh.000300",   # 沪深300
            "000905.SH": "sh.000905",   # 中证500
            "399006.SZ": "sz.399006",   # 创业板指
        }
        bs_code = code_map.get(index_code, "sh.000300")       # 默认沪深300

        # Baostock 的查询需要指定日期
        from datetime import datetime
        today = datetime.now().strftime("%Y-%m-%d")

        with baostock_session(timeout=25.0):
            # 根据指数代码选择对应的查询接口
            rs = bs.query_hs300_stocks(date=today)                # 沪深300
            if "500" in bs_code:
                rs = bs.query_zz500_stocks(date=today)            # 中证500

            # 游标遍历查询结果
            rows = []
            while rs.error_code == "0" and rs.next():
                rows.append(rs.get_row_data())

        if rows:
            df = pd.DataFrame(rows, columns=rs.fields)
            codes = df["code"].tolist()                       # 格式: "sz.000001"
            # 转换为标准格式: "sz.000001" → "000001.SZ"
            result = [f"{c.split('.')[1]}.{c.split('.')[0].upper()}"
                      for c in codes]
            logger.info(f"指数成分股: Baostock ✓ ({len(result)}只)")
            return result
    except Exception as e:
        logger.debug(f"Baostock获取指数成分股失败: {e}")
    return []


# ============================================================
# 数据时效检查
#   用于 Dashboard 首页展示数据新鲜度状态
# ============================================================

def check_data_freshness() -> dict:
    """检查数据库中行情数据的最新日期和统计信息

    返回:
        {
            "latest_date":   最新交易日 "YYYYMMDD",
            "active_stocks": 有数据的股票数量,
            "total_rows":    日线数据总条数,
        }
    """
    from data.storage import get_conn
    with get_conn() as conn:                                 # 获取数据库连接
        cur = conn.execute("SELECT MAX(trade_date) FROM daily_price")
        max_date = cur.fetchone()[0]                         # 最新交易日

        cur = conn.execute("SELECT COUNT(DISTINCT ts_code) FROM daily_price")
        active_stocks = cur.fetchone()[0]                    # 有数据的股票数

        cur = conn.execute("SELECT COUNT(*) FROM daily_price")
        total_rows = cur.fetchone()[0]                       # 总记录数

    return {
        "latest_date": max_date,
        "active_stocks": active_stocks,
        "total_rows": total_rows,
    }


# ============================================================
# 大盘指数数据管理
#   三大指数（上证/深证/创业板）的日线数据，存入 index_daily 表
# ============================================================

# 支持的指数列表（key=ts_code格式, value=中文名）
INDEX_CODES = {
    "000001.SH": "上证指数",
    "399001.SZ": "深证成指",
    "399006.SZ": "创业板指",
    "000300.SH": "沪深300",
}


def _fetch_index_daily_tickflow(index_code: str, start_date: str = "",
                                end_date: str = "") -> pd.DataFrame:
    """TickFlow获取指数日线数据（主力数据源）

    TickFlow 的 klines 接口同样支持指数（如 "000001.SH"），
    symbol 格式与系统 index_code 完全一致，无需转换。
    指数无除权概念，adjust 用 none。
    """
    from core.config import TICKFLOW_API_KEY, TICKFLOW_BASE_URL

    # 未配置 API Key 则跳过此数据源
    if not TICKFLOW_API_KEY or TICKFLOW_API_KEY == "your_key_here":
        return pd.DataFrame()

    try:
        # ---------- 日期转毫秒时间戳 ----------
        # start_date 为空时省略（返回全部历史），需用 count 覆盖
        from datetime import datetime, timezone, timedelta
        tz = timezone(timedelta(hours=8))                      # Asia/Shanghai
        params = {
            "symbol": index_code,        # 与系统指数代码一致: "000001.SH"
            "period": "1d",              # 日线
            "count": 10000,              # 最大10000，覆盖全部历史
            "adjust": "none",            # 指数无需复权
        }
        if start_date:
            params["start_time"] = int(datetime.strptime(
                start_date, "%Y%m%d").replace(tzinfo=tz).timestamp() * 1000)
        if end_date:
            params["end_time"] = int((datetime.strptime(
                end_date, "%Y%m%d") + timedelta(days=1)).replace(
                    tzinfo=tz).timestamp() * 1000) - 1

        # ---------- 调用 TickFlow API ----------
        _tickflow_rate_limit()
        url = f"{TICKFLOW_BASE_URL.rstrip('/')}/v1/klines"
        resp = requests.get(
            url,
            params=params,
            headers={"x-api-key": TICKFLOW_API_KEY},
            timeout=(5, 10),
        )
        if getattr(resp, "status_code", 200) == 429:
            wait_429 = _tickflow_retry_after(resp)
            logger.warning(f"指数 {index_code} TickFlow 触发 429 限流，等待 {wait_429:.1f}s 后重试")
            time.sleep(wait_429)
            _tickflow_rate_limit()
            resp = requests.get(
                url,
                params=params,
                headers={"x-api-key": TICKFLOW_API_KEY},
                timeout=(5, 10),
            )
        resp.raise_for_status()          # 非 2xx 抛异常（含 429 限流）

        data = resp.json().get("data") or {}
        ts_list = data.get("timestamp") or []
        if not ts_list:
            return pd.DataFrame()

        # ---------- 列式数据 → DataFrame ----------
        df = pd.DataFrame(data)
        df["trade_date"] = pd.to_datetime(
            df["timestamp"], unit="ms", utc=True
        ).dt.tz_convert("Asia/Shanghai").dt.strftime("%Y%m%d")  # 毫秒→YYYYMMDD
        df["ts_code"] = index_code                           # 标记指数代码
        df["pct_chg"] = (df["close"].pct_change() * 100).fillna(0.0)  # 计算涨跌幅

        # 按标准列序整理
        cols = ["ts_code", "trade_date", "open", "high", "low", "close",
                "volume", "pct_chg"]
        df = df[cols].sort_values("trade_date").reset_index(drop=True)

        # 按日期范围过滤（服务端已过滤，此处兜底）
        if start_date:
            df = df[df["trade_date"] >= start_date]
        if end_date:
            df = df[df["trade_date"] <= end_date]

        logger.info(f"指数 {index_code} TickFlow ✓ ({len(df)}条)")
        return df
    except Exception as e:
        logger.debug(f"指数 {index_code} TickFlow失败: {e}")
        return pd.DataFrame()


def _fetch_index_daily_baostock(index_code: str, start_date: str = "",
                                end_date: str = "") -> pd.DataFrame:
    """Baostock 获取大盘指数日线数据（第三级免费无限频兜底）。"""
    try:
        import baostock as bs
        parts = index_code.split(".")
        if len(parts) != 2:
            return pd.DataFrame()
        symbol, market = parts[0], parts[1].lower()
        bs_code = f"{market}.{symbol}"
        start_s = start_date or "20210101"
        end_s = end_date or pd.Timestamp.now().strftime("%Y%m%d")
        start_fmt = f"{start_s[:4]}-{start_s[4:6]}-{start_s[6:8]}"
        end_fmt = f"{end_s[:4]}-{end_s[4:6]}-{end_s[6:8]}"

        with baostock_session(timeout=25.0):
            fields, rows = bs_query_rows(
                bs_code,
                "date,open,high,low,close,volume,pctChg",
                start_date=start_fmt,
                end_date=end_fmt,
                frequency="d",
                adjustflag="3",
            )

        if not rows:
            return pd.DataFrame()

        cols = fields if len(fields) == len(rows[0]) else [
            "date", "open", "high", "low", "close", "volume", "pctChg"
        ]
        df = pd.DataFrame(rows, columns=cols)
        for col in ("open", "high", "low", "close", "volume", "pctChg"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna(subset=["close"])
        df = df[df["close"] > 0]
        if df.empty:
            return pd.DataFrame()
        df["volume"] = df["volume"].fillna(0.0)
        df["pct_chg"] = df["pctChg"].fillna(0.0)
        df["trade_date"] = df["date"].astype(str).str.replace("-", "", regex=False)
        df["ts_code"] = index_code
        if start_date:
            df = df[df["trade_date"] >= start_date]
        if end_date:
            df = df[df["trade_date"] <= end_date]
        if df.empty:
            return pd.DataFrame()

        idx_cols = ["ts_code", "trade_date", "open", "high", "low", "close", "volume", "pct_chg"]
        logger.info(f"指数 {index_code} Baostock ✓ ({len(df)}条)")
        return df[idx_cols].sort_values("trade_date").reset_index(drop=True)
    except Exception as e:
        logger.debug(f"指数 {index_code} Baostock 失败: {e}")
        return pd.DataFrame()


def _fetch_index_daily_tencent(index_code: str, start_date: str = "",
                               end_date: str = "") -> pd.DataFrame:
    """腾讯行情接口获取指数当日最新日线（第四级轻量兜底，含已收盘当日柱）。"""
    try:
        quotes = fetch_realtime_quotes([index_code], timeout=5.0)
        q = quotes.get(str(index_code).strip().upper())
        if not q:
            return pd.DataFrame()
        q_time = str(q.get("quote_time") or "").strip()
        q_date = "".join(ch for ch in q_time if ch.isdigit())[:8]
        if len(q_date) != 8:
            return pd.DataFrame()
        if start_date and q_date < start_date:
            return pd.DataFrame()
        if end_date and q_date > end_date:
            return pd.DataFrame()

        close_px = float(q.get("price") or 0.0)
        open_px = float(q.get("open") or close_px)
        high_px = float(q.get("high") or max(open_px, close_px))
        low_px = float(q.get("low") or min(open_px, close_px))
        pct_chg = float(q.get("pct_chg") or 0.0)
        # 腾讯指数成交量单位为手，换算为股(×100)与 AKShare/Baostock index_daily 口径对齐
        vol_shares = float(q.get("volume") or 0.0) * 100.0
        if close_px <= 0:
            return pd.DataFrame()

        cols = ["ts_code", "trade_date", "open", "high", "low", "close", "volume", "pct_chg"]
        df = pd.DataFrame([{
            "ts_code": index_code,
            "trade_date": q_date,
            "open": open_px,
            "high": high_px,
            "low": low_px,
            "close": close_px,
            "volume": vol_shares,
            "pct_chg": pct_chg,
        }], columns=cols)
        logger.info(f"指数 {index_code} 腾讯行情 ✓ (1条, {q_date})")
        return df
    except Exception as e:
        logger.debug(f"指数 {index_code} 腾讯行情失败: {e}")
        return pd.DataFrame()


def _merge_index_frames(base_df: pd.DataFrame, extra_df: pd.DataFrame) -> pd.DataFrame:
    """合并两段指数日线并按 trade_date 去重升序排列（后者覆盖同日旧值）。"""
    if base_df is None or base_df.empty:
        return extra_df if extra_df is not None else pd.DataFrame()
    if extra_df is None or extra_df.empty:
        return base_df
    merged = pd.concat([base_df, extra_df], ignore_index=True)
    merged = merged.drop_duplicates(subset=["trade_date"], keep="last")
    return merged.sort_values("trade_date").reset_index(drop=True)


def fetch_index_daily(index_code: str, start_date: str = "",
                      end_date: str = "") -> pd.DataFrame:
    """获取大盘指数日线数据，多源级联（含熔断跳过与陈旧数据自动继续回退）

    优先级: TickFlow → AKShare（熔断时跳过）→ Baostock → 腾讯当日快照
    若某源返回非空但最新日期早于 end_date（如 AKShare 盘后滞后停在前一日），
    则保留已有数据并继续尝试下一备用源，避免拿旧指数当今日收盘写入库。
    """
    best_df = pd.DataFrame()

    def _max_dt(d: pd.DataFrame) -> str:
        if d is None or d.empty or "trade_date" not in d.columns:
            return ""
        return str(d["trade_date"].astype(str).max())

    def _is_fresh(d: pd.DataFrame) -> bool:
        if d is None or d.empty:
            return False
        if not end_date:
            return True
        return _max_dt(d) >= str(end_date)

    # ---------- 方案1: TickFlow（主力数据源）----------
    df = _fetch_index_daily_tickflow(index_code, start_date, end_date)
    if df is not None and not df.empty:
        if _is_fresh(df):
            return df
        best_df = _merge_index_frames(best_df, df)
        logger.warning(f"指数 {index_code} TickFlow 数据滞后({_max_dt(df)} < {end_date})，继续尝试备用源...")

    # ---------- 方案2: AKShare（备用数据源，尊重熔断器）----------
    if _is_akshare_circuit_open():
        logger.warning(f"指数 {index_code} 跳过 AKShare（熔断中），切换 Baostock/腾讯补拉")
    else:
        MAX_INDEX_RETRIES = 2
        for attempt in range(1, MAX_INDEX_RETRIES + 1):
            try:
                import akshare as ak
                parts = index_code.split(".")
                market = parts[1].lower()
                symbol = parts[0]
                ak_code = f"{market}{symbol}"

                if attempt > 1:
                    wait = 2.0 + random.uniform(0, 2)
                    logger.debug(f"指数 {index_code} 第{attempt}次重试，等待{wait:.1f}s")
                    time.sleep(wait)

                df = call_akshare(ak.stock_zh_index_daily, symbol=ak_code)
                if df is None or df.empty:
                    if attempt < MAX_INDEX_RETRIES:
                        continue
                    break

                df = df.rename(columns={
                    "date": "trade_date", "open": "open", "high": "high",
                    "low": "low", "close": "close", "volume": "volume",
                })
                df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y%m%d")
                df["ts_code"] = index_code
                df["pct_chg"] = (df["close"].pct_change() * 100).fillna(0.0)

                cols = ["ts_code", "trade_date", "open", "high", "low", "close",
                        "volume", "pct_chg"]
                df = df[cols].sort_values("trade_date").reset_index(drop=True)

                if start_date:
                    df = df[df["trade_date"] >= start_date]
                if end_date:
                    df = df[df["trade_date"] <= end_date]

                if df.empty:
                    break
                logger.info(f"指数 {index_code} AKShare ✓ ({len(df)}条)")
                if _is_fresh(df):
                    return _merge_index_frames(best_df, df) if not best_df.empty else df
                best_df = _merge_index_frames(best_df, df)
                if end_date:
                    logger.warning(f"指数 {index_code} AKShare 数据滞后({_max_dt(df)} < {end_date})，继续尝试 Baostock/腾讯...")
                break
            except Exception as e:
                logger.warning(f"获取指数 {index_code} 第{attempt}次失败: {e}")
                if attempt < MAX_INDEX_RETRIES:
                    continue

    # ---------- 方案3: Baostock（第三级兜底）----------
    df_bs = _fetch_index_daily_baostock(index_code, start_date, end_date)
    if df_bs is not None and not df_bs.empty:
        best_df = _merge_index_frames(best_df, df_bs)
        if _is_fresh(best_df):
            return best_df
        if end_date:
            logger.warning(f"指数 {index_code} Baostock 数据滞后({_max_dt(df_bs)} < {end_date})，尝试腾讯行情补齐当日...")

    # ---------- 方案4: 腾讯当日快照（第四级轻量补齐）----------
    df_tx = _fetch_index_daily_tencent(index_code, start_date, end_date)
    if df_tx is not None and not df_tx.empty:
        best_df = _merge_index_frames(best_df, df_tx)

    if not best_df.empty:
        return best_df

    logger.error(f"指数 {index_code} 所有数据源均失败 (TickFlow→AKShare→Baostock→腾讯)")
    return pd.DataFrame()


def update_all_indices(start_date: str = "", end_date: str = "") -> int:
    """更新所有大盘指数数据到数据库（供增量更新和初始化调用）

    参数:
        start_date: 起始日期 "YYYYMMDD"
        end_date:   结束日期 "YYYYMMDD"（默认今天）

    返回:
        写入数据库的总记录数
    """
    from data.storage import save_index_daily

    if not end_date:
        from core.config import beijing_now
        end_date = beijing_now().strftime("%Y%m%d")          # 默认到北京时间今天

    total = 0
    for code in INDEX_CODES:                                 # 遍历三大指数
        df = fetch_index_daily(code, start_date, end_date)   # 拉取数据
        if not df.empty:
            save_index_daily(df)                              # 写入 index_daily 表
            total += len(df)                                  # 累计记录数
    logger.info(f"指数数据更新完成，共 {total} 条")
    return total


# ============================================================
# 轻量实时盘口快照（供盘中价位提醒 5 分钟巡检与看板预览）
# ============================================================

def _to_tencent_symbol(ts_code: str) -> str:
    """将 000001.SH / 399006.SZ / 600036.SH 转换为腾讯 qt.gtimg.cn 代码格式。"""
    raw = str(ts_code or "").strip().upper()
    if "." not in raw:
        return ""
    sym, exch = raw.split(".", 1)
    if exch in ("SH", "SZ") and sym.isdigit() and len(sym) == 6:
        return f"{exch.lower()}{sym}"
    if exch == "BJ" and sym.isdigit() and len(sym) == 6:
        return f"bj{sym}"
    return ""


def parse_tencent_quote_payload(text: str, tx_to_ts: dict[str, str]) -> dict[str, dict]:
    """解析腾讯行情接口返回的批量响应文本为 {ts_code: {...}} 字典。"""
    quotes: dict[str, dict] = {}
    if not text:
        return quotes
    for line in str(text).splitlines():
        line = line.strip()
        if not line or "=" not in line or "~" not in line:
            continue
        lhs, rhs = line.split("=", 1)
        tx_sym = lhs.strip().removeprefix("v_").lower()
        ts_code = tx_to_ts.get(tx_sym)
        if not ts_code:
            continue
        parts = rhs.strip().strip('";').split("~")
        if len(parts) < 35:
            continue
        try:
            price = float(parts[3])
            if not pd.notna(price) or price <= 0:
                continue
            prev_close = float(parts[4]) if parts[4] else 0.0
            open_px = float(parts[5]) if parts[5] else price
            pct_chg = float(parts[32]) if parts[32] else (
                ((price / prev_close) - 1.0) * 100.0 if prev_close > 0 else 0.0
            )
            high_px = float(parts[33]) if parts[33] else price
            low_px = float(parts[34]) if parts[34] else price
        except (TypeError, ValueError):
            continue
        try:
            vol_val = float(parts[6]) if (len(parts) > 6 and parts[6]) else 0.0
        except (TypeError, ValueError):
            vol_val = 0.0
        quotes[ts_code] = {
            "ts_code": ts_code,
            "name": str(parts[1]).strip(),
            "price": price,
            "prev_close": prev_close if prev_close > 0 else price,
            "open": open_px if open_px > 0 else price,
            "high": high_px if high_px > 0 else price,
            "low": low_px if low_px > 0 else price,
            "volume": vol_val,
            "pct_chg": pct_chg,
            "quote_time": str(parts[30]).strip(),
            "is_realtime": True,
        }
    return quotes


def fetch_realtime_quotes(ts_codes: list[str], timeout: float = 5.0) -> dict[str, dict]:
    """批量抓取指定股票/ETF/指数的盘中最新价（轻量不写库，失败静默返回空字典）。"""
    clean_codes = list(dict.fromkeys(str(c).strip().upper() for c in (ts_codes or []) if str(c).strip()))
    tx_to_ts: dict[str, str] = {}
    for code in clean_codes:
        tx_sym = _to_tencent_symbol(code)
        if tx_sym:
            tx_to_ts[tx_sym] = code
    if not tx_to_ts:
        return {}

    import time
    import requests

    quotes: dict[str, dict] = {}
    tx_list = list(tx_to_ts.keys())
    for idx in range(0, len(tx_list), 50):
        batch = tx_list[idx:idx + 50]
        url = f"https://qt.gtimg.cn/q={','.join(batch)}"
        last_err: Exception | None = None
        for attempt in range(2):
            try:
                resp = requests.get(
                    url,
                    timeout=timeout,
                    headers={"User-Agent": "Mozilla/5.0"},
                )
                if resp.status_code == 200 and resp.content:
                    text = resp.content.decode("gbk", errors="ignore")
                    quotes.update(parse_tencent_quote_payload(text, tx_to_ts))
                    last_err = None
                    break
                last_err = RuntimeError(f"HTTP {resp.status_code}")
            except Exception as e:
                last_err = e
            if attempt == 0:
                time.sleep(0.4)
        if last_err is not None:
            logger.warning(f"腾讯实时行情抓取跳过 ({len(batch)}只): {last_err}")
    return quotes
