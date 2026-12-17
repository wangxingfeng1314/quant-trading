"""首页看板 - 大盘概况 + 自选股快照 + 市场情绪"""
import app  # noqa: F401

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from datetime import datetime, timedelta

from data.storage import (
    get_instrument_list, get_daily, get_watchlist, get_daily_count,
    get_signals, batch_get_latest, get_index_daily, get_stocks_with_data,
    get_latest_date, get_index_latest_date, get_valuation_map,
)
from app.st_utils import (
    chinese_dataframe, cached_get_stocks_with_data, cached_check_data_freshness,
    cached_instrument_list, format_strategy_cn, format_direction_cn,
)
from data.indicators import apply_indicators
from core.config import DB_PATH, PROJECT_ROOT, TUSHARE_TOKEN, TICKFLOW_API_KEY, beijing_now
from engine.commission import format_price




@st.cache_data(ttl=60, show_spinner=False)
def _cached_alert_zone_highlights():
    """读取启用中的击球区规则并匹配实时/兜底盘口，供首页顶部状态条高亮展示（60s缓存）。"""
    from data.storage import get_price_alerts
    from data.fetcher import fetch_realtime_quotes
    from services.alert_service import build_alert_status_rows, _load_fallback_quotes

    adf = get_price_alerts(enabled_only=True)
    if adf.empty:
        return [], []
    codes = list(dict.fromkeys(adf["ts_code"].astype(str).str.upper().tolist()))
    qmap = fetch_realtime_quotes(codes)
    miss = [c for c in codes if c not in qmap]
    if miss:
        qmap.update(_load_fallback_quotes(miss))
    srows = build_alert_status_rows(adf, qmap)
    hits = [r for r in srows if "已进入" in str(r.get("状态", "")) or "盘中触及" in str(r.get("状态", ""))]
    nears = [r for r in srows if "逼近" in str(r.get("状态", ""))]
    return hits, nears


