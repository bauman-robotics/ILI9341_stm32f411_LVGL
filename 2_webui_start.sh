#!/usr/bin/env bash
# Запуск веб-интерфейса платы (FastAPI + uvicorn) на 127.0.0.1:8077
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$HERE/.venv/bin/python"
LOG="$HERE/webui/logs/webui.log"
PID="$HERE/webui/run/webui.pid"
mkdir -p "$HERE/webui/logs" "$HERE/webui/run"

if [[ -f "$PID" ]] && kill -0 "$(cat "$PID")" 2>/dev/null; then
  echo "уже запущен, pid $(cat "$PID")"; exit 0
fi

nohup "$PY" "$HERE/webui/app.py" --port 8077 >> "$LOG" 2>&1 &
echo $! > "$PID"
sleep 2
if kill -0 "$(cat "$PID")" 2>/dev/null; then
  echo "веб-интерфейс: http://127.0.0.1:8077  (pid $(cat "$PID"))"
else
  echo "не стартовал, смотрите $LOG"; tail -20 "$LOG"; exit 1
fi
