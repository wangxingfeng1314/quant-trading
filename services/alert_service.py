"""自选股/指数价位提醒与三档击球区管理服务 (Price Alert & Batting-Zone Service)

职责:
  1. 解析并导入用户目标价 Excel（含「目标价」三档击球区、「备货区」、「投资教训」），
     自动解析股票/ETF/指数代码，并将未入自选的相关个股加入自选且拉齐历史行情；
  2. 基于实时盘口快照与收盘兜底行情评估触价状态、计算最近一档偏离度并跨档去重合并；
  3. 联动估值分位与量化策略推荐标签推送提醒，复用 notify_log 与冷却天数防重复刷屏。
"""
import io
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import pandas as pd

import data.storage as _storage
from core.config import DATA_START_DATE, PRICE_ALERT_DEFAULT_COOLDOWN_DAYS, beijing_now
from data.cleaner import clean_daily
from data.fetcher import fetch_instrument_daily, fetch_realtime_quotes
from services.validators import normalize_stock_code

_VALID_CODE_RE = re.compile(r"^\d{6}\.(SH|SZ|BJ)$")

logger = logging.getLogger(__name__)

# 常见指数中文别名映射（严格优先于个股同名匹配，例如 上证指数->000001.SH 而非 000001.SZ）
INDEX_ALIASES = {
    "上证指数": ("000001.SH", "上证指数"),
    "上证": ("000001.SH", "上证指数"),
    "沪指": ("000001.SH", "上证指数"),
    "深证成指": ("399001.SZ", "深证成指"),
    "深成指": ("399001.SZ", "深证成指"),
    "创业板指": ("399006.SZ", "创业板指"),
    "创业板": ("399006.SZ", "创业板指"),
    "沪深300": ("000300.SH", "沪深300"),
    "中证500": ("000905.SH", "中证500"),
    "科创50": ("000688.SH", "科创50"),
}
INDEX_CODE_MAP = {code: cname for code, cname in INDEX_ALIASES.values()}

# 击球区优先级（同日多档同时跌破时，优先高亮深度更大的一档并合并推送）
TIER_PRIORITY = {
    "黄金击球区": 3,
    "深度击球区": 2,
    "普通击球区": 1,
    "止盈警戒": 2,
    "备货观察": 0,
}


def _to_pos_float(val) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        v = float(str(val).replace(",", "").strip())
        if pd.isna(v) or v <= 0:
            return None
        return round(v, 3)
    except (TypeError, ValueError):
        return None


def _is_index_code(ts_code: str) -> bool:
    return str(ts_code or "").strip().upper() in INDEX_CODE_MAP


def resolve_instrument_code(name_or_code: str, inst_df: pd.DataFrame = None) -> tuple[str, str, bool]:
    """将中文名称或股票/指数代码解析为 ``(ts_code, display_name, is_index)``。"""
    raw = str(name_or_code or "").strip()
    if not raw:
        return "", "", False

    upper = raw.upper()
    if upper in INDEX_CODE_MAP:
        return upper, INDEX_CODE_MAP[upper], True
    if raw in INDEX_ALIASES:
        c, cname = INDEX_ALIASES[raw]
        return c, cname, True

    # 若本身是规范代码或 6 位纯数字代码，先做代码规范化校验（防止中文名称被原样回显）
    norm_code = normalize_stock_code(upper)
    df = inst_df if inst_df is not None else _storage.get_instrument_list()
    if norm_code and _VALID_CODE_RE.match(norm_code):
        if norm_code in INDEX_CODE_MAP:
            return norm_code, INDEX_CODE_MAP[norm_code], True
        if df is not None and not df.empty:
            hit = df[df["ts_code"].astype(str).str.upper() == norm_code]
            if not hit.empty:
                return norm_code, str(hit.iloc[0]["name"]).strip(), False
        return norm_code, raw, False

    # 按中文名称精确匹配 -> 去空格匹配 -> 包含匹配
    if df is not None and not df.empty:
        names = df["name"].astype(str).str.strip()
        exact = df[names == raw]
        if exact.empty:
            clean_key = raw.replace(" ", "").upper()
            exact = df[names.str.replace(" ", "", regex=False).str.upper() == clean_key]
        if exact.empty:
            exact = df[names.str.contains(raw, case=False, regex=False)]
        if not exact.empty:
            row = exact.iloc[0]
            return str(row["ts_code"]).strip().upper(), str(row["name"]).strip(), False

    return "", raw, False


