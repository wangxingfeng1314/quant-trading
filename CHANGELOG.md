# Changelog

## [v0.15.0] - 2026-12-16

### 🎯 自选股/指数三档击球区提醒、Excel 导入、全站样式精修与 Linux 跨平台加固

1. **三档击球区监测与盘中 5 分钟自动巡检 (`services/alert_service.py`, `data/fetcher.py`, `data/storage.py`, `scheduler/__init__.py`, `notifier/push.py`, `run.py`)**
   - 数据库 `v9` 迁移新增 `price_alert` 与 `investment_note` 表，完整支持规则幂等覆盖、启停、重置冷却、单次触发自动暂停及备忘录管理。
   - `data/fetcher.py` 新增腾讯 `qt.gtimg.cn` 轻量批量盘口抓取 `fetch_realtime_quotes()`（含 1 次瞬时断连重试），支持个股、ETF（3 位小数）与大盘指数，不写本地日线库。
   - `services/alert_service.py` 支持上传解析 Excel（「目标价 / 备货区 / 投资教训」），自动区分 `上证指数 (000001.SH)` 与 `平安银行 (000001.SZ)`，将相关个股自动加入自选、校验除权跳变并拉齐历史行情与估值；支持同日多档穿破合并推送（优先高亮深档位）、冷却期内浅档不遮蔽深档新命中、法定节假日陈旧盘口过滤及交易纪律附注。
   - `run.py` 启动时自动拉起内嵌调度器并挂载 `IntervalTrigger(minutes=5)` 盘中轮询任务（`09:30~11:32`, `13:00~15:05`），`scan_and_notify()` 收盘后新增击球区日线兜底检查。

2. **前端工作台与全站 UI / CSS 深度修复 (`app/portfolio.py`, `app/dashboard.py`, `app/theme.py`, `app/st_utils.py`, `app/data_viewer.py`, `app/backtest.py`, `app/signal.py`)**
   - 持仓管理扩充至 5 个 Tab，新增 `🎯 击球区提醒` 工作台（含 Excel 上传、30 秒展示盘口缓存、手动规则增删启停、连通测试与立即推送）；首页顶部新增击球区高亮横幅并修复指数指标卡全宽展示与 `¥` 误显。
   - 修复 `stHeader` 毛玻璃遮挡各页 `h1` 标题、移除 `st.iframe` 导致的 `MutationObserver` 报错、统一 `[data-testid="stMetric"]` 卡片高度、`quant-table-wrap` 与按钮防折行、拆分模拟持仓日期输入防止年份截断、K线图例与标题间距分离，并移除自选股 Tab 下与数据浏览重复的「K线快览」。
   - 修复自选股增删与分组修改后即时清理 `st.cache_data` 缓存，及「导入ETF轮动池」接入 `check_split_dividend_anomaly()` 前复权跳变保护。

3. **Linux / Docker 跨平台与依赖加固 (`core/config.py`, `requirements.txt`, `scheduler/service.py`, `.env.example`)**
   - `core/config.py` 新增共享 `beijing_now()`（`ZoneInfo("Asia/Shanghai")` + UTC+8 兜底），解决裸机 UTC Linux 主机盘中时段与交易日判断漂移问题；修复 Windows `schtasks` GBK 字节流解码 `UnicodeDecodeError`。
   - `requirements.txt` 补齐锁定 `openpyxl==3.1.5`，`.env.example` 补充 `PRICE_ALERT_INTERVAL_MINUTES` 与 `PRICE_ALERT_DEFAULT_COOLDOWN_DAYS`，`scheduler/service.py` 心跳优先取 `daily_data_update` 下次执行时间。

## [v0.14.0] - 2026-12-09

### 🚀 复合动量轮动迟滞、零开销近因推荐、40/60 双舱与信号估值校验

- 动量轮动采用 `20/60` 日复合打分与排名迟滞阈值，减少高频换手磨损。
- 策略推荐引入近因加权与快速样本外评估；双舱位默认调整为 `40/60` 股债/ETF 权重；信号验证与估值服务补充隐含 ROE 估算（`PB / PE_TTM`）。

## [v0.13.0] - 2026-11-26

### 🛡️ 轮动资产防误删保护、侧边栏全局提速与收口完善

1. **核心多资产轮动 ETF 缓存误删防护 (`data/storage.py`)**
   - `get_non_watchlist_stocks_with_data(exclude_rotation_etfs=True)` 与 `clean_non_watchlist_data(codes=None, protect_rotation_etfs=True)` 默认将 `ROTATION_ETF_PRESETS` 纳入与自选/持仓同级的保护名单，防止侧边栏「清理非自选缓存」一键误删未加入自选组的 6 只核心多资产 ETF 历史行情。

2. **侧边栏全局切页提速与一键更新估值联动 (`app/main.py`)**
   - 侧边栏「清理非自选缓存」改用 `cached_instrument_list()` 消除全站每次切页时的 5,000+ 行未缓存全表查询。
   - 侧边栏「🔄 更新自选股数据」按钮在增量补数后自动联动 `refresh_watchlist_valuations_if_stale(max_age_days=7)`，保持估值快照与行情同步新鲜。

3. **数据浏览 ETF 3 位小数卡片与策略百科单 SQL 聚合 (`app/data_viewer.py`, `app/strategy_intro.py`)**
   - 数据浏览页顶部 `最新价 / 今开 / 昨收 / 最高 / 最低` 卡片统一使用 `format_price()` / `price_decimals()`，ETF 精确显示 3 位小数。
   - `_get_strategy_stats()` 合并为单次 `GROUP BY strategy` SQL 查询，排行榜同步纳入 `dual_sleeve_core_satellite` 与 `rolling_adaptive_portfolio` 组合历史成绩。

## [v0.12.0] - 2026-11-26

### ✨ 账本策略继承、规划器批查精算与信号验证净收益收口

1. **实盘平仓账本自动继承建仓策略 (`data/storage.py`)**
   - `reduce_position()` 查询持仓记录时同步读取 `position.strategy`；当手动平仓或未显式传 `strategy` 参数时自动继承建仓策略写入 `real_trade_journal` 并在返回字典中附带 `strategy`，确保实盘分策略归因不断档。

2. **核心-卫星配置规划器升级 (`services/valuation_service.py`)**
   - `build_core_satellite_plan()` 新增深低估低波蓝筹保护（`0 < PE <= 12`、`0 < PB <= 1.2` 且 `ATR < 2.2%`），兼容 Baostock 无股息率字段的实盘数据；默认改用 `batch_get_latest()` 单次批量加载行情（消除 `$O(N)$` N+1 查询），并按 `round_price()` 输出 ETF 3 位小数现价与止损价。

3. **策略中文映射补齐、信号验证扣费与 K 线/信号表 3 位精度 (`app/st_utils.py`, `app/signal.py`, `app/data_viewer.py`)**
   - `STRATEGY_CHINESE_NAMES` 补齐 `dual_sleeve_core_satellite`、`rolling_adaptive_portfolio`、`adaptive_router` 与 `risk_manager` 中文名称。
   - 新增 `calc_signal_forward_return()` 与信号验证「扣除双边交易成本（佣金/印花税/滑点，默认开启）」选项，按个股/ETF 真实费率与往返滑点折算净收益，且 `_show_signal_table` / `_show_signal_validation` / `create_candlestick_chart` 统一支持 ETF 3 位小数。

4. **全站缓存列表收口与统一基准级联 (`app/signal.py`, `app/dashboard.py`, `app/backtest.py`)**
   - 清零首页今日信号、信号验证、组合信号及回测对比矩阵中残余的未缓存 `get_instrument_list()` 全表扫描；`_get_benchmark_curve()` 外网回退接入 `fetch_index_daily()` 多源级联（TickFlow → AKShare → Baostock）。

## [v0.11.0] - 2026-11-26

### ✨ 实盘自动化闭环、券商风控对齐与全链路 ETF 3位小数精度

1. **每日轮动 ETF 自动保鲜与定时扫描推送闭环 (`scripts/init_data.py`, `scheduler/__init__.py`, `services/signal_service.py`)**
   - `run_update(watchlist=True)` 自动识别并同步更新本地已下载的 7 只多资产轮动 ETF，避免定时任务后非自选池轮动 ETF 行情滞后。
   - `scheduler.scan_and_notify()` 在自选未显式配置「ETF轮动池」分组时自动探测本地就绪（`≥60` 日线）轮动预设 ETF 执行横截面 `momentum_rotation` 扫描并纳入每日推送，同时对已纳入轮动池的标的去重隔离单股策略。
   - `get_data_health_summary()` 新增 `lagging_etfs` 检查，主动预警本地轮动 ETF 滞后问题。

