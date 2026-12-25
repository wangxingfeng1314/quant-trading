"""Regression tests for 2026-12 Oracle deployment & strategy audit optimizations."""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import requests

from core.models import Signal


def _make_df(closes, start="2026-01-01"):
    dates = pd.bdate_range(start, periods=len(closes)).strftime("%Y%m%d").tolist()
    c = np.asarray(closes, dtype=float)
    return pd.DataFrame({
        "trade_date": dates,
        "open": c,
        "high": c * 1.005,
        "low": c * 0.995,
        "close": c,
        "volume": np.full(len(c), 100000.0),
    })


def test_momentum_rotation_bond_etf_acts_as_defensive_anchor():
    """国债 ETF(511010.SH) 在权益/黄金合格时不应凭借低波霸榜，仅在风险资产不足 top_k 时补位避险。"""
    from strategies.momentum_rotation import MomentumRotationStrategy

    # 511010.SH 极低波动缓慢上涨，comp_mom / max(vol, 0.005) 很高；
    # 518880.SH / 510500.SH 波动较大但趋势明显向上。
    bond = np.linspace(140.0, 141.0, 70)
    gold = np.linspace(5.0, 5.6, 70) + np.sin(np.arange(70)) * 0.12
    zz500 = np.linspace(6.0, 6.5, 70) + np.sin(np.arange(70)) * 0.15
    panel = {
        "511010.SH": _make_df(bond),
        "518880.SH": _make_df(gold),
        "510500.SH": _make_df(zz500),
    }
    strat = MomentumRotationStrategy(
        lookback=20, long_lookback=60, long_weight=0.25,
        rebalance_days=1, top_k=2, ma_filter_period=20,
    )
    sigs = strat.on_bar(panel["511010.SH"]["trade_date"].iloc[-1], panel, portfolio=None)
    buys = [s.ts_code for s in sigs if s.direction == "BUY"]
    assert "511010.SH" not in buys
    assert set(buys) == {"518880.SH", "510500.SH"}

    # 全部风险资产下跌破位时，国债 ETF 作为避险锚顺位补位
    weak_panel = {
        "511010.SH": _make_df(bond),
        "518880.SH": _make_df(np.linspace(6.0, 5.2, 70)),
        "510500.SH": _make_df(np.linspace(7.0, 6.1, 70)),
    }
    weak_sigs = strat.on_bar(weak_panel["511010.SH"]["trade_date"].iloc[-1], weak_panel, portfolio=None)
    weak_buys = [s for s in weak_sigs if s.direction == "BUY"]
    assert len(weak_buys) == 1
    assert weak_buys[0].ts_code == "511010.SH"
    assert "防御避险" in weak_buys[0].reason


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    import data.storage as st

    monkeypatch.setattr(st, "DB_PATH", tmp_path / "quant.db")
    monkeypatch.setattr(st, "_LOCK_FILE", tmp_path / ".update.lock")
    if hasattr(st._thread_local, "conn"):
        st._thread_local.conn.close()
        del st._thread_local.conn
    st.init_db()
    yield st
    if hasattr(st._thread_local, "conn"):
        st._thread_local.conn.close()
        del st._thread_local.conn