def parse_target_workbook(file_or_bytes) -> dict:
    """解析三表结构的目标价 Excel（``目标价`` / ``备货区`` / ``投资教训``）。"""
    import openpyxl

    if isinstance(file_or_bytes, (bytes, bytearray)):
        wb = openpyxl.load_workbook(io.BytesIO(file_or_bytes), data_only=True, read_only=True)
    elif hasattr(file_or_bytes, "read"):
        raw = file_or_bytes.read()
        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
    else:
        wb = openpyxl.load_workbook(Path(file_or_bytes), data_only=True, read_only=True)

    targets = []
    reserve = []
    lessons = []
    try:
        # 1. 目标价（股票/指数 + 普通击球区 / 深度击球区 / 黄金击球区）
        if "目标价" in wb.sheetnames:
            ws = wb["目标价"]
            rows_iter = ws.iter_rows(values_only=True)
            header = None
            tier_cols = {}
            name_idx = 0
            for row in rows_iter:
                vals = [str(c).strip() if c is not None else "" for c in row]
                if not any(vals):
                    continue
                if header is None and any(k in "".join(vals) for k in ("击球", "目标", "股票", "代码", "名称", "普通")):
                    header = vals
                    for ci, col_txt in enumerate(vals):
                        if any(k in col_txt for k in ("股票", "标的", "名称", "代码")):
                            name_idx = ci
                        elif "普通" in col_txt:
                            tier_cols["普通击球区"] = ci
                        elif "深度" in col_txt:
                            tier_cols["深度击球区"] = ci
                        elif "黄金" in col_txt:
                            tier_cols["黄金击球区"] = ci
                    continue
                if not tier_cols:
                    tier_cols = {"普通击球区": 1, "深度击球区": 2, "黄金击球区": 3}
                raw_name = vals[name_idx] if name_idx < len(vals) else ""
                if not raw_name:
                    continue
                tiers = {}
                for tname, ci in tier_cols.items():
                    if ci < len(row):
                        px = _to_pos_float(row[ci])
                        if px is not None:
                            tiers[tname] = px
                if tiers:
                    targets.append({"name": raw_name, "tiers": tiers})

        # 2. 备货区
        if "备货区" in wb.sheetnames:
            ws = wb["备货区"]
            skip_headers = {"备货区", "股票", "标的", "名称", "代码"}
            for row in ws.iter_rows(values_only=True):
                for cell in row:
                    txt = str(cell).strip() if cell is not None else ""
                    if txt and txt not in skip_headers:
                        reserve.append(txt)
                        break

        # 3. 投资教训
        if "投资教训" in wb.sheetnames:
            ws = wb["投资教训"]
            first_seen = False
            col_l, col_d, col_i = 0, 1, 2
            for row in ws.iter_rows(values_only=True):
                vals = [str(c).strip() if c is not None else "" for c in row]
                if not any(vals):
                    continue
                if not first_seen and any(k in "".join(vals) for k in ("教训", "铁律", "规则")):
                    first_seen = True
                    for ci, col_txt in enumerate(vals):
                        if any(k in col_txt for k in ("教训", "内容", "规则")):
                            col_l = ci
                        elif "日期" in col_txt or "时间" in col_txt:
                            col_d = ci
                        elif "后果" in col_txt or "影响" in col_txt:
                            col_i = ci
                    continue
                first_seen = True
                lesson_txt = vals[col_l] if col_l < len(vals) else ""
                if not lesson_txt:
                    continue
                lessons.append({
                    "content": lesson_txt,
                    "note_date": vals[col_d] if col_d < len(vals) else "",
                    "impact": vals[col_i] if col_i < len(vals) else "",
                })
    finally:
        wb.close()

    return {"targets": targets, "reserve": reserve, "lessons": lessons}


