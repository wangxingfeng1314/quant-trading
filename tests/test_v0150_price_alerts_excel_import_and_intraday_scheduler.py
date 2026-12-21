"""v0.15.0 自选股/指数三档击球区价位提醒、Excel 导入及盘中 5 分钟轮询闭环测试套件:

1. SQLite v9 迁移与 CRUD: price_alert / investment_note 表创建及幂等 upsert
2. 腾讯实时盘口解析: 精准区分 sh000001(上证指数) 与 sz000001(平安银行) 及 ETF 3位小数价格
3. Excel 目标价工作簿导入闭环:
   - 解析「目标价(普通/深度/黄金击球区)」「备货区」「投资教训」
   - 指数(上证指数/创业板指)仅建价位提醒，不误塞入个股自选股
   - 全部相关个股(含原自选缺失的中信特钢/宝钢股份/海螺水泥)自动入自选并拉齐历史日线，且不覆盖既有自选备注
4. 触发引擎与防刷屏:
   - 同标的同日穿破多档合并一条推送并高亮更深档位（黄金/深度）
   - 联动估值分位与适配策略标签，遵守 notify_log 当日幂等与冷却天数 / once 自动暂停
5. 调度器 5 分钟盘中巡检:
   - scheduler.start() 注册间隔为 5 分钟的 price_alert_intraday 任务，且严格限定交易时段触发
"""
import io
from datetime import datetime
from types import SimpleNamespace

import openpyxl
import pandas as pd


def _use_temp_db(monkeypatch, tmp_path, filename="alerts_v0150.db"):
    import core.config as core_config
    import data.storage as storage

    old_conn = getattr(storage._thread_local, "conn", None)
    if old_conn is not None:
        try:
            old_conn.close()
        except Exception:
            pass
    storage._thread_local.conn = None

    db_file = tmp_path / filename
    monkeypatch.setattr(storage, "DB_PATH", db_file)
    monkeypatch.setattr(core_config, "DB_PATH", db_file)
    storage.init_db()
    return storage


def _make_sample_excel_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "目标价"
    ws1.append(["股票", "普通击球区", "深度击球区", "黄金击球区"])
    ws1.append(["上证指数", 3500, 3150, 2800])
    ws1.append(["创业板指", 2000, 1800, 1600])
    ws1.append(["招商银行", 38, 35, 32])
    ws1.append(["中信特钢", 12.8, 10.67, 9.14])
    ws1.append(["宝钢股份", 5.4, 4.5, 3.86])

    ws2 = wb.create_sheet("备货区")
    ws2.append(["海螺水泥"])

    ws3 = wb.create_sheet("投资教训")
    ws3.append(["教训", "日期", "后果"])
    ws3.append(["碰上战争的新闻，不要犹豫，除了那些大体量的公司，其他的直接跑", "2026.3.3", "没跑的后果就是一天亏7k+"])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_db_v9_price_alert_and_notes_crud(monkeypatch, tmp_path):
    storage = _use_temp_db(monkeypatch, tmp_path)

    with storage.get_conn() as conn:
        uv = conn.execute("PRAGMA user_version").fetchone()[0]
        assert uv >= 9

    aid1 = storage.upsert_price_alert("600036.SH", 38.0, tier="普通击球区", name="招商银行")
    aid2 = storage.upsert_price_alert("600036.SH", 37.5, tier="普通击球区", name="招商银行")
    assert aid1 == aid2

    df = storage.get_price_alerts()
    assert len(df) == 1 and float(df.iloc[0]["target_price"]) == 37.5

    storage.upsert_price_alert("600036.SH", 35.0, tier="深度击球区", trigger_mode="once")
    storage.mark_price_alert_triggered(aid2, 37.0)
    df_cd = storage.get_price_alerts()
    row_cd = df_cd[df_cd["id"] == aid2].iloc[0]
    assert int(row_cd["enabled"]) == 1 and row_cd["last_triggered_at"] != ""

    once_id = int(df_cd[df_cd["tier"] == "深度击球区"].iloc[0]["id"])
    storage.mark_price_alert_triggered(once_id, 34.8)
    df_once = storage.get_price_alerts()
    assert int(df_once[df_once["id"] == once_id].iloc[0]["enabled"]) == 0

    storage.reset_price_alert_cooldown(once_id)
    assert int(storage.get_price_alerts(enabled_only=True)["id"].tolist().count(once_id)) == 1