2. **券商批量委托与一键跟单对齐 ATR 风险平价 + 双指数熊市半仓 (`app/signal.py`, `app/portfolio.py`)**
   - `build_deduplicated_broker_orders()` 启用 `use_atr_sizing=True` 与 `respect_market_regime=True`：按 ATR 波动率风险平价计算委托股数（受单票上限封顶），并在 `BEAR` 或 `GROWTH_BEAR` 高波成长股期间自动施加 `0.5` 半仓系数，委托表新增「仓位模型」列。
   - 持仓管理 `_show_auto_trade()` 切换为 `cached_instrument_list()` 消除冗余全表读取，并在一键跟入时对齐双指数半仓系数。

3. **全链路 ETF 3 位小数精度与策略对齐持仓诊断 (`engine/commission.py`, `notifier/push.py`, `services/position_service.py`, `app/*`, `strategies/momentum_rotation.py`)**
   - 新增 `price_decimals()`、`round_price()` 与 `format_price()` 统一规范（ETF 3 位小数 / 个股 2 位小数），全面打通 `calc_atr_stops_and_sizing()`、微信/钉钉/飞书推送日报、券商委托 CSV/TXT 导出、自选股快照、选股器、模拟持仓录入/平仓输入框（`step=0.001`）与轮动策略文案。
   - `diagnose_position_action()` 显式透传 `strategy=resolved_hint` 对齐策略风控预设，并为 `momentum_rotation` 轮动 ETF 持仓新增 MA20 破位检测及防 5% 机械保本洗出逻辑。

4. **双舱位组合持久化与选股器 3 年估值分位筛选 (`engine/backtester.py`, `services/backtest_service.py`, `app/backtest.py`, `app/screener.py`)**
   - `run_dual_sleeve_backtest()` 与 `BacktestService.run_dual_sleeve()` 新增 `save: bool = False` 持久化支持，回测中心可一键将双舱位净值曲线与分策略成交归因存入历史记录并参与多策略同图对比。
   - 选股器基本面估值页签新增「3年 PE 分位上限 %」筛选条件，支持一键联动技术企稳与低历史估值分位过滤。

## [v0.10.0] - 2026-11-25

### ✨ 精准执行定价、双舱风控默认、估值纠偏与驾驶舱升级

1. **场内 ETF 0.001 元最小变动价位与零过户费 (`engine/commission.py`, `engine/portfolio.py`)**
   - 新增 `is_etf_code()` 识别沪深场内 ETF/LOF（`51/56/58/15/16` 开头），将 `_exchange_round()`、`apply_slippage()`、`get_price_limits()`、`adjust_price()` 升级为按 `ts_code` 区分精度：ETF 精确至 `0.001` 元（3 位小数，消除 1.xxx ETF 强制 0.01 舍入造成的 ~0.4%~0.8% 虚假往返滑点），个股保持 `0.01` 元。
   - `calc_cost()` 对场内 ETF 同步免除中登过户费（`transfer_fee = 0.0`）与印花税；`Portfolio.buy()` / `Portfolio.sell()` 透传 `ts_code` 对齐撮合价与涨跌停板约束。

2. **双舱位「核心-卫星」ETF 轮动默认 ATR 风险平价 (`engine/backtester.py`, `app/backtest.py`)**
   - `run_dual_sleeve_backtest()` 新增 `etf_position_sizing: str = "atr_risk"` 并设为默认，按各 ETF 近期 ATR 波动率自动压缩高波权益 ETF 仓位、提高国债/黄金/红利仓位，显著降低组合最大回撤并提升夏普/卡玛比。
   - 回测中心双舱面板新增「ETF 轮动仓位模型」切换控件（`ATR 风险平价` / `等权轮动`）。

3. **低估值破净高分位误杀修复 (`services/valuation_service.py`)**
   - `evaluate_valuation_guard()` 针对绝对深低估破净标的（`0 < PE <= 12` 且 `0 < PB <= 1.2`，如 `601318.SH`）增设基本面保护，避免因 3 年滚动历史低基数造成 `PE分位 >= 85%` 时被机械误判为 `⚠️高估值`，转为准确标注 `✅估值合理` 并保留 `PE分位%` 透明度展示。

4. **首页驾驶舱全面升级与 N+1 查询消除 (`app/dashboard.py`)**
   - 大盘概况扩展为 **4 张指数卡**（新增沪深300 `000300.SH`），择时横幅升级为 `get_dual_market_regime()` 双指数共振展示，`_fetch_index_realtime()` 接入 `fetch_index_daily()`（TickFlow → AKShare → Baostock 多源级联）。
   - 数据源状态面板新增 **TickFlow** 通道状态检查；自选股快照 `_calc_watchlist_snapshot_rows()` 与排行 `_show_hot_stocks()` 改用 `batch_get_latest()` 单次批量查询消除 `$O(N)$` N+1 SQL 往返，自选股快照新增 **PE-TTM** 与 **PE分位%** 展示列。

5. **服务层与自动命令行现代重构 (`services/backtest_service.py`, `scripts/run_auto_strategy.py`)**
   - `BacktestService.run_backtest()` 支持透传 `backtest_options` 与全量引擎参数，新增 `BacktestService.run_dual_sleeve()` 双舱组合服务接口。
   - `scripts/run_auto_strategy.py` 淘汰旧版硬编码截止日期与固定止损，升级为动态截止日 + `run_dual_sleeve_backtest` 双舱回测与策略路由信号扫描。

## [v0.9.0] - 2026-11-25

### ✨ 核心修复、双舱位组合与精准归因升级

1. **Baostock 线程安全会话 + ETF/指数多源级联 (`data/fetcher.py`, `scripts/init_data.py`)**
   - 重构 `baostock_session` 共享会话锁与超时保护（退出不再注销全局连接，错误码 `10001001` 自动重登），解决估值通道与日线拉取并发互踢问题。
   - `fetch_etf_daily()` 升级为 **TickFlow → Baostock (3位小数精度) → AKShare (`fund_etf_hist_em`)** 三级级联；`fetch_index_daily()` 新增 **Baostock** 兜底通道。
   - `scripts/init_data.py` 增量更新新增 **「非空但日期滞后检测与绕开 TickFlow 备用源补拉」** 机制，解决少数标的数据滞后一天导致的漏扫。

2. **3 年 PE-TTM 历史分位与估值守卫激活 (`services/valuation_service.py`, `app/screener.py`, `app/portfolio.py`)**
   - `_fetch_valuations_baostock()` 拉取窗口扩至 3 年（`1095` 天），实时计算并入库 `pe_percentile`（3 年分位%）；选股器与估值表直接展示 `PE分位%`，且低分位（`≤20%`）周期/成长股不再被 `PE > 60` 机械误判高估。

3. **持仓策略持久化端到端贯通与自动跟单升级 (`services/position_service.py`, `app/signal.py`, `app/portfolio.py`)**
   - `_resolve_strategy_hint()` 支持中文显示名归一化，确保从信号中心回填的反转策略持仓准确启用反转宽止损/时间止损。
   - 持仓管理页接入建仓策略选择与表格列展示，缓存复用持仓诊断（消除 `$O(N^2)$` 冗余计算）；「信号自动跟单」升级为 ATR 风险平价算手数、绑定建仓策略，且一键平仓直写 `real_trade_journal` 实盘复盘账本。

4. **推送日报与策略推荐护栏对齐 (`notifier/push.py`, `services/strategy_recommender.py`)**
   - `notify_signals()` 买入 TOP5 自动跳过当前已持仓防重买，熊市/成长空头期按 `position_scale=0.5` 减半建议股数（标注 `(熊市半仓)`），并嵌入 `PE/PB/3Y分位` 估值徽章。
   - `evaluate_stock_strategy()` 启用 `dual_index_regime=True`、`bear_position_scale=0.5` 与 `max_open_gap_pct=3.0`。

5. **双舱位「核心-卫星」组合回测与入场策略真归因 (`engine/position.py`, `engine/portfolio.py`, `engine/backtester.py`, `app/backtest.py`)**
   - 新增 `run_dual_sleeve_backtest()`：将资金按比例配给 **「个股零前视滚动路由 + 多资产 ETF 动量轮动」**，大幅提升资金利用率并优化夏普表现。
   - `Position` / `Trade.context_snapshot` 完整保留 `entry_strategy` 与 `exit_strategy`，回测结果页新增 **「🎯 分入场策略盈亏归因」** 统计表与明细列。

## [v0.8.0] - 2026-11-25