def test_whipsaw_guard_isolates_pools_and_dedups_rotation_sells(isolated_db):
    """跨日反手冷却应隔离策略池与已下线策略，且抑制 momentum_rotation 的高位卖后滞后重复卖出。"""
    import engine.scanner as sc

    st = isolated_db
    dates = pd.bdate_range("2026-10-01", periods=70).strftime("%Y%m%d").tolist()
    df = pd.DataFrame({
        "ts_code": "511010.SH",
        "trade_date": dates,
        "open": 141.0, "high": 142.0, "low": 140.0, "close": 141.5,
        "volume": 100000.0, "amount": 14150000.0,
    })
    st.save_daily(df)
    d_prev, d_curr = dates[-2], dates[-1]
    st.save_signals_batch([
        Signal("511010.SH", d_prev, "kdj_cross", "SELL", 0.72, "个股策略卖出", 141.93),
        Signal("511010.SH", d_prev, "high_dividend_value", "SELL", 0.75, "下线策略卖出", 141.90),
        Signal("511010.SH", d_prev, "momentum_rotation", "SELL", 0.85, "前日高位调出", 145.00),
    ])

    # 1. 同池前日 SELL 已于 145.00 提示，若今日为 142.00 滞后重复 SELL -> 抑制
    dup_sell = Signal("511010.SH", d_curr, "momentum_rotation", "SELL", 0.82, "重复调出", 142.00)
    assert sc._apply_cross_day_whipsaw_guard([dup_sell], cooldown_days=3, sell_dedup_days=2) == []

    # 2. 移除同池 SELL，仅保留跨池(kdj_cross)与已下线(high_dividend_value) SELL -> 不应拦截 momentum_rotation BUY
    with st.get_conn() as conn:
        conn.execute("DELETE FROM signal WHERE strategy = 'momentum_rotation'")
    rot_buy = Signal("511010.SH", d_curr, "momentum_rotation", "BUY", 0.90, "轮动入选", 142.04)
    kept = sc._apply_cross_day_whipsaw_guard([rot_buy], cooldown_days=3, sell_dedup_days=2)
    assert len(kept) == 1

    # 3. 已下线策略 SELL 也不应拦截单股活跃策略 BUY
    stock_buy = Signal("511010.SH", d_curr, "signal_combo", "BUY", 0.70, "共振", 142.04)
    with st.get_conn() as conn:
        conn.execute("DELETE FROM signal WHERE strategy = 'kdj_cross'")
    kept_stock = sc._apply_cross_day_whipsaw_guard([stock_buy], cooldown_days=3, sell_dedup_days=2)
    assert len(kept_stock) == 1


def test_ma_cross_dead_cross_filters_steep_rising_slow_ma():
    """慢线陡升且收盘未有效跌破慢线 1% 时，过滤假死叉卖出；有效跌破则确认卖出。"""
    from strategies.ma_cross import MACrossStrategy

    strat = MACrossStrategy(fast_period=5, slow_period=20)
    dates = pd.bdate_range("2026-01-01", periods=25).strftime("%Y%m%d").tolist()

    # 假死叉：慢线仍在上升(+0.5%)，收盘仅略低于慢线(0.3%)
    df_fake = pd.DataFrame({
        "trade_date": dates,
        "open": 10.0, "high": 10.1, "low": 9.9,
        "close": np.full(25, 10.0),
        "volume": np.full(25, 100000.0),
        "ma5": np.concatenate([np.full(24, 10.10), [10.00]]),
        "ma20": np.concatenate([np.full(24, 9.98), [10.03]]),
    })
    assert strat.on_bar(dates[-1], {"600036.SH": df_fake}, portfolio=None) == []

    # 有效破位死叉：慢线上升但收盘跌破慢线 >1%
    df_real = df_fake.copy()
    df_real.loc[df_real.index[-1], "close"] = 9.85
    sigs = strat.on_bar(dates[-1], {"600036.SH": df_real}, portfolio=None)
    assert len(sigs) == 1 and sigs[0].direction == "SELL"


def test_post_webhook_retries_connect_timeout_and_5xx(monkeypatch):
    import notifier.push as p

    calls = {"n": 0, "timeouts": []}
    monkeypatch.setattr("time.sleep", lambda _s: None)

    def flaky_post(url, **kwargs):
        calls["n"] += 1
        calls["timeouts"].append(kwargs.get("timeout"))
        if calls["n"] == 1:
            raise requests.exceptions.ConnectTimeout("connect timed out")
        if calls["n"] == 2:
            return SimpleNamespace(status_code=502, json=lambda: {"msg": "bad gateway"})
        return SimpleNamespace(status_code=200, json=lambda: {"errcode": 0})

    monkeypatch.setattr(p.requests, "post", flaky_post)
    resp = p._post_webhook("https://qyapi.weixin.qq.com/hook", "企业微信", payload={"a": 1})
    assert resp is not None and resp.status_code == 200
    assert calls["n"] == 3
    assert all(t == (5, 25) for t in calls["timeouts"])