def _sync_stock_history_if_needed(ts_code: str, end_date: str) -> tuple[bool, int]:
    """确保指定个股/ETF在本地 daily_price 中拥有齐全且最新历史行情。"""
    latest = _storage.get_latest_date(ts_code)
    existing_df = _storage.get_daily(ts_code)
    if latest and (latest > end_date or (latest == end_date and beijing_now().hour < 15)) and len(existing_df) >= 60:
        return True, len(existing_df)

    start_fetch = DATA_START_DATE if existing_df.empty else latest
    df = fetch_instrument_daily(ts_code, start_fetch, end_date)
    if df is not None and not df.empty:
        df = clean_daily(df)
        if not df.empty:
            df = _storage.align_volume_unit(ts_code, df)
            if _storage.check_split_dividend_anomaly(ts_code, df):
                from services.data_service import resync_full_history
                resync_full_history(ts_code, end_date)
            else:
                _storage.save_daily(df)
    refreshed = _storage.get_daily(ts_code)
    return (not refreshed.empty), len(refreshed)


def import_target_excel(
    file_or_bytes,
    sync_history: bool = True,
    refresh_valuation: bool = True,
    cooldown_days: int = PRICE_ALERT_DEFAULT_COOLDOWN_DAYS,
    trigger_mode: str = "cooldown",
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
) -> dict:
    """导入目标价 Excel：写入三档击球区提醒、备货区与教训，并自动将相关股票加入自选及拉齐行情。"""
    parsed = parse_target_workbook(file_or_bytes)
    inst_df = _storage.get_instrument_list()
    wl_df = _storage.get_watchlist()
    wl_map = (
        dict(zip(wl_df["ts_code"].astype(str).str.upper(), wl_df["recommended_strategy"].fillna("")))
        if (wl_df is not None and not wl_df.empty)
        else {}
    )
    ind_map = (
        dict(zip(inst_df["ts_code"].astype(str).str.upper(), inst_df.get("industry", "")))
        if (inst_df is not None and not inst_df.empty and "industry" in inst_df.columns)
        else {}
    )

    alert_count = 0
    unresolved: list[str] = []
    target_stock_codes: dict[str, str] = {}
    reserve_stock_codes: dict[str, str] = {}
    index_codes_imported: list[str] = []

    for item in parsed["targets"]:
        ts_code, disp_name, is_idx = resolve_instrument_code(item["name"], inst_df=inst_df)
        if not ts_code:
            unresolved.append(item["name"])
            continue
        if is_idx:
            index_codes_imported.append(ts_code)
        else:
            target_stock_codes[ts_code] = disp_name

        for tier_name, px in item["tiers"].items():
            _storage.upsert_price_alert(
                ts_code=ts_code,
                target_price=px,
                tier=tier_name,
                condition="<=",
                name=disp_name,
                trigger_mode=trigger_mode,
                cooldown_days=cooldown_days,
                enabled=1,
            )
            alert_count += 1

    # 保存备货区并解析股票代码
    reserve_saved = 0
    for r_name in parsed["reserve"]:
        ts_code, disp_name, is_idx = resolve_instrument_code(r_name, inst_df=inst_df)
        note_title = f"{disp_name} ({ts_code})" if ts_code else r_name
        _storage.upsert_investment_note(
            category="备货区",
            title=note_title,
            content=f"备货观察标的：{disp_name}" + (f" [{ts_code}]" if ts_code else ""),
        )
        reserve_saved += 1
        if ts_code and not is_idx:
            reserve_stock_codes[ts_code] = disp_name
        elif not ts_code:
            unresolved.append(r_name)

    # 保存投资教训
    lessons_saved = 0
    for ls in parsed["lessons"]:
        _storage.upsert_investment_note(
            category="投资教训",
            title=f"纪律提醒 ({ls['note_date']})" if ls.get("note_date") else "投资教训",
            content=ls["content"],
            note_date=ls.get("note_date", ""),
            impact=ls.get("impact", ""),
        )
        lessons_saved += 1

    # 将表格中全部相关股票（目标价 + 备货区，不含指数）加入自选并补齐历史行情
    all_stock_codes = dict(target_stock_codes)
    for k, v in reserve_stock_codes.items():
        all_stock_codes.setdefault(k, v)

    now_sync = beijing_now()
    if now_sync.weekday() == 5:
        now_sync -= timedelta(days=1)
    elif now_sync.weekday() == 6:
        now_sync -= timedelta(days=2)
    today_str = now_sync.strftime("%Y%m%d")
    added_watchlist: list[str] = []
    synced_stocks: list[str] = []
    sync_failed: list[str] = []

    total_items = len(all_stock_codes)
    for idx, (ts_code, disp_name) in enumerate(all_stock_codes.items(), start=1):
        if progress_callback:
            progress_callback(idx, max(1, total_items), f"{ts_code} {disp_name}")

        already_in_wl = ts_code in wl_map
        if sync_history:
            try:
                ok, rows_cnt = _sync_stock_history_if_needed(ts_code, today_str)
                if ok and rows_cnt > 0:
                    synced_stocks.append(ts_code)
                else:
                    sync_failed.append(ts_code)
            except Exception as e:
                logger.warning(f"导入回补 {ts_code} 历史行情失败: {e}")
                sync_failed.append(ts_code)

        if not already_in_wl:
            grp = "备货区" if (ts_code in reserve_stock_codes and ts_code not in target_stock_codes) else ""
            _storage.add_to_watchlist(ts_code, note=disp_name, group_name=grp)
            added_watchlist.append(ts_code)
            wl_map[ts_code] = ""

        # 若新加入或尚无推荐策略，且本地已有足够日线，自动评估推荐策略
        if not str(wl_map.get(ts_code) or "").strip():
            try:
                df_chk = _storage.get_daily(ts_code)
                if df_chk is not None and len(df_chk) >= 60:
                    from services.strategy_recommender import evaluate_stock_strategy
                    rec = evaluate_stock_strategy(
                        ts_code, name=disp_name, industry=str(ind_map.get(ts_code, "") or ""),
                    )
                    if rec.get("tag"):
                        _storage.update_watchlist_recommendation(ts_code, rec["tag"])
            except Exception as e_rec:
                logger.debug(f"导入策略匹配跳过 {ts_code}: {e_rec}")

    if refresh_valuation and all_stock_codes:
        try:
            from services.valuation_service import fetch_and_cache_valuations
            fetch_and_cache_valuations(list(all_stock_codes.keys()))
        except Exception as e_val:
            logger.debug(f"导入估值同步跳过: {e_val}")

    return {
        "alert_count": alert_count,
        "target_symbols": len(target_stock_codes) + len(index_codes_imported),
        "added_watchlist": added_watchlist,
        "synced_stocks": synced_stocks,
        "sync_failed": sync_failed,
        "reserve_saved": reserve_saved,
        "lessons_saved": lessons_saved,
        "unresolved": unresolved,
    }