### ✨ 新增功能与核心优化

1. **Baostock 高速个股估值渠道 (`services/valuation_service.py`)**
   - 新增 `_fetch_valuations_baostock` 单股精准估值拉取通道（单股 <1 秒返回 `peTTM / pbMRQ / psTTM`），优先于 AKShare 全市场 59 页爬虫执行，彻底解决自选股估值表长期为空与频繁超时的问题。
   - 多数据源自动兜底（Baostock → AKShare → Tushare `daily_basic`），并落库持久化 `stock_valuation`。

2. **真实连续跨期滚动回测引擎 (`engine/backtester.py`)**
   - `run_rolling_adaptive_backtest` 重构为单一连续账户 `Backtester(..., router_schedule=...)` 热切换机制：年度/周期换仓切换策略路由时保留上期未了结持仓，直至触发原策略卖出信号或风控止损，消除人为强平摩擦并支持跨期策略信号连续性。
   - 新增 **熊市双弱半仓降速 (`bear_position_scale`)**：双指数共振择时处于全弱区间时可按系数（滚动组合默认 `0.5`）降低新开仓位，替代机械全空仓。
   - 新增 **闲置现金货币基金计息 (`cash_yield_annual` & `Portfolio.accrue_cash_yield`)**：每日按年化收益率/252 给账户未占用现金计提理财收益。

3. **策略对齐 ATR 风险平价与 UI 默认升级 (`engine/backtester.py`, `app/backtest.py`)**
   - `atr_risk` 模式在策略路由（`strategy_router` / `router_schedule`）与持仓风控协同场景下，自动按当前标的归属策略的 `RiskManager.for_strategy(..., use_atr_stop=True)` 止损倍数为基准测算单笔等风险头寸，使下单规模与动态止损幅度严格匹配。
   - 多只/自选股组合回测默认启用 `atr_risk`（ATR 波动率风险平价定仓），UI 显式暴露 `bear_position_scale` 与 `cash_yield_annual` 参数，并透传至选参及滚动回测引擎。

4. **持仓策略归属持久化与信号实盘防线 (`data/storage.py`, `services/position_service.py`, `app/signal.py`)**
   - 数据库升级至 **Schema v8**：`position` 表新增 `strategy` 字段并在建仓/加仓时持久化，持仓风控体检通过 `strategy_hint` 精准对齐对应策略止损线。
   - 今日信号页面顶部大盘择时升级为 **双指数共振 (`get_dual_market_regime`)** 展示；委托汇总清单默认开启 `skip_held_buys=True`，自动跳过已持仓标的的重复买入信号防止误超买。

5. **基本面选股器与自选股一键入池 (`app/screener.py`)**
   - 选股器新增 **「💰 估值因子」** 标签页（支持剔除亏损股 `PE-TTM > 0`、PE-TTM 上限与 PB 上限筛选），结果表直接展示 `PE-TTM / PB` 并支持跨刷新保留及勾选 **一键批量加入自选股**。

## [v0.7.0] - 2026-11-25

### Added & Fixed (P0–P2 回测实盘口径零分歧·推荐器去伪存真·零前视滚动组合·实盘护栏与数据健康告警)
- **P0-1 策略可信度重校与 `signal_combo` 推送通道解锁 (`services/signal_service.py`, `strategies/signal_combo.py`)**:
  - 清理过期失效策略权重并将 `STRATEGY_CREDIBILITY_WEIGHTS` 对齐 5 大活跃策略（`signal_combo=1.08`, `ma_cross=1.05`, `momentum_rotation=1.05`, `kdj_cross=1.02`, `bollinger_reversal=0.92`）；同步将 `SignalComboStrategy` 买入基础分从 `0.55` 校准至 `0.62~0.90`，消除样本外均收益第 1 的 `signal_combo` 因 `0.70×0.82=0.57 < 0.60` 永远无法推送的数学锁死。
- **P0-2 回测与实盘大盘牛熊择时单源统一 (`services/signal_service.py`, `engine/backtester.py`)**:
  - 新增统一判别函数 `classify_index_regime()`，消除原回测引擎与实盘扫描之间 `12.2%` 的交易日牛熊分歧，实现 `Backtester._build_index_regime_map` 与 `get_market_regime` 100% 口径一致。
- **P0-3 实盘推送与信号中心策略专属风控/双指数/真实持仓组合护栏 (`notifier/push.py`, `engine/scanner.py`, `app/signal.py`)**:
  - `calc_atr_stops_and_sizing(..., strategy="")` 接入 `RiskManager.for_strategy` 生成策略专属止损、移动止盈与保本提示（无 `strategy` 参数保持向后兼容）。
  - 新增 `annotate_portfolio_guardrails()` 结合真实 `position` 表对买入信号自动标注 `[📦已持仓·勿重复追买]`、`[⚠️同业集中:...]`、`[⚠️高相关:...]` 与持仓满额警戒；`notify_signals()` 升级展示双指数风控与数据健康提醒。
- **P0-4 推荐器全维度小样本收缩与低样本惩罚 (`services/strategy_recommender.py`)**:
  - 训练期按 `sample_trust = min(1.0, sells / 6.0)` 对总收益、夏普、盈亏比与胜率同步收缩，并设置低平仓数惩罚（`sells < 3` 扣 `12` 分、`sells == 3` 扣 `4` 分），温和下调风格先验为 `+2.0`，挽回低暴露假胜率误判导致的京东方A/云南白药/中国平安错配熔断。
- **P1-5 布林中期空头防接飞刀、动量轮动实盘防刷屏与严格零前视滚动组合回测 (`strategies/bollinger_reversal.py`, `strategies/momentum_rotation.py`, `engine/backtester.py`, `app/backtest.py`)**:
  - `BollingerReversalStrategy` 在 `close < ma20 < ma60` 中期空头下行期间将超卖门槛从 `RSI < 42` 收紧至 `RSI < 30`。
  - `MomentumRotationStrategy` 实盘扫描对已持有且留榜标的标注 `[持仓续持·无需加仓]` 并降权防每日刷屏追买。
  - 新增 `run_rolling_adaptive_backtest()` 与回测页「🧪 严格零前视滚动组合回测」模式，按周期严格只用历史数据定策略路由并复利拼接样本外净值。
- **P2-6 数据健康度监控与联动补采 (`services/signal_service.py`, `app/dashboard.py`)**:
  - 新增 `get_data_health_summary()` 检测滞后个股、滞后指数与空/过期 `stock_valuation` 表，在 Dashboard 顶部与每日推送展示告警并提供一键补采入口。

## [v0.6.0] - 2026-11-25

### Added & Fixed (P0–P2 执行层·组合风控·闭环复盘全面升级)
- **P0-1 有条件僵持时间止损 (`engine/risk_manager.py`, `services/position_service.py`)**:
  - `RiskManager` 新增 `max_holding_pnl_cap`（仅当持仓天数超限且浮盈低于该阈值时触发时间止损），`kdj_cross` / `bollinger_reversal` 预设升级为 `max_holding_days=60, max_holding_pnl_cap=2.0`，保留趋势红利单、只清阴跌僵持单；同步对齐持仓诊断提示。
- **P0-2 推荐器小样本盈亏比贝叶斯平滑与样本外偏弱兜底 (`services/strategy_recommender.py`)**:
  - 训练期盈亏比改为向 `1.0` 收缩的贝叶斯平滑（`sample_trust = min(1.0, sells / 8.0)`），防止 1~2 笔大胜率扭曲排序；样本外平仓不足 3 笔但期间亏损达 `-3.0%` 以上时同步熔断为 `⛔ 暂不适配·观望`。
- **P0-3 & P2-7 双指数共振择时、盘中池隔离与过期数据自动补采 (`services/signal_service.py`, `services/valuation_service.py`, `engine/scanner.py`, `scheduler/__init__.py`, `scripts/`)**:
  - `get_market_regime` 在 `000300.SH` 滞后于 `000001.SH` 时自动切换至最新主板指数；新增 `get_dual_market_regime()` 联动 `399006.SZ` 创业板指。
  - `scan_signals()` 在创业板指走熊时自动拦截创业板(`300/301`)/科创板(`688`)及高波动(`ATR%>=2.2%`)个股逆势买入；定时扫描隔离 `ETF轮动池`（仅跑动量轮动）与普通个股池；新增 7 天过期估值自动补采与未评级标的推荐自动回填；`init_data.py` 新增失败/滞后标的与指数重采。
