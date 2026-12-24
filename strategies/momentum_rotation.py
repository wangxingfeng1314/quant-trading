"""多资产动量轮动策略（横截面强弱轮动 + 绝对动量空仓防御）"""
from typing import List
import numpy as np
import pandas as pd

from strategies.base import BaseStrategy
from core.models import Signal
from engine.commission import format_price


# 低相关多资产 ETF 推荐轮动池（宽基 + 红利防御 + 黄金避险 + 境外科技 + 国债防御）
ROTATION_ETF_PRESETS = [
    ("510310.SH", "沪深300ETF"),
    ("510500.SH", "中证500ETF"),
    ("159915.SZ", "创业板ETF"),
    ("512890.SH", "红利低波ETF"),
    ("518880.SH", "黄金ETF"),
    ("513100.SH", "纳指ETF"),
    ("511010.SH", "国债ETF"),
]

# 防御避险锚（如国债 ETF）：波动率远低于权益/黄金，直接参与 comp_mom/vol 排名会长期霸榜挤占权益仓位；
# 改为仅在风险资产合格数量不足 top_k 时顺位填补避险仓位。
DEFENSIVE_ETF_CODES = {"511010.SH"}


class MomentumRotationStrategy(BaseStrategy):
    """多资产风险调整动量轮动策略

    机制:
      1. 对标的池内所有资产计算短中复合动量（默认 75% 短期 + 25% 60日中期）与 20 日实现波动率，
         得到风险调整动量得分 ``comp_mom / max(vol, 0.005)``；
      2. 叠加绝对动量与趋势双过滤：仅当资产短期与复合动量均 > 0 且收盘价站在均线上方时具备新开仓资格；
      3. 引入持仓排名缓冲带（Hysteresis）与均线离场容忍度（默认 1%）：已持仓标的只要仍留在
         前 ``top_k + hold_rank_buffer`` 名且未有效跌破容忍均线/动量转负，优先续持以大幅降低换手磨损；
         若全体资产走弱则自动空仓防御。
    """
    name = "momentum_rotation"
    description = "多资产动量轮动策略（短中复合动量 + 持仓排名缓冲带，持强弃弱、熊市空仓防御）"
    style = "综合"
    allow_bear_buy = True
    is_cross_sectional = True
    param_schema = {
        "lookback": {"default": 20, "min_value": 5, "max_value": 120, "desc": "短期动量回看周期（交易日）"},
        "long_lookback": {"default": 60, "min_value": 20, "max_value": 250, "desc": "中期动量回看周期（交易日）"},
        "long_weight": {"default": 0.25, "min_value": 0.0, "max_value": 0.8, "desc": "中期动量权重（0=纯短期）"},
        "rebalance_days": {"default": 10, "min_value": 1, "max_value": 60, "desc": "调仓间隔（交易日）"},
        "top_k": {"default": 2, "min_value": 1, "max_value": 10, "desc": "最多轮动持仓只数"},
        "ma_filter_period": {"default": 20, "min_value": 5, "max_value": 120, "desc": "趋势过滤均线周期"},
        "hold_rank_buffer": {"default": 1, "min_value": 0, "max_value": 3, "desc": "持仓排名缓冲带（前 K+buffer 名内不换出）"},
        "ma_exit_tolerance": {"default": 0.01, "min_value": 0.0, "max_value": 0.05, "desc": "持仓均线离场容忍比例"},
    }

    def __init__(self, lookback: int = 20, rebalance_days: int = 10,
                 top_k: int = 2, ma_filter_period: int = 20,
                 long_lookback: int = 60, long_weight: float = 0.25,
                 hold_rank_buffer: int = 1, ma_exit_tolerance: float = 0.01):
        self.lookback = max(2, int(lookback))
        self.long_lookback = max(self.lookback, int(long_lookback))
        self.long_weight = min(1.0, max(0.0, float(long_weight)))
        self.rebalance_days = max(1, int(rebalance_days))
        self.top_k = max(1, int(top_k))
        self.ma_filter_period = max(2, int(ma_filter_period))
        self.hold_rank_buffer = max(0, int(hold_rank_buffer))
        self.ma_exit_tolerance = min(0.10, max(0.0, float(ma_exit_tolerance)))
        self._bar_count = 0

    def _calc_momentum_snapshot(self, df) -> dict | None:
        """提取单只标的最新的收盘价、短中复合动量、均线与风险调整动量得分（兼容 BarFrame 与 DataFrame）。"""
        min_len = max(self.lookback + 1, self.ma_filter_period, 3)
        if df is None or len(df) < min_len:
            return None
        if "close" not in df.columns or "volume" not in df.columns:
            return None

        last_vol = df["volume"].iloc[-1]
        if last_vol is None or pd.isna(last_vol) or float(last_vol) <= 0:
            return None

        closes = np.asarray(df["close"], dtype=float)
        if len(closes) < min_len:
            return None
        curr_close = float(closes[-1])
        base_close = float(closes[-1 - self.lookback])
        if not np.isfinite(curr_close) or not np.isfinite(base_close) or curr_close <= 0 or base_close <= 0:
            return None

        ma_slice = closes[-self.ma_filter_period:]
        if not np.all(np.isfinite(ma_slice)):
            return None
        ma_val = float(np.mean(ma_slice))
        if ma_val <= 0:
            return None

        mom = curr_close / base_close - 1.0
        if self.long_lookback > self.lookback and len(closes) >= self.long_lookback + 1:
            long_base = float(closes[-1 - self.long_lookback])
            mom_long = (curr_close / long_base - 1.0) if (np.isfinite(long_base) and long_base > 0) else mom
        else:
            mom_long = mom
        comp_mom = (1.0 - self.long_weight) * mom + self.long_weight * mom_long

        vol_win = closes[-min(len(closes), 21):]
        if len(vol_win) >= 3 and np.all(vol_win[:-1] > 0) and np.all(np.isfinite(vol_win)):
            rets = np.diff(vol_win) / vol_win[:-1]
            vol20 = float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.02
        else:
            vol20 = 0.02
        if not np.isfinite(vol20):
            vol20 = 0.02

        rs = comp_mom / max(vol20, 0.005)
        return {
            "close": curr_close,
            "ma": ma_val,
            "mom": mom,
            "mom_long": mom_long,
            "comp_mom": comp_mom,
            "vol": vol20,
            "rs": rs,
        }

    def on_bar(self, trade_date: str, data: dict, portfolio=None) -> List[Signal]:
        if not data:
            return []

        if portfolio is not None:
            bar_idx = self._bar_count
            self._bar_count += 1
            if bar_idx % self.rebalance_days != 0:
                return []

        snapshots = {}
        entry_candidates = []
        defensive_entry_candidates = []
        hold_candidates = []
        ma_floor_factor = 1.0 - self.ma_exit_tolerance
        for ts_code, df in data.items():
            snap = self._calc_momentum_snapshot(df)
            if snap is None:
                continue
            snapshots[ts_code] = snap
            is_defensive = ts_code in DEFENSIVE_ETF_CODES
            if is_defensive:
                # 避险锚仅要求复合动量 >= 0 且站上均线，待风险资产不足 top_k 时顺位补位
                if snap["comp_mom"] > 0 and snap["close"] >= snap["ma"]:
                    defensive_entry_candidates.append((snap["rs"], ts_code, snap))
            else:
                # 风险资产新开仓：短期与复合动量均 > 0 且收盘站在均线之上
                if snap["mom"] > 0 and snap["comp_mom"] > 0 and snap["close"] >= snap["ma"]:
                    entry_candidates.append((snap["rs"], ts_code, snap))
                # 续持缓冲池：复合动量 > 0 且未跌破均线容忍带
                if snap["comp_mom"] > 0 and snap["close"] >= snap["ma"] * ma_floor_factor:
                    hold_candidates.append((snap["rs"], ts_code, snap))

        if not snapshots:
            return []

        entry_candidates.sort(key=lambda item: item[0], reverse=True)
        defensive_entry_candidates.sort(key=lambda item: item[0], reverse=True)
        hold_candidates.sort(key=lambda item: item[0], reverse=True)
        keep_rank_limit = self.top_k + self.hold_rank_buffer
        keep_eligible = {c for _, c, _ in hold_candidates[:keep_rank_limit]}

        signals: List[Signal] = []

        if portfolio is not None:
            # 优先保留仍在缓冲带内（前 top_k + hold_rank_buffer 且未破容忍均线）的现有风险资产持仓
            target_codes: List[str] = []
            if self.hold_rank_buffer > 0:
                held_keep = [
                    c for c, pos in portfolio.positions.items()
                    if not pos.is_empty and c in keep_eligible
                ]
                held_keep.sort(key=lambda c: snapshots[c]["rs"], reverse=True)
                target_codes.extend(held_keep[:self.top_k])
            for _, ts_code, _ in entry_candidates:
                if len(target_codes) >= self.top_k:
                    break
                if ts_code not in target_codes:
                    target_codes.append(ts_code)
            # 风险资产不足 top_k 时，用避险锚填补剩余仓位
            for _, ts_code, _ in defensive_entry_candidates:
                if len(target_codes) >= self.top_k:
                    break
                if ts_code not in target_codes:
                    target_codes.append(ts_code)
            target_set = set(target_codes)

            # 对不在目标持仓集合内的已有持仓平仓，再买入新入选强势标的
            for ts_code, pos in portfolio.positions.items():
                if pos.is_empty or ts_code in target_set:
                    continue
                snap = snapshots.get(ts_code)
                if snap is None:
                    continue
                mom_pct = snap["mom"] * 100
                sell_score = round(min(max(0.75 + max(0.0, -snap["comp_mom"]) * 1.5, 0.72), 0.92), 2)
                signals.append(Signal(
                    ts_code=ts_code,
                    trade_date=trade_date,
                    strategy=self.name,
                    direction="SELL",
                    score=sell_score,
                    reason=(
                        f"动量轮动调出: {self.lookback}日涨幅{mom_pct:+.1f}%，"
                        f"相对强度滑出前{keep_rank_limit}名缓冲带或跌破MA{self.ma_filter_period}"
                    ),
                    price_ref=snap["close"],
                ))

            for rank, ts_code in enumerate(target_codes, start=1):
                snap = snapshots[ts_code]
                pos = portfolio.get_position(ts_code)
                if pos is not None and not pos.is_empty:
                    continue
                buy_score = round(max(0.68, 0.92 - (rank - 1) * 0.06), 2)
                signals.append(Signal(
                    ts_code=ts_code,
                    trade_date=trade_date,
                    strategy=self.name,
                    direction="BUY",
                    score=buy_score,
                    reason=(
                        f"动量轮动第{rank}名入选: {self.lookback}日涨{snap['mom'] * 100:+.1f}%，"
                        f"复合风险动量{snap['rs']:.2f}，站上MA{self.ma_filter_period}({format_price(snap['ma'], ts_code, prefix='')})"
                    ),
                    price_ref=snap["close"],
                ))
        else:
            # 实盘扫描模式（portfolio=None）：查询真实持仓防已持仓标的每日重复高分提醒买入
            held_set = set()
            try:
                from data.storage import get_positions
                for p in (get_positions() or []):
                    if p.get("ts_code") and int(p.get("shares", 0) or 0) > 0:
                        held_set.add(str(p["ts_code"]).strip())
            except Exception:
                held_set = set()

            selected = list(entry_candidates[:self.top_k])
            if len(selected) < self.top_k:
                selected.extend(defensive_entry_candidates[:self.top_k - len(selected)])
            target_set = {c for _, c, _ in selected}

            for rank, (_, ts_code, snap) in enumerate(selected, start=1):
                buy_score = round(max(0.68, 0.92 - (rank - 1) * 0.06), 2)
                is_held = ts_code in held_set
                prefix = "[持仓续持·无需加仓] " if is_held else ""
                if is_held:
                    buy_score = round(max(0.45, buy_score - 0.15), 2)
                defensive_tag = "[防御避险] " if ts_code in DEFENSIVE_ETF_CODES else ""
                signals.append(Signal(
                    ts_code=ts_code,
                    trade_date=trade_date,
                    strategy=self.name,
                    direction="BUY",
                    score=buy_score,
                    reason=(
                        f"{prefix}{defensive_tag}动量轮动第{rank}名优选: {self.lookback}日涨{snap['mom'] * 100:+.1f}%，"
                        f"复合夏普动量{snap['rs']:.2f}，强于MA{self.ma_filter_period}"
                    ),
                    price_ref=snap["close"],
                ))

            for ts_code, snap in snapshots.items():
                if ts_code in target_set:
                    continue
                if ts_code in held_set and ts_code in keep_eligible:
                    # 已有实盘持仓仍在排名缓冲带且未破容忍均线，避免频繁假卖出提醒
                    continue
                if snap["comp_mom"] < -0.02 and snap["close"] < snap["ma"] * ma_floor_factor:
                    sell_score = round(min(max(0.68 + abs(snap["comp_mom"]) * 2.0, 0.68), 0.92), 2)
                    signals.append(Signal(
                        ts_code=ts_code,
                        trade_date=trade_date,
                        strategy=self.name,
                        direction="SELL",
                        score=sell_score,
                        reason=(
                            f"动量走弱调出: {self.lookback}日{'涨' if snap['mom'] >= 0 else '跌'}{abs(snap['mom']) * 100:.1f}%，"
                            f"复合动量{snap['comp_mom'] * 100:+.1f}%且位于MA{self.ma_filter_period}({format_price(snap['ma'], ts_code, prefix='')})下方"
                        ),
                        price_ref=snap["close"],
                    ))

        return signals