def show():
    st.title("📊 A股量化交易系统")

    # 数据时效提示（使用 UI 级缓存，避免高频全表扫描）
    freshness = cached_check_data_freshness()
    latest_date = freshness.get("latest_date", "")
    if latest_date:
        today = beijing_now().strftime("%Y%m%d")
        days_diff = 0
        try:
            d1 = datetime.strptime(latest_date, "%Y%m%d")
            d2 = datetime.strptime(today, "%Y%m%d")
            days_diff = (d2 - d1).days
        except ValueError:
            pass

        if days_diff <= 1:
            status = "✅ 数据正常"
            help_text = ""
        elif days_diff <= 3:
            status = "⚠️ 数据稍旧"
            help_text = "建议运行增量更新"
        elif days_diff <= 5:
            status = "⚠️ 数据较旧"
            help_text = "请运行 `python scripts/init_data.py --update --days 30`"
        else:
            status = "🔴 数据严重滞后"
            help_text = "请尽快运行数据更新"

        active_n = int(freshness["active_stocks"])
        extra_rot_n = 0
        wl_n = 0
        try:
            from data.storage import get_non_watchlist_stocks_with_data
            wl_df = get_watchlist()
            wl_n = len(wl_df) if (wl_df is not None and not wl_df.empty) else 0
            all_non_wl = set(get_non_watchlist_stocks_with_data(exclude_rotation_etfs=False))
            cleanable = set(get_non_watchlist_stocks_with_data(exclude_rotation_etfs=True))
            extra_rot_n = len(all_non_wl - cleanable)
        except Exception:
            extra_rot_n = 0

        if extra_rot_n > 0 and wl_n > 0:
            stocks_label = f"有数据标的: {active_n} 只（自选 {wl_n} + 轮动ETF {extra_rot_n}）"
        else:
            stocks_label = f"有数据股票: {active_n} 只"

        st.caption(f"🕐 数据更新至: **{latest_date}** ({status}) "
                   f"| {stocks_label} "
                   f"| 日线总量: {freshness['total_rows']:,} 条"
                   f"{' | ' + help_text if help_text else ''}")
    else:
        st.warning("⚠️ 数据库为空，请先运行数据初始化: `python scripts/init_data.py --stocks 300`")

    # 数据健康度与估值新鲜度联动告警条
    try:
        from services.signal_service import get_data_health_summary
        health = get_data_health_summary()
        if health.get("has_issues"):
            hc1, hc2 = st.columns([4, 1.3])
            with hc1:
                st.warning(f"⚠️ **数据健康度告警**：{health['summary_text']}")
            with hc2:
                if st.button("🔄 一键补采估值与滞后行情", key="dash_fix_health", width="stretch"):
                    with st.spinner("正在补采自选股估值与滞后行情..."):
                        try:
                            from services.valuation_service import refresh_watchlist_valuations_if_stale
                            refresh_watchlist_valuations_if_stale(max_age_days=0)
                        except Exception:
                            pass
                        lag_codes = [x["ts_code"] for x in health.get("lagging_stocks", [])]
                        if lag_codes or health.get("lagging_indices"):
                            try:
                                from data.storage import update_lock
                                from scripts.init_data import run_update
                                with update_lock(timeout=5) as acq:
                                    if acq:
                                        run_update(watchlist=True, days=15)
                            except Exception:
                                pass
                    st.cache_data.clear()
                    st.rerun()
    except Exception:
        pass

    # 击球区价位提醒联动状态条（仅当存在已进入或 <=3% 逼近目标价的规则时高亮提示）
    try:
        zone_hits, zone_nears = _cached_alert_zone_highlights()
        if zone_hits or zone_nears:
            parts = []
            if zone_hits:
                hit_txt = "、".join(f"**{r['名称']}**({r['最新价']} / {r['状态']})" for r in zone_hits[:5])
                parts.append(f"🎯 **已进入击球区 ({len(zone_hits)}只)**：{hit_txt}")
            if zone_nears:
                near_txt = "、".join(f"**{r['名称']}**({r['距最近档']})" for r in zone_nears[:4])
                parts.append(f"⚡ **逼近击球区 ({len(zone_nears)}只)**：{near_txt}")
            st.info(" ｜ ".join(parts) + "（可在「💼 持仓管理 → 🎯 击球区提醒」查看完整列表）")
    except Exception:
        pass

    hd1, hd2 = st.columns([3.0, 1.15], vertical_alignment="center")
    with hd1:
        st.subheader("📈 大盘概况")
    with hd2:
        with st.popover("📋 每日复盘报告", width="stretch"):
            _render_daily_report()

    _show_market_overview(show_header=False)

    st.markdown("---")


    tab1, tab2, tab3, tab4 = st.tabs(["⭐ 自选股快照", "📡 今日信号", "📊 自选股排行", "🔌 数据健康监控"])

    with tab1:
        _show_watchlist_snapshot()
    with tab2:
        _show_today_signals()
    with tab3:
        _show_hot_stocks()
    with tab4:
        _show_system_status()



