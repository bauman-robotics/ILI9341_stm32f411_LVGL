#!/usr/bin/env python3
"""Демо, управляемое с ПК: все режимы по командам, без сценария на плате.

Зачем: сценарий на плате один раз завис на переходе к «Ассистенту», а кроме
того — из ПК легко держать синхронность: голосовой комментарий звучит ровно в
момент смены режима, картинка и звук подаются тогда, когда нужно.

Порядок (совпадает с платой): меню → часы → куб → звук → ассистент → экран
хоста → картинка → калибровка → управление по USB → финал.

Запуск:
    python tools/demo_pc.py                     # пройти все режимы, комментарии голосом
    python tools/demo_pc.py --no-voice          # без комментариев
    python tools/demo_pc.py --hold 8            # держать каждый режим 8 с
    python tools/demo_pc.py --only audio        # только один режим
"""

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

SUP = "http://127.0.0.1:8095"
GUI = "http://127.0.0.1:8077"
PORT = "/dev/ttyACM0"
BAUD = 512000

PROJ = Path(__file__).resolve().parent.parent
TMP = PROJ / "data" / "tmp"
PICS = PROJ / "ILI9341_stm32f411_LVGL" / "photos" / "pics_to_demo"

# Громкие версии фраз и паузы побольше: с тихим звуком Vosk не распознаёт
TTS_PHRASES = ["tts_count_loud.wav", "tts_clock_loud.wav", "tts_audio_loud.wav"]
TTS_GAP = 2.5

# камера записи — на Raspberry Pi (LAN .56, Wi-Fi .57)
SSH = ["ssh", "-F", "/dev/null", "-o", "BatchMode=yes",
       "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=6",
       "-i", str(Path.home() / ".ssh" / "id_ed25519")]
PI_HOSTS = ["192.168.31.56", "192.168.31.57"]


def pi_host() -> str:
    """Первый доступный адрес Pi (камера IMX708)."""
    for host in PI_HOSTS:
        try:
            r = subprocess.run([*SSH, "pi@" + host, "echo ok"],
                               capture_output=True, text=True, timeout=12)
            if r.returncode == 0 and "ok" in r.stdout:
                return host
        except Exception:  # noqa: BLE001
            continue
    return ""


def post(url: str, body: dict | None = None, timeout: float = 30.0) -> dict:
    r = urllib.request.Request(url, data=json.dumps(body or {}).encode(),
                               headers={"Content-Type": "application/json"},
                               method="POST")
    return json.loads(urllib.request.urlopen(r, timeout=timeout).read().decode())


def cmd(text: str) -> dict:
    return post(SUP + "/api/uart/write", {"port": PORT, "baud": BAUD, "text": text + "\n"})


