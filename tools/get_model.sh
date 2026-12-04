#!/usr/bin/env bash
# Скачать полную русскую модель Vosk и положить в data/models.
#
# Зачем: small-модель (88 МБ) путает короткие команды («раз два три» →
# «растраты»). Полная ru-0.22 (1.8 ГБ) заметно точнее на коротких фразах.
#
# Запуск: ./tools/get_model.sh            # vosk-model-ru-0.22
#         ./tools/get_model.sh 0.42       # другая версия
#
# Потом выбрать модель в GUI: вкладка «Ассистент» → «Модель».
set -euo pipefail

VER="${1:-0.22}"
NAME="vosk-model-ru-${VER}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODELS="$HERE/../data/models"
URL="https://alphacephei.com/vosk/models/${NAME}.zip"

mkdir -p "$MODELS"
cd "$MODELS"

if [[ -d "$NAME" ]]; then
  echo "уже есть: $MODELS/$NAME"
  du -sh "$NAME"
  exit 0
fi

echo "качаю $URL"
if command -v wget >/dev/null; then
  wget -c -O "${NAME}.zip" "$URL"
elif command -v curl >/dev/null; then
  curl -L -C - -o "${NAME}.zip" "$URL"
else
  echo "нужен wget или curl" >&2
  exit 1
fi

echo "распаковываю"
unzip -q "${NAME}.zip"
rm -f "${NAME}.zip"

echo "готово:"
du -sh "$NAME"
echo "теперь выберите «$NAME» в GUI: вкладка «Ассистент» → Модель"
