#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

compose_cmd() {
    docker compose "$@"
}

ensure_docker() {
    if ! command -v docker >/dev/null 2>&1; then
        echo "[错误] 未检测到 docker，请先安装 Docker Engine。" >&2
        exit 1
    fi
    if ! docker compose version >/dev/null 2>&1; then
        echo "[错误] 未检测到 docker compose (v2)，请安装 docker-compose-plugin。" >&2
        exit 1
    fi
}

cmd_init() {
    ensure_docker
    mkdir -p storage/backups logs
    if [ ! -f .env ]; then
        if [ -f .env.example ]; then
            cp .env.example .env
            sed -i.bak 's|^DB_PATH=.*|DB_PATH=/app/storage/quant.db|' .env && rm -f .env.bak
            echo "[完成] 已根据 .env.example 创建 .env（DB_PATH 已设为 /app/storage/quant.db）。"
        else
            echo "[警告] 未找到 .env.example，请手动创建 .env 文件。"
        fi
    else
        echo "[跳过] .env 已存在，保留现有配置。"
    fi
    echo ""
    echo "下一步建议："
    echo "  1. 如需公网访问，请在 .env 中开启登录认证："
    echo "     APP_AUTH_ENABLED=true"
    echo "     运行 ./deploy.sh hash-password 生成 APP_AUTH_PASSWORD_HASH 并写入 .env"
    echo "  2. 填写数据源密钥（如 TICKFLOW_API_KEY / TUSHARE_TOKEN）和推送通知配置。"
    echo "  3. 一键启动服务: ./deploy.sh up"
}

cmd_up() {
    ensure_docker
    mkdir -p storage/backups logs
    local use_build="false"
    local profiles=()
    for arg in "$@"; do
        case "$arg" in
            --build) use_build="true" ;;
            --https) profiles=(--profile https) ;;
            *)
                echo "[错误] up 不支持参数: $arg" >&2
                exit 1
                ;;
        esac
    done

    if [ "$use_build" = "true" ]; then
        if [ ! -f docker-compose.build.yml ] || [ ! -f Dockerfile ]; then
            echo "[错误] 缺少 Dockerfile 或 docker-compose.build.yml，无法本地构建。请去掉 --build 直接拉取镜像。" >&2
            exit 1
        fi
        compose_cmd -f docker-compose.yml -f docker-compose.build.yml "${profiles[@]}" up -d --build
        return
    fi

    if compose_cmd "${profiles[@]}" pull; then
        compose_cmd "${profiles[@]}" up -d
    elif [ -f Dockerfile ] && [ -f docker-compose.build.yml ]; then
        echo "[提示] 预构建镜像拉取失败，自动回退为本地源码构建..."
        compose_cmd -f docker-compose.yml -f docker-compose.build.yml "${profiles[@]}" up -d --build
    else
        echo "[错误] 镜像拉取失败，且当前目录无 Dockerfile 可用于本地构建。" >&2
        exit 1
    fi
}

cmd_down() {
    ensure_docker
    compose_cmd --profile https down
}

cmd_restart() {
    ensure_docker
    compose_cmd restart
}

cmd_update() {
    ensure_docker
    local use_build="false"
    local profiles=()
    for arg in "$@"; do
        case "$arg" in
            --build) use_build="true" ;;
            --https) profiles=(--profile https) ;;
            *)
                echo "[错误] update 不支持参数: $arg" >&2
                exit 1
                ;;
        esac
    done

    if [ -d .git ]; then
        git pull --ff-only || true
    fi

    if [ "$use_build" = "true" ]; then
        compose_cmd -f docker-compose.yml -f docker-compose.build.yml "${profiles[@]}" build
        compose_cmd -f docker-compose.yml -f docker-compose.build.yml "${profiles[@]}" up -d --remove-orphans
    else
        if compose_cmd "${profiles[@]}" pull; then
            compose_cmd "${profiles[@]}" up -d --remove-orphans
        elif [ -f Dockerfile ] && [ -f docker-compose.build.yml ]; then
            echo "[提示] 预构建镜像拉取失败，自动回退为本地源码构建..."
            compose_cmd -f docker-compose.yml -f docker-compose.build.yml "${profiles[@]}" build
            compose_cmd -f docker-compose.yml -f docker-compose.build.yml "${profiles[@]}" up -d --remove-orphans
        else
            echo "[错误] 镜像拉取失败，请检查网络或 GHCR 镜像权限。" >&2
            exit 1
        fi
    fi
}