def play(files: list[Path], stream: bool = False, gap: float = 0.7) -> None:
    """Проиграть файлы (не блокируя, если stream) — звук для микрофона платы."""
    def run() -> None:
        for f in files:
            if not f.is_file():
                print(f"    ! нет {f.name}")
                continue
            subprocess.run(["paplay", "--volume=65536", str(f)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
            time.sleep(gap)

    if stream:
        import threading
        threading.Thread(target=run, daemon=True).start()
    else:
        run()


def voice(key: str, on: bool) -> None:
    if not on:
        return
    f = TMP / f"voice_{key}.wav"
    if f.is_file():
        play([f])
    else:
        print(f"    (нет {f.name} — комментарий пропущен)")


def scene_menu(a) -> None:
    cmd("CMD:menu")
    voice("menu", a.voice)


def scene_clock(a) -> None:
    cmd("CMD:clock")
    voice("clock", a.voice)


def scene_cube(a) -> None:
    cmd("CMD:cube")
    voice("cube", a.voice)


def scene_audio(a) -> None:
    cmd("CMD:micgain 5")
    cmd("CMD:audio")
    cmd("CMD:audioviz 3")          # осциллограф + спектр: видно и форму, и тон
    voice("audio", a.voice)
    ladder = TMP / "stim_levels_short.wav"
    if ladder.is_file():
        play([ladder], stream=True)      # 5.5 с — укладывается в сцену


DEMO_PHRASES = ["раз два три", "покажи часы", "включи аудио"]


# Для демо — МАЛЕНЬКАЯ модель: полная грузится 30-50 с и даёт огромную паузу
# в сцене ассистента (проверено: пользователь начинал говорить в тишину).
DEMO_MODEL = "vosk-model-small-ru-0.22"


def wait_ready(timeout: float, need_seconds: float) -> None:
    """Ждать, пока модель загрузится и поток наберёт enough аудио."""
    t0 = time.time()
    last = 0
    while time.time() - t0 < timeout:
        try:
            st = json.loads(urllib.request.urlopen(GUI + "/api/assistant/state",
                                                   timeout=10).read().decode())
        except Exception:  # noqa: BLE001
            time.sleep(1.0)
            continue
        if st.get("running") and not st.get("loading") \
                and st.get("seconds", 0) >= need_seconds:
            print(f"    ассистент готов: {st.get('seconds', 0):.0f} с звука, "
                  f"модель {st.get('model')}")
            return
        if int(time.time() - t0) // 5 != last:
            last = int(time.time() - t0) // 5
            print(f"    ждём модель/поток: loading={st.get('loading')} "
                  f"звука={st.get('seconds', 0):.0f} с")
        time.sleep(1.0)
    print("    ! ассистент не успел загрузиться")


def scene_asr(a) -> None:
    # Команды плате НЕ выполняем: демо показывает распознавание, а не действия.
    # Модель — полная; small на коротких фразах ошибается.
    try:
        post(GUI + "/api/assistant/settings",
             {"gain": 6, "cmds": False, "screen": 2, "clipboard": False,
              "model": DEMO_MODEL})
    except Exception as e:  # noqa: BLE001
        print(f"    ! настройки ассистента: {e}")
    cmd("CMD:micgain 6")                   # x64: тихий динамик иначе не слышно
    cmd("CMD:asr")
    voice("asr", a.voice)
    # Полная модель грузится ~30-50 с, потом нужно набрать звук: иначе первые
    # фразы уходят в пустоту (проверено — «раз два три» терялась).
    wait_ready(60, need_seconds=6.0)
    play([TMP / f for f in TTS_PHRASES], gap=TTS_GAP)   # фразы с паузами


def scene_text(a) -> None:
    cmd("CMD:text")
    voice("text", a.voice)
    time.sleep(0.4)
    for line in ("Экран хоста: текст с ПК\n",
                 "Host screen: text from PC\n",
                 "Кириллица и English вместе\n"):
        cmd(line.rstrip("\n"))


def scene_img(a) -> None:
    voice("img", a.voice)
    pics = (sorted(PICS.glob("*.jpg")) + sorted(PICS.glob("*.png"))) if PICS.is_dir() else []
    if not pics:
        print("    (нет картинок в photos/pics_to_demo)")
        return
    for i, p in enumerate(pics[:3]):
        if i:
            time.sleep(a.hold * 0.7)
        r = post(SUP + "/api/img/send", {"path": str(p.resolve())}, timeout=60)
        print(f"    картинка {p.name}: {'ок' if r.get('ok') else r.get('detail')}")


def scene_calib(a) -> None:
    # calibrun — сразу процесс с точками (calib открыл бы только меню).
    # Экран сам закрывается по бездействию, поэтому обновляем его в середине
    # сцены: сетка остаётся в кадре всё время.
    cmd("CMD:calibrun")
    voice("calib", a.voice)
    time.sleep(2.5)
    cmd("CMD:calibrun")


def scene_uart(a) -> None:
    cmd("CMD:menu")
    voice("uart", a.voice)
    time.sleep(1.0)
    cmd("CMD:dot on")
    for x, y in ((160, 53), (160, 91)):   # касания по пунктам меню
        cmd(f"CMD:tap {x} {y}")
        time.sleep(1.5)
    cmd("CMD:dot off")


SCENES = [
    ("menu", scene_menu),
    ("clock", scene_clock),
    ("cube", scene_cube),
    ("audio", scene_audio),
    ("asr", scene_asr),
    ("text", scene_text),
    ("img", scene_img),
    ("calib", scene_calib),
    ("uart", scene_uart),
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hold", type=float, default=6.0, help="сколько держать режим, с")
    ap.add_argument("--no-voice", action="store_true", help="без голосовых комментариев")
    ap.add_argument("--only", default="", help="только этот режим")
    ap.add_argument("--record", action="store_true", help="писать видео на камеру Pi")
    ap.add_argument("--times-out", default=str(TMP / "demo_times.json"),
                    help="куда сохранить моменты смены режимов")
    args = ap.parse_args()
    args.voice = not args.no_voice

    try:
        ports = json.loads(urllib.request.urlopen(SUP + "/api/ports", timeout=10).read().decode())
    except Exception as e:  # noqa: BLE001
        print(f"[demo] супервизор недоступен: {e}")
        return 1
    if not ports.get("ports"):
        print("[demo] плата не подключена (/dev/ttyACM0)")
        return 1

    scenes = [s for s in SCENES if not args.only or s[0] == args.only]
    if not scenes:
        print(f"[demo] неизвестный режим {args.only!r}, есть: "
              + ", ".join(n for n, _ in SCENES))
        return 1

    # каждая команда открывает/закрывает порт (~1-2 с), поэтому сцена дольше
    # «hold»; берём с запасом, иначе запись обрывается раньше демо
    total = len(scenes) * (args.hold + 9) + 30
    print(f"[demo] режимов: {len(scenes)}, по {args.hold:.0f} с, "
          f"голос: {'да (Филипп)' if args.voice else 'нет'}")

    cam = None
    raw = "/tmp/pcdemo.h264"
    if args.record:
        host = pi_host()
        if not host:
            print("[demo] Pi недоступна — запись отменена")
            return 1
        ms = int((total + 8) * 1000)
        print(f"[demo] запись {total + 8:.0f} с на Pi ({host}), фокус macro")
        cam = subprocess.Popen(
            [*SSH, "pi@" + host,
             f"rpicam-vid -n -t {ms} --width 1280 --height 720 --framerate 30 "
             f"--autofocus-mode auto --autofocus-range macro "
             f"--codec h264 -o {raw} 2>&1"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(3)      # дать камере сфокусироваться

    t0 = time.time()
    times: list[dict] = []
    for name, fn in scenes:
        times.append({"key": name, "t": round(time.time() - t0, 2)})
        print(f"[{time.time() - t0:5.1f} с] {name}")
        fn(args)
        time.sleep(args.hold)
    times.append({"key": "final", "t": round(time.time() - t0, 2)})
    cmd("CMD:menu")
    voice("final", args.voice)
    total_real = time.time() - t0
    print(f"[demo] готово за {total_real:.0f} с")

    Path(args.times_out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.times_out).write_text(json.dumps(times, ensure_ascii=False, indent=1),
                                    encoding="utf-8")
    print(f"[demo] моменты режимов: {args.times_out}")

    if cam:
        cam.wait(timeout=60)
        out = PROJ / "data" / "video" / (time.strftime("pc_%Y%m%d_%H%M%S") + ".mp4")
        out.parent.mkdir(parents=True, exist_ok=True)
        local = TMP / "pcdemo.h264"
        subprocess.run(["scp", "-F", "/dev/null", "-o", "BatchMode=yes",
                        "-o", "StrictHostKeyChecking=no",
                        "-i", str(Path.home() / ".ssh" / "id_ed25519"),
                        f"pi@{pi_host()}:{raw}", str(local)], check=True, timeout=120)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-fflags", "+genpts",
                        "-r", "30", "-i", str(local), "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
                        str(out)], check=True)
        print(f"[demo] ролик: {out} ({out.stat().st_size // 1024} КБ)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