def _show_market_overview(show_header: bool = True):
    """大盘概况卡片"""
    if show_header:
        st.subheader("📈 大盘概况")

    # 从数据库获取主要指数数据（上证指数、沪深300、深证成指、创业板指）
    index_codes = {
        "000001.SH": "上证指数",
        "000300.SH": "沪深300",
        "399001.SZ": "深证成指",
        "399006.SZ": "创业板指",
    }

    cards = []
    for code, name in index_codes.items():
        # 优先从数据库读取（已缓存）
        df = get_index_daily(code, limit=2)
        if df.empty or len(df) < 2:
            # 数据库没有或数据不足，通过多源级联实时拉取
            df = _fetch_index_realtime(code)
        if not df.empty:
            latest = df.iloc[-1]
            prev = df.iloc[-2] if len(df) > 1 else latest
            latest_close = float(latest.get("close", 0) or 0)
            prev_close = float(prev.get("close", 0) or 0)
            chg = latest_close - prev_close
            chg_pct = (chg / prev_close * 100) if prev_close > 0 else 0.0
            cards.append({
                "name": name,
                "code": code,
                "price": latest_close,
                "chg": chg,
                "chg_pct": chg_pct,
            })

    if cards:
        cols = st.columns(len(cards))
        for i, c in enumerate(cards):
            with cols[i]:
                st.metric(
                    label=f"{c['name']}",
                    value=f"{c['price']:.2f}",
                    delta=f"{c['chg']:+.2f} ({c['chg_pct']:+.2f}%)",
                    delta_color="inverse",
                    help=f"{c['name']} ({c['code']})",
                )
        try:
            from services.signal_service import get_dual_market_regime
            dual = get_dual_market_regime()
            large = dual.get("large_cap", {})
            growth = dual.get("growth", {})
            st.caption(
                f"🧭 **双指数共振择时：{dual.get('combined_regime', 'RANGE')}** ｜ "
                f"权重({large.get('label', '-')}, 仓位≤{large.get('max_position_pct', 70)}%) ｜ "
                f"成长({growth.get('label', '-')}, 仓位≤{growth.get('max_position_pct', 70)}%)"
            )
        except Exception:
            try:
                from services.signal_service import get_market_regime
                regime_info = get_market_regime()
                st.caption(
                    f"🧭 **量化市场环境：{regime_info['label']}** ｜ "
                    f"**建议总仓位：≤ {regime_info['max_position_pct']}%** ｜ "
                    f"{regime_info['advice']}"
                )
            except Exception:
                pass
    else:
        st.info("暂无指数数据，请先运行数据初始化脚本")


@st.cache_data(ttl=300)
def _fetch_index_realtime(index_code: str) -> pd.DataFrame:
    """多源级联实时获取指数最新行情（TickFlow → AKShare → Baostock，缓存 5 分钟）

    Args:
        index_code: '000001.SH'(上证), '000300.SH'(沪深300), '399001.SZ'(深证), '399006.SZ'(创业板)

    Returns:
        含 close / trade_date 列的最近约 30 个交易日 DataFrame
    """
    try:
        from data.fetcher import fetch_index_daily
        now_bj = beijing_now()
        end_dt = now_bj.strftime("%Y%m%d")
        start_dt = (now_bj - timedelta(days=60)).strftime("%Y%m%d")
        df = fetch_index_daily(index_code, start_date=start_dt, end_date=end_dt)
        if df is None or df.empty:
            return pd.DataFrame()
        return df.sort_values("trade_date").tail(30).reset_index(drop=True)
    except Exception:
        return pd.DataFrame()


