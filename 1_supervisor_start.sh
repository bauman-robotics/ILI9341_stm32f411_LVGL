#!/usr/bin/env bash
# Поднять супервизор проекта 31_Dsh_ili9341_stm32f411.
#
#   ./supervisor_start.sh                    # http://127.0.0.1:8095
#   SUP_PORT=8096 ./supervisor_start.sh
#
# Запускать в обычном терминале: супервизору нужен доступ к /dev/bus/usb
# (ST-Link) и /dev/ttyUSB0 (UART). В песочнице агента /dev изолирован.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUP_DIR="$HERE/supervisor"
PY="${PYTHON:-python3}"
PORT="${SUP_PORT:-8095}"
PIDFILE="$SUP_DIR/run/supervisor.pid"
LOG="$SUP_DIR/logs/supervisor.log"
URL="http://127.0.0.1:$PORT"

mkdir -p "$SUP_DIR/run" "$SUP_DIR/logs" "$SUP_DIR/data/debug"

# --- уже запущен? Спрашиваем сам процесс: pid может быть не виден из другого
#     namespace, поэтому проверка через kill -0 тут не показатель -----------
if curl -sf --max-time 2 "$URL/api/ping" >/dev/null 2>&1; then
  pid="$(curl -sf --max-time 2 "$URL/api/ping" | sed -n 's/.*"pid" *: *\([0-9]\+\).*/\1/p')"
  echo "уже работает: pid=${pid:-?}  $URL"
  exit 0
fi
rm -f "$PIDFILE"

# --- зависимости ------------------------------------------------------------
command -v "$PY" >/dev/null || { echo "нет $PY" >&2; exit 1; }
command -v st-flash >/dev/null || echo "предупреждение: st-flash не найден, ST-Link работать не будет" >&2
"$PY" -c "import serial" 2>/dev/null || echo "предупреждение: нет pyserial, UART работать не будет" >&2

# --- старт ------------------------------------------------------------------
: >>"$LOG"
echo "--- $(date -Is) старт ---" >>"$LOG"
nohup "$PY" "$SUP_DIR/supervisor.py" --port "$PORT" >>"$LOG" 2>&1 &
pid=$!
echo "$pid" >"$PIDFILE"

# --- ждём готовности --------------------------------------------------------
for _ in $(seq 1 50); do
  if curl -sf --max-time 1 "$URL/api/ping" >/dev/null 2>&1; then
    break
  fi
  if ! kill -0 "$pid" 2>/dev/null; then
    echo "супервизор упал при старте, лог:" >&2
    tail -20 "$LOG" >&2
    rm -f "$PIDFILE"
    exit 1
  fi
  sleep 0.2
done

if ! curl -sf --max-time 2 "$URL/api/ping" >/dev/null 2>&1; then
  echo "не дождались ответа от $URL, лог:" >&2
  tail -20 "$LOG" >&2
  exit 1
fi

# --- краткий отчёт ----------------------------------------------------------
"$PY" - "$URL" <<'PYEOF'
import json, sys, urllib.request
url = sys.argv[1]
d = json.load(urllib.request.urlopen(url + "/api/status", timeout=15))
sl = d.get("stlink", {})
info = sl.get("info", {})
print(f"супервизор : {url}   pid={d['supervisor']['pid']}")
print(f"ST-Link    : {'найден ' + info.get('dev-type', '') if sl.get('found') else 'НЕ НАЙДЕН'}"
      f"{' sn=' + info['serial'] if info.get('serial') else ''}")
ports = [p["device"] for p in d.get("ports", [])]
print(f"UART       : {', '.join(ports) if ports else 'нет'}")
b = d.get("build")
print(f"сборка     : {b['size']} байт, crc32 {b['crc32']} ({b['mtime']})" if b else "сборка     : нет")
print(f"журнал     : {d['audit']}")
PYEOF

echo "лог: $LOG"
