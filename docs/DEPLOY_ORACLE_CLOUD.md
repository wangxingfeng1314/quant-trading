# 甲骨文云 (Oracle Cloud / OCI) Linux Docker 部署指南

本指南适用于在甲骨文云（Oracle Cloud Infrastructure, OCI）Linux 服务器上使用 Docker 一键部署 **A股量化交易系统**，兼容 **x86_64 (AMD64)** 与 **ARM64 (Ampere A1)** 架构，支持 **Ubuntu** 与 **Oracle Linux**。

---

## ⚡ 最快方式：一行命令一键部署

登录甲骨文云服务器后，直接执行：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/wangxingfeng1314/quant-trading/master/install.sh)
```

向导会自动完成以下工作：
- 检测架构与内存（若为免费 1GB RAM 实例自动设置 `SCANNER_PARALLEL_WORKERS=1` 并提示 Swap）
- 如未安装 Docker / Compose v2，自动安装并配置开机自启
- 选择 **拉取 GHCR 预构建镜像（零克隆，推荐）** 或 **克隆仓库本地构建**
- 交互设置端口、PBKDF2 登录密码哈希、TickFlow Key 与可选域名自动 HTTPS（Caddy）

> 💡 **关于 GitHub GHCR 预构建镜像**：仓库已配置 `.github/workflows/docker-publish.yml`，每次推送代码会自动构建 `linux/amd64` + `linux/arm64` 双架构镜像并发布至 `ghcr.io/wangxingfeng1314/quant-trading:latest`。首次推送后，请在 GitHub 仓库右侧 **Packages** 中将包可见性设为 **Public**，此后任意服务器即可免登录直接拉取。

---

## 1. 部署架构说明

通过 `docker-compose.yml` 编排以下服务：

| 服务 | 容器名 | 作用 | 健康检查 |
| :--- | :--- | :--- | :--- |
| `web` | `quant-web` | Streamlit Web 看板（默认监听 `8501` 端口） | `curl -fsS http://127.0.0.1:8501/_stcore/health` |
| `scheduler` | `quant-scheduler` | 独立定时调度服务（每日收盘后自动更新数据、扫描信号、推送通知） | `python -m scheduler.service --healthcheck` |
| `caddy` *(可选)* | `quant-caddy` | 启用 `--https` 时提供反向代理与 Let's Encrypt 自动 HTTPS | 监听 `80` / `443` |

数据持久化挂载（**避免覆盖代码目录 `/app/data`**）：
- `./storage` → `/app/storage`（存放 `quant.db`、WAL 文件、热备份 `backups/`、调度器心跳 `.scheduler_heartbeat.json` 与更新锁 `.update.lock`）
- `./logs` → `/app/logs`（存放 `quant.log`、`scheduler.log`、`scheduler_service.log`、`init_data.log`）

---

## 2. 甲骨文云防火墙与安全组放行

OCI 需要同时配置 **云控制台安全列表（VCN Security List）** 和 **云服务器系统防火墙**，否则外部无法访问端口。

### 2.1 OCI 控制台（VCN Security List）
1. 登录 Oracle Cloud 控制台 → **Networking** → **Virtual Cloud Networks** → 选择实例所在的 VCN → **Security Lists** → **Default Security List**。
2. 点击 **Add Ingress Rules**，按需放行端口：
   - **直接访问 Streamlit（HTTP）**：Source CIDR `0.0.0.0/0`（建议尽量限制为你的常用 IP），Protocol `TCP`，Destination Port Range `8501`。
   - **使用 Caddy HTTPS**：放行 TCP `80` 和 `443`（无需公网暴露 `8501`）。

### 2.2 云主机系统防火墙

**Ubuntu (OCI 镜像默认带 iptables 规则，需放行并持久化)：**
```bash
# 方式 A：直接放行 8501（或 80/443）
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 8501 -j ACCEPT
# 如启用 HTTPS：
# sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
# sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save
```

