#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_HOST="${TANK_ARENA_HOST:-127.0.0.1}"
BACKEND_PORT="${TANK_ARENA_PORT:-8000}"
FRONTEND_PORT="${TANK_ARENA_FRONTEND_PORT:-5173}"

BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  echo ""
  echo "[Tank Arena] 正在停止前后端服务..."
  if [[ -n "${FRONTEND_PID}" ]] && kill -0 "${FRONTEND_PID}" 2>/dev/null; then
    kill "${FRONTEND_PID}" 2>/dev/null || true
  fi
  if [[ -n "${BACKEND_PID}" ]] && kill -0 "${BACKEND_PID}" 2>/dev/null; then
    kill "${BACKEND_PID}" 2>/dev/null || true
  fi
  wait 2>/dev/null || true
  echo "[Tank Arena] 已安全退出。"
}
trap cleanup INT TERM EXIT

# 1. Start backend (suppress noisy GET/DELETE access logs)
cd "${ROOT_DIR}"
uv run arena-cli serve --host "${BACKEND_HOST}" --port "${BACKEND_PORT}" --no-access-log --log-level warning &
BACKEND_PID=$!

for _ in $(seq 1 40); do
  if curl -fsS "http://${BACKEND_HOST}:${BACKEND_PORT}/api/health" >/dev/null 2>&1; then
    break
  fi
  sleep 0.25
done

# 2. Ensure frontend deps and start Vite dev server quietly
cd "${ROOT_DIR}/frontend"
if [[ ! -d "node_modules" ]]; then
  echo "[Tank Arena] 检测到未安装前端依赖，正在执行 npm install..."
  npm install --silent
fi

npm run dev -- --host 127.0.0.1 --port "${FRONTEND_PORT}" --logLevel warn >/dev/null 2>&1 &
FRONTEND_PID=$!

for _ in $(seq 1 40); do
  if curl -fsS "http://127.0.0.1:${FRONTEND_PORT}" >/dev/null 2>&1; then
    break
  fi
  sleep 0.25
done

print_banner() {
  local C1=$'\033[1;36m'   # Bright Cyan
  local C2=$'\033[1;94m'   # Bright Blue
  local C3=$'\033[1;35m'   # Magenta
  local C4=$'\033[1;95m'   # Bright Magenta
  local G1=$'\033[1;92m'   # Bright Green
  local G2=$'\033[1;32m'   # Green
  local G3=$'\033[0;32m'   # Dark Green
  local Y1=$'\033[1;93m'   # Bright Yellow
  local R1=$'\033[1;91m'   # Bright Red
  local W1=$'\033[1;97m'   # Bold White
  local D1=$'\033[0;90m'   # Dim Gray
  local D2=$'\033[1;37m'   # Light Gray
  local RST=$'\033[0m'
  local URL="http://127.0.0.1:${FRONTEND_PORT}"

  printf "\n"
  printf "%s   ████████╗ █████╗ ███╗   ██╗██╗  ██╗%s     %s █████╗ ██████╗ ███████╗███╗   ██╗ █████╗ %s\n" "$C1" "$RST" "$C3" "$RST"
  printf "%s   ╚══██╔══╝██╔══██╗████╗  ██║██║ ██╔╝%s     %s██╔══██╗██╔══██╗██╔════╝████╗  ██║██╔══██╗%s\n" "$C1" "$RST" "$C3" "$RST"
  printf "%s      ██║   ███████║██╔██╗ ██║█████╔╝ %s     %s███████║██████╔╝█████╗  ██╔██╗ ██║███████║%s\n" "$C2" "$RST" "$C4" "$RST"
  printf "%s      ██║   ██╔══██║██║╚██╗██║██╔═██╗ %s     %s██╔══██║██╔══██╗██╔══╝  ██║╚██╗██║██╔══██║%s\n" "$C2" "$RST" "$C4" "$RST"
  printf "%s      ██║   ██║  ██║██║ ╚████║██║  ██╗%s     %s██║  ██║██║  ██║███████╗██║ ╚████║██║  ██║%s\n" "$C2" "$RST" "$C3" "$RST"
  printf "%s      ╚═╝   ╚═╝  ╚═╝╚═╝  ╚═══╝╚═╝  ╚═╝%s     %s╚═╝  ╚═╝╚═╝  ╚═╝╚══════╝╚═╝  ╚═══╝╚═╝  ╚═╝%s\n" "$C2" "$RST" "$C3" "$RST"
  printf "\n"
  printf "%s               ▄█▄  _%s\n" "$D1" "$RST"
  printf "%s         ▄▄███████████▄▄%s____                                       %s✦%s\n" "$G1" "$D2" "$Y1" "$RST"
  printf "%s      ▄███████████████████▄%s▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄██▄%s  %s─ ─ ═ %s✺%s💥%s\n" "$G1" "$D2" "$RST" "$Y1" "$R1" "$Y1" "$RST"
  printf "%s     ███████████████████████████%s▀▀▀%s\n" "$G2" "$G1" "$RST"
  printf "%s  ▄▄███████████████████████████████▄▄%s       %s╭────────────────────────────────╮%s\n" "$G3" "$RST" "$D1" "$RST"
  printf "%s █████████████████████████████████████▄%s     %s│%s %s● ONLINE%s                       %s│%s\n" "$G2" "$RST" "$D1" "$RST" "$G1" "$RST" "$D1" "$RST"
  printf "%s ▀███████████████████████████████████▀%s      %s│%s %s游戏入口%s  %s%-21s%s%s│%s\n" "$D2" "$RST" "$D1" "$RST" "$C1" "$RST" "$W1" "$URL" "$RST" "$D1" "$RST"
  printf "%s  ╰─(◉)══(◉)══(◉)══(◉)══(◉)══(◉)══(◉)─╯%s      %s│%s %s停止服务%s  %s按 Ctrl + C 退出%s      %s│%s\n" "$D1" "$RST" "$D1" "$RST" "$Y1" "$RST" "$D2" "$RST" "$D1" "$RST"
  printf "                                            %s╰────────────────────────────────╯%s\n\n" "$D1" "$RST"
}

print_banner

wait