def test_post_webhook_does_not_retry_read_timeout(monkeypatch):
    import notifier.push as p

    calls = {"n": 0}
    monkeypatch.setattr("time.sleep", lambda _s: None)

    def slow_post(url, **kwargs):
        calls["n"] += 1
        raise requests.exceptions.ReadTimeout("read timed out")

    monkeypatch.setattr(p.requests, "post", slow_post)
    with pytest.raises(requests.exceptions.ReadTimeout):
        p._post_webhook("https://sctapi.ftqq.com/SCTxxx.send", "Server酱", form={"title": "t"})
    assert calls["n"] == 1


def test_kdj_cross_risk_preset_shortened_holding_days():
    from engine.risk_manager import RiskManager

    rm = RiskManager.for_strategy("kdj_cross")
    assert rm.max_holding_days == 20


def test_scheduler_job_listener_logs_real_elapsed(monkeypatch, tmp_path, caplog):
    import logging
    import scheduler
    from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_SUBMITTED

    listeners = []

    class FakeScheduler:
        def __init__(self, *args, **kwargs):
            self.running = True

        def add_job(self, *args, **kwargs):
            pass

        def add_listener(self, fn, mask):
            listeners.append((fn, mask))

        def start(self):
            pass

        def shutdown(self, **kwargs):
            self.running = False

    monkeypatch.setattr(scheduler, "LOG_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "BackgroundScheduler", FakeScheduler)
    monkeypatch.setattr(scheduler, "SCHEDULER_ENABLED", True)

    scheduler.start()
    try:
        assert listeners
        fn, mask = listeners[0]
        assert mask & EVENT_JOB_SUBMITTED
        with caplog.at_level(logging.INFO, logger="scheduler"):
            fn(SimpleNamespace(job_id="daily_data_update", code=EVENT_JOB_SUBMITTED, exception=None))
            fn(SimpleNamespace(job_id="daily_data_update", code=EVENT_JOB_EXECUTED, exception=None))
        assert any("执行成功 (耗时 " in r.message and "s)" in r.message for r in caplog.records)
    finally:
        scheduler.stop()


def test_tencent_valuation_extras_parse_and_backfill(monkeypatch):
    import services.valuation_service as vs

    # Construct exact indices (45=tmv, 46=pb, 52=pe_ttm, 64=div_yield)
    fields = ["0"] * 70
    fields[1], fields[2], fields[3] = "招商银行", "600036", "42.73"
    fields[39], fields[45], fields[46], fields[52], fields[64] = "7.05", "10776.44", "0.91", "6.94", "4.72"
    raw = f'v_sh600036="{"~".join(fields)}";'

    import requests as rq
    monkeypatch.setattr(rq, "get", lambda *a, **kw: SimpleNamespace(status_code=200, text=raw))
    extras = vs._fetch_tencent_valuation_extras(["600036.SH"])
    assert extras["600036.SH"]["dividend_yield"] == 4.72
    assert extras["600036.SH"]["market_cap_yi"] == 10776.44
    assert extras["600036.SH"]["pe_ttm"] == 6.94
    assert extras["600036.SH"]["pb"] == 0.91


def test_dynamic_strategy_weights_fallback_and_adjust(isolated_db):
    import services.signal_service as ss
    from datetime import timedelta
    from core.config import beijing_now

    st = isolated_db
    # 样本不足 -> 回退静态先验
    w_prior = ss.compute_dynamic_strategy_weights(lookback_days=120, min_samples=20)
    assert w_prior == ss.STRATEGY_CREDIBILITY_WEIGHTS

    # 造 25 个 bollinger_reversal 强盈利 BUY 样本
    end_dt = beijing_now()
    dates = [(end_dt - timedelta(days=i)).strftime("%Y%m%d") for i in range(60, -1, -1)]
    closes = [10.0 * (1.01 ** i) for i in range(len(dates))]
    df = pd.DataFrame({
        "ts_code": "600036.SH", "trade_date": dates,
        "open": closes, "high": closes, "low": closes, "close": closes,
        "volume": 100000.0, "amount": 1000000.0,
    })
    st.save_daily(df)
    sigs = [
        Signal("600036.SH", dates[i], "bollinger_reversal", "BUY", 0.7, "test", closes[i])
        for i in range(25)
    ]
    st.save_signals_batch(sigs)
    w_dyn = ss.compute_dynamic_strategy_weights(lookback_days=200, min_samples=20)
    assert w_dyn["bollinger_reversal"] > ss.STRATEGY_CREDIBILITY_WEIGHTS["bollinger_reversal"]
    assert 0.85 <= w_dyn["bollinger_reversal"] <= 1.15


def test_scheduler_skips_duplicate_file_handler_in_log_dir(monkeypatch, tmp_path):
    import logging
    import logging.handlers
    import scheduler

    class FakeScheduler:
        def __init__(self, *args, **kwargs):
            self.running = True
        def add_job(self, *args, **kwargs):
            pass
        def add_listener(self, *args, **kwargs):
            pass
        def start(self):
            pass
        def shutdown(self, **kwargs):
            self.running = False

    svc_log = tmp_path / "scheduler_service.log"
    existing_h = logging.handlers.RotatingFileHandler(svc_log, maxBytes=1024, backupCount=1, encoding="utf-8")
    root = logging.getLogger()
    root.addHandler(existing_h)
    monkeypatch.setattr(scheduler, "LOG_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "BackgroundScheduler", FakeScheduler)
    monkeypatch.setattr(scheduler, "SCHEDULER_ENABLED", True)
    try:
        scheduler.start()
        assert scheduler._LOG_HANDLER is None
        assert not (tmp_path / "scheduler.log").exists()
    finally:
        scheduler.stop()
        root.removeHandler(existing_h)
        existing_h.close()


def test_init_data_run_update_does_not_mutate_sys_argv(monkeypatch):
    import sys
    import scripts.init_data as init_data

    orig_argv = list(sys.argv)
    called = {}
    monkeypatch.setattr(init_data, "check_data_freshness", lambda: {"latest_date": "20261218", "active_stocks": 10})
    monkeypatch.setattr(init_data, "update_data", lambda **kw: called.update(kw) or 0)
    init_data.run_update(days=7, watchlist=True)
    assert sys.argv == orig_argv
    assert called["days"] == 7 and called["watchlist"] is True


def test_fetch_index_daily_skips_open_circuit_and_falls_back_on_stale(monkeypatch):
    """AKShare 熔断时应直接跳过；AKShare 返回陈旧日期(< end_date)时应继续回退到 Baostock/腾讯。"""
    import sys
    import types
    import data.fetcher as fetcher

    ak_called = {"n": 0}
    bs_called = {"n": 0}
    tx_called = {"n": 0}

    # 1. 熔断开启 -> 跳过 AKShare，走 Baostock 补齐
    monkeypatch.setattr(fetcher, "_fetch_index_daily_tickflow", lambda *a, **kw: pd.DataFrame())
    monkeypatch.setattr(fetcher, "_is_akshare_circuit_open", lambda: True)
    fake_ak = types.SimpleNamespace(
        stock_zh_index_daily=lambda **kw: ak_called.__setitem__("n", ak_called["n"] + 1) or pd.DataFrame()
    )
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)
    bs_df = pd.DataFrame([{
        "ts_code": "000001.SH", "trade_date": "20261223",
        "open": 3600.0, "high": 3610.0, "low": 3590.0, "close": 3595.0,
        "volume": 39553563200.0, "pct_chg": -0.22,
    }])
    monkeypatch.setattr(fetcher, "_fetch_index_daily_baostock", lambda *a, **kw: bs_called.__setitem__("n", bs_called["n"] + 1) or bs_df)
    monkeypatch.setattr(fetcher, "_fetch_index_daily_tencent", lambda *a, **kw: tx_called.__setitem__("n", tx_called["n"] + 1) or pd.DataFrame())

    df1 = fetcher.fetch_index_daily("000001.SH", "20261220", "20261223")
    assert ak_called["n"] == 0
    assert bs_called["n"] == 1
    assert df1["trade_date"].max() == "20261223"

    # 2. AKShare 未熔断但仅返回陈旧数据(20261222 < 20261223) -> 继续回退 Baostock 与腾讯补齐
    monkeypatch.setattr(fetcher, "_is_akshare_circuit_open", lambda: False)
    stale_ak_df = pd.DataFrame([{
        "date": "2026-12-22", "open": 3620.0, "high": 3628.0, "low": 3595.0, "close": 3603.0, "volume": 40939468900.0,
    }])
    monkeypatch.setitem(
        sys.modules, "akshare",
        types.SimpleNamespace(stock_zh_index_daily=lambda **kw: stale_ak_df.copy()),
    )
    monkeypatch.setattr(fetcher, "_fetch_index_daily_baostock", lambda *a, **kw: pd.DataFrame())
    tx_df = pd.DataFrame([{
        "ts_code": "000001.SH", "trade_date": "20261223",
        "open": 3600.0, "high": 3610.0, "low": 3578.0, "close": 3578.63,
        "volume": 33968354000.0, "pct_chg": -0.68,
    }])
    monkeypatch.setattr(fetcher, "_fetch_index_daily_tencent", lambda *a, **kw: tx_df.copy())

    df2 = fetcher.fetch_index_daily("000001.SH", "20261220", "20261223")
    assert df2["trade_date"].tolist() == ["20261222", "20261223"]
    assert df2.iloc[-1]["close"] == pytest.approx(3578.63)


def test_fetch_index_daily_tencent_parses_quote(monkeypatch):
    import data.fetcher as fetcher

    monkeypatch.setattr(fetcher, "fetch_realtime_quotes", lambda codes, timeout=5.0: {
        "000300.SH": {
            "ts_code": "000300.SH", "open": 3933.50, "high": 3936.96, "low": 3915.14,
            "price": 3928.00, "volume": 112605665.0, "pct_chg": -0.04,
            "quote_time": "20261223153500",
        }
    })
    df = fetcher._fetch_index_daily_tencent("000300.SH", "20261220", "20261223")
    assert len(df) == 1
    assert df.iloc[0]["trade_date"] == "20261223"
    assert df.iloc[0]["volume"] == pytest.approx(11260566500.0)
    assert fetcher._fetch_index_daily_tencent("000300.SH", "20261220", "20261222").empty


def test_scan_signals_logs_dynamic_weights_once(isolated_db, monkeypatch, caplog):
    import logging
    import engine.scanner as sc

    st = isolated_db
    dates = pd.bdate_range("2026-09-01", periods=70).strftime("%Y%m%d").tolist()
    for code in ("600036.SH", "600900.SH"):
        st.save_daily(pd.DataFrame({
            "ts_code": code, "trade_date": dates,
            "open": 30.0, "high": 30.5, "low": 29.5, "close": 30.0,
            "volume": 100000.0, "amount": 3000000.0,
        }))
    monkeypatch.setenv("SCANNER_DYNAMIC_WEIGHTS", "true")
    monkeypatch.setattr(
        "services.signal_service.get_strategy_credibility_weights",
        lambda use_dynamic=None: {"kdj_cross": 1.01, "ma_cross": 1.03},
    )
    with caplog.at_level(logging.INFO, logger="engine.scanner"):
        sc.scan_signals(
            universe=["600036.SH", "600900.SH"],
            strategy_names=["kdj_cross"],
            end_date=dates[-1],
            save=False,
            parallel=False,
            anti_whipsaw=False,
        )
    hits = [r.message for r in caplog.records if "动态策略权重已应用:" in r.message]
    assert len(hits) == 1
    assert "kdj_cross" in hits[0]


def test_should_force_refresh_recommendations_friday_only():
    from datetime import datetime
    import scheduler

    # 2026-12-25 is Friday; 2026-12-24 is Thursday; 2026-12-26 is Saturday
    assert scheduler.should_force_refresh_recommendations(datetime(2026, 12, 24, 15, 35)) is False
    assert scheduler.should_force_refresh_recommendations(datetime(2026, 12, 25, 15, 35)) is True
    assert scheduler.should_force_refresh_recommendations(datetime(2026, 12, 26, 15, 35)) is False
    assert scheduler.should_force_refresh_recommendations(datetime(2026, 12, 21, 15, 35)) is False


def test_tickflow_sliding_window_limiter_and_retry_after(monkeypatch):
    import data.fetcher as fetcher

    fake_clock = {"t": 100.0}
    slept = []
    monkeypatch.setattr(fetcher.time, "monotonic", lambda: fake_clock["t"])
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: (slept.append(s), fake_clock.__setitem__("t", fake_clock["t"] + s)))

    lim = fetcher._SlidingWindowRateLimiter(max_calls=2, window_seconds=60.0)
    assert lim.acquire() == 0.0
    assert lim.acquire() == 0.0
    waited = lim.acquire()
    assert waited >= 60.0
    assert len(slept) == 1

    assert fetcher._tickflow_retry_after(SimpleNamespace(headers={"Retry-After": "12"})) == 12.0
    assert fetcher._tickflow_retry_after(SimpleNamespace(headers={"Retry-After": "999"})) == 62.0
    assert fetcher._tickflow_retry_after(SimpleNamespace(headers={})) == 30.0


