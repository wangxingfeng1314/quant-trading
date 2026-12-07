#!/usr/bin/env bash
set -euo pipefail

REPO_OWNER="${REPO_OWNER:-wangxingfeng1314}"
REPO_NAME="${REPO_NAME:-quant-trading}"
REPO_BRANCH="${REPO_BRANCH:-master}"
RAW_BASE="https://raw.githubusercontent.com/${REPO_OWNER}/${REPO_NAME}/${REPO_BRANCH}"
REPO_URL="https://github.com/${REPO_OWNER}/${REPO_NAME}.git"

AUTO_YES="false"
for arg in "$@"; do
    case "$arg" in
        -y|--yes) AUTO_YES="true" ;;
        -h|--help)
            cat <<'EOF'
A股量化交易系统 - 一键部署安装脚本

用法:
  bash <(curl -fsSL https://raw.githubusercontent.com/wangxingfeng1314/quant-trading/master/install.sh)
  curl -fsSL https://raw.githubusercontent.com/wangxingfeng1314/quant-trading/master/install.sh | bash -s -- -y

环境变量（可选，非交互模式适用）:
  INSTALL_DIR        安装目录（默认: $HOME/quant-trading）
  DEPLOY_MODE        部署方式: pull（默认，拉取 GHCR 镜像）或 build（拉取源码本地构建）
  WEB_PORT           Web 访问端口（默认: 8501）
  APP_AUTH_PASSWORD  开启登录认证并设置密码（至少 8 位）
  TICKFLOW_API_KEY   TickFlow 数据源 API Key
  DOMAIN             绑定域名（填写后自动启用 Caddy HTTPS）
EOF
            exit 0
            ;;
    esac
done

HAS_TTY="false"
if [ -t 0 ] || [ -r /dev/tty ]; then
    HAS_TTY="true"
fi

prompt_read() {
    local prompt_text="$1"
    local default_val="${2:-}"
    local var_name="$3"
    local silent="${4:-false}"
    local input=""

    if [ "$AUTO_YES" = "true" ] || [ "$HAS_TTY" != "true" ]; then
        printf -v "$var_name" '%s' "$default_val"
        return
    fi

    if [ "$silent" = "true" ]; then
        read -rsp "$prompt_text" input </dev/tty
        echo "" >/dev/tty
    else
        read -rp "$prompt_text" input </dev/tty
    fi

    if [ -z "$input" ]; then
        input="$default_val"
    fi
    printf -v "$var_name" '%s' "$input"
}

run_sudo() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    elif command -v sudo >/dev/null 2>&1; then
        sudo "$@"
    else
        echo "[错误] 需要 root 或 sudo 权限执行: $*" >&2
        exit 1
    fi
}

upsert_env_var() {
    local file="$1"
    local key="$2"
    local val="$3"
    local tmp
    tmp="$(mktemp)"
    awk -v k="$key" -v v="$val" '
        BEGIN { updated = 0 }
        $0 ~ "^#?[[:space:]]*" k "=" {
            if (!updated) {
                print k "=" v
                updated = 1
            }
            next
        }
        { print }
        END {
            if (!updated) {
                print k "=" v
            }
        }
    ' "$file" > "$tmp"
    mv "$tmp" "$file"
}

detect_system() {
    local arch os_name mem_kb swap_kb mem_mb
    arch="$(uname -m)"
    os_name="$(uname -s)"
    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        os_name="${PRETTY_NAME:-$os_name}"
    fi
    echo "[系统] 操作系统: ${os_name} | 架构: ${arch}"

    if [ -r /proc/meminfo ]; then
        mem_kb="$(awk '/^MemTotal:/ {print $2}' /proc/meminfo || echo 0)"
        swap_kb="$(awk '/^SwapTotal:/ {print $2}' /proc/meminfo || echo 0)"
        mem_mb=$((mem_kb / 1024))
        echo "[硬件] 内存: ${mem_mb} MB | Swap: $((swap_kb / 1024)) MB"
        if [ "$mem_mb" -gt 0 ] && [ "$mem_mb" -le 1536 ] && [ "$swap_kb" -eq 0 ]; then
            LOW_MEM_NO_SWAP="true"
            echo ""
            echo "⚠️  检测到当前主机内存 <= 1.5GB 且未开启 Swap（如甲骨文免费 E2.1.Micro）："
            echo "   建议先执行以下命令添加 2GB Swap 防止 OOM："
            echo "   sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile"
            echo ""
        fi
    fi
}

