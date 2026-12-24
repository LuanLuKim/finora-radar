#!/usr/bin/env bash
# Bật Finora Radar bằng một lệnh: bash scripts/vnpt/run.sh     Dừng: Ctrl+C
# Đổi cổng: FINORA_WEB_PORT=9000 bash ...   Làm lại từ đầu: FINORA_DB_PATH=var/ten-moi.sqlite bash ...
set -eu
cd "$(dirname "$0")/../.."
py=${PYTHON:-.venv/bin/python}; [ -x "$py" ] || py=../.venv/bin/python; [ -x "$py" ] || py=python3
busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
free() { local p=$1; while busy "$p"; do p=$((p + 1)); done; echo "$p"; }
export FINORA_API_PORT=${FINORA_API_PORT:-$(free 18000)} FINORA_WEB_PORT=${FINORA_WEB_PORT:-$(free 18080)}
for p in "$FINORA_API_PORT" "$FINORA_WEB_PORT"; do if busy "$p"; then echo "Cổng $p đang có chương trình khác dùng."; exit 1; fi; done
export PYTHONPATH=src FINORA_VNPT=1 FINORA_DEMO=0 FINORA_MONITOR_SECONDS=0 FINORA_FEATURED=MCH-951
export FINORA_VNPT_OCR=${FINORA_VNPT_OCR:-local} FINORA_AI_MODE=${FINORA_AI_MODE:-live}
export FINORA_DATASET=$PWD/var/vnpt/seed-44/demo/package FINORA_AS_OF=2026-12-02T23:59:59+07:00
export FINORA_ACCOUNT_STORES=MCH-951:owner,MCH-952:owner FINORA_DB_PATH=${FINORA_DB_PATH:-$PWD/var/radar-demo.sqlite}
export FINORA_BACKEND_URL=http://127.0.0.1:$FINORA_API_PORT
[ -d "$FINORA_DATASET" ] || "$py" -B -m scripts.vnpt.build --seed 44 --split demo
"$py" -B -m backend.api.server & api=$!
node src/frontend/server.mjs & web=$!
trap 'kill $api $web 2>/dev/null || true' EXIT INT TERM
until curl -sf -o /dev/null "http://127.0.0.1:$FINORA_WEB_PORT/api/session/accounts"; do
  kill -0 $api 2>/dev/null && kill -0 $web 2>/dev/null || { echo "Khởi động lỗi, xem dòng báo lỗi phía trên."; exit 1; }
  sleep 0.3
done
echo; echo "Mở: http://127.0.0.1:$FINORA_WEB_PORT/?shop=MCH-951&vnpt=1#assurance   (chọn Nguyễn Thu Mai)"
wait -n $api $web