def test_parse_tencent_realtime_quote_distinguishes_index_and_stock():
    from data.fetcher import parse_tencent_quote_payload

    # 35 段以上标准腾讯返回行（000001.SH 上证指数 vs 000001.SZ 平安银行 vs 510310.SH ETF）
    def _tline(prefix, code, name, now, prev, open_px, pct, high, low, qtime):
        fields = [""] * 36
        fields[0] = "1"
        fields[1] = name
        fields[2] = code
        fields[3] = str(now)
        fields[4] = str(prev)
        fields[5] = str(open_px)
        fields[30] = qtime
        fields[32] = str(pct)
        fields[33] = str(high)
        fields[34] = str(low)
        return f'v_{prefix}{code}="' + "~".join(fields) + '";'

    payload = "\n".join([
        _tline("sh", "000001", "上证指数", 3495.5, 3520.0, 3510.0, -0.70, 3515.0, 3488.0, "20261216103000"),
        _tline("sz", "000001", "平安银行", 11.42, 11.50, 11.48, -0.70, 11.55, 11.38, "20261216103000"),
        _tline("sh", "510310", "沪深300ETF", 3.942, 3.951, 3.945, -0.23, 3.950, 3.925, "20261216103000"),
    ])
    parsed = parse_tencent_quote_payload(
        payload,
        {"sh000001": "000001.SH", "sz000001": "000001.SZ", "sh510310": "510310.SH"},
    )
    assert parsed["000001.SH"]["name"] == "上证指数" and parsed["000001.SH"]["price"] == 3495.5
    assert parsed["000001.SZ"]["name"] == "平安银行" and parsed["000001.SZ"]["price"] == 11.42
    assert parsed["510310.SH"]["price"] == 3.942


def test_import_target_excel_adds_all_stocks_and_backfills_history(monkeypatch, tmp_path):
    storage = _use_temp_db(monkeypatch, tmp_path)
    import services.alert_service as alert_svc
    import services.strategy_recommender as sr

    # 预置 stock_basic，且 600036.SH 已在自选并有老备注 + 70 天数据；其余 3 只均未入自选且无日线
    storage.save_stock_list(pd.DataFrame([
        {"ts_code": "600036.SH", "symbol": "600036", "name": "招商银行", "market": "主板", "list_date": "20020409", "industry": "银行", "is_st": 0, "delist_date": ""},
        {"ts_code": "000708.SZ", "symbol": "000708", "name": "中信特钢", "market": "主板", "list_date": "19970519", "industry": "特种钢", "is_st": 0, "delist_date": ""},
        {"ts_code": "600019.SH", "symbol": "600019", "name": "宝钢股份", "market": "主板", "list_date": "20001212", "industry": "普钢", "is_st": 0, "delist_date": ""},
        {"ts_code": "600585.SH", "symbol": "600585", "name": "海螺水泥", "market": "主板", "list_date": "20020207", "industry": "水泥", "is_st": 0, "delist_date": ""},
    ]))
    today_str = datetime.now().strftime("%Y%m%d")
    dates = pd.bdate_range(end=today_str, periods=70).strftime("%Y%m%d").tolist()
    df_cmb = pd.DataFrame({
        "ts_code": ["600036.SH"] * len(dates),
        "trade_date": dates,
        "open": [40.0] * len(dates),
        "high": [40.5] * len(dates),
        "low": [39.5] * len(dates),
        "close": [40.2] * len(dates),
        "volume": [1000000.0] * len(dates),
        "amount": [40000000.0] * len(dates),
        "pct_chg": [0.1] * len(dates),
        "turnover": [0.5] * len(dates),
        "adj_factor": [1.0] * len(dates),
    })
    storage.save_daily(df_cmb)
    storage.add_to_watchlist("600036.SH", note="既有核心底仓备注", recommended_strategy="⚡ KDJ短线企稳")

    fetched_codes = []

    def _fake_fetch(ts_code, start_date, end_date, **kw):
        fetched_codes.append(ts_code)
        return pd.DataFrame({
            "ts_code": [ts_code] * len(dates),
            "trade_date": dates,
            "open": [10.0] * len(dates),
            "high": [10.2] * len(dates),
            "low": [9.8] * len(dates),
            "close": [10.1] * len(dates),
            "volume": [500000.0] * len(dates),
            "amount": [5000000.0] * len(dates),
            "pct_chg": [0.2] * len(dates),
            "turnover": [0.3] * len(dates),
            "adj_factor": [1.0] * len(dates),
        })

    monkeypatch.setattr(alert_svc, "fetch_instrument_daily", _fake_fetch)
    monkeypatch.setattr(sr, "evaluate_stock_strategy", lambda *a, **kw: {"tag": "↔️ 布林反转 (样本外+5.0%)"})

    summary = alert_svc.import_target_excel(
        _make_sample_excel_bytes(),
        sync_history=True,
        refresh_valuation=False,
    )
    assert summary["alert_count"] == 15  # 5 标的 x 3 档击球区
    assert summary["reserve_saved"] == 1
    assert summary["lessons_saved"] == 1
    assert summary["unresolved"] == []

    # 中信特钢 / 宝钢股份 / 海螺水泥 均已加入自选并拉齐历史行情，指数未加入自选
    wl_df = storage.get_watchlist()
    wl_codes = set(wl_df["ts_code"].tolist())
    assert {"600036.SH", "000708.SZ", "600019.SH", "600585.SH"}.issubset(wl_codes)
    assert "000001.SH" not in wl_codes and "399006.SZ" not in wl_codes
    assert set(["000708.SZ", "600019.SH", "600585.SH"]).issubset(set(fetched_codes))
    assert not storage.get_daily("000708.SZ").empty
    assert not storage.get_daily("600585.SH").empty
    # 招商银行原有备注不受影响
    assert wl_df[wl_df["ts_code"] == "600036.SH"].iloc[0]["note"] == "既有核心底仓备注"
    # 海螺水泥归入备货区且拿到推荐策略标签
    hl_row = wl_df[wl_df["ts_code"] == "600585.SH"].iloc[0]
    assert hl_row["group_name"] == "备货区"
    assert "布林反转" in hl_row["recommended_strategy"]