install_docker_if_needed() {
    if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
        echo "[检测] Docker & Docker Compose v2 已就绪。"
        return
    fi

    local do_install="Y"
    if [ "$AUTO_YES" != "true" ] && [ "$HAS_TTY" = "true" ]; then
        prompt_read "未检测到 Docker 或 Compose v2，是否自动安装？[Y/n]: " "Y" do_install
    fi
    case "$do_install" in
        [nN]*)
            echo "[退出] 请先安装 Docker 与 docker-compose-plugin 后重新运行本脚本。"
            exit 1
            ;;
    esac

    local os_id=""
    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        os_id="${ID:-}"
    fi

    if [ "$os_id" = "ol" ] || [ "$os_id" = "rhel" ] || [ "$os_id" = "centos" ] || [ "$os_id" = "rocky" ] || [ "$os_id" = "almalinux" ]; then
        echo "[安装] 在 ${os_id} 上安装 Docker CE..."
        run_sudo dnf install -y dnf-utils git curl
        run_sudo dnf config-manager --add-repo https://download.docker.com/linux/centos/docker-ce.repo
        run_sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
        run_sudo systemctl enable --now docker
    else
        echo "[安装] 使用官方脚本安装 Docker..."
        curl -fsSL https://get.docker.com | run_sudo sh
        if command -v systemctl >/dev/null 2>&1; then
            run_sudo systemctl enable --now docker || true
        fi
    fi

    if [ "$(id -u)" -ne 0 ]; then
        run_sudo usermod -aG docker "$USER" || true
    fi
}

docker_cmd_prefix() {
    if docker info >/dev/null 2>&1; then
        echo ""
    elif command -v sudo >/dev/null 2>&1 && sudo docker info >/dev/null 2>&1; then
        echo "sudo"
    else
        echo ""
    fi
}

generate_password_hash() {
    local raw_pwd="$1"
    if command -v python3 >/dev/null 2>&1; then
        QUANT_RAW_PWD="$raw_pwd" python3 -c '
import hashlib, os
pwd = os.environ["QUANT_RAW_PWD"]
salt = os.urandom(16)
iters = 200000
dk = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), salt, iters)
print(f"{iters}${salt.hex()}${dk.hex()}")
'
        return 0
    fi
    return 1
}