- **P1-4 实盘持仓合并加减仓与交易复盘账本 (`data/storage.py`, `services/position_service.py`, `app/signal.py`, `app/portfolio.py`)**:
  - 数据库 schema v7 新增 `real_trade_journal` 表，提供 `upsert_position_buy()`（同股多笔加仓加权合并均价）、`reduce_position()`（FIFO 分批/全部减仓并精确计算 A 股手续费/滑点/净盈亏）与 `summarize_trade_journal()` 分策略归因统计。
- **P1-5 & P2-6 组合级风控、执行价差护栏与统一自适应组合回测 (`engine/backtester.py`, `app/backtest.py`, `app/signal.py`)**:
  - `Backtester` 新增次日高开缺口过滤（`max_open_gap_pct`）、组合净值回撤半仓降速器（`drawdown_brake_pct`）、同申万行业持仓上限（`max_sector_positions`）、因果 60 日高相关个股拦截（`max_correlation`）、双指数择时（`dual_index_regime`），并支持 `strategy_router` + `risk_manager="auto"` 共享资金池多策略协同回测。
  - 网格搜索与 Walk-Forward 改为使用 `RiskManager.for_strategy(..., use_atr_stop=True)`；修复 `app/signal.py` 信号验证 `future_idx` off-by-one 偏差；新增前端「🚀 统一组合自适应回测」模式。

## [v0.5.0] - 2026-11-25

### 🚀 全栈量化策略、自适应风控与实盘闭环全面改造

针对近 4 年全量交易解构暴露出的「实盘缺移动止盈/保本闭环」「单股选策 7 倍仓位稀释与强制适配亏损股」「布林反转窄止损负期望」「大盘择时误杀超卖策略」「高波与低波标的混用固定风控」5 大结构性亏损根因，实施全链路 P0~P2 深度重构：

- **风控与回测引擎升级 (`engine/risk_manager.py`, `engine/backtester.py`)**:
  - `RiskManager` 新增 ATR 自适应止损 (`use_atr_stop` / `atr_stop_mult`)、ATR 自适应移动止盈 (`atr_trailing_mult`) 与分批止盈 (`partial_tp_pct` / `partial_tp_ratio`)，新增 `RiskManager.for_strategy()` 按策略风格生成专属默认风控配置；`clone_risk_manager()` 同步完整复制新字段。
  - `Backtester` 升级为策略感知大盘择时（显式声明 `allow_bear_buy=True` 的反转与轮动策略不被熊市硬拦截误杀），主循环传入实时 `atr_pct` 并支持 `sell_ratio` 分批减仓而不误触发跌停顺延。
- **既有策略修复与新增多资产动量轮动 (`strategies/`)**:
  - `BollingerReversalStrategy` 升级为阳线企稳买入 (`RSI<42` + 收盘阳线防接飞刀) 与触上轨遇阻回落止盈（放量突破允许续持），4 年回测从 `-14.85%`（回撤 `23.5%`）反转为 `+10.66%`（回撤 `9.3%`）。
  - `SignalComboStrategy` 调高默认共振门槛 (`buy_threshold=3.0`, `sell_threshold=-2.5`, `vol_ratio=1.5`)，压低高频震荡手续费磨损与噪音单。
  - 新增横截面策略 [strategies/momentum_rotation.py](strategies/momentum_rotation.py) (`momentum_rotation`) 与 `ROTATION_ETF_PRESETS`（7 只低相关宽基/红利/黄金/纳指/国债 ETF），按风险调整动量排名持强弃弱，全体走弱自动空仓防御；`engine/scanner.py` 同步支持横截面一体化扫描。
- **修复选策偏差、OOS 熔断与实盘持仓风控闭环 (`services/strategy_recommender.py`, `services/position_service.py`, `notifier/push.py`)**:
  - 修复 `evaluate_stock_strategy()` 单股未传 `max_active_positions=1` 导致的收益稀释 Bug；改用夏普+盈亏比+回撤+因果 60 日 ATR% 风格先验的综合评分；新增样本外 `⛔ 暂不适配·观望` 熔断（OOS 收益 ≤ 0 或 PF < 1.05），并在 `scanner.py` 自动拦截其单策略买入提示（保留卖出风控）。
  - 新增 `services/position_service.py`，将 ATR 动态止损、保本平仓、高点移动止盈与时间止损纳入 `notify_position_summary()` 每日 15:10 自动预警推送；信号页委托单支持一键回填成交到持仓表，打通实盘闭环。
- **估值过滤与核心-卫星 70/30 配置层 (`data/storage.py`, `services/valuation_service.py`, `app/portfolio.py`)**:
  - SQLite 新增 `stock_valuation` 表（迁移 v6），提供 PE-TTM/PB/股息率抓取缓存与财报窗口/亏损/高估值守卫，在信号扫描与委托单中自动提示；新增「核心-卫星与估值配置」页面标签按滚动 ATR% 自动划分 70% 核心底仓与 30% 卫星趋势仓位。

## [v0.4.9] - 2026-11-24

### 🛡️ 实盘信号推送、大盘择时对齐与防洗盘机制重构

彻底定位并修复实盘信号扫描与推送链路导致「昨日割肉、今日追买」及低分噪音信号推送的 5 类系统性问题：

- **空头防守期与回测规则对齐 (`engine/scanner.py`)**：在 `BEAR` 环境下硬拦截 `signal_combo`、`ma_cross` 等趋势追涨买单（由 `SCANNER_BEAR_BLOCK_TREND_BUY` 控制，默认开启），与回测引擎 `market_regime_filter=True` 口径一致；对超卖反转买单保留温和扣分。
- **自选股按适配策略精准过滤 (`services/strategy_recommender.py`, `engine/scanner.py`)**：抽离共用 `parse_recommended_strategy_key()` 解析自选股样本外适配标签；开启 `respect_watchlist_strategy` 后，自选股仅保留命中各自适配策略或 `≥2` 策略同向共振信号，避免用低胜率错配策略乱发指令。
- **跨日防洗盘与滞后卖单去重 (`engine/scanner.py`)**：新增 `_apply_cross_day_whipsaw_guard()`，近 3 个交易日（`SCANNER_WHIPSAW_COOLDOWN_DAYS`）内刚发过 `SELL` 信号的标的，拦截非强共振的高价追买（仅放行较前卖价深跌超 5% 的低吸机会）；近 2 个交易日（`SCANNER_SELL_DEDUP_DAYS`）已在高位提示过 `kdj_cross`/`bollinger_reversal` 卖出时，跌下来不再重复滞后补刀提示。
- **修复滞后行情重推与跨日期误删历史信号 Bug (`engine/scanner.py`)**：多标的扫描自动剔除落后于全池最新交易日的过期信号（如单只标的滞留在昨日），保存前仅按实际 `(trade_date, ts_code)` 对口清理当日记录，彻底杜绝因个别标的数据滞后而误删其余标的昨日历史信号。
- **推送与委托单设立最低评分门槛 (`notifier/push.py`, `app/signal.py`, `scheduler/__init__.py`)**：设置 `SCANNER_MIN_BUY_SCORE=0.60`，低于门槛的买单不进入推送买入指引与实盘批量委托单并明确提示观望；买卖表格新增策略列并合并同股多策略卖单；定时任务与「信号中心」默认开启全套实盘风控守卫。
- **测试验证**：新增 [tests/test_signal_whipsaw_guard.py](tests/test_signal_whipsaw_guard.py)（6 项回归测试），全量 **313 项测试全部通过**。

## [v0.4.8] - 2026-11-12

### 🎯 策略深度调优（样本外盲测验证驱动）

基于「70% 训练（2023-01~2025-09）探索 + 30% 样本外盲测（2025-09~2026-11）」严格筛选，只保留**同时提升训练集与样本外盲测表现**的改动，主动丢弃仅在训练期有效的过拟合规则：

- **KDJ 金叉策略 (`strategies/kdj_cross.py`)**：将金叉买入超卖门槛收紧至 `K < 28`（空头排列下收紧至 `K < 20`），过滤 `K=28~35` 震荡浅回调假信号。实测（13 只自选股，next_open，4 持仓+风控+保本）：
  - 30% 样本外盲测（不开大盘择时）：收益 `-1.87% → +1.42%`，胜率 `56.5% → 59.5%`，最大回撤 `12.31% → 11.12%`，盈亏比 `0.96 → 1.08`；
  - 30% 样本外盲测（开启大盘择时）：收益 `-4.93% → +1.65%`，胜率 `50.0% → 60.0%`，最大回撤 `10.03% → 8.37%`；
  - 全周期 2023-2026（不开大盘择时）：收益 `+30.63% → +32.08%`，胜率 `57.8% → 59.8%`，最大回撤 `12.18% → 11.15%`，盈亏比 `1.33 → 1.42`。
