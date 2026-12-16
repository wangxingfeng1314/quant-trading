<p align="center">
  <h1 align="center">📊 A股量化交易系统</h1>
  <p align="center">
    以<strong>自选股为中心</strong>的个人 A 股量化系统
    <br />
    多数据源 · 策略回测 · 信号扫描 · 一键跟单
    <br />
    <br />
    <a href="#-一键-docker-部署推荐"><strong>🐳 一键 Docker 部署 »</strong></a>
    ·
    <a href="#-快速启动"><strong>🚀 本地快速启动 »</strong></a>
    ·
    <a href="#-功能页面"><strong>📖 功能指南 »</strong></a>
    ·
    <a href="#-策略体系"><strong>🧩 4大精选核心策略 »</strong></a>
  </p>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-v0.15.0-blue" alt="version" />
  <img src="https://img.shields.io/badge/python-3.11-green" alt="python" />
  <img src="https://img.shields.io/badge/docker-amd64%20%7C%20arm64-2496ED?logo=docker&logoColor=white" alt="docker" />
  <img src="https://img.shields.io/badge/tests-402%20passed-brightgreen" alt="tests" />
  <img src="https://img.shields.io/badge/streamlit-1.58-red" alt="streamlit" />
</p>

---

## 📋 目录

- [🐳 一键 Docker 部署（推荐）](#-一键-docker-部署推荐)
- [🚀 快速启动](#-快速启动)
- [💡 设计理念](#-设计理念)
- [📖 功能页面](#-功能页面)
- [🧩 策略体系](#-策略体系)
- [⚙️ 数据管理](#️-数据管理)
- [🔬 回测引擎](#-回测引擎)
- [📡 消息推送](#-消息推送)
- [🧪 测试与CI/CD](#-测试与cicd)
- [📦 依赖](#-依赖)
- [🏗️ 系统架构](#️-系统架构)
- [➕ 添加新策略](#-添加新策略)
- [📜 Changelog](#-changelog)

---

## 🐳 一键 Docker 部署（推荐）

支持 **x86_64 (AMD64)** 与 **ARM64 (甲骨文云 Ampere A1 / Apple Silicon)**，开箱即用。

### 方式一：一行命令全自动安装（Linux 云服务器推荐）

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/wangxingfeng1314/quant-trading/master/install.sh)
```

脚本将自动检测系统架构与内存、安装 Docker（如未安装）、引导配置端口/登录密码/TickFlow Key/HTTPS 域名，并拉取 GHCR 预构建镜像启动。

### 方式二：单容器 `docker run` 极速体验

一个容器同时包含 **Streamlit Web + 每日定时调度服务**（适合快速尝鲜或个人 NAS）：

```bash
docker run -d \
  --name quant-trading \
  --restart unless-stopped \
  -p 8501:8501 \
  -e TZ=Asia/Shanghai \
  -e TICKFLOW_API_KEY=your_key_here \
  -e APP_AUTH_ENABLED=true \
  -e APP_AUTH_PASSWORD=your_strong_password \
  -v "$(pwd)/storage:/app/storage" \
  -v "$(pwd)/logs:/app/logs" \
  ghcr.io/wangxingfeng1314/quant-trading:latest
```

### 方式三：Docker Compose 部署（生产推荐，Web 与调度解耦）

无需克隆源码，仅下载编排文件即可启动；如需本地源码构建可附加 `docker-compose.build.yml`：

```bash
# A. 直接拉取 GHCR 预构建镜像启动（零克隆）
mkdir -p quant-trading && cd quant-trading
curl -fsSLO https://raw.githubusercontent.com/wangxingfeng1314/quant-trading/master/docker-compose.yml
curl -fsSLO https://raw.githubusercontent.com/wangxingfeng1314/quant-trading/master/.env.example
curl -fsSLO https://raw.githubusercontent.com/wangxingfeng1314/quant-trading/master/deploy.sh
chmod +x deploy.sh && ./deploy.sh init && ./deploy.sh up

# B. 或克隆源码本地构建（适合二次开发）
git clone https://github.com/wangxingfeng1314/quant-trading.git && cd quant-trading
./deploy.sh init && ./deploy.sh up --build
```

> 📖 甲骨文云（Oracle Cloud）防火墙放行、1GB 内存 Swap 优化、本地数据库迁移与 Caddy 自动 HTTPS 详见：[甲骨文云 Docker 部署指南](docs/DEPLOY_ORACLE_CLOUD.md)

---

## 🚀 快速启动

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 配置（TickFlow 为日线/指数/ETF 主力数据源，需填 API Key）
cp .env.example .env   # 然后在 .env 填入 TICKFLOW_API_KEY

# 3. 首次初始化（先加自选股，然后只下载自选股数据）
py scripts/init_data.py --watchlist

# 4. 启动系统
py run.py
```

浏览器自动打开 **http://localhost:8501**

### ⏰ 每日推荐工作流

```
盘中每 5 分钟自动轻巡检（09:30~11:32, 13:00~15:05 北京时间）→ 触发击球区即时推送
  ↓
15:10 定时任务自动更新收盘数据 + 估值/推荐校准 + 盘后价位兜底检查
  ↓
🏠 首页看板 → 看双指数大盘 + 击球区高亮横幅 + 数据健康度 + 自选股快照
  ↓
📡 信号中心 → 扫描今日信号 & 导出券商委托单
  ↓
🔍 选股筛选 → 找符合形态标的
  ↓
🔬 回测中心 → 验证策略参数（支持并行网格搜索 & 双舱位核心-卫星回测）
  ↓
💼 持仓管理 → 击球区盯盘 / 一键跟单 / 核心-卫星仓位配置
```

---

## 💡 设计理念

**自选股中心化**——系统所有功能围绕你的自选股展开，不淹没在全市场 5000+ 只股票里。

```
加自选股 → 自动下载数据 → 自动扫描信号 → 页面刷新可见
```

| 对比项 | 传统全市场扫描 | ✅ 本系统（自选股中心） |
|:-------|:-------------|:---------------------|
| 数据量 | 5000+ 只 | 你关注的 N 只 |
| 扫描速度 | 几分钟 | 几秒 |
| 关注度 | 分散 | 聚焦 |
| 信号噪音 | 大量无效信号 | 只产生你关心的信号 |

---

## 📖 功能页面

### 🏠 首页看板
一屏掌握全局：双指数大盘概况（上证/沪深300/深证/创业板）、**击球区联动高亮横幅**、**数据与估值健康度告警面板**（含数据库完整性检查）、自选股快照（趋势/RSI/MA20/PE分位）、今日信号排行、涨跌幅榜及每日复盘报告。

> **数据健康面板**：指标卡片 + 数据源状态 + 自选股/轮动ETF健康度明细 + 一键补采 + 导出健康报告 + 数据库完整性检查。

### 📈 数据浏览
搜索股票/ETF → 选日期范围 → 勾选指标 → 看K线 + 顶部指标卡片。
- 支持：均线(MA5/20/60)、MACD、布林带、RSI
- 默认只列出有数据的标的（股票 + ETF）
- **同花顺风格 K线**：红涨绿跌、四色均线、十字光标联动、昨收/最新价虚线

### 🔬 回测中心（5个Tab）

| Tab | 功能 | 说明 |
|:----|:-----|:------|
| ① **运行回测** | 单次回测/批量自选股 | 选策略→调参数→选股票→运行→权益曲线+月度热力图+滚动夏普 |
| ② **参数优化** | 网格搜索(串行+并行) | 选策略→设优化目标→设参数范围→运行→热力图+最佳参数 |
| ③ **样本外验证** | Walk-forward 滚动验证 | 每折前段挑参、后段验证→逐折对比+样本外拼接曲线+参数稳定性+蒙特卡洛 |
| ④ **多策略对比** | 叠加权益曲线 | 对比单股多策略效果 |
| ⑤ **历史记录** | 过往回测 | 展开查看详情+交易明细 |

**回测特性：**
- ✅ A股费用模型（佣金万2.5/最低5元/印花万5/过户费）
- ✅ 滑点模型（可配置千分之一）
- ✅ 涨跌停限制（主板±10%/ST±5%/创业板±20%）
- ✅ T+1 交易规则
- ✅ **双撮合模式**：`next_open`（次日开盘价撮合，严格杜绝未来函数）与 `current_close`（当日收盘价撮合）
- ✅ **持仓只数控制**：`max_active_positions` 动态控制持仓上限，超额买入信号按置信度横截面排序优选
- ✅ **统一风控挂载**：支持挂载 `RiskManager`，实现固定硬止损、移动跟踪止盈、**保本止损保护**与最大持仓周期退出
- ✅ **大盘牛熊择时网关**：`market_regime_filter` 联动沪深300环境，空头熊市期自动拦截逆势买入，彻底消除假突破磨损并压降最大回撤
- ✅ **自选股智能自适应匹配**：批量回测时每只标的自动匹配其专属最高胜率量化策略，告别单策略削足适履
- ✅ **双轮驱动看板与收益日历**：盈亏比(Profit Factor)、平均单笔盈亏、保本出场单数、月度收益热力图与年度收益日历明细表
- ✅ **决策上下文快照 (Tier 3)**：`context_snapshot` 记录触发信号与成交时当期的关键指标与决策依据
- ✅ **停牌日市值向前结转**：持仓标的停牌当日无 K 线时，按最近一次已知收盘价结转市值，杜绝"停牌一天 = 净值暴跌"的虚假回撤
- ✅ **前复权口径统一**：行情统一为前复权序列，送转派息已内含于价格，回测不再二次叠加现金分红（`handle_corporate_action` 仅保留给不复权数据管道）
- ✅ **涨跌停按交易所规则**：涨跌停价用 `ROUND_HALF_UP` 舍入，封板判定结合当日最高/最低价，只有真正一字板才拒单
- ✅ **ATR 仓位无未来函数**：`next_open` 撮合只用信号日已知数据，执行日收盘价与 ATR 不会反向改写买入股数
- ✅ **撮合规则全链路一致**：网格搜索 / 样本外验证复用单次回测的仓位方式、持仓上限与大盘择时（`build_backtest_options`）
- ✅ **成交量单位整批归一化**：避免前复权因子漂移导致同一标的出现 100 倍成交量断层
- ✅ 评分仓位管理（5%~20% 动态权重）
- ✅ 沪深300基准对比（优先本地离线检索，自动降级网络）
- ✅ 绩效归因（月度热力图/逐年收益/滚动夏普/卡玛比率/最大回撤）
- ✅ 导出报告与交易明细
- 🚀 **网格搜索并行化**：多核 CPU 加速参数优化
- 🧪 **样本外验证框架**：Walk-forward 滚动验证（前段选参 / 后段验证）、参数稳定性检验（最优 vs 邻居）、交易序列蒙特卡洛（重排测路径风险 + 自助重采样测收益不确定性）
- ⚡ **列式行情视图**：`BarFrame` / `BarSeries` 提供 DataFrame 兼容子集，避开 pandas 3.0 移除 `_item_cache` 后每次取列重建 Series 的开销，热点路径提速 2.5~8 倍

### 🔍 选股筛选
按技术因子筛选股票/ETF：均线多头/MACD金叉/RSI范围/放量/布林带/KDJ金叉/涨跌幅。
- 成交量单位规范为“万手”，杜绝百倍放大失真
- 综合评分排序（含类型标记） → 导出 CSV

### 📡 信号中心（4个Tab）

| Tab | 功能 |
|:----|:------|
| ① **实时扫描** | 选策略+范围（自选股/全部有数据股票），带进度条 + 流动性与停牌守卫 |
| ② **历史信号** | 按策略/方向筛选 |
| ③ **信号验证 ⭐** | 验证信号后 N 日涨跌幅 + 胜率统计 |
| ④ **组合信号** | 多策略同标的仲裁（同向共振增强 + 多空冲突净额博弈） |

> 💼 **实盘批量委托单生成器 (Broker-Ready Order Sheet)**：信号扫描后自动按照可用资金与单票上限折算整百股，卖出信号智能联动模拟持仓实际持股数量，支持加折价委托与硬止损价设置，一键导出通用券商 CSV 与通达信/同花顺批量委托 TXT。

### 💼 持仓管理（5个Tab）

| Tab | 功能 |
|:----|:------|
| ① **⭐ 自选股** | 添加/批量移除（表单级封装防跳顶） + 分组管理 + 一键导入 ETF 轮动池 + AI 策略匹配重估 |
| ② **🎯 击球区提醒** | Excel 三表一键导入（「目标价」普通/深度/黄金击球区 + 「备货区」 + 「投资教训」） + 盘中每 5 分钟轻量盯盘 + 手动规则管理/测试推送 + 交易纪律备忘 |
| ③ **📈 模拟持仓** | 买入/分批平仓记账（持久化到 SQLite） + ATR 动态止损/移动止盈雷达 + 实盘交易复盘归因账本 |
| ④ **📡 信号跟单** | 一键跟入/跟出信号到持仓（对齐 ATR 风险平价与双指数熊市半仓） + K线买卖点标注 |
| ⑤ **🧱 核心-卫星估值** | 基本面估值快照（PE-TTM/3年分位/PB/股息率） + 70% 核心底仓 / 30% 卫星趋势仓位与整手建议规划 |

### 📚 策略百科
策略说明 + 参数详情 + 历史回测排行榜。

---

## 🧩 策略体系（四大风格·精选冠军策略）

系统已针对 A 股真实撮合环境（`next_open` 次日开盘价撮合、印花税、佣金与滑点，严格杜绝未来函数）完成严谨回测筛选，在四大交易风格中各保留**实战收益最佳、回撤最小、胜率最高**的 1 个核心策略，并经过深度胜率与风控调优：

| 交易风格 | 策略名称 | 策略文件 | 核心逻辑与胜率增强优化 | 回测表现评价 (10只核心股池) |
|:---|:---|:---|:---|:---|
| ⚡ **短线** | **KDJ超卖企稳与极值高抛** | `kdj_cross.py` | 低位超卖企稳金叉介入，极度超买 (K>=82) 主动止盈落袋防回吐。 | 🏆 **胜率 59.7%**，累计收益 **+25.9%**，最大回撤 15.2% |
| 📈 **中长线** | **双均线顺势趋势追踪** | `ma_cross.py` | 经典快慢均线系统，增加慢线斜率向上校验与 MA60 顺势保护。 | 🏆 累计收益 **+40.8%** (年化 +9.8%)，最大回撤大幅压降至 **13.9%** |
| ↔️ **震荡** | **布林带反转与触轨高抛** | `bollinger_reversal.py` | 触及布林下轨且 RSI<45 超卖共振买入，触及上轨逢高离场。 | 🏆 **胜率高达 60.3%**，累计收益扭亏为盈达到 **+8.0%** |
| 🧩 **综合** | **多因子高置信信号共振** | `signal_combo.py` | 趋势+动量+量能+强弱多维共振打分 (>=2.5分开仓)，过滤透支大阳线。 | 🏆 累计收益 **+47.9%** (🎯年化 **+11.25%**)，夏普比率 **0.60** |

---

## ⚙️ 数据管理

### 数据源级联

```
TickFlow（主力，RESTful + 前复权）
  └─ 失败 → AKShare（备用，免费前复权）
       └─ 失败 → Tushare Pro（备用，需Token）
            └─ 失败 → Baostock（兜底，免费无限量）
```

| 数据源 | 用途 | Token | 熔断保护 | 重试策略 |
|:------:|:-----|:-----:|:---------|:---------|
| **TickFlow** 🏆 | 日线/指数/ETF（前复权） | ✅ | — | 2次重试 |
| **AKShare** | 日线/指数/成分股 | ❌ | 连续20次失败→熔断300s | 3次，指数退避+随机 |
| **Tushare Pro** | 股票列表(含行业)/复权因子 | ✅ | — | 2次重试 |
| **Baostock** | 日线最后兜底 | ❌ | — | 级联自然兜底 |

> **ETF 数据源**：ETF 列表（1600+ 只）与日线均来自 TickFlow（`/v1/exchanges/*/instruments?type=etf` + `/v1/klines`），与股票共用 `daily_price` 表；选股筛选/回测/信号扫描/持仓管理等全功能支持 ETF。

### 常用命令

```bash
# 自选股初始化
py scripts/init_data.py --watchlist

# 增量更新
py scripts/init_data.py --update --days 30 --watchlist

# 全市场模式
py scripts/init_data.py --stocks 300 --resume   # 断点续传
```

### Windows 定时任务

| 任务名 | 触发时间 | 脚本 |
|:-------|:---------|:-----|
| `QuantTrading-DataUpdate` | 每个工作日 15:10 | `scripts/update_data.bat` |

```bash
schtasks /query /tn QuantTrading-DataUpdate  # 查看状态
schtasks /run /tn QuantTrading-DataUpdate   # 手动触发
```

也可以在 Streamlit UI 侧边栏点击 **「🔄 更新自选股数据」** 按钮（带进度条）。

### 配置项（.env）

```
# 数据源
TICKFLOW_API_KEY=             # TickFlow API Key（https://tickflow.org 控制台生成）
TICKFLOW_BASE_URL=            # TickFlow 服务地址（默认 https://api.tickflow.org）
TUSHARE_TOKEN=                # 可选，AKShare不需要

# 回测参数
SLIPPAGE_RATE=0.001          # 滑点千分之一
COMMISSION_RATE=0.00025      # 佣金万2.5
STAMP_TAX_RATE=0.0005        # 印花税万5
DEFAULT_CAPITAL=100000       # 默认资金10万
DATA_START_DATE=20210701     # 数据起始日期

# 定时调度与盘中价位提醒
SCHEDULER_ENABLED=true
SCHEDULER_HOUR=15
SCHEDULER_MINUTE=10
PRICE_ALERT_INTERVAL_MINUTES=5       # 盘中击球区盯盘轮询间隔（分钟）
PRICE_ALERT_DEFAULT_COOLDOWN_DAYS=3  # 同一档位触价冷却天数（日历日）

# 安全
APP_AUTH_ENABLED=false       # 启用登录认证（true/false）
APP_AUTH_PASSWORD=           # 认证密码（APP_AUTH_ENABLED=true 时生效）

# 推送通道（可选，5通道任一）
WECOM_WEBHOOK=               # 企业微信机器人 Webhook
DINGTALK_WEBHOOK=            # 钉钉机器人 Webhook
DINGTALK_SECRET=             # 钉钉加签密钥
SERVER_CHAN_KEY=             # Server酱 Key
PUSHPLUS_TOKEN=              # PushPlus Token
FEISHU_WEBHOOK=              # 飞书机器人 Webhook
```

---

## 🔬 回测引擎

### 核心特性
- **逐日因果律迭代**：加载数据 → 构建日期序列 → 逐日产生信号 → 撮合成交 → 记录权益
- **双撮合执行模式**：
  - `next_open`（次日开盘价撮合）：信号收盘产生，次日开盘买入，严格杜绝回测未来函数
  - `current_close`（当日收盘价撮合）：经典当日收盘即时成交模式
- **持仓规模与动态准入**：`max_active_positions` 控制同时持股总数上限，信号按置信度 score 横截面排序择优买入
- **出场风控管理器 (RiskManager)**：支持固定比例止损、最高浮盈动态跟踪止盈、保本止损保护（锁定本金不转亏）、持仓到期强制平仓
- **大盘牛熊择时网关**：内置熊市空头防守机制，自动过滤下行趋势期的假突破买单，大幅提升胜率并降低回撤
- **智能自适应自选股回测**：根据每只标的历史特性（低波白马 vs 高弹成长）自动匹配专属最高胜率策略与最优风控参数
- **A股完整费用模型**：佣金万2.5（最低5元）、印花税万5（仅卖出）、过户费万0.1、滑点千1
- **风控交易规则**：涨跌停限制、T+1锁定、评分仓位管理（5%~20%）
- **停牌市值结转**：持仓股停牌当日沿用最近一次已知收盘价，避免市值归零污染回撤与夏普
- **前复权口径**：行情为前复权序列，分红送转已内含于价格，不重复叠加现金分红
- **全链路决策快照 (Tier 3)**：交易记录与风控平仓包含 `context_snapshot`，实现完整因果归因
- **绩效全面评估**：总收益、年化收益、最大回撤、夏普比率、卡玛比率(Calmar)、Alpha、Beta、胜率
- **网格搜索**：`grid_search()`（串行）+ `grid_search_parallel()`（并行，利用多核 CPU），预加载数据带 LRU 缓存，多组合复用同一份行情
- **样本外验证**：`walk_forward()` + `parameter_stability()` + `monte_carlo_trades()`（`engine/validation.py`）
- **基准对比**：沪深300归一化权益曲线（优先本地数据库检索，自动降级在线获取）

### 网格搜索并行化

```python
from engine.backtester import grid_search_parallel

results = grid_search_parallel(
    strategy_cls=MyStrategy,
    universe=["000001.SZ"],
    start_date="20240101", end_date="20241231",
    param_grid={"fast": [5, 10, 20], "slow": [30, 60, 120]},
    metric="sharpe_ratio",
    max_workers=4,   # 默认 = CPU 核心数
)
```

### 样本外验证（walk-forward）

网格搜索得到的是**样本内最优**参数，直接当业绩展示会系统性高估。`walk_forward` 把区间切成 n 折，每折只用训练段挑参，再在紧随其后、从未参与选参的测试段运行：

```python
from engine.validation import walk_forward

report = walk_forward(
    strategy_cls=MyStrategy,
    param_grid={"fast": [5, 10], "slow": [20, 30]} ,
    universe=["600900.SH", "600036.SH", "601318.SH"],
    start_date="20200101", end_date="20241231",
    n_splits=4,          # 4 折：测试段互不重叠且首尾相接
    train_ratio=0.7,     # 首折训练段占 70%，之后每折滚动一个测试窗宽度
    metric="total_return",
    execution_mode="next_open",
)
print(report.summary())
```

报告包含三件事：

| 检验 | 回答的问题 | 判读标准 |
|:--|:--|:--|
| **样本外效率** | 收益在样本外衰减了多少 | 样本外均值/样本内均值 ≥ 50% 才算站得住 |
| **参数稳定性** | 最优参数是稳健高原还是孤立尖峰 | 邻居均值/最优值 ≥ 0.7 稳健，< 0.5 高度可疑 |
| **蒙特卡洛** | 换个交易顺序/换批交易会怎样 | 实盘承受能力按重排 95% 分位回撤准备 |

蒙特卡洛刻意分成两个口径，避免常见误用：**重排（permutation）** 不改变盈亏总和，只能测路径风险（回撤可能多深）；**自助重采样（bootstrap）** 才有收益分布，亏损概率取自它。

---

## 📡 消息推送

支持 **5 通道** 自动选择（至少一个成功即返回 True）：

| 通道 | 环境变量 | 配置位置 |
|:-----|:---------|:---------|
| 🔔 Server酱 | `SERVER_CHAN_KEY` | .env |
| 📱 PushPlus | `PUSHPLUS_TOKEN` | .env |
| 💬 企业微信机器人 | `WECOM_WEBHOOK` | .env |
| 🤖 钉钉机器人 | `DINGTALK_WEBHOOK` + `DINGTALK_SECRET` | .env |
| ✈️ 飞书机器人 | `FEISHU_WEBHOOK` | .env |

推送内容：信号日报（TOP5买入/卖出）、回测结果通知、**每日持仓盈亏日报**、**盘中击球区价位提醒卡片**（自动同标的多档合并高亮、联动 PE 分位与适配策略及交易纪律备忘）。

### 数据源 & API 限速
- **Tushare**：令牌桶算法限速（`_TokenBucket`），支持突发请求，长期平均速率稳定
- **AKShare**：指数退避重试（3次）+ 熔断保护（连续20次失败→跳过300s）
- **TickFlow**：`x-api-key` 请求头鉴权，429 限流按异常重试（2次）

---

## 🧪 测试与CI/CD

### 单元测试（402个全部通过）

```bash
# 运行全部测试
py -m pytest tests/ -q

# 运行指定测试文件
py -m pytest tests/test_v0150_price_alerts_excel_import_and_intraday_scheduler.py -v
```

| 测试文件 | 测试数 | 覆盖内容 |
|:---------|:------|:---------|
| `test_models.py` | 11 | Signal/Trade/BacktestResult/StockInfo 数据模型与快照 |
| `test_commission.py` | 18 | 费用计算/滑点/涨跌停/取整手/零量防护（18个边界测试） |
| `test_portfolio.py` | 13 | 买入/卖出/权益计算/除权分红/T+1跨日结转/绩效指标 |
| `test_backtester.py` | 7 | 回测主循环/next_open撮合/持仓上限/零拷贝/网格搜索 |
| `test_backtester_integration.py` | 5 | 真实 cleaner+indicators 集成测试 |
| `test_storage.py` | 24 | SQLite 表 CRUD 全覆盖与 WAL 事务 |
| `test_schema_alignment.py` | 11 | 模型-数据库表结构对齐验证 |
| `test_strategies_coverage.py` | 52 | 策略信号生成与边界条件全覆盖 |
| `test_tier_optimizations.py` | 29 | Tier 1/2/3 优化（零拷贝/除权断层/快照/时序突破/对象布尔） |
| `test_expert_optimizations.py` | 6 | 专家级风控与连接池并发测试 |
| `test_p0_p1_p2.py` | 8 | P0~P2 级历史缺陷回归与防护验证 |
| `test_ui_cache.py` | 8 | Streamlit 缓存机制、HTML 表格与静态 MIME 类型校验 |
| `test_p0_correctness_fixes.py` | 14 | P0 正确性回归（停牌市值结转/保本阈值/收益基准/基准日期对齐/Beta ddof） |
| `test_bar_view.py` | 14 | 列式视图与 DataFrame 接口等价性（切片/负索引/NaN/回退路径） |
| `test_validation.py` | 18 | 样本外验证（折切分无穿越/收益复利一致/参数稳定性/蒙特卡洛双口径） |
| `test_p1_correctness_fixes.py` | 29 | P0/P1 正确性回归（断层判定/安全全量替换/成交量单位/涨跌停舍入与封板/ATR 无未来函数/风控克隆/撮合规则透传） |
| `test_v0150_price_alerts_excel_import_and_intraday_scheduler.py` | 14 | Excel 导入入自选/三档击球区/冷却与节假日过滤/腾讯盘口/Linux 时区与调度闭环 |

### CI/CD

项目已配置 GitHub Actions（`.github/workflows/ci.yml`），每次 push/PR 自动执行 `ruff` 语法检查（F821/E9 等）与全部 `33` 个测试模块的 `402` 项测试。

---

## 📦 依赖

所有依赖已锁定版本，见 `requirements.txt`。

### 核心
| 包 | 版本 | 用途 |
|:---|:----|:------|
| streamlit | 1.58.0 | Web UI 框架 |
| pandas | 3.0.3 | 数据处理 |
| numpy | 2.2.4 | 数值计算 |
| openpyxl | 3.1.5 | Excel 目标价工作簿解析导入 |
| plotly | 6.8.0 | 交互图表 |

### 数据源
| 包 | 版本 | 用途 |
|:---|:----|:------|
| akshare | 1.18.64 | 🏆 主力数据源 |
| tushare | 1.4.29 | 备用数据源 |
| baostock | 0.9.2 | 兜底数据源 |
| requests | 2.33.1 | HTTP 请求 |

### 其他
| 包 | 版本 | 用途 |
|:---|:----|:------|
| apscheduler | 3.11.2 | 定时调度 |
| python-dotenv | 1.2.2 | 配置管理 |
| pytest | 9.1.1 | 单元测试 |

---

## 🏗️ 系统架构

```
quant-trading/
├── app/                      # Streamlit 7 个功能页面
│   ├── main.py               # 主入口 + 侧边栏（登录认证 + 数据库恢复确认）
│   ├── dashboard.py          # 🏠 首页看板（含数据健康面板）
│   ├── data_viewer.py        # 📈 数据浏览/K线（同花顺风格）
│   ├── backtest.py           # 🔬 回测中心（+ 并行网格搜索 + 结果对比 UI）
│   ├── signal.py             # 📡 信号中心（含 CSV 导出）
│   ├── portfolio.py          # 💼 持仓管理（含 CSV 导出）
│   ├── screener.py           # 🔍 选股筛选（股票+ETF）
│   ├── theme.py              # 主题样式（响应式移动端适配）
│   └── strategy_intro.py     # 📚 策略百科（按风格分组）
├── core/                     # 配置 + 数据模型 + 自定义异常
│   ├── config.py             # .env 配置加载（集中化配置，消除魔法数字）
│   ├── models.py             # Signal/Trade/BacktestResult/StockInfo
│   └── exceptions.py         # 自定义异常体系（QuantError 及子类）
├── data/                     # 数据层
│   ├── fetcher.py            # 多源级联（TickFlow→AKShare→Tushare→Baostock）+ ETF
│   ├── fetcher_base.py       # DataSource 抽象基类 + DAILY_COLUMNS 常量
│   ├── fetcher_circuit.py    # CircuitBreaker 熔断 + TokenBucket 限流
│   ├── storage.py            # SQLite CRUD（连接池 + 版本化迁移 + 批量写入）
│   ├── indicators.py         # 技术指标（MA/MACD/RSI/BOLL/KDJ/ATR）
│   └── cleaner.py            # 数据清洗（OHLC校验/停牌过滤/去重）
├── engine/                   # 回测与执行引擎
│   ├── backtester.py         # 回测主循环 + next_open/current_close 双撮合 + 零拷贝
│   ├── bar_view.py           # 列式只读视图（BarFrame/BarSeries，DataFrame 兼容子集）
│   ├── validation.py         # 样本外验证（walk-forward + 参数稳定性 + 蒙特卡洛）
│   ├── portfolio.py          # 组合管理（滑点/费用/除权除息/权益跟踪）
│   ├── position.py           # 持仓类（T+1规则 + __bool__ 语义）
│   ├── risk_manager.py       # 统一风控管理器（硬止损/跟踪止盈/周期退出）
│   ├── commission.py         # A股费用模型（佣金/印花税/过户费/零量防护）
│   └── scanner.py            # 信号扫描器（并行扫描 + 缓存，支持股票+ETF）
├── services/                 # 服务层（解耦 UI 与数据访问）
│   ├── alert_service.py      # 击球区三档价位提醒、Excel 导入与盘中巡检服务
│   ├── backtest_service.py   # 回测/网格搜索/对比服务
│   ├── data_service.py       # 数据查询/更新服务（断层检测 + 安全全量替换 + 单位对齐）
│   ├── position_service.py   # 持仓诊断与交易归因账本服务
│   ├── signal_service.py     # 信号扫描/仲裁/数据健康检查服务
│   ├── strategy_recommender.py # 零前视样本外策略适配推荐引擎
│   ├── validators.py         # 输入校验（股票代码/日期/资金）
│   └── valuation_service.py  # 估值快照抓取与核心-卫星 70/30 配置规划服务
├── strategies/               # 4大风格核心策略 + 多资产ETF动量轮动（自动发现注册）
├── scripts/                  # 运维脚本（init_data / docker_launcher / 计划任务脚本）
├── scheduler/                # APScheduler 定时调度（15:10 更新闭环 + 盘中5分钟价位巡检 + 独立心跳服务）
├── notifier/                 # 消息推送（5通道：Server酱/PushPlus/企微/钉钉/飞书）
├── tests/                    # 402 个单元与回归测试（33个测试模块全部通过）
├── .github/workflows/        # CI/CD
├── CHANGELOG.md              # 更新日志
└── requirements.txt          # 版本锁定
```

---

## ➕ 添加新策略

3 步完成：

```python
# 1. strategies/my_strategy.py 新建文件
from strategies.base import BaseStrategy
from core.models import Signal

class MyStrategy(BaseStrategy):
    name = "my_strategy"
    description = "自定义策略说明"
    param_schema = {
        "period": {"default": 20, "desc": "计算周期"},
    }

    def on_bar(self, trade_date, data, portfolio=None):
        signals = []
        for ts_code, df in data.items():
            row = df.iloc[-1]
            # 你的信号逻辑
            signals.append(Signal(
                ts_code=ts_code, trade_date=row["trade_date"],
                strategy=self.name, direction="BUY",
                score=0.8, price_ref=row["close"],
                reason="信号原因",
            ))
        return signals

# 2. strategies/__init__.py 注册一行
#    在 STRATEGY_REGISTRY 中加入:
#    "my_strategy": MyStrategy,

# 3. 重启 Streamlit，自动识别
```

---

## 📜 Changelog

详见 [CHANGELOG.md](./CHANGELOG.md)

### v0.15.0 关键更新（2026-12-16）

- 🎯 **三档击球区与盘中 5 分钟价位提醒闭环** — 数据库 v9 迁移新增 `price_alert` / `investment_note` 表；新增 `services/alert_service.py` 与持仓页「🎯 击球区提醒」工作台，支持「普通 / 深度 / 黄金」三档监测及「止盈警戒」，跨档同日自动合并推送并联动 PE 分位、适配策略与交易纪律备忘，支持 `cooldown` 冷却天数与 `once` 单次暂停，首页顶部同步展示击球区高亮横幅。
- 📥 **Excel 目标价工作簿一键导入** — 解析「目标价 / 备货区 / 投资教训」，精准区分上证指数(`000001.SH`)与平安银行(`000001.SZ`)，指数只建规则不入个股自选，相关个股自动加入自选并按前复权保护拉齐历史行情、估值与策略标签。
- ⏱️ **盘中轻量巡检与跨平台加固** — `run.py` 内嵌启动 APScheduler，新增交易日盘中每 5 分钟腾讯轻量盘口抓价（含瞬时断连重试、法定节假日陈旧盘口过滤、`15:10` 收盘兜底与 `INFO` 日志）；新增 `beijing_now()` 保证裸机 UTC Linux 主机按北京时间运行，修复 Windows `schtasks` GBK 输出 `UnicodeDecodeError`，补齐 `openpyxl==3.1.5`。
- 🎨 **全站 UI / 样式深度优化** — 消除 `st.iframe` 引起的 `MutationObserver` 报错、修复顶部顶栏模糊遮挡 `h1` 标题、统一指标卡等高、表格与按钮防折行、K线图例与标题分离、模拟持仓买入日期框扩容并移除自选股重复的 K线快览。
- 🧪 **402 项测试全量通过** — 33 个测试模块 100% 通过，`ruff` 零问题，7 个页面 `AppTest` 渲染验证通过。

### v0.4.6 关键更新（2026-11-12）

- 🧪 **策略推荐去除选择偏差** — `strategy_recommender` 改为训练段 70% 选策略、测试段 30% 冻结策略单独回测；界面标签与推荐理由只引用样本外业绩，新增 `is_oos` / `train_window` / `test_window` / `oos_*` 字段，样本外成交 <3 次时不展示业绩标签
- 📐 **Wilder 指标口径修正** — RSI / ATR 改标准 Wilder（前 N 个 delta 的 SMA 作种子后递推），预热期输出 NaN 而非短窗均值或中性 50；旧 `ewm(alpha=1/n)` 首值可差 13 个 RSI 点
- 🚦 **撮合真实性** — 封板判定改用「滑点 + 涨跌停裁剪后」的最终成交价，堵住略低于涨停价的委托绕过一字板拒单；`current_close` 模式下一字跌停未成交卖单跨日重试；新增参与率上限 `MAX_PARTICIPATION_RATE` 与平方根冲击成本 `SLIPPAGE_IMPACT_K`（**默认关闭**，保持既有回测基线，开启后需重跑基线）
- 🛡️ **数据与迁移安全** — 迁移改为声明式逐版本事务，DDL 失败即回滚且不推进 `user_version`（v5 新增 `notify_log` 推送幂等表）；更新锁元数据原子写、所有权 token 校验、半截 JSON 不再误判孤儿锁、Win64 句柄修正；Tushare 复权因子为空或覆盖率不足一律放弃该源；`get_instrument_list()` 补回 `industry/is_st/list_date/delist_date`，修复 ST 判定与行业启发式恒失效；新增 `get_point_in_time_universe()` 为历史股票池回填预留接口
- 🔒 **安全加固** — 移除硬编码默认口令 `quant123`（开启认证必须设 ≥8 位密码或 PBKDF2 哈希），恒定时间比较 + 会话 8 小时过期 + 失败退避；Webhook 强制 https + 官方域名白名单 + 禁私网 IP + 禁重定向，日志对 URL/token 正则脱敏，响应体只记状态码
- ⏱️ **调度幂等** — Windows 计划任务与 APScheduler 双入口当日只推一次（`notify_log` 去重键），日志 handler 去重并在 `stop()` 时移除
- 🔧 **工程规范** — 新增 `pyproject.toml`（ruff / mypy / pytest）与 `requirements-dev.txt`；CI 增加 ruff F821 零容忍门禁与全量报告，import 冒烟检查失败即让 CI 失败；ruff 首次扫描发现并修复 `scripts/init_data.py` 中 `pd` 未导入导致的 NameError
- 🧪 **297 项测试全量通过** — 新增 `test_p2_hardening_fixes.py`(19)

> **已知限制（本轮未处理）**：幸存者偏差需要回填退市股历史行情（本地数据源暂无），`get_point_in_time_universe()` 目前仅在 `stock_basic.delist_date` 有数据时生效；组合层行业/相关性约束、`app/backtest.py`(2144 行) 拆分与熔断器状态持久化待排期。

### v0.4.5 关键更新（2026-11-12）

- 🛡️ **数据丢失链条堵死** — 除权断层判定改为多证据分级（重叠交易日同日价格 / 可信涨跌幅 / 相邻交易日超板块涨跌停），合法涨停与长期停牌复牌不再被误判；新增 `replace_daily()` 安全全量替换（行数与起点校验 + 压缩备份 + 单事务）与 `resync_full_history()`（起点取库内最早日、重拉失败整次放弃、绝不写回断裂数据）
- 📊 **成交量单位污染已清洗** — `clean_daily` 改为整批判定，不再用前复权价做逐行分母；新增 `align_volume_unit()` 与 `scripts/repair_volume_units.py`。真实库中 `601318.SH` 的 2812 行「手」已归一为「股」，消除 2026-07-31 的 99.69 倍断层（替换前已自动备份）
- 🎯 **ATR 仓位未来函数修复** — `next_open` 撮合只用信号日已知数据，执行日收盘价/ATR 不再改写买入股数
- 🚦 **涨跌停判定修正** — 封板判定接入当日 high/low（只有一字板才拒单），涨跌停价改用交易所 `ROUND_HALF_UP`，修复 769 个价位的 1 分钱偏差
- ⚙️ **撮合规则全链路透传** — 新增 `build_backtest_options()`，网格搜索 / 并行网格 / walk-forward / 参数稳定性统一使用与单次回测相同的仓位、持仓上限与择时配置；风控克隆统一到 `clone_risk_manager()`，不再静默丢掉保本止损配置
- 🧪 **278 项测试全量通过** — 新增 `test_p1_correctness_fixes.py`(29)

### v0.4.4 关键更新（2026-11-06）

- 🧪 **样本外验证框架** — 新增 `engine/validation.py`：Walk-forward 滚动验证（每折前段挑参、后段验证，测试段严格不参与选参）+ 参数稳定性检验（最优 vs 邻居，识别孤立尖峰）+ 交易序列蒙特卡洛（重排测路径风险、自助重采样测收益不确定性）。回测中心新增「样本外验证」Tab，含逐折对比、样本外拼接净值、分布直方图与 Markdown 导出
- ⚡ **回测提速 3.5s → 1.1s** — 消除 `date_index` 的 `iterrows` 构建（单次 2.7s）、新增 `engine/bar_view.py` 列式只读视图（绕过 pandas 3.0 移除 `_item_cache` 后每次取列重建 Series 的开销）、主循环改 numpy 直读、ST 与基准收益加缓存。四条内置策略指标完全一致，单策略提速 2.5~8 倍
- 🗂️ **网格搜索数据复用** — `preload_backtest_data` 加 LRU 缓存，多组合与多折共享同一份预计算指标；`grid_search()` 新增 `preloaded_data` 入参
- 🧪 **249 项测试全量通过** — 新增 `test_bar_view.py`(14) 与 `test_validation.py`(18)；测试套件耗时 66.9s → 26.8s

### v0.4.3 关键更新（2026-11-06）

- 🩺 **停牌日持仓市值向前结转** — 修复持仓标的停牌当日市值被按 0 计的缺陷。实测（600900.SH 停牌区间买入持有）最大回撤由 **21.87% 修正为 2.56%**、夏普 0.24 → 0.34，此前回撤与风险指标被系统性放大
- ⚖️ **保本单判定改为相对成交额** — 由固定 15 元绝对阈值改为 `|盈亏|/成交额 <= 0.1%`，与资金规模脱钩问题解决，阈值支持 `.env` 配置
- 📐 **总收益率分母修正** — 改用 `initial_capital` 而非首日收盘权益，消除首日成交带来的系统性偏移
- 🎯 **Alpha/Beta 基准按日期精确对齐** — 由尾部截断改为 `trade_date` join；同时修正 `np.cov(ddof=1)` 与 `np.var(ddof=0)` 混用导致 Beta 放大 `n/(n-1)` 倍的问题
- 📖 **前复权口径澄清** — 明确送转派息已内含于前复权价格，回测不重复叠加现金分红
- 🧪 **217 项测试全量通过** — 新增 14 项 P0 正确性回归测试

### v0.4.2 关键更新（2026-11-06）

- 🎯 **自选股 AI 策略智能推荐与性格诊断** — 研发 `services/strategy_recommender.py` 智能推荐引擎，结合历史行情对 4 大冠军策略进行快速真实撮合回测，自动为自选股计算最佳适配策略、胜率与收益。
- 💼 **持仓管理「推荐策略」列** — 在自选股列表中增加推荐策略展示，一目了然看清适合做短线 KDJ、震荡布林还是中长线均线趋势。
- 🔍 **添加自选股实时诊断与回测匹配** — 搜索选中标的时即时展现 AI 策略诊断卡片，添加标的时自动下载日线并进行深度策略回测校准。
- 📊 **标的数据补全** — 彻底补齐士兰微 (`600460.SH`) 完整 5 年日线历史数据（1296 条）。
- 🧪 **201 项测试全量通过** — 新增策略推荐单元测试，全量 201 项自动化测试 100% 通过。

### v0.4.1 关键更新（2026-11-05）

- 🏆 **四大风格精选冠军策略** — 对历史策略在 A 股次日开盘 (`next_open`) 实盘撮合环境下全量回测，精简保留胜率最高、回撤最低的四大王牌策略（短线 KDJ、中长线 MA趋势、震荡 BOLL反转、综合 信号共振），全方位优化胜率与假突破过滤
- 🌐 **页面导航与 URL 双向同步** — 侧边栏单选导航与浏览器 URL (`?page=...`) 实时双向同步，支持 F5 刷新保留当前页面、直链直接定位与常用别名智能映射（如 `?page=bt`）
- 🎨 **布局体验与空白 div 深度修复** — 彻底消除主区域及侧边栏标题上方的空白占位 div，收缩顶部冗余内边距，实现主界面与侧边栏标题顶格贴合
- 🔍 **多股票搜索交互升级** — 回测与信号扫描的多股票选择全面升级为带实时模糊搜索的多选框控件 (`st.multiselect`)
- 🧪 **196 个测试用例全部通过** — 新增 URL 路由与切页自动化测试套件，全量 196 个用例 100% 通过

### v0.4.0 关键更新（2026-09-16）

- 🛡️ **突破策略因果律时序隔离** — 修复海龟突破 (`turtle.py`) 与唐奇安通道 (`donchian_breakout.py`) 时序基准错位，引入隔离的昨日基准 `prev_high_n` / `prev_upper`，彻底消除突破次日连阳重复发射买入信号的重大隐患
- 🔍 **背离与形态时序严密化** — 修复 MACD / RSI 背离统计窗口包含今日导致底背离判定恒假的逻辑死锁；布林收口引入昨日状态容错
- 🧱 **除权除息断层保护 (Tier 2 架构)** — `DataService` 与 `init_data.py` 全面接入 `check_split_dividend_anomaly`，在增量同步时自动识别前复权基准重置，并自动清空陈旧缓存全量重取
- 🧭 **统一出场风控管理器** — 新增 `engine/risk_manager.py`，支持固定比例硬止损、动态跟踪止盈（最高浮盈激活 + 高点回撤锁定）、最大持仓天数自动退出
- 📸 **全链路决策快照 (Tier 3 架构)** — 交易记录与风控平仓包含 `context_snapshot`，完整记录买卖当时的市场状态与决策依据
- 💼 **券商实盘批量委托单生成器** — 信号中心新增 Broker-Ready Order Sheet，支持按资金上限与加折价自动算手，智能匹配当前实际持仓卖出股数，一键导出通达信/同花顺/通用券商格式
- ⚖️ **多策略冲突仲裁与净额博弈** — `resolve_signal_conflicts` 实现同向共振增强增信与多空冲突净额博弈（Net Score），消除相反信号互搏
- 🏷️ **界面与表格列结构规范** — 模拟持仓与自选股列表统一格式化为规范复合“股票”列，去除冗余的“代码”与“名称”列；成交量规范统一为“万手”；表单级多选封装彻底防跳顶
- 🧪 **191 个测试用例全部通过** — 12 个测试套件 100% 通过，涵盖模型、策略、存储、风控与 UI 缓存

### v0.3.0 关键更新
- 🔄 **自选股中心化重构** — 所有功能围绕自选股
- 🧩 **17个策略** — 短线(4)/震荡(5)/中长线(6)/综合(2)，按风格分类展示
- 🚀 **并行网格搜索** — 多核 CPU 加速参数优化
- 🧪 **89个单元测试+集成测试** — 7个测试文件全覆盖
- 🩺 **数据健康面板 + 数据库完整性检查** — 启动时自动校验
- 💬 **5通道推送 + 持仓日报** — 信号推送 + 每日盈亏推送（新增飞书）
- 🏆 **TickFlow 数据源** — 日线/指数/ETF 主力数据源（前复权，RESTful）
- 📊 **ETF 全功能支持** — 列表+日线+筛选+回测+信号+持仓全链路
- 🔐 **SQLite 锁优化** — WAL模式 + timeout + 文件锁防双写
- ⚡ **信号扫描缓存** — 当天已扫过的直接返回数据库结果
- 🤖 **策略自动发现** — importlib 扫描目录，新增策略零配置
- 📋 **CI/CD + 模型对齐测试** — GitHub Actions + 表结构验证

---

<p align="center">
  Made with ❤️ for A股量化 | v0.15.0
</p>
