"""v0.14.0 复合动量轮动缓冲带、零前视近窗加权推荐、40/60 双舱默认值、下线策略过滤与 ROE 补全测试套件:

1. MomentumRotationStrategy:
   - 短中复合动量（20d/60d）计算与短序列向后兼容降级
   - 排名缓冲带（hold_rank_buffer=1）+ 均线离场容忍度（ma_exit_tolerance=0.01）减少不必要换手
   - 跌破容忍均线或滑出缓冲带时及时轮出
2. strategy_recommender:
   - recency_weight=0.5 严格仅在训练段内后半程生效（零前视），且能切换至近期强势策略
3. run_dual_sleeve_backtest:
   - 默认 stock_weight == 0.4（40% 个股 + 60% 多资产 ETF 轮动）
4. app/signal.py:
   - _filter_signals_by_active_strategies 正确过滤历史下线策略，并保留启用策略与 ensemble_*
5. valuation_service:
   - _estimate_implied_roe 与 _fetch_valuations_baostock 正常补全隐含 ROE 且安全过滤异常估值
"""
import inspect
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest


def _make_price_df(closes, start="2026-01-01"):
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


def test_momentum_rotation_composite_and_short_series_fallback():
    """验证短中复合动量计算正确，且序列长度不足 long_lookback 时安全降级为短期动量。"""
    from strategies.momentum_rotation import MomentumRotationStrategy

    strat = MomentumRotationStrategy(
        lookback=20, long_lookback=60, long_weight=0.25,
        rebalance_days=10, top_k=2, ma_filter_period=20,
        hold_rank_buffer=1, ma_exit_tolerance=0.01,
    )
    # 仅 30 日数据（< 61）：mom_long 安全退化为 mom
    short_df = _make_price_df(np.linspace(1.0, 1.2, 30))
    snap_short = strat._calc_momentum_snapshot(short_df)
    assert snap_short is not None
    assert snap_short["mom_long"] == pytest.approx(snap_short["mom"], rel=1e-6)
    assert snap_short["comp_mom"] == pytest.approx(snap_short["mom"], rel=1e-6)

    # 80 日数据（>= 61）：前 20 日平盘后稳步走高，20/60 复合动量与短期动量不同且为正
    c_80 = np.concatenate([np.full(20, 1.0), np.linspace(1.0, 1.4, 60)])
    long_df = _make_price_df(c_80)
    snap_long = strat._calc_momentum_snapshot(long_df)
    assert snap_long is not None
    expected_mom = float(c_80[-1] / c_80[-21] - 1.0)
    expected_mom_l = float(c_80[-1] / c_80[-61] - 1.0)
    expected_comp = 0.75 * expected_mom + 0.25 * expected_mom_l
    assert snap_long["mom"] == pytest.approx(expected_mom, rel=1e-6)
    assert snap_long["mom_long"] == pytest.approx(expected_mom_l, rel=1e-6)
    assert snap_long["comp_mom"] == pytest.approx(expected_comp, rel=1e-6)