cmd_logs() {
    ensure_docker
    local service="${1:-}"
    if [ -n "$service" ]; then
        compose_cmd logs -f --tail=200 "$service"
    else
        compose_cmd logs -f --tail=100
    fi
}

cmd_status() {
    ensure_docker
    compose_cmd ps
}

cmd_init_data() {
    ensure_docker
    if [ "$#" -eq 0 ]; then
        compose_cmd exec web python scripts/init_data.py --watchlist
    else
        compose_cmd exec web python scripts/init_data.py "$@"
    fi
}

cmd_run_update() {
    ensure_docker
    compose_cmd exec scheduler python scripts/run_scheduled_update.py
}

cmd_backup() {
    ensure_docker
    mkdir -p storage/backups
    local filename="quant_$(date +%Y%m%d_%H%M%S).db"
    compose_cmd exec -T web python -c \
        "from pathlib import Path; from data.storage import backup_database; backup_database(Path('/app/storage/backups/$filename')); print('/app/storage/backups/$filename')"
    echo "[完成] 热备已保存至 ./storage/backups/$filename"
}

cmd_hash_password() {
    local pwd1 pwd2
    read -rsp "请输入要设置的登录密码（至少 8 位）: " pwd1
    echo ""
    if [ "${#pwd1}" -lt 8 ]; then
        echo "[错误] 密码长度至少 8 位。" >&2
        exit 1
    fi
    read -rsp "请再次输入密码确认: " pwd2
    echo ""
    if [ "$pwd1" != "$pwd2" ]; then
        echo "[错误] 两次输入密码不一致。" >&2
        exit 1
    fi

    local py_cmd=(python3)
    if ! command -v python3 >/dev/null 2>&1; then
        ensure_docker
        py_cmd=(docker compose run --rm --no-deps web python)
    fi

    QUANT_RAW_PWD="$pwd1" "${py_cmd[@]}" -c '
import hashlib, os
pwd = os.environ["QUANT_RAW_PWD"]
salt = os.urandom(16)
iters = 200000
dk = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), salt, iters)
print(f"APP_AUTH_PASSWORD_HASH={iters}${salt.hex()}${dk.hex()}")
'
}

cmd_help() {
    cat <<'EOF'
A股量化交易系统 - Docker 部署管理脚本

用法: ./deploy.sh <命令> [参数]

命令:
  init                       初始化运行目录 (storage/, logs/) 与 .env 配置
  up [--build] [--https]     启动服务（默认拉取 GHCR 预构建镜像；--build 本地构建；--https 启用 Caddy HTTPS）
  down                       停止并移除容器（保留 storage/ 和 logs/ 数据）
  restart                    重启所有服务
  update [--build] [--https] 拉取最新镜像（或代码并重建）并滚动更新容器
  logs [service]             查看实时日志（可选 web / scheduler / caddy）
  status                     查看容器运行与健康检查状态
  init-data [args]           执行数据初始化（默认 --watchlist，可传 --stocks 300 等）
  run-update                 手动触发一次定时数据更新 + 信号扫描 + 推送
  backup                     在线热备 SQLite 数据库到 ./storage/backups/
  hash-password              生成 PBKDF2-HMAC-SHA256 密码哈希用于 .env
  help                       显示本帮助信息
EOF
}

main() {
    local subcmd="${1:-help}"
    shift || true
    case "$subcmd" in
        init) cmd_init "$@" ;;
        up) cmd_up "$@" ;;
        down) cmd_down "$@" ;;
        restart) cmd_restart "$@" ;;
        update) cmd_update "$@" ;;
        logs) cmd_logs "$@" ;;
        status) cmd_status "$@" ;;
        init-data) cmd_init_data "$@" ;;
        run-update) cmd_run_update "$@" ;;
        backup) cmd_backup "$@" ;;
        hash-password) cmd_hash_password "$@" ;;
        help|-h|--help) cmd_help ;;
        *)
            echo "[错误] 未知命令: $subcmd" >&2
            cmd_help
            exit 1
            ;;
    esac
}

main "$@"