def _load_fallback_quotes(ts_codes: list[str]) -> dict[str, dict]:
    """当实时行情不可用或需要收盘兜底时，从本地 daily_price / index_daily 读取最新一根 K 线。"""
    out: dict[str, dict] = {}
    for raw in ts_codes:
        code = str(raw).strip().upper()
        if not code:
            continue
        df = _storage.get_index_daily(code, limit=3) if _is_index_code(code) else _storage.get_daily(code, limit=3)
        if df is None or df.empty:
            continue
        last = df.iloc[-1]
        prev = df.iloc[-2] if len(df) >= 2 else last
        close_px = float(last["close"])
        prev_px = float(prev["close"]) if float(prev["close"]) > 0 else close_px
        low_px = float(last["low"]) if "low" in last and pd.notna(last["low"]) else close_px
        high_px = float(last["high"]) if "high" in last and pd.notna(last["high"]) else close_px
        pct = ((close_px / prev_px) - 1.0) * 100.0 if prev_px > 0 else 0.0
        out[code] = {
            "ts_code": code,
            "name": INDEX_CODE_MAP.get(code, ""),
            "price": close_px,
            "prev_close": prev_px,
            "open": float(last["open"]) if "open" in last and pd.notna(last["open"]) else close_px,
            "high": high_px,
            "low": low_px,
            "pct_chg": pct,
            "quote_time": str(last["trade_date"]),
            "is_realtime": False,
        }
    return out


def _is_suspected_ex_dividend_gap(quote: dict) -> bool:
    """日线兜底模式下检测极小概率的除权除息未复权跳空（单日低开超 22% 且收盘未收回）。"""
    if quote.get("is_realtime", True):
        return False
    prev_c = float(quote.get("prev_close") or 0)
    close_c = float(quote.get("price") or 0)
    if prev_c <= 0 or close_c <= 0:
        return False
    return (close_c / prev_c - 1.0) < -0.22