def test_cross_tier_merge_dedup_and_valuation_enrichment(monkeypatch, tmp_path):
    storage = _use_temp_db(monkeypatch, tmp_path)
    import services.alert_service as alert_svc
    import notifier.push as push_mod

    storage.add_to_watchlist("600036.SH", recommended_strategy="⚡ KDJ短线企稳 (样本外胜率75%/+6.7%)")
    storage.save_valuation_batch([{"ts_code": "600036.SH", "pe_ttm": 6.96, "pb": 0.90, "pe_percentile": 35.0}])
    storage.upsert_investment_note("投资教训", "碰上战争新闻果断减仓避险", note_date="2026.3.3", impact="日亏7k+")
    storage.upsert_price_alert("600036.SH", 38.0, tier="普通击球区", name="招商银行")
    storage.upsert_price_alert("600036.SH", 35.0, tier="深度击球区", name="招商银行")
    storage.upsert_price_alert("000001.SH", 3500.0, tier="普通击球区", name="上证指数")

    # 招商银行 34.80 同时跌破 38.0 与 35.0 -> 应合并为 1 条并选深度击球区为主；上证指数 3550 未触发
    monkeypatch.setattr(alert_svc, "fetch_realtime_quotes", lambda codes, **kw: {
        "600036.SH": {"ts_code": "600036.SH", "name": "招商银行", "price": 34.80, "low": 34.60, "high": 35.40, "pct_chg": -2.8, "quote_time": "103000", "is_realtime": True},
        "000001.SH": {"ts_code": "000001.SH", "name": "上证指数", "price": 3550.0, "low": 3540.0, "high": 3560.0, "pct_chg": 0.2, "quote_time": "103000", "is_realtime": True},
    })

    sent_msgs = []
    monkeypatch.setattr(push_mod, "send_notification", lambda title, content, **kw: sent_msgs.append((title, content)) or True)

    out1 = alert_svc.check_and_notify_price_alerts(use_realtime=True, allow_daily_fallback=False, source_label="盘中5分钟巡检")
    assert out1["triggered_count"] == 1 and out1["pushed"] is True
    assert len(sent_msgs) == 1
    title, body = sent_msgs[0]
    assert "深度击球区" in body and "同步穿破普通击球区" in body
    assert "6.96" in body or "7.0" in body
    assert "KDJ短线企稳" in body
    assert "战争新闻" in body

    # 同日第二次轮询受冷却期 + notify_log 幂等拦截，不会重复推送
    out2 = alert_svc.check_and_notify_price_alerts(use_realtime=True, allow_daily_fallback=False, source_label="盘中5分钟巡检")
    assert out2["triggered_count"] == 0 and len(sent_msgs) == 1


