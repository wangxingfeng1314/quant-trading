"""Streamlit 中文组件工具 - 替换内置组件的英文文本"""
import calendar
import mimetypes
import os
import socket
import subprocess
import time
from datetime import date, datetime
import streamlit as st
import pandas as pd


def _is_windows() -> bool:
    return os.name == "nt"


def _decode_subprocess_output(raw: bytes | str | None) -> str:
    """安全解码 Windows 子进程输出（兼容 UTF-8 与中文系统默认 GBK/CP936）。"""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    for enc in ("utf-8", "gbk", "cp936"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def get_scheduler_status_caption() -> str:
    """获取侧边栏定时任务状态文案（兼容 Linux/Docker 心跳与 Windows 计划任务）"""
    from core.config import PRICE_ALERT_INTERVAL_MINUTES, SCHEDULER_ENABLED, SCHEDULER_HOUR, SCHEDULER_MINUTE

    schedule_str = f"{SCHEDULER_HOUR:02d}:{SCHEDULER_MINUTE:02d}"

    try:
        from scheduler.service import read_heartbeat

        meta = read_heartbeat()
    except Exception:
        meta = None

    if meta:
        try:
            age = time.time() - float(meta.get("updated_at", 0))
        except (TypeError, ValueError):
            age = float("inf")
        if age <= 180:
            hb_status = meta.get("status")
            if hb_status == "running":
                next_raw = meta.get("next_run_time") or ""
                if len(next_raw) >= 16 and next_raw[4] == "-":
                    next_str = next_raw[5:16]
                else:
                    next_str = schedule_str
                return f"⏰ 定时调度: 运行中 (下次 {next_str})"
            if hb_status == "disabled":
                return "⏰ 定时任务: 已禁用"

    try:
        import scheduler as _sched
        st_info = _sched.get_status()
        if st_info.get("running"):
            return f"⏰ 调度运行中 · {schedule_str}更新 · 盘中{PRICE_ALERT_INTERVAL_MINUTES}m"
    except Exception:
        pass

    if _is_windows():
        try:
            # 必须以 bytes 读取再用 _decode_subprocess_output 解码，避免 PYTHONUTF8/UTF-8 模式下
            # subprocess._readerthread 读取 Windows GBK 管道输出时抛出 UnicodeDecodeError
            result = subprocess.run(
                ["schtasks", "/query", "/tn", "QuantTrading-DataUpdate", "/fo", "LIST", "/v"],
                capture_output=True, text=False, timeout=3,
            )
            if result.returncode == 0:
                stdout_text = _decode_subprocess_output(result.stdout)
                for line in stdout_text.splitlines():
                    if "下次运行时间" in line or "状态" in line:
                        return f"⏰ {line.strip()}"
                return f"⏰ 定时任务: {schedule_str} 每日执行"
            return "⏰ 定时任务: 未配置"
        except Exception:
            return f"⏰ 定时任务: {schedule_str} 每日执行"

    if not SCHEDULER_ENABLED:
        return "⏰ 定时任务: 已禁用"
    return f"⏰ 定时任务: 调度服务未运行 (计划 {schedule_str})"


def register_static_mimetypes():
    """注册 Windows 下可能缺失的静态资源 MIME 类型，避免字体/JS 被当成 text/plain"""
    for mime_type, ext in (
        ("font/woff2", ".woff2"),
        ("font/woff", ".woff"),
        ("application/javascript", ".js"),
        ("application/javascript", ".mjs"),
        ("text/css", ".css"),
    ):
        mimetypes.add_type(mime_type, ext, strict=True)


def get_dual_stack_server_address() -> str:
    """探测系统是否支持 IPv6+IPv4 双栈监听（'::'），解决 Windows 下 localhost 走 ::1 超时问题"""
    sock = None
    try:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        sock.bind(("::", 0))
        return "::"
    except OSError:
        return "0.0.0.0"
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def chinese_date_input(label: str, default_start: date = None,
                       default_end: date = None, key: str = None) -> tuple:
    """中文日期范围 — 快捷范围按钮 + 年月日数字输入，无日历控件，绝无英文

    优化：顶部提供「近1月/近3月/近半年/近1年/全部」快捷按钮，
    点击自动设置下方年月日输入框并刷新，无需手动逐年月日。
    """
    from datetime import timedelta

    if default_start is None:
        default_start = date(date.today().year - 2, 1, 1)
    if default_end is None:
        default_end = date.today()

    st.markdown(f"**📅 {label}**")

    # ---------- 快捷范围按钮 ----------
    # 点击后写入年月日输入框的 session_state 并 rerun
    from core.config import DATA_START_DATE
    today = date.today()
    all_start = datetime.strptime(DATA_START_DATE, "%Y%m%d").date()
    presets_list = [
        ("近1月", today - timedelta(days=30), today),
        ("近3月", today - timedelta(days=90), today),
        ("近半年", today - timedelta(days=180), today),
        ("近1年", today - timedelta(days=365), today),
        ("全部", all_start, today),
    ]
    for chunk in (presets_list[:3], presets_list[3:]):
        pc = st.columns(len(chunk))
        for col, (label_p, s, e) in zip(pc, chunk):
            with col:
                if st.button(label_p, key=f"{key}_preset_{label_p}",
                             width="stretch"):
                    st.session_state[f"{key}_sy"] = s.year
                    st.session_state[f"{key}_sm"] = s.month
                    st.session_state[f"{key}_sd"] = s.day
                    st.session_state[f"{key}_ey"] = e.year
                    st.session_state[f"{key}_em"] = e.month
                    st.session_state[f"{key}_ed"] = e.day
                    st.rerun()

    # ---------- 开始日期 ----------
    st.caption("开始日期")
    c1, c2, c3 = st.columns(3)
    with c1:
        sy = st.number_input("年", min_value=2019, max_value=2030, step=1,
                             value=default_start.year, key=f"{key}_sy", label_visibility="collapsed")
    with c2:
        sm = st.number_input("月", min_value=1, max_value=12, step=1,
                             value=default_start.month, key=f"{key}_sm", label_visibility="collapsed")
    with c3:
        sd = st.number_input("日", min_value=1, max_value=31, step=1,
                             value=default_start.day, key=f"{key}_sd", label_visibility="collapsed")

    # ---------- 结束日期 ----------
    st.caption("结束日期")
    c4, c5, c6 = st.columns(3)
    with c4:
        ey = st.number_input("年", min_value=2019, max_value=2030, step=1,
                             value=default_end.year, key=f"{key}_ey", label_visibility="collapsed")
    with c5:
        em = st.number_input("月", min_value=1, max_value=12, step=1,
                             value=default_end.month, key=f"{key}_em", label_visibility="collapsed")
    with c6:
        ed = st.number_input("日", min_value=1, max_value=31, step=1,
                             value=default_end.day, key=f"{key}_ed", label_visibility="collapsed")

    max_s_day = calendar.monthrange(int(sy), int(sm))[1]
    max_e_day = calendar.monthrange(int(ey), int(em))[1]
    s = f"{int(sy):04d}{int(sm):02d}{min(int(sd), max_s_day):02d}"
    e = f"{int(ey):04d}{int(em):02d}{min(int(ed), max_e_day):02d}"
    return s, e


def chinese_date_picker(label: str, default_val: date = None,
                        key: str = None) -> str:
    """中文单日期 — 3个数字输入框，无日历控件，绝无英文"""
    if default_val is None:
        default_val = date.today()

    st.markdown(f"**📅 {label}**")
    c1, c2, c3 = st.columns(3)
    with c1:
        y = st.number_input("年", min_value=2019, max_value=2030,
                            value=default_val.year, key=key, label_visibility="collapsed")
    with c2:
        m = st.number_input("月", min_value=1, max_value=12,
                            value=default_val.month, key=f"{key}_m", label_visibility="collapsed")
    with c3:
        d = st.number_input("日", min_value=1, max_value=31,
                            value=default_val.day, key=f"{key}_d", label_visibility="collapsed")

    max_day = calendar.monthrange(int(y), int(m))[1]
    return f"{int(y):04d}{int(m):02d}{min(int(d), max_day):02d}"


def _build_chinese_dataframe_html(df: pd.DataFrame, height: int = 400) -> str:
    """构建零缩进、无空行的紧凑数据表格 HTML，避免被 Markdown 解析为代码块"""
    raw_table = df.to_html(index=False, escape=False, na_rep="-")
    table_html = "\n".join(line.strip() for line in raw_table.splitlines() if line.strip())
    css = (
        ".quant-table-wrap table{min-width:100%;width:max-content;border-collapse:collapse;font-size:13.5px;font-variant-numeric:tabular-nums;}"
        ".quant-table-wrap th{background-color:#131c30;color:#8b98b8;padding:9px 12px;"
        "text-align:left !important;position:sticky;top:0;z-index:1;white-space:nowrap;"
        "border-bottom:2px solid #2a3a5e;font-weight:600;}"
        ".quant-table-wrap td{padding:7px 12px;border-bottom:1px solid #1e2a44;"
        "color:#dbe2ee;background-color:#0d1526;white-space:nowrap;}"
        ".quant-table-wrap tr:hover td{background-color:#182338;}"
    )
    parts = [
        f'<div class="quant-table-wrap" style="overflow-x:auto;overflow-y:auto;height:{height}px;border:1px solid #1e2a44;border-radius:10px;background-color:#0d1526;">',
        f"<style>{css}</style>",
        table_html,
        "</div>",
        f'<div style="text-align:right;font-size:12px;color:#8b98b8;margin-top:4px;">共 {len(df)} 条记录</div>',
    ]
    return "\n".join(parts)


def chinese_dataframe(df: pd.DataFrame, height: int = 400):
    """中文数据表格（替代 st.dataframe 的英文 AG Grid）— 深色金融主题"""
    html = _build_chinese_dataframe_html(df, height=height)
    if hasattr(st, "html"):
        st.html(html)
    else:
        st.markdown(html, unsafe_allow_html=True)


def chinese_metric_grid(metrics: dict, columns: int = 4):
    """中文指标卡片网格

    Args:
        metrics: {"标签": "值", ...}
        columns: 每行显示几个
    """
    cols = st.columns(columns)
    for i, (label, value) in enumerate(metrics.items()):
        with cols[i % columns]:
            st.metric(label=label, value=value)


# 策略风格 → 图标/颜色映射
STYLE_META = {
    "短线": ("⚡", "#ef5350"),
    "震荡": ("↔️", "#ffd54f"),
    "中长线": ("📈", "#4fc3f7"),
    "综合": ("🧩", "#ab47bc"),
}


def strategy_label(name: str, desc: str, style: str = "综合") -> str:
    """策略下拉标签：带风格图标与名称，如 "⚡[短线] kdj_cross - KDJ金叉死叉" """
    icon, _ = STYLE_META.get(style, ("📌", "#8b98b8"))
    return f"{icon}[{style}] {name} - {desc}"


def strategy_style_badge(style: str) -> str:
    """策略风格徽章 HTML（用于卡片展示）"""
    icon, color = STYLE_META.get(style, ("📌", "#8b98b8"))
    return (f'<span style="background:{color}22;color:{color};border:1px solid '
            f'{color}55;border-radius:6px;padding:1px 8px;font-size:0.8rem;'
            f'margin-right:6px;">{icon}{style}</span>')


# ============================================================
# UI 级数据高频读取缓存（减少 40万行日线全表扫描与重跑耗时）
# ============================================================

@st.cache_data(ttl=300)
def cached_get_stocks_with_data(min_days: int = 60) -> list:
    """缓存版获取有日线数据的标的代码（缓存 5 分钟）"""
    from data.storage import get_stocks_with_data
    return get_stocks_with_data(min_days)


@st.cache_data(ttl=120)
def cached_check_data_freshness() -> dict:
    """缓存版数据时效检查（缓存 2 分钟）"""
    from data.fetcher import check_data_freshness
    return check_data_freshness()


@st.cache_data(ttl=300)
def cached_instrument_list() -> pd.DataFrame:
    """缓存版全标的列表（股票 + ETF，缓存 5 分钟）"""
    from data.storage import get_instrument_list
    return get_instrument_list()


# 常见策略代号到中文规范名称映射
STRATEGY_CHINESE_NAMES = {
    "macd_cross": "MACD金叉死叉",
    "ma_cross": "双均线交叉",
    "ma_bullish": "均线多头排列",
    "ma_pullback": "均线回踩",
    "ma60_breakout": "60日均线突破",
    "rsi_oversold": "RSI超卖反弹",
    "rsi_divergence": "RSI底背离",
    "bollinger_reversal": "布林带触轨反转",
    "boll_squeeze": "布林带收口突破",
    "kdj_cross": "KDJ金叉死叉",
    "double_bottom": "W底形态反转",
    "turtle": "海龟交易法则",
    "donchian_breakout": "唐奇安通道突破",
    "volume_price_breakout": "量价突破",
    "multi_factor": "多因子综合评分",
    "signal_combo": "双策略组合验证",
    "high_dividend_value": "高股息价值红利",
    "momentum_rotation": "多资产动量轮动",
    "arbitrated_net": "多空博弈净额",
    "dual_sleeve_core_satellite": "双舱位核心-卫星组合",
    "rolling_adaptive_portfolio": "零前视滚动自适应组合",
    "adaptive_router": "自适应策略路由",
    "risk_manager": "风控止损止盈",
}


def format_strategy_cn(name: str) -> str:
    """将策略代号转换为规范中文名称"""
    if not name:
        return ""
    name_str = str(name).strip()
    if name_str in STRATEGY_CHINESE_NAMES:
        return STRATEGY_CHINESE_NAMES[name_str]
    if name_str.startswith("ensemble_"):
        count = name_str.split("_")[-1]
        return f"多策略共振({count}合一)"
    # 处理逗号分隔的多策略（如 "macd_cross, rsi_oversold"）
    if "," in name_str:
        parts = [p.strip() for p in name_str.split(",") if p.strip()]
        return ", ".join(STRATEGY_CHINESE_NAMES.get(p, p) for p in parts)
    # 从 STRATEGY_REGISTRY 取 description
    try:
        from strategies import STRATEGY_REGISTRY
        if name_str in STRATEGY_REGISTRY:
            desc = STRATEGY_REGISTRY[name_str].description
            if "（" in desc:
                return desc.split("（")[0].strip()
            if "(" in desc:
                return desc.split("(")[0].strip()
            return desc[:12].strip()
    except Exception:
        pass
    return name_str


def format_direction_cn(direction: str, with_icon: bool = True) -> str:
    """将交易方向 BUY/SELL 转换为中文 买入/卖出"""
    if not direction:
        return ""
    d_upper = str(direction).strip().upper()
    if d_upper in ("BUY", "买入", "🟢 买入"):
        return "🟢 买入" if with_icon else "买入"
    elif d_upper in ("SELL", "卖出", "🔴 卖出"):
        return "🔴 卖出" if with_icon else "卖出"
    return str(direction)


def format_stock_cn(ts_code: str, name_map: dict = None) -> str:
    """将股票代码转换为带中文名称的格式，如 '000001.SZ 平安银行'"""
    if not ts_code:
        return ""
    code_str = str(ts_code).strip()
    if name_map is None:
        stock_df = cached_instrument_list()
        name_map = dict(zip(stock_df["ts_code"], stock_df["name"])) if not stock_df.empty else {}
    name = name_map.get(code_str, "")
    return f"{code_str} {name}".strip() if name else code_str



