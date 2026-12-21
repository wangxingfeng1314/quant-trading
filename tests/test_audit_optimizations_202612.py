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


def test_post_webhook_retries_timeout_and_5xx(monkeypatch):
    import notifier.push as p

    calls = {"n": 0}
    monkeypatch.setattr("time.sleep", lambda _s: None)

    def flaky_post(url, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise requests.exceptions.ReadTimeout("timed out")
        if calls["n"] == 2:
            return SimpleNamespace(status_code=502, json=lambda: {"msg": "bad gateway"})
        return SimpleNamespace(status_code=200, json=lambda: {"errcode": 0})

    monkeypatch.setattr(p.requests, "post", flaky_post)
    resp = p._post_webhook("https://qyapi.weixin.qq.com/hook", "企业微信", payload={"a": 1})
    assert resp is not None and resp.status_code == 200
    assert calls["n"] == 3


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
