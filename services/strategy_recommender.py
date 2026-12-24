"""智能策略推荐引擎 (Strategy Recommender Service)

功能:
1. 快速回测评估：基于标的近期历史行情数据，对4大冠军策略（短线KDJ、震荡布林、顺势双均线、综合多因子）进行真实撮合回测；
2. 收益与胜率综合决策：结合策略胜率、累计收益、最大回撤，自动为标的匹配最佳策略；
3. 启发式冷启动：当标的无历史行情时，根据行业属性与标的类型进行特征推荐；
4. 批量更新自选股推荐标签，供自选股列表与信号跟踪直观展示。
"""
import logging
from datetime import datetime
import numpy as np
import pandas as pd

from core.config import beijing_now
from data.storage import (
    get_daily, get_watchlist, get_instrument_list, update_watchlist_recommendation,
)
from engine.backtester import Backtester, preload_backtest_data
from engine.risk_manager import RiskManager
from strategies import STRATEGY_REGISTRY

logger = logging.getLogger(__name__)

PREFIX_MAP = {
    "kdj_cross": "⚡ KDJ短线企稳",
    "bollinger_reversal": "↔️ 布林反转",
    "ma_cross": "📈 双均线趋势",
    "signal_combo": "🧩 多因子共振",
    "momentum_rotation": "🔄 动量轮动",
}


def is_no_trade_recommendation(rec_tag: str) -> bool:
    """判断自选股推荐标签是否被样本外熔断为「暂不适配·观望」。"""
    if rec_tag is None:
        return False
    text = str(rec_tag).strip()
    return ("暂不适配" in text) or ("⛔" in text)


def parse_recommended_strategy_key(rec_tag: str) -> str:
    """从自选股推荐标签（中文展示文本或策略键名）解析出规范策略键名。

    若标签为空、属于「暂不适配」熔断或无法识别任何内置策略，返回空字符串 ``""``。
    """
    if rec_tag is None:
        return ""
    text = str(rec_tag).strip()
    if not text or text.lower() in ("nan", "none"):
        return ""
    if is_no_trade_recommendation(text):
        return ""
    lower = text.lower()
    if "动量轮动" in text or "momentum_rotation" in lower or "rotation" in lower:
        return "momentum_rotation"
    if "布林" in text or "bollinger" in lower:
        return "bollinger_reversal"
    if "双均线" in text or "ma_cross" in lower:
        return "ma_cross"
    if "kdj" in lower:
        return "kdj_cross"
    if "多因子" in text or "共振" in text or "signal_combo" in lower or "combo" in lower:
        return "signal_combo"
    return ""

# 样本外切分参数：训练段选策略，测试段冻结策略后评估并展示业绩。
# 旧实现让 4 个策略在同一段全样本上取 argmax，还把这段「样本内最优」
# 的收益/胜率当作推荐依据展示，属于典型的选择偏差 + 多重比较偏差。
OOS_TRAIN_RATIO = 0.7
OOS_MIN_TEST_DAYS = 20
OOS_MIN_TRADES = 3


def _norm_date(value) -> str:
    """把 2023-01-01 / 20230101 / 2023/01/01 统一成 YYYYMMDD"""
    return str(value or "").replace("-", "").replace("/", "").strip()


def _split_oos_window(dates: list):
    """按交易日切出 (训练段日期, 测试段日期)；数据不足返回 None"""
    if len(dates) < OOS_MIN_TEST_DAYS + 20:
        return None
    cut = int(len(dates) * OOS_TRAIN_RATIO)
    cut = min(max(cut, 20), len(dates) - OOS_MIN_TEST_DAYS)
    if cut >= len(dates):
        return None
    return dates[:cut], dates[cut:]