main() {
    echo "============================================================"
    echo "   📊 A股量化交易系统 - Docker 一键部署向导"
    echo "   📦 仓库: https://github.com/${REPO_OWNER}/${REPO_NAME}"
    echo "============================================================"
    echo ""

    LOW_MEM_NO_SWAP="false"
    detect_system
    install_docker_if_needed

    local default_dir="${INSTALL_DIR:-$HOME/quant-trading}"
    local target_dir=""
    prompt_read "1) 安装目录 [默认: ${default_dir}]: " "$default_dir" target_dir

    local default_mode="${DEPLOY_MODE:-pull}"
    local mode_choice=""
    if [ "$default_mode" = "build" ]; then
        mode_choice="2"
    else
        mode_choice="1"
    fi
    if [ "$AUTO_YES" != "true" ] && [ "$HAS_TTY" = "true" ]; then
        echo "2) 选择部署方式："
        echo "   [1] 拉取 GitHub 预构建镜像（推荐，无需克隆源码，分钟级启动）"
        echo "   [2] 克隆完整仓库并本地构建镜像（适合二次开发或自定义修改）"
        prompt_read "请输入选项 [1/2，默认 1]: " "1" mode_choice
    fi
    if [ "$mode_choice" = "2" ]; then
        DEPLOY_MODE="build"
    else
        DEPLOY_MODE="pull"
    fi

    local web_port=""
    prompt_read "3) Web 访问端口 [默认: ${WEB_PORT:-8501}]: " "${WEB_PORT:-8501}" web_port

    local auth_pwd="${APP_AUTH_PASSWORD:-}"
    if [ -z "$auth_pwd" ] && [ "$AUTO_YES" != "true" ] && [ "$HAS_TTY" = "true" ]; then
        local enable_auth=""
        prompt_read "4) 公网部署建议开启登录认证，是否现在设置密码？[Y/n]: " "Y" enable_auth
        case "$enable_auth" in
            [nN]*) ;;
            *)
                while true; do
                    prompt_read "   请输入登录密码（至少 8 位）: " "" auth_pwd true
                    if [ "${#auth_pwd}" -lt 8 ]; then
                        echo "   ⚠️  密码至少 8 位，请重新输入。"
                        continue
                    fi
                    local auth_pwd2=""
                    prompt_read "   请再次输入确认: " "" auth_pwd2 true
                    if [ "$auth_pwd" != "$auth_pwd2" ]; then
                        echo "   ⚠️  两次密码不一致，请重新输入。"
                        auth_pwd=""
                        continue
                    fi
                    break
                done
                ;;
        esac
    fi

    local tickflow_key="${TICKFLOW_API_KEY:-}"
    if [ -z "$tickflow_key" ]; then
        prompt_read "5) TickFlow API Key（可选，直接回车跳过，稍后可在 .env 填写）: " "" tickflow_key
    fi

    local domain_val="${DOMAIN:-}"
    if [ -z "$domain_val" ]; then
        prompt_read "6) 绑定域名启用 Caddy 自动 HTTPS（可选，直接回车跳过使用 HTTP）: " "" domain_val
    fi

    echo ""
    echo "[准备] 正在准备部署目录: ${target_dir}"
    mkdir -p "${target_dir}/docker" "${target_dir}/storage/backups" "${target_dir}/logs"

    if [ "$DEPLOY_MODE" = "build" ]; then
        if ! command -v git >/dev/null 2>&1; then
            echo "[错误] 本地构建模式需要 git，请先安装 git。" >&2
            exit 1
        fi
        if [ -d "${target_dir}/.git" ]; then
            echo "[更新] 检测到已有仓库，拉取最新代码..."
            git -C "$target_dir" pull --ff-only || true
        elif [ -z "$(ls -A "$target_dir" 2>/dev/null | grep -vE '^(docker|storage|logs)$' || true)" ]; then
            local tmp_clone
            tmp_clone="$(mktemp -d)"
            git clone --depth 1 --branch "$REPO_BRANCH" "$REPO_URL" "$tmp_clone"
            cp -a "$tmp_clone"/. "$target_dir"/
            rm -rf "$tmp_clone"
        else
            echo "[提示] 目录非空，更新核心部署文件..."
            curl -fsSL "${RAW_BASE}/docker-compose.yml" -o "${target_dir}/docker-compose.yml"
            curl -fsSL "${RAW_BASE}/docker-compose.build.yml" -o "${target_dir}/docker-compose.build.yml"
            curl -fsSL "${RAW_BASE}/Dockerfile" -o "${target_dir}/Dockerfile"
            curl -fsSL "${RAW_BASE}/deploy.sh" -o "${target_dir}/deploy.sh"
        fi
    else
        echo "[下载] 拉取精简部署文件（无需克隆源码）..."
        curl -fsSL "${RAW_BASE}/docker-compose.yml" -o "${target_dir}/docker-compose.yml"
        curl -fsSL "${RAW_BASE}/.env.example" -o "${target_dir}/.env.example"
        curl -fsSL "${RAW_BASE}/deploy.sh" -o "${target_dir}/deploy.sh"
        curl -fsSL "${RAW_BASE}/docker/Caddyfile" -o "${target_dir}/docker/Caddyfile"
    fi

    chmod +x "${target_dir}/deploy.sh"
    if [ -f "${target_dir}/docker/entrypoint.sh" ]; then
        chmod +x "${target_dir}/docker/entrypoint.sh"
    fi

    cd "$target_dir"
    if [ ! -f .env ]; then
        cp .env.example .env
    fi

    upsert_env_var .env "DB_PATH" "/app/storage/quant.db"
    upsert_env_var .env "LOG_DIR" "/app/logs"
    upsert_env_var .env "WEB_PORT" "$web_port"

    if [ "$LOW_MEM_NO_SWAP" = "true" ]; then
        upsert_env_var .env "SCANNER_PARALLEL_WORKERS" "1"
    fi

    if [ -n "$tickflow_key" ]; then
        upsert_env_var .env "TICKFLOW_API_KEY" "$tickflow_key"
    fi

    if [ -n "$auth_pwd" ]; then
        upsert_env_var .env "APP_AUTH_ENABLED" "true"
        local pwd_hash=""
        if pwd_hash="$(generate_password_hash "$auth_pwd")"; then
            upsert_env_var .env "APP_AUTH_PASSWORD" ""
            upsert_env_var .env "APP_AUTH_PASSWORD_HASH" "$pwd_hash"
        else
            upsert_env_var .env "APP_AUTH_PASSWORD" "$auth_pwd"
        fi
    fi

    local up_args=()
    if [ "$DEPLOY_MODE" = "build" ]; then
        up_args+=(--build)
    fi
    if [ -n "$domain_val" ]; then
        upsert_env_var .env "DOMAIN" "$domain_val"
        upsert_env_var .env "BIND_HOST" "127.0.0.1"
        up_args+=(--https)
    fi

    echo ""
    echo "[启动] 正在启动服务..."
    local sudo_prefix
    sudo_prefix="$(docker_cmd_prefix)"
    if [ -n "$sudo_prefix" ]; then
        $sudo_prefix ./deploy.sh up "${up_args[@]}"
    else
        ./deploy.sh up "${up_args[@]}"
    fi

    local pub_ip=""
    pub_ip="$(curl -fsS --max-time 3 https://api.ipify.org 2>/dev/null || echo "<服务器IP>")"

    echo ""
    echo "============================================================"
    echo "  ✅ A股量化交易系统部署完成！"
    echo "============================================================"
    if [ -n "$domain_val" ]; then
        echo "  🌐 访问地址: https://${domain_val}"
    else
        echo "  🌐 访问地址: http://${pub_ip}:${web_port}"
    fi
    echo "  📁 安装目录: ${target_dir}"
    echo "  🗄️  数据目录: ${target_dir}/storage"
    echo ""
    echo "  ⚠️  甲骨文云提醒：请在 OCI 控制台 VCN 安全列表及系统防火墙放行对应端口！"
    echo ""
    echo "  常用运维命令（在 ${target_dir} 目录下执行）："
    echo "    ./deploy.sh status              # 查看容器状态"
    echo "    ./deploy.sh logs                # 查看实时日志"
    echo "    ./deploy.sh init-data           # 首次初始化自选股数据"
    echo "    ./deploy.sh run-update          # 手动执行一次更新+扫信号+推送"
    echo "    ./deploy.sh backup              # 在线热备数据库"
    echo "    ./deploy.sh update              # 一键升级到最新版本"
    echo "============================================================"
}

main "$@"
