#!/usr/bin/env bash
# Определяет, какая прошивка сейчас в STM32F411 (через ST-Link) и какому
# из трёх проектов она соответствует.
#
# Запускать в обычном терминале (не в песочнице DSH): нужен доступ к
# /dev/bus/usb/<bus>/<dev> для 0483:3748.
#
#   ./identify_loaded_firmware.sh            # прочитать чип и определить
#   ./identify_loaded_firmware.sh fw.bin     # проанализировать готовый дамп
#
set -uo pipefail

FW="${1:-/tmp/fw_loaded.bin}"
ADDR="0x08000000"
SIZE="0x80000"   # 512 KB — весь флеш STM32F411CE

# ---------------------------------------------------------------- чтение чипа
if [ ! -f "$FW" ]; then
  echo "== ST-Link =="
  if ! st-info --probe; then
    echo
    echo "НЕТ ДОСТУПА К ST-Link (libusb -4) — починить так:"
    echo "  lsusb | grep 0483                       # найти bus/device"
    echo "  sudo chmod 666 /dev/bus/usb/<bus>/<dev>"
    echo "или постоянное udev-правило:"
    echo "  echo 'SUBSYSTEM==\"usb\", ATTR{idVendor}==\"0483\", MODE=\"666\"' | \\"
    echo "    sudo tee /etc/udev/rules.d/49-stlink.rules && sudo udevadm control -R"
    exit 1
  fi
  echo
  echo "== чтение $SIZE байт из $ADDR =="
  st-flash read "$FW" "$ADDR" "$SIZE" || exit 1
fi

[ -s "$FW" ] || { echo "дамп пустой: $FW"; exit 1; }

# --------------------------------------------------------------- разбор дампа
TXT="$(strings -n 4 "$FW" | tr -d '\r')"

# Последний непустой байт (0xFF = стёртый флеш) — реальный размер прошивки
USED=$(python3 - "$FW" <<'PY'
import sys
d = open(sys.argv[1], 'rb').read()
end = len(d)
while end > 0 and d[end-1] in (0xFF, 0x00):
    end -= 1
print(end)
PY
)

echo
echo "== дамп =="
printf '  файл:   %s\n' "$FW"
printf '  размер: %s байт записано (из %s прочитано)\n' "$USED" "$((SIZE))"
printf '  CRC32:  %s\n' "$(python3 -c "import zlib,sys;print('%08X'%zlib.crc32(open(sys.argv[1],'rb').read()))" "$FW")"
printf '  vector: SP=%s  Reset=%s\n' \
  "$(python3 -c "import struct,sys;d=open(sys.argv[1],'rb').read(8);print(hex(struct.unpack('<I',d[0:4])[0]))" "$FW")" \
  "$(python3 -c "import struct,sys;d=open(sys.argv[1],'rb').read(8);print(hex(struct.unpack('<I',d[4:8])[0]))" "$FW")"

# ------------------------------------------------------------- сигнатуры
# (метка|подпись) — подписи взяты из исходников соответствующих проектов
declare -A SIGS
SIGS[FreeRTOS_ILI9341_stm32f411]='
QWERTY keyboard layout drawn
Task: QWERTY Keyboard Layout
FREERTOS: Creating TouchTask
MALLOC FAILED - Out of heap memory
STACK OVERFLOW in task
Cyclic scrolling text with Font1_2x
TOUCH: TouchTask started
Task: Alphabet Display
'
SIGS[LVGL_ILI9341_stm32f411_LVGL]='
Touchscreen Calibration
Tap buttons to test touchscreen
Btn1 CLICKED
Button presses will appear here
Touch screen to draw dots
Touchscreen Test
'
SIGS[ChibiOS_ILI9341_stm32f411_ChibiOS]='
VELOCITY FACTOR
REFERENCE POSITION
RESET AND
SMITH
ELECTRICAL
nanovna
'

echo
echo "== совпадения сигнатур =="
declare -A HITS
for proj in "${!SIGS[@]}"; do
  n=0; total=0; found=()
  while IFS= read -r sig; do
    [ -z "$sig" ] && continue
    total=$((total+1))
    if printf '%s' "$TXT" | grep -qF -- "$sig"; then
      n=$((n+1)); found+=("$sig")
    fi
  done <<< "${SIGS[$proj]}"
  HITS[$proj]=$n
  printf '  %-32s %d/%d\n' "$proj" "$n" "$total"
  for f in "${found[@]}"; do printf '        + %s\n' "$f"; done
done

# ---------------------------------------------------------------- вердикт
echo
best=""; bestn=0; tie=""
for proj in "${!HITS[@]}"; do
  n=${HITS[$proj]}
  if [ "$n" -gt "$bestn" ]; then best="$proj"; bestn=$n; tie=""
  elif [ "$n" -eq "$bestn" ] && [ "$n" -gt 0 ]; then tie="$tie $proj"; fi
done

echo "== ВЕРДИКТ =="
if [ -z "$best" ] || [ "$bestn" -eq 0 ]; then
  echo "  Ни одна подпись не найдена — во флеше либо стёртое состояние (0xFF),"
  echo "  либо прошивка не из этих трёх проектов."
  printf '  Доля 0xFF в дампе: %s%%\n' \
    "$(python3 -c "import sys;d=open(sys.argv[1],'rb').read();print(round(100*d.count(0xFF)/len(d),1))" "$FW")"
elif [ -n "$tie" ]; then
  echo "  Неоднозначно: $best ($bestn совпадений) и$tie"
else
  echo "  Похоже на проект: $best  ($bestn совпадений подписей)"
fi
echo
echo "Полезные куски дампа:"
printf '%s\n' "$TXT" | grep -iE 'freertos|chibios|lvgl|nanovna|qwerty|touch|task' | head -15 | sed 's/^/    /'