**Oracle Linux 8 / 9 (默认使用 firewalld)：**
```bash
sudo firewall-cmd --permanent --add-port=8501/tcp
# 如启用 HTTPS：
# sudo firewall-cmd --permanent --add-service=http
# sudo firewall-cmd --permanent --add-service=https
sudo firewall-cmd --reload
```

---

## 3. 安装 Docker 与 Docker Compose v2

### 3.1 Ubuntu (22.04 / 24.04，AMD64 & ARM64 通用)
```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker

# 验证安装
docker --version
docker compose version
```

### 3.2 Oracle Linux 8 / 9 (AMD64 & ARM64 通用)
```bash
sudo dnf install -y dnf-utils git curl
sudo dnf config-manager --add-repo https://download.docker.com/linux/centos/docker-ce.repo
sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
newgrp docker

docker --version
docker compose version
```

---

## 4. 免费版 1GB 内存机型优化（VM.Standard.E2.1.Micro）

如果你使用的是甲骨文免费 **1GB RAM** 实例（`E2.1.Micro`），**强烈建议**先创建 2GB Swap 并限制扫描并行度，防止安装或扫描时 OOM：

```bash
# 1. 创建 2GB Swap 交换空间
sudo fallocate -l 2G /swapfile || sudo dd if=/dev/zero of=/swapfile bs=1M count=2048
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

2. 在 `.env` 中限制多进程扫描核数：
```env
SCANNER_PARALLEL_WORKERS=1
```

*(ARM64 Ampere A1 4核 24GB 内存实例无需上述限制，可保持默认 `SCANNER_PARALLEL_WORKERS=0` 自动利用多核。)*

---

## 5. 上传项目并迁移本地数据库（可选）

### 5.1 上传项目代码到服务器
在本地 Windows PowerShell 中，或直接在服务器上 `git clone`：
```bash
# 服务器端拉取（如已托管至 Git 仓库）
git clone <你的仓库地址> quant-trading
cd quant-trading
```
或者从本地打包上传（排除 `.venv`、`__pycache__`、本地大日志等）：
```powershell
# 在本地 Windows E:\wxf\claude\quant-trading 目录执行
scp -r app core data engine notifier scheduler scripts services strategies .streamlit Dockerfile docker-compose.yml .dockerignore .env.example deploy.sh requirements.txt docker docs <用户>@<服务器IP>:~/quant-trading/
```

确保脚本具有可执行权限（Linux 端）：
```bash
cd ~/quant-trading
chmod +x deploy.sh docker/entrypoint.sh
```

### 5.2 安全迁移本地 Windows 数据库（含自选股/持仓/历史K线）
> ⚠️ **不要直接复制正在运行的 `quant.db`！** SQLite 开启了 WAL 模式，直接拷贝可能遗漏 `quant.db-wal` 中的未落盘事务。

1. **在本地 Windows 端做一次在线热备**（或停止本地运行后拷贝）：
   - 方式一：打开本地 Web 界面侧边栏，点击 **「💾 备份数据库」**，在 `data/backups/` 下生成完整一致的 `quant_YYYYMMDD_HHMMSS.db`。
   - 方式二：命令行生成热备：
     ```powershell
     py -c "from pathlib import Path; from data.storage import backup_database; backup_database(Path('data/backups/migrate.db'))"
     ```
2. **上传热备文件到服务器的 `storage/quant.db`**：
   ```powershell
   ssh <用户>@<服务器IP> "mkdir -p ~/quant-trading/storage/backups ~/quant-trading/logs"
   scp data/backups/migrate.db <用户>@<服务器IP>:~/quant-trading/storage/quant.db
   ```

---

## 6. 初始化配置与公网安全加固

```bash
cd ~/quant-trading
./deploy.sh init
```

编辑 `.env`，**公网部署务必开启登录认证**：
1. 生成 PBKDF2-HMAC-SHA256 密码哈希（避免明文密码落盘）：
   ```bash
   ./deploy.sh hash-password
   ```
2. 将输出的 `APP_AUTH_PASSWORD_HASH=200000$...` 粘贴到 `.env` 中，并设置：
   ```env
   APP_AUTH_ENABLED=true
   APP_AUTH_PASSWORD=
   APP_AUTH_PASSWORD_HASH=200000$<你的salt>$<你的hash>
   ```
3. 填入数据源与推送配置（如 `TICKFLOW_API_KEY`、`TUSHARE_TOKEN`、`SERVER_CHAN_KEY` / `WECOM_WEBHOOK` 等）。

### 可选：使用 Caddy 绑定域名开启 HTTPS
1. 将你的域名 A 记录解析到甲骨文云服务器公网 IP。
2. 在 `.env` 中配置：
   ```env
   DOMAIN=quant.yourdomain.com
   BIND_HOST=127.0.0.1
   ```
   *(将 `BIND_HOST=127.0.0.1` 后，8501 端口仅在本机回环监听，外部只能通过 Caddy 的 443 HTTPS 访问。)*

---

## 7. 启动与日常运维命令

```bash
# 1. 启动服务（默认拉取 GHCR 预构建镜像；如未公开或需本地源码构建请加 --build）
./deploy.sh up
#    本地源码构建：
#    ./deploy.sh up --build
#    启用 Caddy 自动 HTTPS（可与 --build 组合）：
#    ./deploy.sh up --https