def test_momentum_rotation_sell_reason_direction_wording():
    from strategies.momentum_rotation import MomentumRotationStrategy

    # 65 日序列：60 日高位 12.0，近 20 日均价约 8.45；末日 8.02 低于 MA20*0.99 且 20 日涨 +0.9%，复合动量仍为负
    c = np.concatenate([
        np.full(44, 12.0),
        np.array([7.95]),
        np.full(19, 8.50),
        np.array([8.02]),
    ])
    strat = MomentumRotationStrategy(lookback=20, long_lookback=60, long_weight=0.5, top_k=1, ma_filter_period=20)
    sigs = strat.on_bar("20261223", {"510310.SH": _make_df(c)}, portfolio=None)
    sells = [s for s in sigs if s.direction == "SELL"]
    assert len(sells) == 1
    assert "20日涨" in sells[0].reason
    assert "20日跌+" not in sells[0].reason


def test_recommender_preserves_zero_profit_factor(monkeypatch):
    import services.strategy_recommender as sr

    fake_res = SimpleNamespace(
        total_return=-5.0, win_rate=0.0, trade_count=4, sell_count=2,
        max_drawdown=8.0, sharpe_ratio=-1.2, profit_factor=0.0,
        equity_curve=[], trades=[],
    )

    class FakeBT:
        def __init__(self, *a, **kw):
            pass
        def run(self, save=False):
            return fake_res

    monkeypatch.setattr(sr, "Backtester", FakeBT)
    monkeypatch.setattr(sr, "preload_backtest_data", lambda *a, **kw: None)
    df = _make_df(np.linspace(10.0, 11.0, 120), start="2023-01-01")
    df["ts_code"] = "600019.SH"
    monkeypatch.setattr(sr, "get_daily", lambda code: df)
    out = sr.evaluate_stock_strategy("600019.SH", start_date="2023-01-01", end_date="2024-01-01")
    assert out["oos_profit_factor"] == 0.0