def test_scheduler_registers_5min_price_alert_and_trading_window(monkeypatch, tmp_path):
    import scheduler

    assert scheduler.is_intraday_trading_window(datetime(2026, 12, 16, 9, 30)) is True
    assert scheduler.is_intraday_trading_window(datetime(2026, 12, 16, 11, 31)) is True
    assert scheduler.is_intraday_trading_window(datetime(2026, 12, 16, 12, 15)) is False
    assert scheduler.is_intraday_trading_window(datetime(2026, 12, 16, 14, 55)) is True
    assert scheduler.is_intraday_trading_window(datetime(2026, 12, 19, 10, 0)) is False  # 周六闭市

    added_jobs = []

    class FakeScheduler:
        running = True

        def __init__(self, **kwargs):
            pass

        def add_job(self, fn, trigger=None, id=None, **kwargs):
            added_jobs.append((id, fn, trigger))

        def add_listener(self, *args, **kwargs):
            pass

        def start(self):
            pass

        def shutdown(self, **kwargs):
            pass

    monkeypatch.setattr(scheduler, "LOG_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "BackgroundScheduler", FakeScheduler)
    monkeypatch.setattr(scheduler, "SCHEDULER_ENABLED", True)
    scheduler.start()
    try:
        job_ids = {j[0]: j[2] for j in added_jobs}
        assert "daily_data_update" in job_ids
        assert "price_alert_intraday" in job_ids
        # 5 分钟间隔确认（300 秒）
        assert int(job_ids["price_alert_intraday"].interval.total_seconds()) == 300
    finally:
        scheduler.stop()


def test_get_configured_push_channels(monkeypatch):
    import notifier.push as push_mod

    monkeypatch.setattr(push_mod, "SERVER_CHAN_KEY", "SCT_xxx")
    monkeypatch.setattr(push_mod, "PUSHPLUS_TOKEN", "")
    monkeypatch.setattr(push_mod, "WECOM_WEBHOOK", "")
    monkeypatch.setattr(push_mod, "DINGTALK_WEBHOOK", "")
    monkeypatch.setattr(push_mod, "FEISHU_WEBHOOK", "https://open.feishu.cn/open-apis/bot/v2/hook/abc")
    assert push_mod.get_configured_push_channels() == ["Server酱", "飞书"]


def test_status_board_intraday_hit_index_no_yuan_and_nan_pe_guard(monkeypatch):
    """验证盘中触及状态对齐、指数推送不带货币符号¥、且 PE=NaN 不显示 nan%"""
    import notifier.push as push_mod
    import services.alert_service as alert_svc

    alerts_df = pd.DataFrame([
        {
            "id": 1, "ts_code": "000001.SH", "name": "上证指数",
            "tier": "普通击球区", "condition": "<=", "target_price": 3500.0,
            "enabled": 1, "last_triggered_at": "", "cooldown_days": 3,
        },
        {
            "id": 2, "ts_code": "600036.SH", "name": "招商银行",
            "tier": "止盈警戒", "condition": ">=", "target_price": 45.0,
            "enabled": 1, "last_triggered_at": "", "cooldown_days": 3,
        },
    ])
    # 上证指数现价 3505 但盘中最低 3495 <= 3500 -> 应显示「盘中触及普通击球区」
    quotes = {
        "000001.SH": {"ts_code": "000001.SH", "name": "上证指数", "price": 3505.0, "low": 3495.0, "high": 3520.0, "pct_chg": -0.3, "is_realtime": True},
        "600036.SH": {"ts_code": "600036.SH", "name": "招商银行", "price": 42.3, "low": 42.0, "high": 42.6, "pct_chg": 0.2, "is_realtime": True},
    }
    rows = alert_svc.build_alert_status_rows(alerts_df, quotes)
    by_code = {r["代码"]: r for r in rows}
    assert "盘中触及普通击球区" in by_code["000001.SH"]["状态"]
    assert by_code["600036.SH"]["止盈警戒"] == "45"

    sent = []
    monkeypatch.setattr(push_mod, "send_notification", lambda t, c, **kw: sent.append((t, c)) or True)
    grps = alert_svc.evaluate_price_alerts(alerts_df, quotes)
    push_mod.notify_price_alerts(
        grps,
        val_map={"000001.SH": {"pe_ttm": float("nan"), "pe_percentile": float("nan")}},
    )
    assert len(sent) == 1
    body = sent[0][1]
    assert "¥3505" not in body and "¥3500" not in body
    assert "nan" not in body.lower()


def test_scheduler_update_data_job_calls_run_update_and_scan(monkeypatch):
    """回归验证 scheduler.update_data_job 完整执行加锁更新、估值补齐与扫描通知。"""
    from contextlib import contextmanager
    import scheduler
    import scripts.init_data as init_data
    import data.storage as storage

    calls = []

    @contextmanager
    def _fake_lock(**kw):
        calls.append("lock")
        yield True

    monkeypatch.setattr(scheduler, "is_trading_weekday", lambda *a, **kw: True)
    monkeypatch.setattr(scheduler, "_has_today_market_data", lambda *a, **kw: True)
    monkeypatch.setattr(storage, "update_lock", _fake_lock)
    monkeypatch.setattr(init_data, "run_update", lambda **kw: calls.append(("run_update", kw)))
    monkeypatch.setattr(scheduler, "scan_and_notify", lambda **kw: calls.append("scan_and_notify"))

    import services.valuation_service as vs
    import services.strategy_recommender as sr
    monkeypatch.setattr(vs, "refresh_watchlist_valuations_if_stale", lambda **kw: 0)
    monkeypatch.setattr(sr, "batch_update_watchlist_recommendations", lambda **kw: 0)

    scheduler.update_data_job()
    assert "lock" in calls
    assert any(isinstance(c, tuple) and c[0] == "run_update" for c in calls)
    assert "scan_and_notify" in calls


def test_status_board_cooldown_only_marks_when_all_hit_tiers_cooled():
    """浅档已冷却但当日深档新命中时，看板不应误标为(冷却中)。"""
    from datetime import datetime
    from core.config import beijing_now
    import services.alert_service as alert_svc

    now = datetime(2026, 12, 16, 14, 0, 0)
    alerts_df = pd.DataFrame([
        {
            "id": 1, "ts_code": "600036.SH", "name": "招商银行",
            "tier": "普通击球区", "condition": "<=", "target_price": 43.0,
            "enabled": 1, "last_triggered_at": "2026-12-16T10:00:00", "cooldown_days": 3,
        },
        {
            "id": 2, "ts_code": "600036.SH", "name": "招商银行",
            "tier": "深度击球区", "condition": "<=", "target_price": 41.0,
            "enabled": 1, "last_triggered_at": "", "cooldown_days": 3,
        },
    ])
    quotes_deep = {
        "600036.SH": {"ts_code": "600036.SH", "name": "招商银行", "price": 40.8, "low": 40.8, "high": 43.2, "pct_chg": -3.1, "is_realtime": True},
    }
    rows = alert_svc.build_alert_status_rows(alerts_df, quotes_deep, now_dt=now)
    assert rows[0]["状态"] == "🎯 已进入深度击球区"

    quotes_shallow = {
        "600036.SH": {"ts_code": "600036.SH", "name": "招商银行", "price": 42.5, "low": 42.5, "high": 43.2, "pct_chg": -1.2, "is_realtime": True},
    }
    rows2 = alert_svc.build_alert_status_rows(alerts_df, quotes_shallow, now_dt=now)
    assert rows2[0]["状态"] == "🎯 已进入普通击球区 (冷却中)"


def test_check_and_notify_skips_stale_holiday_quote_when_require_today(monkeypatch, tmp_path):
    """盘中巡检开启 require_today_quote=True 时，应忽略法定节假日返回的前交易日陈旧盘口。"""
    from datetime import datetime
    from core.config import beijing_now
    import services.alert_service as alert_svc
    import notifier.push as push_mod

    storage = _use_temp_db(monkeypatch, tmp_path, filename="holiday_guard.db")
    storage.upsert_price_alert("600036.SH", 43.0, tier="普通击球区", name="招商银行")

    monkeypatch.setattr(
        alert_svc,
        "fetch_realtime_quotes",
        lambda codes: {
            "600036.SH": {
                "ts_code": "600036.SH", "name": "招商银行", "price": 42.0, "low": 42.0, "high": 43.1,
                "pct_chg": -1.0, "quote_time": "20200101150000", "is_realtime": True,
            }
        },
    )
    pushed_calls = []
    monkeypatch.setattr(push_mod, "notify_price_alerts", lambda groups, **kw: pushed_calls.append(groups) or True)

    out_stale = alert_svc.check_and_notify_price_alerts(
        use_realtime=True, allow_daily_fallback=False, require_today_quote=True,
    )
    assert out_stale["triggered_count"] == 0
    assert pushed_calls == []

    today_qt = beijing_now().strftime("%Y%m%d") + "100500"
    monkeypatch.setattr(
        alert_svc,
        "fetch_realtime_quotes",
        lambda codes: {
            "600036.SH": {
                "ts_code": "600036.SH", "name": "招商银行", "price": 42.0, "low": 42.0, "high": 43.1,
                "pct_chg": -1.0, "quote_time": today_qt, "is_realtime": True,
            }
        },
    )
    out_fresh = alert_svc.check_and_notify_price_alerts(
        use_realtime=True, allow_daily_fallback=False, require_today_quote=True,
    )
    assert out_fresh["triggered_count"] == 1
    assert out_fresh["pushed"] is True


def test_fetch_realtime_quotes_retries_once_on_transient_error(monkeypatch):
    """验证腾讯实时行情抓取遇到瞬时断连时会自动重试 1 次并成功返回盘口。"""
    import requests
    import data.fetcher as fetcher

    calls = {"n": 0}
    sample_body = (
        'v_sh600036="1~招商银行~600036~42.10~42.30~42.20~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~20261216145000~-0.20~-0.47~42.49~42.09~";\n'
    ).encode("gbk")

    class _OkResp:
        status_code = 200
        content = sample_body

    def _flaky_get(url, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise requests.ConnectionError("transient reset")
        return _OkResp()

    monkeypatch.setattr(requests, "get", _flaky_get)
    q = fetcher.fetch_realtime_quotes(["600036.SH"])
    assert calls["n"] == 2
    assert "600036.SH" in q
    assert q["600036.SH"]["price"] == 42.10


def test_linux_posix_scheduler_status_and_beijing_now(monkeypatch):
    """验证 Linux (posix) 环境下不调用 Windows schtasks 且北京时间工具稳定返回 naive datetime。"""
    import app.st_utils as su
    from core.config import beijing_now

    bn = beijing_now()
    assert bn.tzinfo is None and 2020 <= bn.year <= 2100

    monkeypatch.setattr(su, "_is_windows", lambda: False)
    monkeypatch.setattr(
        su.subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Linux 不应调用 schtasks")),
    )
    import scheduler.service as sched_svc
    monkeypatch.setattr(sched_svc, "read_heartbeat", lambda: None)
    import scheduler
    monkeypatch.setattr(scheduler, "get_status", lambda: {"running": False, "jobs": []})
    cap = su.get_scheduler_status_caption()
    assert "调度服务未运行" in cap or "已禁用" in cap


def test_run_update_refreshes_today_intraday_bar_after_close(monkeypatch, tmp_path):
    """回归：盘中已写入今日未收盘快照时，增量更新自选股不得因 latest==today 而跳过收盘覆写。"""
    from datetime import timedelta
    from core.config import beijing_now
    import scripts.init_data as init_data

    storage = _use_temp_db(monkeypatch, tmp_path, filename="refresh_today.db")
    today_ymd = beijing_now().strftime("%Y%m%d")
    prev_ymd = (beijing_now() - timedelta(days=1)).strftime("%Y%m%d")

    storage.save_stock_list(pd.DataFrame([{
        "ts_code": "000708.SZ", "symbol": "000708", "name": "中信特钢",
        "industry": "特钢", "market": "主板", "list_date": "19970326", "is_st": 0, "delist_date": "",
    }]))
    storage.add_to_watchlist("000708.SZ")
    storage.save_daily(pd.DataFrame([
        {"ts_code": "000708.SZ", "trade_date": prev_ymd, "open": 12.40, "high": 12.67, "low": 12.37, "close": 12.60, "volume": 22_000_000.0, "amount": 2.7e8, "pct_chg": 1.37},
        {"ts_code": "000708.SZ", "trade_date": today_ymd, "open": 12.56, "high": 12.68, "low": 12.55, "close": 12.64, "volume": 5_725_500.0, "amount": 7.2e7, "pct_chg": 0.32},
    ]))

    monkeypatch.setattr("time.sleep", lambda *a: None)
    monkeypatch.setattr(init_data, "update_all_indices", lambda *a, **kw: 0)
    monkeypatch.setattr(init_data, "fetch_etf_list", lambda: pd.DataFrame())
    monkeypatch.setattr(
        init_data,
        "fetch_instrument_daily",
        lambda tc, s, e, **kw: pd.DataFrame([
            {"ts_code": tc, "trade_date": prev_ymd, "open": 12.40, "high": 12.67, "low": 12.37, "close": 12.60, "volume": 22_000_000.0, "amount": 2.7e8, "pct_chg": 1.37},
            {"ts_code": tc, "trade_date": today_ymd, "open": 12.56, "high": 12.68, "low": 12.55, "close": 12.61, "volume": 14_267_300.0, "amount": 1.8e8, "pct_chg": 0.08},
        ]),
    )

    init_data.run_update(days=5, watchlist=True)
    df_out = storage.get_daily("000708.SZ")
    today_row = df_out[df_out["trade_date"] == today_ymd].iloc[0]
    assert float(today_row["close"]) == 12.61
    assert float(today_row["volume"]) == 14_267_300.0


def test_check_split_anomaly_ignores_today_intraday_drift(monkeypatch, tmp_path):
    """验证今日盘中价位与收盘价正常波动不会被误判为前复权基准迁移。"""
    from datetime import timedelta
    from core.config import beijing_now

    storage = _use_temp_db(monkeypatch, tmp_path, filename="intraday_split_guard.db")
    today_ymd = beijing_now().strftime("%Y%m%d")
    prev_ymd = (beijing_now() - timedelta(days=1)).strftime("%Y%m%d")

    storage.save_daily(pd.DataFrame([
        {"ts_code": "000708.SZ", "trade_date": prev_ymd, "open": 12.50, "high": 12.70, "low": 12.40, "close": 12.60, "volume": 1e7, "amount": 1.2e8, "pct_chg": 0.5},
        {"ts_code": "000708.SZ", "trade_date": today_ymd, "open": 12.60, "high": 12.80, "low": 12.50, "close": 12.64, "volume": 5e6, "amount": 6e7, "pct_chg": 0.32},
    ]))
    settled_df = pd.DataFrame([
        {"ts_code": "000708.SZ", "trade_date": prev_ymd, "open": 12.50, "high": 12.70, "low": 12.40, "close": 12.60, "volume": 1e7, "amount": 1.2e8, "pct_chg": 0.5},
        {"ts_code": "000708.SZ", "trade_date": today_ymd, "open": 12.60, "high": 12.80, "low": 11.95, "close": 12.00, "volume": 2e7, "amount": 2.4e8, "pct_chg": -4.76},
    ])
    assert storage.check_split_dividend_anomaly("000708.SZ", settled_df) is False


def test_run_update_retries_when_today_fallback_returns_yesterday(monkeypatch, tmp_path):
    """当库内已有今日盘中快照且首轮降级只抓到昨日数据时，lag_targets 必须触发重试补回今日终值。"""
    from datetime import timedelta
    from core.config import beijing_now
    import scripts.init_data as init_data

    storage = _use_temp_db(monkeypatch, tmp_path, filename="lag_today_fallback.db")
    today_ymd = beijing_now().strftime("%Y%m%d")
    prev_ymd = (beijing_now() - timedelta(days=1)).strftime("%Y%m%d")

    storage.save_stock_list(pd.DataFrame([
        {"ts_code": "000708.SZ", "symbol": "000708", "name": "中信特钢", "industry": "特钢", "market": "主板", "list_date": "19970326", "is_st": 0, "delist_date": ""},
        {"ts_code": "600036.SH", "symbol": "600036", "name": "招商银行", "industry": "银行", "market": "主板", "list_date": "20020409", "is_st": 0, "delist_date": ""},
    ]))
    storage.add_to_watchlist("000708.SZ")
    storage.add_to_watchlist("600036.SH")
    storage.save_daily(pd.DataFrame([
        {"ts_code": "000708.SZ", "trade_date": today_ymd, "open": 12.56, "high": 12.68, "low": 12.55, "close": 12.61, "volume": 1.4e7, "amount": 1.8e8, "pct_chg": 0.08},
        {"ts_code": "600036.SH", "trade_date": today_ymd, "open": 42.30, "high": 42.49, "low": 42.20, "close": 42.36, "volume": 2.8e7, "amount": 1.2e9, "pct_chg": 0.14},
    ]))

    monkeypatch.setattr("time.sleep", lambda *a: None)
    monkeypatch.setattr(init_data, "update_all_indices", lambda *a, **kw: 0)
    monkeypatch.setattr(init_data, "fetch_etf_list", lambda: pd.DataFrame())
    monkeypatch.setattr(init_data, "check_split_dividend_anomaly", lambda *a, **kw: False)
    monkeypatch.setattr(init_data, "align_volume_unit", lambda tc, df: df)

    calls = {"600036.SH": 0}

    def _fake_fetch(tc, s, e, skip_tickflow=False):
        if tc == "000708.SZ":
            return pd.DataFrame([{"ts_code": tc, "trade_date": today_ymd, "open": 12.56, "high": 12.68, "low": 12.55, "close": 12.61, "volume": 1.4e7, "amount": 1.8e8, "pct_chg": 0.08}])
        calls["600036.SH"] += 1
        # 首轮与 skip_tickflow 均模拟只返回昨日；终轮恢复 TickFlow 返回今日收盘 42.11
        if calls["600036.SH"] <= 2:
            return pd.DataFrame([{"ts_code": tc, "trade_date": prev_ymd, "open": 42.1, "high": 42.5, "low": 42.0, "close": 42.30, "volume": 7.1e7, "amount": 3.0e9, "pct_chg": 0.1}])
        return pd.DataFrame([{"ts_code": tc, "trade_date": today_ymd, "open": 42.3, "high": 42.49, "low": 42.09, "close": 42.11, "volume": 5.5e7, "amount": 2.3e9, "pct_chg": -0.45}])

    monkeypatch.setattr(init_data, "fetch_instrument_daily", _fake_fetch)
    init_data.run_update(days=5, watchlist=True)
    df_cmb = storage.get_daily("600036.SH")
    row_today = df_cmb[df_cmb["trade_date"] == today_ymd].iloc[0]
    assert float(row_today["close"]) == 42.11
    assert calls["600036.SH"] == 3


def test_save_daily_preserves_3_decimals_for_etf_and_2_for_stock(monkeypatch, tmp_path):
    """验证 daily_price 落库时 ETF 保留 3 位小数（如 3.958），个股保持 2 位小数。"""
    storage = _use_temp_db(monkeypatch, tmp_path, filename="etf_3dec.db")
    storage.save_daily(pd.DataFrame([
        {"ts_code": "510310.SH", "trade_date": "20261216", "open": 3.942, "high": 3.976, "low": 3.925, "close": 3.958, "volume": 2.6e8, "amount": 1.0e9, "pct_chg": 0.18},
        {"ts_code": "000708.SZ", "trade_date": "20261216", "open": 12.564, "high": 12.681, "low": 12.552, "close": 12.614, "volume": 1.4e7, "amount": 1.8e8, "pct_chg": 0.08},
    ]))
    df_etf = storage.get_daily("510310.SH")
    df_stk = storage.get_daily("000708.SZ")
    assert float(df_etf.iloc[0]["close"]) == 3.958
    assert float(df_etf.iloc[0]["open"]) == 3.942
    assert float(df_stk.iloc[0]["close"]) == 12.61


def test_scheduler_daily_update_cron_skips_weekends(monkeypatch, tmp_path):
    """验证 daily_data_update CronTrigger 仅在周一至周五触发，自动跳过周六周日。"""
    from datetime import datetime, timezone, timedelta
    import scheduler

    added_jobs = []

    class FakeScheduler:
        running = True

        def __init__(self, **kwargs):
            pass

        def add_job(self, fn, trigger=None, id=None, **kwargs):
            added_jobs.append((id, fn, trigger))

        def add_listener(self, *args, **kwargs):
            pass

        def start(self):
            pass

        def shutdown(self, **kwargs):
            pass

    monkeypatch.setattr(scheduler, "LOG_DIR", tmp_path)
    monkeypatch.setattr(scheduler, "BackgroundScheduler", FakeScheduler)
    monkeypatch.setattr(scheduler, "SCHEDULER_ENABLED", True)
    monkeypatch.setattr(scheduler, "SCHEDULER_HOUR", 15)
    monkeypatch.setattr(scheduler, "SCHEDULER_MINUTE", 10)
    scheduler.start()
    try:
        triggers = {jid: trig for jid, _, trig in added_jobs}
        trig = triggers["daily_data_update"]
        cst = timezone(timedelta(hours=8))
        # 周五 16:00 之后的下一次触发必须跳过周六 12-19 与周日 12-20，落在周一 12-21 15:10
        fri_after = datetime(2026, 12, 18, 16, 0, tzinfo=cst)
        next_fire = trig.get_next_fire_time(None, fri_after)
        assert next_fire is not None
        assert (next_fire.year, next_fire.month, next_fire.day, next_fire.hour, next_fire.minute) == (2026, 12, 21, 15, 10)
    finally:
        scheduler.stop()


def test_scheduler_skips_weekend_and_holiday_and_passes_require_today_quote(monkeypatch, tmp_path):
    """验证周六日直接拦截、工作日法定节假日无当日新行情时跳过扫描推送、交易日盘后兜底开启 require_today_quote。"""
    from contextlib import contextmanager
    from datetime import datetime, timezone, timedelta
    import scheduler
    import scripts.init_data as init_data
    import services.alert_service as alert_svc
    import notifier.push as push_mod

    storage = _use_temp_db(monkeypatch, tmp_path, filename="holiday_guard.db")
    # 库内只有周五 20261218 收盘数据
    storage.save_index_daily(pd.DataFrame([
        {"ts_code": "000001.SH", "trade_date": "20261218", "open": 3300, "high": 3310, "low": 3290, "close": 3305, "volume": 1e9, "amount": 1e11, "pct_chg": 0.1},
    ]))

    cst = timezone(timedelta(hours=8))
    calls = {"run_update": 0, "notify_pos": 0, "price_alert_kwargs": []}

    @contextmanager
    def _fake_lock(**kw):
        yield True

    monkeypatch.setattr(storage, "update_lock", _fake_lock)
    monkeypatch.setattr(init_data, "run_update", lambda **kw: calls.__setitem__("run_update", calls["run_update"] + 1))
    monkeypatch.setattr(push_mod, "notify_position_summary", lambda: calls.__setitem__("notify_pos", calls["notify_pos"] + 1) or False)
    monkeypatch.setattr(
        alert_svc,
        "check_and_notify_price_alerts",
        lambda **kw: calls["price_alert_kwargs"].append(kw) or {"triggered_count": 0, "pushed": False},
    )
    import services.valuation_service as vs
    import services.strategy_recommender as sr
    monkeypatch.setattr(vs, "refresh_watchlist_valuations_if_stale", lambda **kw: 0)
    monkeypatch.setattr(sr, "batch_update_watchlist_recommendations", lambda **kw: 0)

    # 1. 周六 2026-12-19 & 周日 2026-12-20：既不更新也不扫描推送
    for day in (19, 20):
        monkeypatch.setattr(scheduler, "beijing_now", lambda d=day: datetime(2026, 12, d, 15, 10, tzinfo=cst))
        scheduler.update_data_job()
        scheduler.scan_and_notify()
    assert calls["run_update"] == 0
    assert calls["notify_pos"] == 0
    assert calls["price_alert_kwargs"] == []

    # 2. 工作日（周一 2026-12-21）但遇法定节假日休市（库内最新仍为 20261218 < 20261221）：
    # update_data_job 只拉取确认无新数据后即停止，绝不推送；scan_and_notify 直接跳过
    monkeypatch.setattr(scheduler, "beijing_now", lambda: datetime(2026, 12, 21, 15, 10, tzinfo=cst))
    scheduler.update_data_job()
    scheduler.scan_and_notify()
    assert calls["run_update"] == 1
    assert calls["notify_pos"] == 0
    assert calls["price_alert_kwargs"] == []

    # 3. 正常开市交易日（周一 2026-12-21 写入当日 K 线后）：完整推送且盘后兜底传 require_today_quote=True
    storage.save_index_daily(pd.DataFrame([
        {"ts_code": "000001.SH", "trade_date": "20261221", "open": 3305, "high": 3320, "low": 3300, "close": 3315, "volume": 1e9, "amount": 1e11, "pct_chg": 0.3},
    ]))
    scheduler.update_data_job()
    assert calls["run_update"] == 2
    assert calls["notify_pos"] == 1
    assert len(calls["price_alert_kwargs"]) == 1
    assert calls["price_alert_kwargs"][0]["require_today_quote"] is True

    # 4. 手动 force=True 在周末仍可强制执行
    monkeypatch.setattr(scheduler, "beijing_now", lambda: datetime(2026, 12, 19, 15, 10, tzinfo=cst))
    scheduler.scan_and_notify(force=True)
    assert calls["notify_pos"] == 2
    assert calls["price_alert_kwargs"][1]["require_today_quote"] is False
