#!/usr/bin/env bash
# Клон не собирается без LVGL: он в .gitignore (117 МБ), но версия должна быть
# зафиксирована. Этот скрипт ставит ровно ту, с которой собирали — 9.0.0.
#
#   ./tools/fetch_lvgl.sh
#
# Если каталог уже на месте — ничего не делает (проверяет наличие lvgl.h).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/ILI9341_stm32f411_LVGL/lvgl"
TAG="v9.0.0"
REPO="https://github.com/lvgl/lvgl.git"

if [ -f "$DEST/lvgl.h" ]; then
    MAJ=$(awk '/LVGL_VERSION_MAJOR/ {print $3; exit}' "$DEST/lvgl.h")
    MIN=$(awk '/LVGL_VERSION_MINOR/ {print $3; exit}' "$DEST/lvgl.h")
    PAT=$(awk '/LVGL_VERSION_PATCH/ {print $3; exit}' "$DEST/lvgl.h")
    echo "LVGL уже установлен: $DEST (${MAJ}.${MIN}.${PAT})"
    exit 0
fi

echo "Клонирую LVGL $TAG → $DEST"
git clone --depth 1 --branch "$TAG" "$REPO" "$DEST"
echo "готово: $(du -sh "$DEST" | cut -f1)"