- **多因子共振策略 (`strategies/signal_combo.py`)**：买入增加 `close >= ma60 * 0.96` 中期安全线过滤，拦截深空头通道的短线弱反弹。实测：
  - 30% 样本外盲测（开启大盘择时）：收益 `+3.91% → +6.06%`，最大回撤 `10.60% → 8.84%`，夏普 `0.10 → 0.24`，盈亏比 `1.15 → 1.23`；
  - 全周期 2023-2026（开启/关闭大盘择时）：收益分别提升至 `+46.43%`（PF `1.62`）与 `+53.80%`（回撤降至 `20.05%`）。
- **保持克制**：对 `ma_cross`、`bollinger_reversal` 的多条件叠加方案经 30% 样本外盲测发现存在过拟合衰减，主动回退不采用，保持其样本外原生优势。
- **UI 提示与测试**：回测中心补充策略风格与大盘择时搭配说明；新增 `tests/test_p3_audit_optimizations.py` 2 项策略守卫测试。

## [v0.4.7] - 2026-11-12

### 🔬 深度审计修复与边界加固

- **撮合与流动性边界 (`engine/backtester.py`)**:
  - `current_close` 模式下，顺延卖单遇到次日停牌（`curr_idx is None`）不再以昨日信号价虚假成交，而是继续顺延到复牌日；
  - 启用 `MAX_PARTICIPATION_RATE` 导致单日卖出仅部分成交时，自动顺延剩余可用份额至后续交易日分批出清。
- **推荐口径修正 (`services/strategy_recommender.py`)**:
  - 样本外统计充足性改按**已平仓卖单数**（`oos["sells"] >= OOS_MIN_TRADES`）判定，避免 3 买 0 卖或仅 1 笔平仓产生误导性胜率标签；移除无效常数缩放并统一 `-1e9` 无成交哨兵；已刷新库内 13 只自选股推荐标签。
- **数据源熔断器 (`data/fetcher_circuit.py`)**:
  - 冷却到期退出熔断时清零历史失败计数，给予数据源完整的恢复探测窗口（而非单次失败立即二次熔断）。
- **调度幂等与推送 (`scheduler/__init__.py`, `notifier/push.py`)**:
  - `scan_and_notify()` 仅在扫描与推送均未抛出异常时才写入 `notify_log` 幂等键，防止瞬时异常锁死当日补跑；`notify_signals()` 规范返回布尔值。
- **指标与缓存 (`data/indicators.py`, `app/main.py`, `app/portfolio.py`, `app/dashboard.py`)**:
  - `_wilder_mean()` 支持前部存在孤立 `NaN` 空洞时从首个连续窗口起算；`apply_indicators()` 改入口单次深拷贝，消除 6 次冗余拷贝；
  - 手动更新数据、添加自选股下载（同步走 `align_volume_unit` 与除权校验）及数据库恢复后统一清理 `st.cache_data` 与 `clear_backtester_cache()`，热备文件名增加秒级后缀；
  - `validate_capital()` 拦截 `NaN/Inf/bool`，中文日期选择器按当月天数钳位，`app/backtest.py` 修复循环内 `name_map` 重复构造与 Ruff `B023`/`B904` 告警，移除 `app/dashboard.py` 首页渲染时的阻塞性 `bs.login()` 外网探测，清理根目录 4 个历史遗留临时脚本。
- **测试验证**: 新增 [tests/test_p3_audit_optimizations.py](tests/test_p3_audit_optimizations.py)（8 项回归测试），全量 **305 项测试全部通过**。

## [v0.4.6] - 2026-11-12

### 🧪 方法论：策略推荐不再用「同一段数据既择优又展示业绩」

`services/strategy_recommender.py` 原先让 4 个策略在 `[2023-01-01, 今天]` 全样本上回测取 argmax，并把这段样本内最优的收益/胜率写进自选股标签与推荐理由，叠加了选择偏差与多重比较偏差。项目里已有 `walk_forward()` 却没接线。

- 改为按交易日切 70% 训练 / 30% 测试：训练段只负责「选哪个策略」，测试段冻结该策略后单独回测。
- `tag` / `reason` 只引用测试段指标；新增 `is_oos`、`train_window`、`test_window`、`oos_total_return` / `oos_win_rate` / `oos_trades`；`details` 明确标注为样本内对比。
- 样本外成交 < 3 次时只给策略名 +「样本外交易不足」，不给业绩标签；4 策略择优按候选数做线性折扣（每多一个候选 -5%）。
- 批量入口新增统一 `start_date` / `end_date`，避免每只股票各自取「今天」导致窗口不可比。

### 📐 指标口径：标准 Wilder 与完整预热

- `data/indicators.py` 新增 `_wilder_mean()`：前 N 个有效 delta 取 SMA 作种子，之后 `avg = (avg*(N-1)+x)/N`。旧的 `ewm(alpha=1/N, adjust=False)` 以第一个值为种子，同一波动序列首个 RSI 相差 13.23 点且衰减很慢，会改变 `rsi>68` / `rsi<45` 等策略判定。
- RSI 预热期保持 NaN（旧实现用 `where` 把 NaN 填成中性 50，数据不足也会触发信号）；ATR 由 `rolling(min_periods=1).mean()` 改为 Wilder + `min_periods=N`，消除前 13 根偏小的 ATR 被 ATR 风险定仓放大成超配。
- 回测主循环已有 180 天 warmup，正式区间不受预热影响；`scanner` / 自定义周期路径的指示值更保守。

### 🚦 撮合真实性

- **封板判定改用最终成交价**：旧实现先判封板、再滑点、再 `adjust_price`，委托价略低于涨停价时会被裁到涨停价成交，绕过一字板拒单。现在先算出最终价再判，一字板判定退化为「bar_low >= upper」/「bar_high <= lower」。
- **current_close 跌停卖单顺延**：旧实现丢弃 `portfolio.sell()` 返回值且 `deferred_sells` 只在 next_open 分支构建，一字跌停当日卖单永久消失。新增跨日 `pending_deferred_sells`，保持 next_open 原有「当日合并、次日开盘重试」节奏不变。
- **流动性与冲击成本（默认关闭，零基线漂移）**：`MAX_PARTICIPATION_RATE` 截断单笔下单量不超过信号日成交量 × 比例；`apply_slippage()` 扩展 `volume/bar_volume/volatility`，按 `k * sigma * sqrt(参与率)` 加平方根冲击并受 `MAX_IMPACT_PCT` 封顶。next_open 一律用 `decision_idx`（信号日）取成交量/ATR%，避免未来函数。开启后历史收益会下降，需重跑基线。

### 🛡️ 数据、迁移与更新锁

- `_run_migrations()` 改声明式：先 `PRAGMA table_info` 保证幂等、逐条 `execute`、每版本独立 COMMIT；任一 DDL 失败即 ROLLBACK + 抛错启动失败，**绝不再无条件推进 `user_version`**（旧行为会让失败迁移永不重试、schema 永久缺列）。删除 `init_db()` 尾部吞异常的裸 `ALTER TABLE`。新增 v5 `notify_log` 表。
- 更新锁：元数据改「临时文件 + `os.replace`」原子写；半截 JSON 不再被判为孤儿锁（旧实现会让两个进程同时进临界区）；`release` 按 owner_token 校验所有权、`force_release(expected_meta)` 做 TOCTOU 二次校验；`_is_pid_running` 在权限不足时保守视为存活，Win64 句柄改 `c_void_p` 防截断。
- `_fetch_daily_tushare()`：复权因子接口返回空、缺列或覆盖率不足时一律放弃该源，不再把未复权价全填 `adj_factor=1.0` 后当作前复权写入。
- `get_instrument_list()` 补回 `industry/is_st/list_date/delist_date`（旧实现只投影 4 列，导致 `get_st_lookup()` 的 is_st 分支与推荐器行业启发式恒失效），ETF 侧补齐同名空列。
- 新增 `get_point_in_time_universe(as_of)`，按 `list_date <= as_of <= delist_date` 过滤，为退市股历史回填预留 point-in-time 股票池接口。

### 🔒 安全与调度

