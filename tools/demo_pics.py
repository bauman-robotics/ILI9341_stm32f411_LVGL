#!/usr/bin/env python3
"""Отвечает на запросы демо: шлёт картинки из photos/pics_to_demo на плату.

Зачем: в автономном демо плата не умеет хранить картинки, но если есть связь
с ПК, она просит кадр строкой ``[DEMO] img`` в USB CDC. Этот скрипт слушает
лог через супервизор и на каждый запрос отправляет СЛЕДУЮЩУЮ картинку из
папки по кругу (через ``POST /api/img/send`` — он же конвертирует в RGB565 и
шлёт COBS-кадрами).

Запуск:
    python tools/demo_pics.py                 # папка по умолчанию
    python tools/demo_pics.py --dir photos/pics_to_demo
    python tools/demo_pics.py --once           # ответить на один запрос и выйти
"""

import argparse
import json
import time
import urllib.request
from pathlib import Path

SUP = "http://127.0.0.1:8095"
PORT = "/dev/ttyACM0"
BAUD = 512000
MARKER = "[DEMO] img"

PROJ = Path(__file__).resolve().parent.parent
DEFAULT_DIR = PROJ / "ILI9341_stm32f411_LVGL" / "photos" / "pics_to_demo"
EXTS = {".jpg", ".jpeg", ".png", ".bmp"}


def sup(path: str, body: dict, timeout: float = 60.0) -> dict:
    req = urllib.request.Request(SUP + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode())


def pictures(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in EXTS)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=str(DEFAULT_DIR))
    ap.add_argument("--once", action="store_true", help="ответить и выйти")
    ap.add_argument("--size", default="", help="например 320x240")
    args = ap.parse_args()

    folder = Path(args.dir)
    pics = pictures(folder)
    if not pics:
        print(f"[demo_pics] в {folder} нет картинок ({', '.join(sorted(EXTS))})")
        return 1
    print(f"[demo_pics] картинок: {len(pics)} — {', '.join(p.name for p in pics)}")
    print(f"[demo_pics] жду в логе {MARKER!r}…")

    idx = 0
    mark = sup("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": 10 ** 9})["to"]
    tail = ""   # метка может разрезаться между двумя опросами лога
    try:
        while True:
            r = sup("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": mark}, timeout=30)
            mark = r.get("to", mark)
            text = r.get("text") or ""
            blob = tail + text
            done = False
            if MARKER in blob:
                pic = pics[idx % len(pics)]
                idx += 1
                body = {"path": str(pic)}
                if args.size:
                    body["size"] = args.size
                s = sup("/api/img/send", body, timeout=60)
                print(f"  [{idx}] {pic.name}: {'ок' if s.get('ok') else s.get('detail')}")
                done = True
                if args.once:
                    return 0
            tail = "" if done else blob[-64:]
            time.sleep(0.15)
    except KeyboardInterrupt:
        print("\n[demo_pics] остановлен")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