def _show_system_status():
    """📊 数据健康监控面板 — 数据时效、数据源状态、系统概览"""
    st.subheader("📊 数据健康监控")

    # ---------- 第一行：关键指标卡片 ----------
    freshness = cached_check_data_freshness()
    latest_date = freshness.get("latest_date", "")
    watchlist = get_watchlist()
    watchlist_count = len(watchlist)
    daily_count = freshness.get("total_rows", get_daily_count())
    stocks_with_data = cached_get_stocks_with_data(min_days=1)
    stocks_with_data_count = len(stocks_with_data)
    signals_count = len(get_signals(limit=100))
    idx_latest = get_index_latest_date()

    # 数据新鲜度判定
    today = beijing_now().strftime("%Y%m%d")
    days_diff = 999
    if latest_date:
        try:
            d1 = datetime.strptime(latest_date, "%Y%m%d")
            d2 = datetime.strptime(today, "%Y%m%d")
            days_diff = (d2 - d1).days
        except ValueError:
            pass

    if days_diff <= 1:
        fresh_icon = "✅"
        fresh_label = "正常"
        fresh_color = "green"
    elif days_diff <= 3:
        fresh_icon = "⚠️"
        fresh_label = f"滞后 {days_diff} 天"
        fresh_color = "orange"
    elif days_diff <= 5:
        fresh_icon = "⚠️"
        fresh_label = f"滞后 {days_diff} 天"
        fresh_color = "orange"
    else:
        fresh_icon = "🔴"
        fresh_label = f"严重滞后 {days_diff} 天" if days_diff != 999 else "无数据"
        fresh_color = "red"

    # 数据源状态检测（轻量级，不做阻塞性外网探测以免拖慢首页渲染）
    import importlib.util
    ds_tickflow = "🟢 就绪" if (TICKFLOW_API_KEY and TICKFLOW_API_KEY != "your_key_here") else "🟡 未配置"
    ds_akshare = "🟢 就绪" if importlib.util.find_spec("akshare") else "🟡 未安装"
    ds_tushare = "🟡 未配置" if not TUSHARE_TOKEN else "🟢 就绪"
    ds_baostock = "🟢 就绪" if importlib.util.find_spec("baostock") else "🟡 未安装"

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("📅 数据日期", latest_date or "无数据",
              delta=fresh_label, delta_color="inverse" if "严重" in fresh_label else ("normal" if fresh_icon == "✅" else "off"))
    k2.metric("⭐ 自选股", f"{watchlist_count} 只")
    k3.metric("📊 有数据股票", f"{stocks_with_data_count} 只")
    k4.metric("📡 历史信号", f"{signals_count} 条",
              delta=f"共 {len(get_signals(trade_date=today.replace('-','')))} 条今日信号" if signals_count > 0 else None)
    k5.metric("🗄️ 日线总量", f"{daily_count:,} 条")

    # ---------- 第二行：数据源状态 ----------
    with st.expander("🔌 数据源状态", expanded=True):
        ds_cols = st.columns(5)
        with ds_cols[0]:
            st.markdown(f"**TickFlow** {ds_tickflow}")
            st.caption("主力接口（日线/ETF/指数）")
        with ds_cols[1]:
            st.markdown(f"**AKShare** {ds_akshare}")
            st.caption("备用数据源（ETF/行情快照）")
        with ds_cols[2]:
            st.markdown(f"**Baostock** {ds_baostock}")
            st.caption("兜底数据源（估值/ETF/日线）")
        with ds_cols[3]:
            st.markdown(f"**Tushare** {ds_tushare}")
            st.caption("备用数据源（股票列表/行业）")
        with ds_cols[4]:
            idx_status = f"🟢 {idx_latest}" if idx_latest else "🟡 未同步"
            st.markdown(f"**大盘指数** {idx_status}")
            st.caption("上证/沪深300/深证/创业板")

    # ---------- 第三行：自选股数据健康度明细 ----------
    if not watchlist.empty:
        st.markdown("**📅 自选股数据健康度明细**")
        today_str = beijing_now().strftime("%Y%m%d")
        health_stock_df = cached_instrument_list()
        health_name_map = dict(zip(health_stock_df["ts_code"], health_stock_df["name"])) if not health_stock_df.empty else {}
        health_rows = []
        from data.storage import batch_get_daily_summary
        wl_codes = watchlist["ts_code"].tolist()
        summary_map = batch_get_daily_summary(wl_codes)
        for _, wl_row in watchlist.iterrows():
            ts_code = wl_row["ts_code"]
            name = health_name_map.get(ts_code, "") or wl_row.get("note", "") or ts_code
            info = summary_map.get(ts_code)
            if info is not None:
                row_count = info["count"]
                latest = info["latest_date"]
            else:
                row_count = len(get_daily(ts_code))
                latest = get_latest_date(ts_code)

            if latest:
                try:
                    d1 = datetime.strptime(latest, "%Y%m%d")
                    d2 = datetime.strptime(today_str, "%Y%m%d")
                    gap = (d2 - d1).days
                except ValueError:
                    gap = 999
                if gap <= 1:
                    icon, tip = "✅", "数据正常"
                elif gap <= 3:
                    icon, tip = "⚠️", f"滞后 {gap} 天，建议更新"
                else:
                    icon, tip = "🔴", f"严重滞后 {gap} 天，请立即更新"
                status = f"{latest} ({icon} {tip})"
            else:
                status = "🔴 无数据"
            health_rows.append({
                "代码": ts_code,
                "名称": name,
                "K线数": f"{row_count} 条",
                "数据状态": status,
            })
        if health_rows:
            st.dataframe(
                pd.DataFrame(health_rows),
                column_config={
                    "代码": "代码",
                    "名称": "名称",
                    "K线数": st.column_config.TextColumn("K线数", width="small"),
                    "数据状态": st.column_config.TextColumn("数据状态", width="medium"),
                },
                hide_index=True,
                width="stretch",
            )

    # ---------- 操作按钮 ----------
    col_a, col_b, col_c = st.columns(3)
    with col_a:
        if st.button("🔄 更新自选股数据", width="stretch", type="primary"):
            from data.storage import update_lock
            with update_lock(timeout=10) as acquired:
                if not acquired:
                    st.warning("⏳ 另一个更新任务正在运行中")
                    if st.button("🔓 强制重置更新锁", key="dash_reset_lock", width="stretch"):
                        from data.storage import force_release_update_lock
                        force_release_update_lock()
                        st.success("锁已重置，请重试")
                        st.rerun()
                else:
                    from scripts.init_data import run_update
                    from engine.backtester import clear_backtester_cache
                    with st.spinner("正在更新数据..."):
                        run_update(watchlist=True)
                    st.cache_data.clear()
                    clear_backtester_cache()
                    st.rerun()
    with col_b:
        try:
            db_display = DB_PATH.relative_to(PROJECT_ROOT).as_posix()
        except ValueError:
            db_display = str(DB_PATH)
        st.markdown(f"🏷️ 版本: v0.15.0 | 🗄️ `{db_display}`")
    with col_c:
        import json
        report = {
            "时间": beijing_now().isoformat(),
            "数据最新日期": latest_date,
            "数据状态": fresh_label,
            "有数据股票": stocks_with_data_count,
            "日线总条数": daily_count,
            "自选股数": watchlist_count,
            "历史信号数": signals_count,
            "指数最新日期": idx_latest,
        }
        st.download_button(
            "📋 导出健康报告 (JSON)",
            json.dumps(report, ensure_ascii=False, indent=2),
            file_name=f"data_health_{today}.json",
            mime="application/json",
            width="stretch",
        )