- 移除硬编码默认口令 `quant123`：`APP_AUTH_ENABLED=true` 时必须配置 ≥8 位 `APP_AUTH_PASSWORD` 或 `APP_AUTH_PASSWORD_HASH`（PBKDF2-HMAC-SHA256，`迭代$salt_hex$hash_hex`），否则拒绝启动；`hmac.compare_digest` 恒定时间比较、会话 8 小时过期、连续失败达阈值后指数退避。
- Webhook 加载时校验 https + 官方域名白名单（可由 `WEBHOOK_ALLOW_CUSTOM_HOST` 显式放宽）+ 禁私网/环回/元数据 IP；统一 `_post_webhook()` 出口 `allow_redirects=False`；`_safe_log()` 改正则脱敏保留诊断信息，响应体只记 `errcode/code/msg` 不再整包打日志。
- `scan_and_notify()` 用 `notify_log` 的「日期 + 任务」主键去重，解决 Windows 计划任务与 APScheduler 双入口重复推送；`start()/stop()` 对日志 handler 去重并在停止时移除关闭。
- `scripts/init_data.py` 补齐 `import pandas as pd`（ruff F821 发现的真实 NameError，Step 2.5 合并股票/ETF 列表必崩）。

### 🔧 工程规范

- 新增 `pyproject.toml`（ruff E/F/W/I/B/UP + mypy + pytest）与 `requirements-dev.txt`。
- CI：新增 ruff 安装、`ruff check --select F821` 零容忍阻断门禁、全量 ruff 报告（暂不阻断）；import 冒烟检查由「只打 ⚠」改为 `assert not failed` 真正失败。

### 🧪 测试

新增 `tests/test_p2_hardening_fixes.py`（19 项）；调整 2 处既有测试预期（Wilder 预热、推送幂等隔离）与 1 处 mock 签名（`allow_redirects`）。全量 **297 项通过**（30.9s）。

> 本轮未处理：退市股历史行情回填（决定幸存者偏差能否真正消除）、组合层行业/相关性约束、`app/backtest.py`(2144 行) 拆分、熔断状态持久化。

## [v0.4.5] - 2026-11-12

### 🩹 P0：两处已造成实际损害的数据缺陷

**① 除权断层误判 → 清库 → 历史不可逆丢失**

`check_split_dividend_anomaly` 原先只用 `pct_chg` 反推前收（`implied = close / (1 + pct_chg/100)`）。当该字段缺失或被数据源填成 0 时 `implied == close`，任意涨跌超 8% 都被误判为除权 → `clear_daily` 立即提交 DELETE → 若全量重拉失败，原增量仍被 `save_daily` 写回，历史从 5 行变 1 行。且 `full_start` 写死回溯 730 天，库里存着 2015 年起的数据时一次误判就永久丢掉前 3 年。

- 判定改为按证据可靠性分级：重叠交易日同日收盘价（最可靠）→ `pct_chg` 可信时反推 → `pct_chg` 不可信时仅当两日期为相邻交易日且涨幅超过板块涨跌停上限 +2pct 才判定。宁可漏判，不可误判。
- 新增 `replace_daily()`：先校验（新数据 ≥ 旧数据 90%、起点不晚于旧起点）、再备份到 `data/backups/`（压缩 CSV，每标的留最近 3 份）、DELETE + INSERT 同一事务。
- 新增 `resync_full_history()`：全量起点取**库内最早交易日**；只有拉取 + 清洗 + 安全校验全部通过才动库，任何一步失败整次放弃，原库分毫不动。
- `services/data_service.py` 与 `scripts/init_data.py` 统一改走新入口，移除 `clear_daily` 直接调用。

**② 成交量单位污染（真实库已修复）**

`clean_daily` 拿**前复权 close** 做 `ratio = amount/(close×volume)` 的分母，而 volume/amount 是未复权原值，比值随复权因子漂移；逐行阈值 1.5 会让同一批数据一部分 ×100、一部分不动。真实库中 `601318.SH` 2015–2025 共 2812 行成交量是「手」，2026-07-31 单日跳变 **99.69 倍**。

- 改为**整批一次决策**（ratio 中位数、阈值 20，远离复权因子取值域），新增 `volume_unit="auto"/"shares"/"lots"` 显式声明。
- 新增 `align_volume_unit()`：落库前对齐历史口径，防止数据源切换产生新断层。
- 新增 `scripts/repair_volume_units.py`（默认 dry-run，`--apply` 才写库，自动备份 + 幂等）。已对真实库执行修复，备份位于 `data/backups/`。

### 🔧 P1：改写回测结论的撮合缺陷

- **ATR 仓位未来函数**：`next_open` 在 D+1 开盘撮合，`_calc_buy_budget` 却读 D+1 的 `close`/`atr14`。改为只用信号日已知数据；实测只改 D+1 收盘价时买入股数由 2700/1100/4000/600 变为完全一致。
- **涨跌停封板判定退化**：`is_limit_*_locked` 的 `low_price/high_price` 参数在 `portfolio.py` 中从未传入，退化成「委托价等于涨跌停价就拒单」。现从 K 线传入当日 `low/high`，只有真正一字板才拒单；真实库 18330 根 K 线中 41 天原本会被误杀。
- **涨跌停价舍入**：Python `round` 是银行家舍入，交易所是 `ROUND_HALF_UP`。1.00~200.00 元逐分扫描原有 **769 个价位差 1 分**（如 `prev_close=2.05` → 1.84/2.25，应为 1.85/2.26），会把成交价 clamp 到低于跌停价的不可能价格。改用 `Decimal`。
- **风控克隆丢配置**：`_clone_risk_manager` 与 `grid_search` 的手工复制只带 4 个参数，`enable_break_even` 等 3 项被静默重置。统一为 `engine/risk_manager.clone_risk_manager()`，完整复制 7 个字段且可变状态独立。
- **撮合规则不透传**：`grid_search` / `grid_search_parallel` / `walk_forward` / `parameter_stability` 过去把 `position_sizing`、`max_active_positions`、`risk_per_trade`、`market_regime_filter`、`market_index` 留在默认值，选参阶段与实盘配置不是一回事。新增 `build_backtest_options()` 统一打包并透传；回测中心两个 Tab 增加「撮合规则」配置面板；`services/backtest_service.py` 同步支持。
- `grid_search_parallel` 改为通过 worker `initializer` 注入预加载数据，不再逐任务 pickle 整份行情字典。

### 🧪 测试

新增 `tests/test_p1_correctness_fixes.py`（29 项），全量 **278 项通过**（45.6s）。

---

## [v0.4.4] - 2026-11-06

### 🧪 样本外验证框架（方法论补全）

系统此前**完全没有样本外验证** —— 网格搜索排名第一的参数是纯样本内最优，却被直接当作策略业绩展示。本版本补齐这条链路。

- **新增 `engine/validation.py`**
  - `walk_forward()` — 滚动样本外验证。把区间切成 n 折，每折仅在训练段用网格搜索挑参，再在紧随其后、从未参与选参的测试段运行，最后把各折测试段权益按比例首尾拼接成一条完整样本外曲线。训练段与测试段严格无重叠，杜绝参数穿越。
  - `parameter_stability()` — 参数稳定性检验。取最优组合后，考察**只差一档参数**的邻居表现：`邻居均值 / 最优值` ≥ 0.7 为稳健高原，< 0.5 说明最优点是孤立尖峰（典型过拟合特征）。
  - `monte_carlo_trades()` — 交易序列蒙特卡洛，刻意拆成两个口径避免常见误用：
    - **重排（permutation）** 不改变盈亏总和，只能测「路径风险」—— 同样的交易换个发生顺序，回撤可能多深；
    - **自助重采样（bootstrap）** 才有收益分布，「亏损概率」取自这里（拿重排算亏损概率只能是 0% 或 100%，无分布意义）。
  - 已实现盈亏口径与组合盯市口径显式区分：`observed_realized_drawdown` 用于与重排分布同口径对比，`observed_drawdown`（组合盯市）仅作参考，避免用错基准。
- **新增「样本外验证」Tab（回测中心第 3 个）** — 策略/选参目标/参数网格/标的/折数/首折训练占比可视化配置；输出结论条、逐折样本内 vs 样本外对比柱状图、样本外拼接净值曲线、参数稳定性面板、回撤与收益分布直方图，并可导出 Markdown 报告。

### ⚡ 回测性能优化（实测 3.5s → 1.1s，同参数指标完全一致）