def _in_cooldown(alert_row: dict, now_dt: datetime) -> bool:
    last_raw = str(alert_row.get("last_triggered_at") or "").strip()
    cd_days = int(alert_row.get("cooldown_days") or 0)
    if not last_raw or cd_days <= 0:
        return False
    try:
        last_dt = datetime.fromisoformat(last_raw[:19])
        return (now_dt.date() - last_dt.date()).days < cd_days
    except ValueError:
        return False


def evaluate_price_alerts(
    alerts_df: pd.DataFrame,
    quotes_map: dict[str, dict],
    now_dt: Optional[datetime] = None,
    force: bool = False,
) -> list[dict]:
    """评估所有启用的价位提醒规则，按标的聚合并挑选最深击中档位。"""
    if alerts_df is None or alerts_df.empty:
        return []
    now = now_dt or beijing_now()
    grouped_hits: dict[str, list[dict]] = {}

    for _, row in alerts_df.iterrows():
        if int(row.get("enabled", 1) or 0) != 1:
            continue
        code = str(row["ts_code"]).strip().upper()
        quote = quotes_map.get(code)
        if not quote or float(quote.get("price") or 0) <= 0:
            continue
        if _is_suspected_ex_dividend_gap(quote):
            continue

        cond = ">=" if str(row.get("condition", "<=")).strip() == ">=" else "<="
        target_px = float(row["target_price"])
        curr_px = float(quote["price"])
        # 日线收盘兜底使用当日最低/最高价，实时盘口使用最新价与日内最低/最高价联合判断
        check_low = min(curr_px, float(quote.get("low") or curr_px))
        check_high = max(curr_px, float(quote.get("high") or curr_px))

        is_hit = (check_low <= target_px) if cond == "<=" else (check_high >= target_px)
        if not is_hit:
            continue
        if not force and _in_cooldown(row.to_dict(), now):
            continue

        grouped_hits.setdefault(code, []).append({
            "id": int(row["id"]),
            "ts_code": code,
            "name": str(row.get("name") or quote.get("name") or code),
            "tier": str(row.get("tier") or "普通击球区"),
            "condition": cond,
            "target_price": target_px,
            "trigger_mode": str(row.get("trigger_mode") or "cooldown"),
            "cooldown_days": int(row.get("cooldown_days") or 0),
            "note": str(row.get("note") or ""),
            "current_price": curr_px,
            "check_price": check_low if cond == "<=" else check_high,
            "pct_chg": float(quote.get("pct_chg") or 0.0),
            "quote_time": str(quote.get("quote_time") or ""),
            "is_realtime": bool(quote.get("is_realtime", True)),
        })

    merged_groups: list[dict] = []
    for code, hits in grouped_hits.items():
        # 按档位优先级降序排列，其次对 <= 选目标价更低（更深）的一档
        hits.sort(
            key=lambda h: (
                TIER_PRIORITY.get(h["tier"], 1),
                -h["target_price"] if h["condition"] == "<=" else h["target_price"],
            ),
            reverse=True,
        )
        primary = hits[0]
        shallower = hits[1:]
        dev_pct = ((primary["current_price"] / primary["target_price"]) - 1.0) * 100.0
        merged_groups.append({
            "ts_code": code,
            "name": primary["name"],
            "primary_alert": primary,
            "all_alerts": hits,
            "shallower_alerts": shallower,
            "current_price": primary["current_price"],
            "pct_chg": primary["pct_chg"],
            "deviation_pct": round(dev_pct, 2),
            "quote_time": primary["quote_time"],
            "is_realtime": primary["is_realtime"],
        })

    merged_groups.sort(
        key=lambda g: (TIER_PRIORITY.get(g["primary_alert"]["tier"], 1), -g["deviation_pct"]),
        reverse=True,
    )
    return merged_groups