@st.cache_data(ttl=60)
def _calc_watchlist_snapshot_rows(watchlist_tuples: tuple, name_tuples: tuple) -> list:
    """缓存版自选股行情与趋势指标计算（批量查询消除 N+1 + 估值分位展示，缓存 1 分钟）"""
    name_map = dict(name_tuples)
    codes = [tc for tc, _ in watchlist_tuples]
    df_map = {}
    if codes:
        batch_df = batch_get_latest(codes, limit=60)
        if batch_df is not None and not batch_df.empty:
            for code, grp in batch_df.groupby("ts_code"):
                df_map[code] = grp.sort_values("trade_date").reset_index(drop=True)
    val_map = {}
    if codes:
        try:
            val_map = get_valuation_map(codes) or {}
        except Exception:
            val_map = {}

    rows = []
    for ts_code, note in watchlist_tuples:
        df = df_map.get(ts_code)
        if df is None or df.empty:
            df = get_daily(ts_code, limit=60)
        if df is None or df.empty:
            continue

        latest = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else latest
        chg_pct = ((latest["close"] - prev["close"]) / prev["close"]) * 100 if prev["close"] else 0

        # 计算MA20趋势与RSI
        df_ind = apply_indicators(df.copy(), ["ma", "rsi"])
        ma20 = df_ind["ma20"].iloc[-1] if "ma20" in df_ind.columns else 0
        rsi = df_ind["rsi14"].iloc[-1] if "rsi14" in df_ind.columns else 50

        # 判断趋势
        if latest["close"] > ma20 and rsi > 50:
            trend = "🟢 多头"
        elif latest["close"] < ma20 and rsi < 50:
            trend = "🔴 空头"
        else:
            trend = "🟡 震荡"

        vinfo = val_map.get(ts_code) or {}
        pe = vinfo.get("pe_ttm")
        pct = vinfo.get("pe_percentile")
        pe_str = f"{float(pe):.1f}" if (pe is not None and pd.notna(pe)) else "-"
        pct_str = f"{float(pct):.0f}%" if (pct is not None and pd.notna(pct)) else "-"

        rows.append({
            "代码": ts_code,
            "名称": name_map.get(ts_code, ts_code),
            "最新价": format_price(latest["close"], ts_code),
            "涨跌幅": f"{chg_pct:.2f}%",
            "趋势": trend,
            "RSI": f"{rsi:.1f}",
            "MA20": format_price(ma20, ts_code),
            "PE-TTM": pe_str,
            "PE分位%": pct_str,
            "备注": note,
        })
    return rows