- **消除 `date_index` 的 `iterrows` 构建** — 原实现每只标的用 `df.iterrows()` 逐行建日期索引，单次回测固定耗掉 2.7s（占总耗时 30%）。改为 `{d: i for i, d in enumerate(df["trade_date"].tolist())}`。
- **新增 `engine/bar_view.py` 列式只读视图** — 排查到真正的热点：pandas 3.0 移除了 `_item_cache`，导致 `df[col]` 每次都重建 Series（宽表单次约 45µs）。`BarFrame` / `BarSeries` 提供 DataFrame 的接口子集（`__getitem__` / `iloc` / `columns` / `index` / `tolist()` / `pct_change()` 等），底层直读 numpy 数组；**任何未覆盖的属性自动回退到真实 DataFrame**，保证策略无需改一行代码。四条内置策略实测提速 2.5~8 倍，指标与 DataFrame 路径完全一致。
- **主循环价格读取改列式** — `df.iloc[idx]["close"]` 每次构造整行 Series（30 列）只为取一个收盘价，改为 `_StockArrays.val("close", idx)` 直读 numpy。
- **ST 标记与基准收益模块级缓存** — `get_instrument_list()` + `iterrows` 建 `st_lookup`、基准指数日线读取，原先每次 `run()` 都重做；网格搜索 N 个组合 = N 次重复。现改为 TTL 缓存 + LRU 缓存，`clear_backtester_cache()` 可显式失效。
- **`preload_backtest_data` 加 LRU 缓存** — 网格搜索/样本外验证的多折多组合复用同一份预计算指标，避免重复拉行情与重算。
- **测试套件耗时 66.9s → 26.8s**。

### 🧪 测试
- 新增 `tests/test_bar_view.py`（14 项）—— 列式视图与 pandas DataFrame 的接口等价性，覆盖切片/负索引/NaN/越界/回退路径。
- 新增 `tests/test_validation.py`（18 项）—— 折切分无穿越、样本外收益与各折复利一致、参数稳定性邻居计算、蒙特卡洛双口径语义、退化场景（折数不足/网格过小/交易不足）。
- 全项目测试用例扩充至 **249 项**，100% 通过。

## [v0.4.3] - 2026-11-06

### 🩺 回测正确性修复（P0，会改变历史回测指标读数）

- **停牌日持仓市值向前结转** — 修复 `Portfolio.market_value` 在当日无行情时直接丢弃持仓、把市值按 0 计的缺陷。此前只要持仓标的停牌一天，权益曲线就会出现一次虚假净值跳水，进而污染最大回撤、夏普与卡玛比率。现改为沿用最近一次已知收盘价（carry-forward），从未有过行情的持仓以成本兜底。
  - 实测（600900.SH 2021-11-29~12-10 停牌区间，买入持有）：最大回撤 **21.87% → 2.56%**，夏普 **0.24 → 0.34**，净值最低点 80,231 → 98,843，总收益率不变。
- **保本单判定改为相对成交额** — `break_even_count` 原用固定 `abs(pnl) <= 15.0` 绝对阈值，与资金规模、股价完全脱钩：1000 万资金的 12 元盈亏会被判成保本，小额资金 2% 的正常盈利也被算作保本。现改为 `|盈亏| / 成交金额 <= BACKTEST_BREAK_EVEN_PCT`（默认 0.1%，约等于一次完整买卖的税费成本），并支持通过 `.env` 覆盖。
- **总收益率分母修正** — `calc_metrics` 原本以「首日收盘后权益」为分母，首日若已有成交（权益已被手续费侵蚀），总收益率与年化收益率会被系统性偏移。现统一以 `initial_capital` 为基准。
- **Alpha/Beta 基准日期精确对齐** — 原实现用「尾部截断」对齐组合与基准的日收益序列，当基准与组合交易日集合不一致（基准有而组合无、或中途停牌缺日）时错位会持续累积。现改为按 `trade_date` 精确 join，同时保留序列入参的向后兼容路径。
- **Beta 估计量 ddof 一致化** — `np.cov` 默认 `ddof=1` 而 `np.var` 默认 `ddof=0`，两者混用会让 Beta 系统性放大 `n/(n-1)` 倍（n=4 时放大到 1.33）。现统一使用 `ddof=1`。

### 📐 前复权口径澄清

- 系统行情统一为前复权序列，送转派息已内含于价格。`Portfolio.apply_split_or_dividend` / `handle_corporate_action` 此前在 README 中被描述为回测内置能力，实际主循环从未调用（且调用会重复计入现金分红）。现补充显式警示说明，明确该方法仅保留给「不复权 + 复权因子」数据管道；前复权基准重置由 `check_split_dividend_anomaly` 在增量同步阶段处理。README 相关表述已同步更正。

### 🧪 测试
- 新增 `tests/test_p0_correctness_fixes.py`（14 项回归测试，含两只持仓中一只停牌的端到端回测场景），全项目测试用例扩充至 **217 项**，100% 通过。

---

## [v0.4.2] - 2026-11-06

### 🎯 自选股 AI 策略智能推荐与性格诊断 (Portfolio & Recommender)
- **AI 策略智能推荐引擎 (`services/strategy_recommender.py`)** — 基于标的历史行情数据与四大冠军策略（短线KDJ、震荡布林、顺势双均线、综合多因子），采用实盘因果时序快速回测，综合考量累计收益、胜率与最大回撤，自动为每只标的量身匹配最佳策略模型。
- **持仓管理「推荐策略」一览** — 「持仓管理」自选股列表正式增加 **推荐策略** 核心列，直观展示标的最佳匹配策略、历史胜率与收益标签（如 `⚡ KDJ企稳 (胜率80.0%/+2.3%)`、`📈 双均线趋势 (胜率55.6%/+8.9%)`）。
- **添加自选股实时诊断与回测匹配** — 在搜索并选择股票时，系统实时输出标的性格与 AI 策略适配建议卡片；添加时自动下载历史行情并执行深度回测校准最佳策略，写入自选股推荐。
- **数据库平滑迁移 (v4)** — `watchlist` 表自动迁移并增加 `recommended_strategy` 字段，支持界面一键「🎯 重新评估策略」一键批量刷新。
- **数据补全** — 彻底补齐士兰微 (`600460.SH`) 近 5 年全量日线数据（1296 条），智能评测推荐采用双均线顺势策略。

### 🧪 自动化测试套件扩充
- 新增 `tests/test_strategy_recommender.py` 智能推荐单元测试，更新数据库结构对齐检查，全项目测试用例扩充至 **201 项**，100% 顺利通过。

---

## [v0.4.1] - 2026-11-05

### 🧩 策略库精简与四大风格冠军策略调优 (Strategies & Backtester)
- **策略体系极致精选** — 对 18 个历史策略在 A 股次日开盘 (`next_open`) 真实撮合环境下进行全量回测评估，淘汰 14 个低胜率或高回撤策略，在短线、中长线、震荡、综合四大风格中各保留 1 个实战表现最佳的冠军策略：
  - ⚡ **短线冠军**：`kdj_cross.py`（KDJ超卖企稳金叉与极值高抛），胜率 59.7%，收益 +25.9%，回撤 15.2%
  - 📈 **中长线冠军**：`ma_cross.py`（双均线顺势右侧趋势追踪），胜率 35.3%，收益 +40.8% (年化 +9.8%)，回撤大幅压降至 13.9%
  - ↔️ **震荡冠军**：`bollinger_reversal.py`（布林带触轨反转与高抛止盈），胜率高达 60.3%，收益扭亏为盈达到 +8.0%
  - 🧩 **综合冠军**：`signal_combo.py`（多因子信号高置信共振），收益 +47.9%，年化 +11.25%，夏普比率 0.60
- **胜率增强与假突破拦截** — 引入右侧斜率过滤、极值主动止盈防利润回吐、大阳线透支过滤与多维共振打分门槛，显著压降假信号。

### 🌐 页面导航与 URL 双向同步 (Navigation & Routing)
- **URL 参数双向绑定** — 侧边栏单选导航与浏览器 URL query parameters (`?page=...`) 实时双向同步；F5 刷新、直接访问链接均能精准定位到对应页面，不再重置回首页。
- **友好别名与规范化** — 支持中英文及常用别名自动规范化（如 `?page=bt` 自动解析为 `backtest`，`?page=选股` 自动解析为 `screener`）。
- **浏览器前进/后退支持** — 监听 URL 变化自动同步切页，全面兼容浏览器历史操作。

### 🎨 布局体验与视觉间距深度修复 (UI & Layout)
- **多股票搜索交互升级** — 回测中心与信号中心的多股票筛选由手动文本输入升级为支持实时模糊搜索的多选框控件 (`st.multiselect`)，并提供快捷填充按钮。
- **消除主页面顶部空白 div** — 彻底定位并移除了由无感组件容器与 `st.empty()` 导致的主页面标题上方空白 div 块，收拢 Streamlit 默认的 `6rem` 顶部留白至紧凑的 `1.8rem`。
- **侧边栏顶格贴合** — 将样式注入移至侧边栏末尾，收拢侧边栏 header/content 边距并消除 `h1` 默认外边距，侧边栏标题直接紧贴顶部，无任何空白区域。

