#!/usr/bin/env python3
"""Проигрыватель сценария демонстрации проекта.

Шлёт на плату команды CMD:* и подписи в большое текстовое окно через
супервизор (/api/uart/write). Нужен для съёмки видео: сцены идут по
таймлайну, повторяемо, без ручных нажатий.

Использование:
    python3 demo/demo_play.py --list          # показать сценарий с таймингом
    python3 demo/demo_play.py --captions      # только подписи (тапы делаете руками)
    python3 demo/demo_play.py                 # полный автопрогон
    python3 demo/demo_play.py --from 4        # начать с 4-й сцены
    python3 demo/demo_play.py --speed 1.5     # медленнее в 1.5 раза

Требуется запущенный супервизор и прошивка с поддержкой CMD: (см.
info/36_uart_protocol.md).
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

API = "http://127.0.0.1:8095/api/uart/write"
PORT = "/dev/ttyUSB0"
BAUD = 512000

# --------------------------------------------------------------------------
# Сценарий: (имя, комментарий для слайда, длительность, действия)
# Каждая сцена начинается с подписи в большом окне, затем показывает режим.
# --------------------------------------------------------------------------

def cap(*lines):
    """Показать подпись в большом текстовом окне."""
    return ("CMD:text\n" + "\n".join(lines) + "\n")


def cmd(name):
    return "CMD:%s\n" % name


def taps(points, hold=1.0):
    """Серия эмулированных касаний с включённым маркером."""
    return [cmd("dot on")] + ["CMD:tap %d %d\n" % p for p in points] + [cmd("dot off")]


def clock_action():
    """Поставить текущее время/дату непосредственно перед показом часов."""
    import datetime
    try:
        from zoneinfo import ZoneInfo
        now = datetime.datetime.now(ZoneInfo("Europe/Moscow"))
    except Exception:
        now = datetime.datetime.utcnow() + datetime.timedelta(hours=3)
    now += datetime.timedelta(seconds=2)
    send("CMD:date " + now.strftime("%d.%m.%Y") + "\n")
    time.sleep(0.15)
    send("CMD:time " + now.strftime("%H:%M:%S") + "\n")


def reply_action():
    """Показать ответ хоста в правом окне — двусторонний канал."""
    time.sleep(1.2)
    send("Привет! Вижу тебя.\n")
    time.sleep(0.3)
    send("Набрано на устройстве — ответ пришёл по UART.\n")


SCENES = [
    {
        "name": "Титул",
        "slide": "STM32F411 + ILI9341 320x240, LVGL 9, тач XPT2046",
        "cap": ["STM32F411 · ILI9341 320×240",
                "LVGL 9.0 · тач XPT2046", "",
                "ДЕМОНСТРАЦИЯ ПРОЕКТА", "",
                "SPI 48 МГц + DMA · 3D на голом C"],
        "cap_dur": 4.0, "dur": 0, "gap": 0,
        "actions": [],
    },
    {
        "name": "Меню",
        "slide": "Меню режимов: переключение касанием, без перезагрузки",
        "cap": ["Меню режимов", "переключение касанием, без перезагрузки"],
        "cap_dur": 2.5, "dur": 3, "gap": 0.6,
        "actions": [cmd("menu")],
    },
    {
        "name": "Часы",
        "slide": "Часы: время и дата, установка по UART",
        "cap": ["Часы", "время и дата, установка по UART"],
        "cap_dur": 2.5, "dur": 5, "gap": 0.8,
        "actions": [cmd("clock"), clock_action],
    },
    {
        "name": "Куб",
        "slide": "3D-куб: 26 FPS, кадр 37 мс, SPI 48 МГц + DMA",
        "cap": ["Вращающийся куб",
                "полная перерисовка 320×240: 37 мс (~26 FPS)",
                "SPI 48 МГц, DMA, 5.5 МБ/с"],
        "cap_dur": 2.5, "dur": 5, "gap": 0.3,
        "actions": [cmd("cube")],
    },
    {
        "name": "Цвет и байты",
        "slide": "Порядок байт RGB565: своп в flush_cb",
        "cap": ["Цвета", "8 полос: порядок байт RGB565 свопается в flush_cb"],
        "cap_dur": 2.5, "dur": 4, "gap": 0.3,
        "actions": [cmd("colors")],
    },
    {
        "name": "Клавиатура",
        "slide": "Клавиатура: два языка, два регистра, Shift на символ",
        "cap": ["Клавиатура",
                "латиница и кириллица, два регистра",
                "Shift действует на один следующий символ",
                "стрелка вправо — отправить"],
        "cap_dur": 3.0, "dur": 3, "gap": 0.7,
        "actions": [
            cmd("keyboard"),
            cmd("dot on"),
            "CMD:tap 28 225\n",
            "CMD:tap 114 165\n",
            "CMD:tap 139 165\n",
            "CMD:tap 135 195\n",
            "CMD:tap 63 165\n",
            "CMD:tap 126 135\n",
            "CMD:tap 160 195\n",
            cmd("dot off"),
            "CMD:tap 257 225\n",   # стрелка вправо — отправить
            reply_action,            # и ответ в правое окно
        ],
    },
    {
        "name": "Калибровка",
        "slide": "Калибровка тача: сетка 5x4, RMS 2.4 px",
        "cap": ["Калибровка тача",
                "сетка 5×4, билинейная интерполяция",
                "средняя ошибка 2.4 px"],
        "cap_dur": 2.5, "dur": 4, "gap": 0.3,
        "actions": [cmd("calib")],
    },
    {
        "name": "Управление по UART",
        "slide": "UART: команды и эмуляция касаний",
        "cap": ["Управление по UART",
                "команды CMD:… и эмуляция касаний",
                "маркер показывает точку нажатия"],
        "cap_dur": 2.5, "dur": 2, "gap": 1.0,
        "actions": [
            cmd("menu"),
            cmd("dot on"),
            "CMD:tap 160 53\n",
            cmd("menu"),
            "CMD:tap 160 91\n",
            cmd("menu"),
            cmd("dot off"),
        ],
    },
    {
        "name": "Финал",
        "slide": "Итог проекта",
        "cap": ["Готово", "",
                "меню · часы · куб · клавиатура · калибровка",
                "управление по UART и эмуляция тача", "",
                "Спасибо за внимание"],
        "cap_dur": 4.0, "dur": 0, "gap": 0,
        "actions": [],
    },
]


def send(text: str) -> None:
    body = json.dumps({"port": PORT, "baud": BAUD, "text": text}).encode("utf-8")
    req = urllib.request.Request(API, data=body,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r)
    except (urllib.error.URLError, TimeoutError) as e:
        sys.exit(f"супервизор недоступен: {e}\n"
                 f"запустите ./supervisor_start.sh")
    if not data.get("ok"):
        sys.exit(f"ошибка записи в UART: {data.get('detail')}")


PULL = "http://127.0.0.1:8095/api/uart/pull"
_log_mark = 0


def pull_recent(tail: int = 800) -> str:
    """Последние байты лога.

    Не используем абсолютные смещения: фоновый читатель супервизора при
    переподключении порта начинает счётчик заново, и метки «уезжают».
    """
    body = json.dumps({"port": PORT, "baud": BAUD}).encode("utf-8")
    req = urllib.request.Request(PULL, data=body,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        d = json.load(r)
    txt = d.get("text") or ""
    return txt[-tail:]


def pull_since(mark: int) -> tuple[str, int]:
    body = json.dumps({"port": PORT, "baud": BAUD, "from": mark}).encode("utf-8")
    req = urllib.request.Request(PULL, data=body,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        d = json.load(r)
    return (d.get("text") or ""), int(d.get("to") or mark)


VERIFY = True


def send_checked(text: str, expect: str, tries: int = 3) -> None:
    """Отправить и убедиться, что плата подтвердила: терять команду в записи
    нельзя, а порт изредка теряет байты (см. info/36)."""
    global _log_mark
    if not VERIFY:
        send(text)          # без проверки: на записи повторы недопустимы
        return
    for attempt in range(1, tries + 1):
        send(text)
        deadline = time.time() + 3.0
        chunk = ""
        while time.time() < deadline:
            time.sleep(0.15)
            chunk = pull_recent()
            if expect in chunk:
                return
        head = text.split("\n", 1)[0].strip()
        print(f"    ! нет подтверждения (попытка {attempt}): {head}")
        print(f"      ждали {expect!r}, хвост: "
              f"{[l for l in chunk.splitlines() if l.startswith('[CMD]') or l.startswith('[UI]')][-2:]}")
    print(f"    !! не удалось доставить: {text.strip()}")


def total_duration() -> float:
    return sum(float(s.get("cap_dur", 0)) + float(s.get("dur", 0)) for s in SCENES)


def show_list() -> None:
    t = 0.0
    print(f"{'#':>2}  {'начало':>7}  {'длит':>5}  сцена")
    print("-" * 66)
    for i, s in enumerate(SCENES, 1):
        total = float(s.get("cap_dur", 0)) + float(s.get("dur", 0))
        print(f"{i:>2}  {t:>6.0f}s  {total:>4.0f}s  {s['name']}")
        print(f"      подпись: {s['slide']}")
        t += total
    print("-" * 66)
    print(f"всего: {t:.0f} с ({int(t // 60)}:{int(t % 60):02d})")


def play(start: int, speed: float, captions_only: bool) -> None:
    print(f"сценарий: {len(SCENES)} сцен, {total_duration():.0f} с, "
          f"скорость x{1 / speed:.2f}")
    print("Ctrl+C — остановить\n")

    for i, scene in enumerate(SCENES, 1):
        if i < start:
            continue
        print(f"[{i}/{len(SCENES)}] {scene['name']} ({scene['dur']} с)")
        print(f"    слайд: {scene['slide']}")

        acts = scene["actions"]
        if captions_only:
            acts = [a for a in acts if isinstance(a, str) and a.startswith("CMD:text")]

        acts = scene["actions"]
        if captions_only:
            acts = []

        # 1) подпись держим cap_dur секунд
        if "cap" in scene:
            send(cap(*scene["cap"]))
            if not captions_only:
                time.sleep(float(scene.get("cap_dur", 2.5)) * speed)

        # 2) действия с паузами
        gap = float(scene.get("gap", 0.8))
        first = True
        for a in acts:
            if not first and gap > 0:
                time.sleep(gap * speed)
            if callable(a):
                a()
            elif VERIFY and a.startswith("CMD:") and not a.startswith("CMD:tap") \
                    and not a.startswith("CMD:down") and not a.startswith("CMD:up") \
                    and not a.startswith("CMD:dot"):
                tag = a.split("\n", 1)[0].strip().split(":", 1)[1]
                send_checked(a, "[CMD] " + ("bigtext" if tag == "text" else tag))
            else:
                send(a)
            first = False

        # 3) остаток сцены
        if not captions_only:
            time.sleep(float(scene.get("dur", 0)) * speed)

    print("\nсценарий завершён")


def main() -> None:
    ap = argparse.ArgumentParser(description="Проигрыватель демонстрации")
    ap.add_argument("--list", action="store_true", help="показать сценарий")
    ap.add_argument("--from", dest="start", type=int, default=1, help="с какой сцены")
    ap.add_argument("--speed", type=float, default=1.0, help="множитель задержек")
    ap.add_argument("--no-verify", action="store_true",
                    help="не проверять доставку (для записи видео)")
    ap.add_argument("--captions", action="store_true",
                    help="только подписи (действия делаете руками)")
    args = ap.parse_args()

    global VERIFY
    VERIFY = not args.no_verify

    if args.list:
        show_list()
        return
    play(max(1, args.start), max(0.2, args.speed), args.captions)


if __name__ == "__main__":
    main()