def _show_watchlist_snapshot():
    """自选股快照"""
    watchlist = get_watchlist()
    if watchlist.empty:
        st.info("暂无自选股，请前往「持仓管理」添加")
        return

    stock_df = cached_instrument_list()
    name_tuples = tuple(zip(stock_df["ts_code"], stock_df["name"])) if not stock_df.empty else ()
    notes = watchlist["note"].fillna("").tolist() if "note" in watchlist.columns else [""] * len(watchlist)
    wl_tuples = tuple(zip(watchlist["ts_code"], notes))

    rows = _calc_watchlist_snapshot_rows(wl_tuples, name_tuples)
    if rows:
        df = pd.DataFrame(rows)
        chinese_dataframe(df)
    else:
        st.warning("自选股暂无行情数据")


def _show_today_signals():
    """今日信号"""
    today = beijing_now().strftime("%Y%m%d")
    signals = get_signals(trade_date=today, limit=20)

    if signals.empty:
        st.info("今日暂无交易信号，请前往「信号中心」扫描")
        return

    stock_df = cached_instrument_list()
    name_map = {}
    if not stock_df.empty:
        name_map = dict(zip(stock_df["ts_code"], stock_df["name"]))

    rows = []
    for _, sig in signals.iterrows():
        rows.append({
            "股票": f"{sig['ts_code']} {name_map.get(sig['ts_code'], '')}",
            "方向": format_direction_cn(sig["direction"], with_icon=True),
            "策略": format_strategy_cn(sig["strategy"]),
            "评分": f"{sig['score']:.2f}",
            "参考价": format_price(sig["price_ref"], sig["ts_code"]) if sig["price_ref"] else "-",
            "原因": sig.get("reason", ""),
        })

    if rows:
        df = pd.DataFrame(rows)
        chinese_dataframe(df)
        st.caption(f"共 {len(rows)} 条信号 | 完整信息请前往「信号中心」")