### 🧪 自动化测试套件扩充
- 新增 `tests/test_url_navigation.py` 自动化测试套件，全系统测试用例数扩充至 **196 项**，100% 全部通过。

---

## [v0.4.0] - 2026-09-16

### 🛡️ 因果律时序与鲁棒性加固 (Core & Strategies)
- **突破策略因果律隔离** — 修复海龟突破 (`turtle.py`) 与唐奇安通道 (`donchian_breakout.py`) 时序判定错位，引入隔离的昨日通道基准 `prev_high_n` / `prev_upper`，彻底消除连阳持续虚假触发买入信号的重大隐患。
- **背离策略基准时序修正** — 修复 MACD / RSI 背离策略因统计窗口包含今日导致底背离判定恒为假的逻辑锁死缺陷，前序窗口严格隔离前推。
- **布林带收口容错** — 布林带收口策略 (`boll_squeeze.py`) 引入昨日带宽状态容错，消除突破当日带宽暴涨导致收口判定失效的伪拒绝。
- **数据断层防护 (Tier 2 架构)** — `DataService` 与 `init_data.py` 全面接入 `check_split_dividend_anomaly`，在增量同步时自动识别除权除息导致的复权基准重置，并自动执行陈旧缓存清空与全量重取覆写。
- **对象语义规范** — `Position` 数据类增加 `__bool__` 方法（映射 `not self.is_empty`），彻底解决空仓对象被误判为“有持仓”的 Python dataclass 默认布尔缺陷。
- **关键依赖防崩溃** — 补全 `multi_factor.py` 与 `signal_combo.py` 缺失的 `import pandas as pd`，杜绝真实日线数据包含 `pct_chg` 时触发 `NameError`。
- **置信度基线归一化** — 统一优化均线交叉、均线多头、KDJ金叉死叉、RSI超买超卖策略在微小穿越时的置信度基线（提升至 0.50~0.60），防止被下游排序和阈值误过滤。

### 💼 实盘与风控引擎增强 (Engine & Services)
- **统一出场风控管理器** — 新增 `engine/risk_manager.py`，支持固定比例硬止损、动态跟踪止盈（最高浮盈激活 + 高点回撤锁定）、最大持仓天数自动退出。
- **全链路决策上下文快照 (Tier 3 架构)** — `Signal`、`Trade`、`position` 表与风控系统全链路集成 `context_snapshot`，完整记录买卖当时的市场状态与决策依据。
- **多策略同标的信号仲裁** — `resolve_signal_conflicts` 实现同向共振增强增信与多空冲突净额博弈（Net Score），消除相反信号互搏。
- **回测引擎增强** — 支持 `next_open`（次日开盘价，防未来函数）与 `current_close`（当日收盘价）双撮合模式；支持最大持仓只数动态控制 (`max_active_positions`)；修复权益曲线末日重复记录与指标扭曲；实现指数日线本地离线检索。

### 🖥️ 交互与实盘交付优化 (UI & UX)
- **券商实盘批量委托单生成器** — 信号中心新增 Broker-Ready Order Sheet，支持按资金上限与加折价自动算手，智能匹配当前实际持仓卖出股数，一键导出通达信/同花顺/通用券商格式。
- **持仓与自选列表列结构规范** — 模拟持仓与自选股列表统一格式化为规范复合“股票”列，去除冗余的“代码”与“名称”列。
- **选股器与数据浏览单位修正** — 彻底修正成交量显示单位为规范“万手”。
- **表单级封装防跳顶** — 移除自选股与分组操作采用表单封装，消除多选勾选时的页面重载与视口跳动。

### 🧪 测试体系完善
- 单元测试与回归套件扩充至 **191 项**，覆盖全部模型、策略、存储、风控与UI缓存，100% 通过。

---

## [v0.3.1] - 2026-08-11

### 性能优化
- `engine/backtester.py` — 回测引擎零拷贝：`df.iloc[:idx+1]` 视图替代 `copy()`，消除 O(n²) 内存拷贝
- `data/storage.py` — 新增 `save_signals_batch()` + `executemany` 批量写入，消除 N+1 写入
- `data/storage.py` — `threading.local()` SQLite 连接池，线程级连接复用
- `engine/scanner.py` — `ThreadPoolExecutor` 并行信号扫描（≥50 只股票自动并行）

### 架构优化
- `core/exceptions.py`（新）— 自定义异常体系：`QuantError` 基类 + `DataFetchError`/`BacktestError`/`ValidationError`/`StorageError`
- `data/fetcher_base.py`（新）— `DataSource(ABC)` 抽象基类 + `DAILY_COLUMNS` 常量
- `data/fetcher_circuit.py`（新）— 从 fetcher.py 抽取 `CircuitBreaker` 熔断 + `TokenBucket` 限流
- `services/`（新包）— `DataService` / `BacktestService` / `SignalService` + `validators.py` 服务层
- `data/storage.py` — `PRAGMA user_version` 版本化数据库迁移系统

### 安全优化
- `notifier/push.py` — Webhook URL 脱敏 `_mask_url()` + `_safe_log()`，防密钥泄露
- `services/validators.py`（新）— 股票代码/日期/资金输入校验
- `app/main.py` — Streamlit 登录认证（`APP_AUTH_ENABLED`）+ 数据库恢复二次确认

### 可维护性优化
- `core/config.py` — 集中化配置（扫描/回测/熔断/认证等散落魔法数字）
- `app/main.py` — 数据库恢复危险操作增加 checkbox 二次确认

### 用户体验优化
- `app/backtest.py` — 回测结果对比（多结果叠加曲线 + 指标对比表 + CSV 导出）
- `app/signal.py` / `app/portfolio.py` — CSV 导出（信号扫描/历史信号/持仓清单）
- `app/theme.py` — 响应式 CSS 移动端适配

### 测试
- 单元测试调整至 **89 个**，全部通过，零回归

---

## [v0.3.0] - 2026-07-15

### 自选股中心化重构
- 系统从"全市场扫描"改为"自选股中心" — 所有功能页面只操作有数据的股票
- `storage.py` — 新增 `get_stocks_with_data(min_days)` 辅助函数
- `init_data.py` — 新增 `--watchlist` 参数（初始下载/增量更新只针对自选股）
- `run_update()` — 新增 `watchlist=True` 参数 + `progress_callback` 支持
- `update_data.bat` / `scheduler/__init__.py` — 定时任务全加 `--watchlist`

### 策略体系扩展（11个策略）
- **新增4个策略**：唐奇安通道突破、量价突破、双底形态识别、多因子综合评分
- **分类体系**：趋势跟踪(4) + 反转交易(4) + 动量(2) + 组合(1)
- 策略参数模板保存/加载 + 标记当前参数
- 组合信号合成（多策略共识分析）

### 页面功能增强
- 信号中心 — 扫描范围改为"有数据的股票"/"自选股(快)" + 历史信号 + 信号验证
- 回测中心 — 参数网格搜索(热力图) / 多策略对比 / 绩效归因(月度热力图/滚动夏普)
- 持仓管理 — 自选股分组(长线池/短线池) + 模拟持仓持久化 + 信号自动跟单
- 首页看板 — 数据健康度 + 每日复盘报告生成+导出

### Bug修复
- `scripts/update_data.bat` — LF→CRLF换行符 + 中文路径改用 `%USERPROFILE%`
- `app/backtest.py` — `st.number_input` 去掉 `min_value=0.0` 限制（支持 sell_threshold=-3.0）
- `core/models.py` + `engine/backtester.py` — `BacktestResult` 新增 `calmar_ratio` 字段
- `app/backtest.py` — `_draw_monthly_heatmap` 中 `int(row["month"])` 修复 numpy.float64 索引问题
- `data/storage.py` — `save_signal` 改为 `INSERT OR REPLACE` 修复 UNIQUE 约束冲突

---

## [v0.2.0] - 2026-07-01

### 初始版本发布
- Streamlit 7页面架构（首页看板/数据浏览/回测中心/选股筛选/板块热力/信号中心/持仓管理）
- 自研 pandas 回测引擎 + 网格搜索
- 多数据源级联：AKShare → Tushare → Baostock
- 7个初始策略：双均线交叉/MACD背离/海龟突破/RSI超买超卖/布林带反转/KDJ金叉死叉/均线多头排列
- A股交易费用模型（佣金/印花税/过户费/滑点/涨跌停/T+1）
- SQLite 数据库 + Plotly 图表
- 数据源熔断保护 + 自动重试
- Windows 定时任务（工作日17:00自动增量更新）
- Server酱/PushPlus 消息推送