def check_and_notify_price_alerts(
    use_realtime: bool = True,
    allow_daily_fallback: bool = True,
    force: bool = False,
    source_label: str = "盘中5分钟巡检",
    require_today_quote: bool = False,
) -> dict:
    """执行一次价位提醒检查：抓行情 -> 评估击球区 -> 按日/冷却去重 -> 推送通知。"""
    alerts_df = _storage.get_price_alerts(enabled_only=True)
    if alerts_df.empty:
        return {"checked": 0, "triggered_count": 0, "pushed": False, "groups": [], "source": source_label}

    codes = list(dict.fromkeys(alerts_df["ts_code"].astype(str).str.upper().tolist()))
    quotes: dict[str, dict] = {}
    if use_realtime:
        quotes = fetch_realtime_quotes(codes)
    if allow_daily_fallback:
        missing = [c for c in codes if c not in quotes]
        if missing:
            quotes.update(_load_fallback_quotes(missing))

    now = beijing_now()
    today_key = now.strftime("%Y%m%d")
    if require_today_quote and quotes:
        filtered_quotes: dict[str, dict] = {}
        for k, q in quotes.items():
            q_digits = re.sub(r"\D", "", str(q.get("quote_time") or ""))
            if len(q_digits) >= 8 and q_digits[:8] != today_key:
                continue
            filtered_quotes[k] = q
        quotes = filtered_quotes

    candidate_groups = evaluate_price_alerts(alerts_df, quotes, now_dt=now, force=force)

    to_push_groups: list[dict] = []
    for grp in candidate_groups:
        code = grp["ts_code"]
        tier_tag = grp["primary_alert"]["tier"]
        job_key = f"price_alert:{code}:{tier_tag}:{today_key}"
        if not force:
            try:
                if _storage.notification_already_sent(job_key):
                    continue
            except Exception:
                pass
        grp["notify_job_key"] = job_key
        to_push_groups.append(grp)

    if not to_push_groups:
        return {
            "checked": len(codes),
            "triggered_count": 0,
            "pushed": False,
            "groups": [],
            "source": source_label,
        }

    # 挂载估值、策略标签与投资纪律备忘
    stock_codes = [g["ts_code"] for g in to_push_groups if not _is_index_code(g["ts_code"])]
    val_map = _storage.get_valuation_map(stock_codes) if stock_codes else {}
    wl_df = _storage.get_watchlist()
    wl_map = (
        dict(zip(wl_df["ts_code"].astype(str).str.upper(), wl_df["recommended_strategy"].fillna("")))
        if (wl_df is not None and not wl_df.empty)
        else {}
    )
    lessons_df = _storage.get_investment_notes("投资教训")
    lessons = lessons_df.to_dict("records") if (lessons_df is not None and not lessons_df.empty) else []

    from notifier.push import notify_price_alerts

    pushed = notify_price_alerts(
        to_push_groups,
        source_label=source_label,
        val_map=val_map,
        wl_map=wl_map,
        lessons=lessons,
    )

    if pushed:
        now_iso = now.isoformat()
        for grp in to_push_groups:
            for item in grp["all_alerts"]:
                _storage.mark_price_alert_triggered(item["id"], grp["current_price"], triggered_at=now_iso)
            try:
                _storage.mark_notification_sent(grp["notify_job_key"])
            except Exception as e_log:
                logger.debug(f"登记价位提醒幂等键跳过: {e_log}")

    return {
        "checked": len(codes),
        "triggered_count": len(to_push_groups),
        "pushed": pushed,
        "groups": to_push_groups,
        "source": source_label,
    }


