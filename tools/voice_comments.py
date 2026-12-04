#!/usr/bin/env python3
"""Голосовые комментарии к режимам демо (Yandex SpeechKit, голос «Филипп»).

Генерирует по файлу на каждый режим: ``data/tmp/voice_<режим>.wav``.
Их проигрывает ``tools/demo_tts.py``, когда плата сообщает о смене режима
(``[DEMO] mode=<режим>``) — так комментарий звучит синхронно с экраном.

Запуск:
    python tools/voice_comments.py                    # голос filipp (по умолчанию)
    python tools/voice_comments.py --voice alena      # другой голос
    python tools/voice_comments.py --force            # перезаписать готовые

Нужны ключи Yandex SpeechKit (tts/.secrets/tts.env): YANDEX_API_KEY,
YANDEX_FOLDER_ID — см. tools/tts.py.
"""

import argparse
import subprocess
import sys
from pathlib import Path

PROJ = Path(__file__).resolve().parent.parent
TMP = PROJ / "data" / "tmp"
TTS = PROJ / "tools" / "tts.py"

# Комментарий на каждый режим демо (ключ = имя режима в [DEMO] mode=<...>).
COMMENTS: dict[str, str] = {
    "menu":  "Меню режимов. Переключение касанием, без перезагрузки.",
    "clock": "Часы. Время идёт от включения питания, а командой с компьютера "
             "его можно выставить точно.",
    "cube":  "Вращающийся куб. Полная перерисовка экрана за тридцать семь "
             "миллисекунд, это двадцать шесть кадров в секунду.",
    "audio": "Визуализация звука. Сверху форма сигнала с микрофона, ниже "
             "спектр по Гёрцелю: видно и форму, и частоты.",
    "asr":   "Ассистент. Речь распознаётся на компьютере и возвращается на "
             "плату по USB, а плата печатает её в окне.",
    "text":  "Экран хоста. Текст с компьютера крупным шрифтом, кириллица и "
             "латиница.",
    "calib": "Калибровка тача. Сетка пять на четыре, средняя ошибка два и "
             "четыре десятых пикселя.",
    "img":   "Картинки с компьютера. Плата просит кадр, компьютер присылает "
             "его полосами, и картинка появляется на экране.",
    "uart":  "Управление по USB. Команды и эмуляция касаний.",
    "final": "Демонстрация завершена. Спасибо за внимание.",
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--voice", default="filipp", help="голос (filipp, alena, oksana, zahar…)")
    ap.add_argument("--force", action="store_true", help="перезаписать существующие")
    ap.add_argument("--only", default="", help="сгенерировать только этот режим")
    args = ap.parse_args()

    TMP.mkdir(parents=True, exist_ok=True)
    items = [(k, v) for k, v in COMMENTS.items() if not args.only or k == args.only]
    print(f"[voice] голос: {args.voice}, фраз: {len(items)}")

    bad = 0
    for key, text in items:
        out = TMP / f"voice_{key}.wav"
        if out.is_file() and not args.force:
            print(f"  {key:6s} уже есть ({out.stat().st_size // 1024} КБ)")
            continue
        r = subprocess.run([sys.executable, str(TTS), "--text", text,
                            "--out", str(out), "--voice", args.voice],
                           capture_output=True, text=True, timeout=120)
        if r.returncode != 0 or not out.is_file():
            bad += 1
            print(f"  {key:6s} ОШИБКА: {(r.stderr or r.stdout).strip()[-160:]}")
        else:
            print(f"  {key:6s} {out.stat().st_size // 1024} КБ")

    print(f"[voice] готово, ошибок: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