# 2. 查看容器状态与健康检查（确认 quant-web 和 quant-scheduler 均为 healthy）
./deploy.sh status

# 3. 首次初始化数据（如果未从本地迁移数据库）
./deploy.sh init-data --watchlist
#    或初始化前 300 只股票：
#    ./deploy.sh init-data --stocks 300

# 4. 手动触发一次完整的「更新 → 扫描 → 推送」闭环测试
./deploy.sh run-update

# 5. 查看实时日志
./deploy.sh logs             # 全部容器
./deploy.sh logs web         # 仅 Web
./deploy.sh logs scheduler   # 仅定时任务

# 6. 在线热备数据库到 ./storage/backups/
./deploy.sh backup

# 7. 更新升级（拉取最新 GHCR 镜像并滚动更新；本地构建模式加 --build）
./deploy.sh update           # 或 ./deploy.sh update --build --https

# 8. 停止服务（保留 ./storage 和 ./logs 数据）
./deploy.sh down
```

---

## 8. 常见问题排查

1. **容器内行情接口超时或被境内数据源限流**
   - 甲骨文云海外节点（如东京/首尔/圣何塞）访问部分境内免费接口（AKShare/东方财富等）可能出现间歇性超时。
   - 建议优先配置 **TickFlow (`TICKFLOW_API_KEY`)** 作为主力数据源，或在 `.env` 中配置 `HTTP_PROXY` / `HTTPS_PROXY`。
2. **显示 `scheduler` 处于 unhealthy 或「调度服务未运行」**
   - 执行 `./deploy.sh logs scheduler` 查看报错。
   - 若你在 `.env` 中设置了 `SCHEDULER_ENABLED=false`，`scheduler` 容器仍会保持存活并正常通过 `--healthcheck`。
3. **两个容器同时操作出现更新锁提示**
   - `quant-web` 与 `quant-scheduler` 共享 `./storage/.update.lock`，并带有容器 `hostname` 隔离与自动陈旧锁回收（默认 600 秒）；可在 Web 侧边栏点击「🔓 强制重置更新锁」或稍等片刻。
4. **ARM64 (Ampere A1) 首次构建较慢**
   - 部分科学计算包若无对应 wheel 会在 `builder` 阶段从源码编译，通常需 3~6 分钟，属正常现象；后续更新代码只要 `requirements.txt` 不变会命中 Docker 层缓存，几秒即可完成。
