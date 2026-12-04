#!/usr/bin/env bash
# Остановить веб-интерфейс
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID="$HERE/webui/run/webui.pid"
if [[ -f "$PID" ]] && kill -0 "$(cat "$PID")" 2>/dev/null; then
  kill "$(cat "$PID")" && echo "остановлен"
else
  echo "не запущен"
fi
rm -f "$PID"