def test_momentum_rotation_ranking_hysteresis_and_exit_tolerance():
    """验证持仓排名缓冲带在标的名次微跌至第 2 名（top_k=1, buffer=1）时保留续持，跌出缓冲带则调出。"""
    from strategies.momentum_rotation import MomentumRotationStrategy

    class _FakePos:
        def __init__(self, empty=False):
            self.is_empty = empty

    class _FakePortfolio:
        def __init__(self, held_codes):
            self.positions = {c: _FakePos(empty=False) for c in held_codes}

        def get_position(self, code):
            return self.positions.get(code)

    # 3 只均站上 MA20 的正动量 ETF：A 最强、B 次强(已持仓)、C 第3
    data_panel = {
        "518880.SH": _make_price_df(np.linspace(1.0, 1.35, 70)),
        "512890.SH": _make_price_df(np.linspace(1.0, 1.25, 70)),
        "510310.SH": _make_price_df(np.linspace(1.0, 1.05, 70)),
    }
    strat = MomentumRotationStrategy(
        lookback=20, long_lookback=60, long_weight=0.25,
        rebalance_days=1, top_k=1, ma_filter_period=20,
        hold_rank_buffer=1, ma_exit_tolerance=0.01,
    )
    pf_keep = _FakePortfolio(["512890.SH"])
    sigs_keep = strat.on_bar("20260410", data_panel, portfolio=pf_keep)
    # 512890 排第 2（<= top_k + buffer = 2），应触发缓冲续持，不卖也不追买 518880
    assert sigs_keep == []

    # 若已持仓为第 3 名 510310（> top_k + buffer = 2），应触发调出并切换至第 1 名 518880
    pf_exit = _FakePortfolio(["510310.SH"])
    sigs_exit = strat.on_bar("20260411", data_panel, portfolio=pf_exit)
    dirs = {(s.ts_code, s.direction) for s in sigs_exit}
    assert ("510310.SH", "SELL") in dirs
    assert ("518880.SH", "BUY") in dirs


def test_recommender_recency_weight_uses_zero_lookahead_train_slice(monkeypatch):
    """验证 recency_weight 零额外回测开销地切片训练段后半程净值/成交，绝不越界测试段。"""
    import services.strategy_recommender as sr

    dates = pd.bdate_range("2023-01-02", periods=220).strftime("%Y%m%d").tolist()
    df = _make_price_df(np.linspace(10.0, 12.0, len(dates)), start="2023-01-02")
    train_dates = dates[:154]
    mid_idx = len(train_dates) // 2
    seen_windows = []

    def _build_curve(first_half_end, second_half_end):
        c1 = np.linspace(100000.0, first_half_end, mid_idx)
        c2 = np.linspace(first_half_end, second_half_end, len(train_dates) - mid_idx + 1)[1:]
        vals = np.concatenate([c1, c2])
        return [{"date": d, "equity": float(v)} for d, v in zip(train_dates, vals)]

    class _MockBacktester:
        def __init__(self, strategy_cls, params, universe, start_date, end_date, **kw):
            self.sname = strategy_cls.name
            self.start_date = start_date
            self.end_date = end_date
            seen_windows.append((self.sname, start_date, end_date))

        def run(self, save=False):
            is_train = self.start_date == dates[0]
            if not is_train:
                return SimpleNamespace(
                    total_return=5.0, win_rate=60.0, trade_count=6, sell_count=3,
                    max_drawdown=3.0, sharpe_ratio=1.0, profit_factor=1.5,
                )
            if self.sname == "ma_cross":
                # 训练前半段微亏，后半段近窗强势拉升 (+25%)
                eq = _build_curve(95000.0, 120000.0)
                trs = [SimpleNamespace(trade_date=train_dates[mid_idx + i * 10], direction="SELL", pnl=2500.0) for i in range(4)]
                return SimpleNamespace(
                    total_return=5.0, win_rate=55.0, trade_count=10, sell_count=5,
                    max_drawdown=5.0, sharpe_ratio=0.5, profit_factor=1.4,
                    equity_curve=eq, trades=trs,
                )
            if self.sname == "kdj_cross":
                # 训练前半段暴赚但后半段回撤 (-12%)
                eq = _build_curve(125000.0, 109000.0)
                trs = [SimpleNamespace(trade_date=train_dates[mid_idx + i * 10], direction="SELL", pnl=-1500.0) for i in range(4)]
                return SimpleNamespace(
                    total_return=9.0, win_rate=60.0, trade_count=10, sell_count=5,
                    max_drawdown=4.0, sharpe_ratio=0.8, profit_factor=1.6,
                    equity_curve=eq, trades=trs,
                )
            return SimpleNamespace(
                total_return=0.5, win_rate=45.0, trade_count=8, sell_count=4,
                max_drawdown=7.0, sharpe_ratio=0.1, profit_factor=1.0,
            )

    monkeypatch.setattr(sr, "Backtester", _MockBacktester)
    res_rec = sr.evaluate_stock_strategy(
        "600000.SH", start_date=dates[0], end_date=dates[-1],
        preloaded_data={"600000.SH": df}, recency_weight=0.5,
    )
    train_end = res_rec["train_window"][1]
    test_start = res_rec["test_window"][0]
    assert train_end < test_start
    # 严格只有 4 次训练段回测 + 1 次样本外回测（不额外重跑 Backtester）
    assert len(seen_windows) == 5
    train_calls = [w for w in seen_windows if w[1] == dates[0]]
    assert len(train_calls) == 4 and all(e == train_end for _, _, e in train_calls)
    assert res_rec["strategy"] == "ma_cross"