def _extract_subperiod_metrics(res, recent_start: str) -> dict | None:
    """从已完成的训练段回测结果中切片计算后半程近窗指标（零额外回测开销，且严格零前视）。"""
    eq = getattr(res, "equity_curve", None) or []
    if not eq or not isinstance(eq[0], dict) or "date" not in eq[0] or "equity" not in eq[0]:
        return None
    sub_eq = [p for p in eq if _norm_date(p["date"]) >= recent_start]
    if len(sub_eq) < 20:
        return None
    vals = np.array([float(p["equity"]) for p in sub_eq], dtype=float)
    if vals[0] <= 0 or np.any(vals <= 0):
        return None

    tot_ret = float((vals[-1] / vals[0] - 1.0) * 100.0)
    rets = np.diff(vals) / vals[:-1]
    std_r = float(np.std(rets, ddof=1)) if len(rets) > 2 else 0.0
    sh = (float(np.mean(rets)) * 252.0 - 0.02) / (std_r * float(np.sqrt(252.0))) if std_r > 1e-9 else 0.0
    peak = np.maximum.accumulate(vals)
    mdd = abs(float(np.min((vals - peak) / peak) * 100.0))

    trades = getattr(res, "trades", None) or []
    sub_trades = [t for t in trades if _norm_date(getattr(t, "trade_date", "")) >= recent_start]
    sub_sells = [t for t in sub_trades if getattr(t, "direction", "") == "SELL"]
    sells_n = len(sub_sells)
    if sells_n > 0:
        pnls = [float(getattr(t, "pnl", 0.0) or 0.0) for t in sub_sells]
        wins = sum(1 for p in pnls if p > 0)
        win_rate = wins / sells_n * 100.0
        gp = sum(p for p in pnls if p > 0)
        gl = abs(sum(p for p in pnls if p < 0))
        pf = (gp / gl) if gl > 1e-9 else (3.0 if gp > 0 else 1.0)
    else:
        win_rate, pf = 0.0, 1.0

    return {
        "total_return": tot_ret,
        "win_rate": win_rate,
        "trades": len(sub_trades),
        "sells": sells_n,
        "mdd": mdd,
        "sharpe": sh,
        "profit_factor": pf,
    }


def _score_strategy_metrics(m: dict, atr_bucket: str, s_name: str) -> float:
    """对单段回测指标计算带小样本贝叶斯收缩的综合效用评分。"""
    sells = int(m.get("sells", 0) or 0)
    if sells == 0 and m.get("trades", 0) == 0:
        return -1e9
    raw_pf = min(max(float(m.get("profit_factor", 1.0)), 0.0), 3.0)
    sample_trust = min(1.0, max(0.0, float(sells)) / 6.0)
    eff_pf = 1.0 + (raw_pf - 1.0) * sample_trust
    eff_ret = float(m["total_return"]) * sample_trust
    eff_sharpe = float(m["sharpe"]) * sample_trust
    eff_win_delta = (float(m["win_rate"]) - 45.0) * sample_trust
    low_sample_pen = -12.0 if sells < 3 else (-4.0 if sells == 3 else 0.0)
    style_prior = 0.0
    if atr_bucket == "low" and s_name in ("kdj_cross", "bollinger_reversal"):
        style_prior = 2.0
    elif atr_bucket == "high" and s_name in ("ma_cross", "signal_combo"):
        style_prior = 2.0
    return (
        eff_ret * 0.85
        + eff_sharpe * 12.0
        + (eff_pf - 1.0) * 8.0
        + eff_win_delta * 0.15
        - float(m["mdd"]) * 0.55
        + style_prior
        + low_sample_pen
    )