def build_alert_status_rows(
    alerts_df: pd.DataFrame,
    quotes_map: dict[str, dict],
    val_map: dict = None,
    wl_map: dict = None,
    now_dt: Optional[datetime] = None,
) -> list[dict]:
    """为看板与持仓页生成按标的汇总的「击球区距离与状态」列表。"""
    if alerts_df is None or alerts_df.empty:
        return []
    val_map = val_map or {}
    wl_map = wl_map or {}
    now = now_dt or beijing_now()

    by_code: dict[str, list[dict]] = {}
    has_tp_col = False
    for _, r in alerts_df.iterrows():
        code = str(r["ts_code"]).strip().upper()
        if str(r.get("tier") or "") == "止盈警戒":
            has_tp_col = True
        by_code.setdefault(code, []).append(r.to_dict())

    rows: list[dict] = []
    for code, items in sorted(by_code.items()):
        quote = quotes_map.get(code)
        curr_px = float(quote["price"]) if (quote and float(quote.get("price") or 0) > 0) else None
        pct_chg = float(quote.get("pct_chg") or 0.0) if quote else None
        check_low = min(curr_px, float(quote.get("low") or curr_px)) if curr_px is not None else None
        check_high = max(curr_px, float(quote.get("high") or curr_px)) if curr_px is not None else None

        tier_px: dict[str, float] = {}
        enabled_items = [x for x in items if int(x.get("enabled", 1) or 0) == 1]
        for x in items:
            tier_px[str(x.get("tier") or "")] = float(x["target_price"])

        name = next((str(x.get("name") or "").strip() for x in items if str(x.get("name") or "").strip()), code)
        if quote and quote.get("name"):
            name = quote["name"]

        # 计算最近目标档距离 & 当前/盘中击球区命中状态（与 evaluate_price_alerts 保持严格一致）
        hit_now = []
        hit_intraday = []
        nearest_dist = None
        nearest_label = "-"
        if curr_px is not None:
            for item_idx, x in enumerate(enabled_items):
                tpx = float(x["target_price"])
                cond = ">=" if str(x.get("condition", "<=")).strip() == ">=" else "<="
                tier = str(x.get("tier") or "普通击球区")
                if (cond == "<=" and curr_px <= tpx) or (cond == ">=" and curr_px >= tpx):
                    hit_now.append((TIER_PRIORITY.get(tier, 1), tier, tpx, item_idx, x))
                elif (cond == "<=" and check_low <= tpx) or (cond == ">=" and check_high >= tpx):
                    hit_intraday.append((TIER_PRIORITY.get(tier, 1), tier, tpx, item_idx, x))
                dist = ((curr_px / tpx) - 1.0) * 100.0 if tpx > 0 else 0.0
                if nearest_dist is None or abs(dist) < abs(nearest_dist):
                    nearest_dist = dist
                    nearest_label = f"{tier}({tpx:g})"

        if not enabled_items:
            status = "⏸️ 已暂停"
            sort_pri = 9
        elif hit_now:
            hit_now.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
            cd_suffix = " (冷却中)" if all(_in_cooldown(item[4], now) for item in hit_now) else ""
            status = f"🎯 已进入{hit_now[0][1]}{cd_suffix}"
            sort_pri = -hit_now[0][0]
        elif hit_intraday:
            hit_intraday.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
            cd_suffix = " (冷却中)" if all(_in_cooldown(item[4], now) for item in hit_intraday) else ""
            status = f"🎯 盘中触及{hit_intraday[0][1]}{cd_suffix}"
            sort_pri = -hit_intraday[0][0]
        elif nearest_dist is not None and abs(nearest_dist) <= 3.0:
            status = f"⚡ 逼近 ({nearest_dist:+.1f}%)"
            sort_pri = 0
        else:
            status = "👀 观察中"
            sort_pri = 1

        v = val_map.get(code) or {}
        pe_pct = v.get("pe_percentile")
        pe_txt = f"{float(pe_pct):.0f}%" if (pe_pct is not None and pd.notna(pe_pct)) else "-"
        strat_tag = str(wl_map.get(code) or "").strip() or ("大盘指数" if _is_index_code(code) else "-")

        row_dict = {
            "_sort_pri": sort_pri,
            "_nearest_abs": abs(nearest_dist) if nearest_dist is not None else 999.0,
            "代码": code,
            "名称": name,
            "最新价": f"{curr_px:.3f}" if (curr_px is not None and code.startswith(("51", "15"))) else (f"{curr_px:.2f}" if curr_px is not None else "-"),
            "今日涨跌": f"{pct_chg:+.2f}%" if pct_chg is not None else "-",
            "普通击球区": f"{tier_px['普通击球区']:g}" if "普通击球区" in tier_px else "-",
            "深度击球区": f"{tier_px['深度击球区']:g}" if "深度击球区" in tier_px else "-",
            "黄金击球区": f"{tier_px['黄金击球区']:g}" if "黄金击球区" in tier_px else "-",
        }
        if has_tp_col:
            row_dict["止盈警戒"] = f"{tier_px['止盈警戒']:g}" if "止盈警戒" in tier_px else "-"
        row_dict.update({
            "距最近档": f"{nearest_dist:+.2f}% ({nearest_label})" if nearest_dist is not None else "-",
            "状态": status,
            "PE分位%": pe_txt,
            "适配策略": strat_tag,
        })
        rows.append(row_dict)

    rows.sort(key=lambda r: (r["_sort_pri"], r["_nearest_abs"], r["代码"]))
    for r in rows:
        r.pop("_sort_pri", None)
        r.pop("_nearest_abs", None)
    return rows