def test_dual_sleeve_default_stock_weight_040():
    """验证双舱组合回测默认配比切换为 40% 个股 + 60% 多资产 ETF 轮动。"""
    from engine.backtester import run_dual_sleeve_backtest

    sig = inspect.signature(run_dual_sleeve_backtest)
    assert sig.parameters["stock_weight"].default == 0.4


def test_filter_signals_by_active_strategies():
    """验证信号验证页默认过滤历史上已下线策略（donchian_breakout/turtle/ma60_breakout）。"""
    from app.signal import _filter_signals_by_active_strategies

    df = pd.DataFrame([
        {"strategy": "bollinger_reversal", "direction": "BUY"},
        {"strategy": "momentum_rotation", "direction": "BUY"},
        {"strategy": "ensemble_2", "direction": "BUY"},
        {"strategy": "donchian_breakout", "direction": "BUY"},
        {"strategy": "turtle", "direction": "SELL"},
        {"strategy": "ma60_breakout", "direction": "BUY"},
    ])
    filtered = _filter_signals_by_active_strategies(df, active_only=True)
    assert filtered["strategy"].tolist() == ["bollinger_reversal", "momentum_rotation", "ensemble_2"]

    unfiltered = _filter_signals_by_active_strategies(df, active_only=False)
    assert len(unfiltered) == 6


def test_estimate_implied_roe_and_baostock_enrichment(monkeypatch):
    """验证隐含 ROE (PB / PE_TTM) 估算准确、边界安全过滤，且 Baostock 估值同步自动填充 roe。"""
    from types import ModuleType
    import sys
    import services.valuation_service as vs

    assert vs._estimate_implied_roe(10.0, 1.5) == 15.0
    assert vs._estimate_implied_roe(-10.0, 1.5) is None
    assert vs._estimate_implied_roe(10.0, 0.0) is None
    assert vs._estimate_implied_roe(None, 1.5) is None
    assert vs._estimate_implied_roe(0.5, 2.0) is None  # 400% 超出合理区间拦截

    fake_bs = ModuleType("baostock")
    fake_bs.login = lambda: SimpleNamespace(error_code="0", error_msg="")
    fake_bs.logout = lambda: None
    monkeypatch.setitem(sys.modules, "baostock", fake_bs)

    import data.fetcher as fetcher_mod
    from contextlib import contextmanager

    @contextmanager
    def _ok_session(**kw):
        yield fake_bs

    rows = [["2026-12-01", "20.0", str(10.0 + i * 0.2), "2.0", "1.5"] for i in range(25)]
    monkeypatch.setattr(fetcher_mod, "baostock_session", _ok_session)
    monkeypatch.setattr(fetcher_mod, "bs_query_rows", lambda *a, **kw: ([], rows))

    res = vs._fetch_valuations_baostock(["600036.SH"], "2026-12-09T15:30:00")
    assert "600036.SH" in res
    expected_roe = vs._estimate_implied_roe(res["600036.SH"]["pe_ttm"], res["600036.SH"]["pb"])
    assert res["600036.SH"]["roe"] == expected_roe and expected_roe > 0