def _show_hot_stocks():
    """自选股涨跌幅排行（原热门股票，改为只显示自选股表现）"""
    watchlist = get_watchlist()
    if watchlist.empty:
        st.info("暂无自选股，请前往「持仓管理」添加")
        return

    stock_df = cached_instrument_list()
    name_map = {}
    if not stock_df.empty:
        name_map = dict(zip(stock_df["ts_code"], stock_df["name"]))

    codes = watchlist["ts_code"].tolist()
    df_map = {}
    if codes:
        batch_df = batch_get_latest(codes, limit=10)
        if batch_df is not None and not batch_df.empty:
            for code, grp in batch_df.groupby("ts_code"):
                df_map[code] = grp.sort_values("trade_date").reset_index(drop=True)

    rows = []
    for _, wl in watchlist.iterrows():
        ts_code = wl["ts_code"]
        df = df_map.get(ts_code)
        if df is None or df.empty:
            df = get_daily(ts_code, limit=10)
        if df is None or df.empty:
            continue
        latest = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else latest
        if "pct_chg" in latest and pd.notna(latest["pct_chg"]):
            pct = float(latest["pct_chg"])
        else:
            pct = ((latest["close"] - prev["close"]) / prev["close"]) * 100 if prev["close"] > 0 else 0.0

        vol_val = latest.get("volume", latest.get("vol", 0)) or 0
        vol_lots = int(float(vol_val) / 100)

        rows.append({
            "代码": ts_code,
            "名称": name_map.get(ts_code, ""),
            "现价": format_price(latest["close"], ts_code),
            "涨跌幅": f"{pct:+.2f}%",
            "成交量(手)": f"{vol_lots:,}",
        })

    if rows:
        rows.sort(key=lambda r: float(r["涨跌幅"].replace("%", "").replace("+", "")), reverse=True)
        df = pd.DataFrame(rows)
        chinese_dataframe(df)
        st.caption("自选股今日涨跌幅排行")
    else:
        st.info("暂无自选股行情数据")


def _render_daily_report():
    """渲染每日复盘报告（自选股表现 + 今日信号 + 数据库状态）"""
    now_bj = beijing_now()
    today_str = now_bj.strftime("%Y-%m-%d")
    today_date = now_bj.strftime("%Y%m%d")
    watchlist = get_watchlist()
    stock_df = cached_instrument_list()
    name_map = dict(zip(stock_df["ts_code"], stock_df["name"])) if stock_df is not None and not stock_df.empty else {}
    signals = get_signals(trade_date=today_date, limit=50)

    lines = [f"# 📊 每日复盘深度报告 — {today_str}", ""]

    # 1. 自选股表现
    lines.append("## ⭐ 自选股表现")
    if not watchlist.empty:
        lines.append("| 标的代码 | 证券名称 | 最新收盘价 | 今日涨跌幅 |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for _, wl in watchlist.iterrows():
            ts_code = wl["ts_code"]
            df = get_daily(ts_code, limit=2)
            if not df.empty:
                latest = df.iloc[-1]
                prev = df.iloc[-2] if len(df) > 1 else latest
                if "pct_chg" in latest and pd.notna(latest["pct_chg"]):
                    pct = float(latest["pct_chg"])
                else:
                    pct = ((latest["close"] - prev["close"]) / prev["close"]) * 100 if prev["close"] > 0 else 0.0
                lines.append(f"| {ts_code} | {name_map.get(ts_code, '')} | {format_price(latest['close'], ts_code)} | {pct:+.2f}% |")
    else:
        lines.append("暂无自选股记录")
    lines.append("")

    # 2. 今日信号
    lines.append("## 📡 今日策略信号")
    if not signals.empty:
        for _, sig in signals.iterrows():
            direction = format_direction_cn(sig["direction"], with_icon=True)
            lines.append(f"- {direction} **{sig['ts_code']} {name_map.get(sig['ts_code'], '')}** "
                         f"| 评分 {sig['score']:.2f} | 策略: {format_strategy_cn(sig['strategy'])} | {sig.get('reason', '')}")
    else:
        lines.append("今日暂无策略触发信号（可前往「信号中心」执行扫描）")
    lines.append("")

    # 3. 数据状态
    lines.append("## ⚙️ 数据资产状态")
    freshness = cached_check_data_freshness()
    lines.append(f"- 数据库最新行情日: **{freshness.get('latest_date', '未知')}**")
    lines.append(f"- 监控自选股总数: **{len(watchlist)}** 只")
    lines.append(f"- 数据库有效日线记录: **{freshness.get('total_rows', 0):,}** 条")

    report_md = "\n".join(lines)
    st.markdown(report_md)
    st.download_button(
        "📥 导出为 Markdown 报告",
        data=report_md.encode("utf-8"),
        file_name=f"复盘报告_{today_date}.md",
        mime="text/markdown",
        width="stretch",
    )