def evaluate_stock_strategy(ts_code: str, name: str = "", industry: str = "",
                            start_date: str = "2023-01-01", end_date: str = "",
                            preloaded_data: dict = None,
                            recency_weight: float = 0.5) -> dict:
    """评估单只股票/ETF最匹配的交易策略

    参数:
        ts_code: 标的代码 (如 600460.SH)
        name: 标的中文名称
        industry: 所属行业或板块
        start_date: 回测起始日期 (默认 2023-01-01)
        end_date: 回测截止日期 (空则为今日)

    返回:
        {
            "strategy": str,        # 策略键名 (如 'ma_cross')
            "strategy_cn": str,     # 中文简称 (如 '双均线趋势')
            "tag": str,             # 界面展示标签 (如 '📈 双均线趋势 (胜率55.6%/+8.9%)')
            "reason": str,          # 推荐原因详解
            "details": dict,        # 4大策略在「训练段」的样本内对比数据
            "is_backtested": bool,  # 是否基于真实回测数据
            "is_oos": bool,         # 展示业绩是否来自样本外测试段
            "train_window": list,   # [训练段起, 训练段止]
            "test_window": list,    # [测试段起, 测试段止]
            "oos_total_return": float, "oos_win_rate": float, "oos_trades": int,
        }

    方法论：训练段只用于「选哪个策略」，测试段冻结该策略后单独回测，
    tag / reason 只引用测试段指标，杜绝「同一段数据既择优又展示业绩」。
    """
    if not end_date:
        end_date = beijing_now().strftime("%Y%m%d")

    df = preloaded_data[ts_code] if (preloaded_data and ts_code in preloaded_data) else get_daily(ts_code)
    # 若数据不足60日线，采用行业特征启发式推荐
    if df.empty or len(df) < 60:
        feature_text = f"{name} {industry} {ts_code}".upper()
        is_growth = any(k in feature_text for k in [
            "半导体", "芯片", "电子", "科技", "军工", "新能", "光伏", "通信", "计算机", "软件", "AI"
        ])
        is_defensive = any(k in feature_text for k in [
            "电力", "煤炭", "银行", "保险", "公路", "港口", "红利", "ETF", "300", "50"
        ])

        if is_growth:
            strategy_key = "ma_cross"
            tag = "📈 双均线趋势 (成长弹性推荐)"
            reason = "该标的具有成长性与高弹性特征，推荐采用双均线顺势追踪捕捉主升浪趋势。"
        elif is_defensive:
            strategy_key = "bollinger_reversal"
            tag = "↔️ 布林反转 (高股息防御推荐)"
            reason = "该标的具有稳健慢牛与低波动特征，推荐采用布林带触轨高抛低吸。"
        else:
            strategy_key = "kdj_cross"
            tag = "⚡ KDJ短线企稳 (稳健底仓推荐)"
            reason = "标的暂无完整历史日线，默认匹配短线超卖企稳金叉策略。"

        return {
            "strategy": strategy_key,
            "strategy_cn": PREFIX_MAP.get(strategy_key, strategy_key),
            "tag": tag,
            "reason": reason,
            "details": {},
            "is_backtested": False,
        }

    # ---------- 样本外切分：训练段选策略，测试段冻结策略后评估 ----------
    start = _norm_date(start_date)
    end = _norm_date(end_date)
    all_dates = sorted({
        _norm_date(d) for d in df["trade_date"].astype(str).tolist()
        if start <= _norm_date(d) <= end
    })
    split = _split_oos_window(all_dates)
    if split is None:
        return {
            "strategy": "kdj_cross",
            "strategy_cn": PREFIX_MAP["kdj_cross"],
            "tag": "⚡ KDJ短线企稳 (样本不足)",
            "reason": "区间内交易日不足以切出训练段/测试段，不展示业绩标签，"
                      "避免把样本内最优收益当作推荐依据。",
            "details": {},
            "is_backtested": False,
            "is_oos": False,
        }

    train_dates, test_dates = split
    train_start, train_end = train_dates[0], train_dates[-1]
    test_start, test_end = test_dates[0], test_dates[-1]

    try:
        # 一次预加载覆盖训练段+测试段，测试段首日的长周期指标已在训练段数据上预热
        if preloaded_data and ts_code in preloaded_data:
            preloaded = preloaded_data
        else:
            preloaded = preload_backtest_data([ts_code], train_start, test_end)
    except Exception as e:
        logger.warning(f"预加载标的 {ts_code} 数据失败: {e}")
        preloaded = None

    # 仅使用训练段末尾60日K线统计因果 ATR%（绝不偷看测试段波动率）
    train_atr_pct = None
    if preloaded and ts_code in preloaded:
        df_pre = preloaded[ts_code]
        if (df_pre is not None and not df_pre.empty
                and "atr_pct" in df_pre.columns and "trade_date" in df_pre.columns):
            sub_atr = df_pre[df_pre["trade_date"].astype(str) <= train_end]["atr_pct"].dropna().tail(60)
            if not sub_atr.empty:
                med_atr = float(sub_atr.median())
                if med_atr == med_atr and med_atr > 0:
                    train_atr_pct = round(med_atr, 2)
    atr_bucket = "unknown" if train_atr_pct is None else ("low" if train_atr_pct < 2.2 else "high")

    empty_stats = {"total_return": 0.0, "win_rate": 0.0, "trades": 0,
                   "sells": 0, "mdd": 0.0, "sharpe": 0.0,
                   "profit_factor": 1.0, "has_pf": False}

    def _run(s_name: str, s_start: str, s_end: str, recent_start: str = ""):
        s_cls = STRATEGY_REGISTRY[s_name]
        params = {k: v.get("default", 0) for k, v in s_cls.param_schema.items()}
        rm = RiskManager.for_strategy(s_name, use_atr_stop=True)
        mrf = s_name in ("ma_cross", "signal_combo")
        bt = Backtester(
            strategy_cls=s_cls, params=params, universe=[ts_code],
            start_date=s_start, end_date=s_end, initial_capital=100000.0,
            execution_mode="next_open", risk_manager=rm,
            preloaded_data=preloaded,
            max_active_positions=1,
            market_regime_filter=mrf,
            dual_index_regime=True,
            bear_position_scale=0.5,
            max_open_gap_pct=3.0,
        )
        res = bt.run(save=False)
        has_pf = hasattr(res, "profit_factor")
        raw_pf = getattr(res, "profit_factor", None)
        pf_val = 1.0 if raw_pf is None else float(raw_pf)
        full_m = {
            "total_return": float(res.total_return),
            "win_rate": float(res.win_rate),
            "trades": int(res.trade_count),
            "sells": int(getattr(res, "sell_count", 0)),
            "mdd": float(res.max_drawdown),
            "sharpe": float(res.sharpe_ratio),
            "profit_factor": pf_val,
            "has_pf": has_pf,
        }
        rec_m = _extract_subperiod_metrics(res, recent_start) if recent_start else None
        return full_m, rec_m

    rw = min(0.8, max(0.0, float(recency_weight or 0.0)))
    use_recency = (rw > 0.0) and (len(train_dates) >= 80)
    recent_start = train_dates[len(train_dates) // 2] if use_recency else ""

    stats = {}
    recent_stats = {}
    strategy_candidates = ["kdj_cross", "bollinger_reversal", "ma_cross", "signal_combo"]
    for s_name in strategy_candidates:
        if s_name not in STRATEGY_REGISTRY:
            continue
        try:
            full_m, rec_m = _run(s_name, train_start, train_end, recent_start=recent_start)
            stats[s_name] = full_m
            if rec_m is not None:
                recent_stats[s_name] = rec_m
        except Exception as e:
            logger.warning(f"标的 {ts_code} 训练段回测策略 {s_name} 异常: {e}")
            stats[s_name] = dict(empty_stats)

    if not stats:
        return {
            "strategy": "kdj_cross", "strategy_cn": PREFIX_MAP["kdj_cross"],
            "tag": "⚡ KDJ短线企稳", "reason": "策略回测无有效结果，采用默认推荐。",
            "details": {}, "is_backtested": False, "is_oos": False,
        }

    # 综合效用评分（严格在训练段内部完成）：
    # 在全训练段得分基础上，直接从训练段净值/成交切片计算「训练段后半程近期窗口」加权，
    # 零额外回测耗时且绝不前视测试段
    best_s, best_score = None, -1e12
    for s_name, m in stats.items():
        full_score = _score_strategy_metrics(m, atr_bucket, s_name)
        score = full_score
        rec_m = recent_stats.get(s_name)
        if use_recency and full_score > -1e8 and rec_m is not None:
            if int(rec_m.get("sells", 0) or 0) > 0 or int(rec_m.get("trades", 0) or 0) > 0:
                recent_score = _score_strategy_metrics(rec_m, atr_bucket, s_name)
                score = (1.0 - rw) * full_score + rw * recent_score
        if score > best_score:
            best_score, best_s = score, s_name
    if best_s is None:
        best_s = "kdj_cross"

    prefix = PREFIX_MAP.get(best_s, best_s)
    # 测试段冻结策略，只用样本外业绩生成标签与理由
    try:
        oos, _ = _run(best_s, test_start, test_end)
    except Exception as e:
        logger.warning(f"标的 {ts_code} 样本外回测失败: {e}")
        oos = dict(empty_stats)

    # 胜率仅由已平仓卖单计算，因此样本外必须满足最低平仓笔数 (sells >= OOS_MIN_TRADES)
    # 若样本外收益<=0或盈亏比<1.05，或虽不足3笔平仓但已显著亏损(<=-3%)，强制触发「暂不适配·观望」熔断(oos_passed=False)；
    # 若仅因样本期较短导致平仓<3笔且未出现明显亏损，则保留 oos_passed=None（放行标注「样本外交易不足」）
    oos_passed = None
    if oos["sells"] >= OOS_MIN_TRADES:
        has_pf = bool(oos.get("has_pf", False))
        oos_passed = (oos["total_return"] > 0.0) and (not has_pf or oos["profit_factor"] >= 1.05)
        if oos_passed:
            if oos["win_rate"] >= 55.0:
                tag = f"{prefix} (样本外胜率{oos['win_rate']:.1f}%/{oos['total_return']:+.1f}%)"
            else:
                tag = f"{prefix} (样本外{oos['total_return']:+.1f}%/回撤{oos['mdd']:.1f}%)"
        else:
            tag = f"⛔ 暂不适配·观望 ({prefix} 样本外{oos['total_return']:+.1f}%/回撤{oos['mdd']:.1f}%)"
    elif oos["sells"] >= 1 and oos["total_return"] <= -3.0:
        oos_passed = False
        tag = f"⛔ 暂不适配·观望 ({prefix} 样本外交易不足且偏弱{oos['total_return']:+.1f}%)"
    else:
        tag = f"{prefix} (样本外交易不足)"

    reason = (
        f"训练段 {train_start}~{train_end} 比较 {len(stats)} 个策略后选出该策略；"
        f"以下业绩来自从未参与选参的样本外测试段 {test_start}~{test_end}："
        f"总收益 {oos['total_return']:+.2f}%，胜率 {oos['win_rate']:.1f}%，"
        f"盈亏比 {oos.get('profit_factor', 1.0):.2f}，最大回撤 {oos['mdd']:.2f}%，"
        f"平仓 {oos['sells']} 笔（总成交 {oos['trades']} 次）。"
        f"（details 中的分策略对比为样本内结果，不可当作业绩）"
    )

    return {
        "strategy": best_s,
        "strategy_cn": prefix,
        "tag": tag,
        "reason": reason,
        "details": stats,
        "is_backtested": True,
        "is_oos": True,
        "oos_passed": oos_passed,
        "oos_profit_factor": oos.get("profit_factor", 1.0),
        "atr_bucket": atr_bucket,
        "train_window": [train_start, train_end],
        "test_window": [test_start, test_end],
        "oos_total_return": oos["total_return"],
        "oos_win_rate": oos["win_rate"],
        "oos_trades": oos["trades"],
    }


def batch_update_watchlist_recommendations(force: bool = False,
                                           progress_callback = None,
                                           start_date: str = "20230101",
                                           end_date: str = "") -> int:
    """批量更新所有自选股的推荐策略标签

    参数:
        force: 若为 True，则重新评估全部自选股；若为 False，仅评估尚无推荐标签的标的
        progress_callback: 进度回调 (current, total, ts_code, name)
        start_date / end_date: 统一评估窗口。批量评估必须共用同一终点，
            否则每只股票各自取「今天」，样本外窗口长度不可比。

    返回:
        更新成功的标的数量
    """
    if not end_date:
        end_date = beijing_now().strftime("%Y%m%d")
    wl = get_watchlist()
    if wl.empty:
        return 0

    inst_df = get_instrument_list()
    name_map = dict(zip(inst_df["ts_code"], inst_df["name"])) if not inst_df.empty else {}
    ind_map = dict(zip(inst_df["ts_code"], inst_df.get("industry", ""))) if not inst_df.empty and "industry" in inst_df.columns else {}

    rotation_preset_set = set()
    try:
        from strategies.momentum_rotation import ROTATION_ETF_PRESETS
        rotation_preset_set = {str(c).strip() for c, _ in ROTATION_ETF_PRESETS if str(c).strip()}
    except Exception:
        rotation_preset_set = set()

    has_group = "group_name" in wl.columns
    targets = []
    rotation_targets = set()
    for _, r in wl.iterrows():
        code = str(r["ts_code"]).strip()
        if not code:
            continue
        rec = r.get("recommended_strategy", "")
        grp = str(r.get("group_name") or "").strip() if has_group else ""
        if force or not rec or not str(rec).strip():
            targets.append(code)
            if grp == "ETF轮动池" or code in rotation_preset_set:
                rotation_targets.add(code)

    if not targets:
        return 0

    regular_targets = [c for c in targets if c not in rotation_targets]
    preloaded = None
    if regular_targets:
        try:
            preloaded = preload_backtest_data(
                regular_targets, _norm_date(start_date), _norm_date(end_date),
            )
        except Exception as e:
            logger.debug(f"批量评估预加载行情跳过: {e}")
            preloaded = None

    updated = 0
    total = len(targets)
    for idx, code in enumerate(targets):
        c_name = name_map.get(code, "")
        c_ind = ind_map.get(code, "")
        if progress_callback:
            progress_callback(idx + 1, total, code, c_name)

        if code in rotation_targets:
            update_watchlist_recommendation(code, "🔄 动量轮动 (多资产横截面轮动)")
        else:
            res = evaluate_stock_strategy(
                code, name=c_name, industry=c_ind,
                start_date=start_date, end_date=end_date,
                preloaded_data=preloaded,
            )
            update_watchlist_recommendation(code, res["tag"])
        updated += 1

    return updated
