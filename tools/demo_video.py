#!/usr/bin/env python3
"""Записать демо платы на камеру, скачать и обрезать.

Что делает:
  1. запускает запись на Raspberry Pi (камера IMX708, rpicam-vid → H.264);
  2. запускает на плате ``CMD:demo`` и параллельно отвечает на запросы демо:
     проигрывает фразы (``[DEMO] tts``), лестницу для осциллографа
     (``[DEMO] audio``) и картинки (``[DEMO] img``);
  3. ждёт конца записи, скачивает файл, конвертирует в MP4 и обрезает
     заданным окном (``--start`` / ``--duration``), кладёт в ``data/video``.

Примеры:
    python tools/demo_video.py                       # 140 с, весь ролик
    python tools/demo_video.py --start 20 --duration 60   # вырезать 20…80 с

Требуется: Pi доступна по ssh (ключ id_ed25519), плата — /dev/ttyACM0,
супервизор на 127.0.0.1:8095, GUI на 8077 (для распознавания речи).
"""

import argparse
import json
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

SUP = "http://127.0.0.1:8095"
GUI = "http://127.0.0.1:8077"
PORT = "/dev/ttyACM0"
BAUD = 512000
# .56 — ethernet (LAN), .57 — Wi-Fi; какая доступна, та и используется
PI_HOSTS = ["192.168.31.56", "192.168.31.57"]
PI = "pi@" + PI_HOSTS[0]
SSH = ["ssh", "-F", "/dev/null", "-o", "BatchMode=yes",
       "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=6",
       "-i", str(Path.home() / ".ssh" / "id_ed25519")]

PROJ = Path(__file__).resolve().parent.parent
TMP = PROJ / "data" / "tmp"
OUT = PROJ / "data" / "video"
PICS = PROJ / "ILI9341_stm32f411_LVGL" / "photos" / "pics_to_demo"
TTS = ["tts_count.wav", "tts_clock.wav", "tts_audio.wav"]


def post(url: str, body: dict | None = None, timeout: float = 30.0) -> dict:
    r = urllib.request.Request(url, data=json.dumps(body or {}).encode(),
                               headers={"Content-Type": "application/json"},
                               method="POST")
    return json.loads(urllib.request.urlopen(r, timeout=timeout).read().decode())


def play_async(files: list[Path]) -> None:
    """Проигрывает файлы в отдельном потоке: опрос лога не должен стоять."""
    def run() -> None:
        for f in files:
            subprocess.run(["paplay", "--volume=65536", str(f)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
            time.sleep(0.8)
    threading.Thread(target=run, daemon=True).start()


def board(text: str) -> dict:
    return post(SUP + "/api/uart/write", {"port": PORT, "baud": BAUD, "text": text})


def pi(cmd: str, timeout: float = 30.0) -> subprocess.CompletedProcess:
    return subprocess.run([*SSH, PI, cmd], capture_output=True, text=True, timeout=timeout)


def check_pi() -> bool:
    """Находит доступный адрес Pi (LAN или Wi-Fi) и запоминает его в PI."""
    global PI
    for host in PI_HOSTS:
        try:
            r = subprocess.run([*SSH, "pi@" + host, "echo ok"],
                               capture_output=True, text=True, timeout=12)
            if r.returncode == 0 and "ok" in r.stdout:
                PI = "pi@" + host
                print(f"[video] Pi: {host}")
                return True
        except Exception:
            continue
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--duration", type=float, default=140, help="сколько писать, с")
    ap.add_argument("--start", type=float, default=0, help="с какой секунды обрезать")
    ap.add_argument("--keep", type=float, default=0, help="длина обрезки (0 — до конца)")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--fps", type=int, default=30)
    args = ap.parse_args()

    if not check_pi():
        print("[video] Pi недоступна по ssh — запись невозможна")
        return 1
    ports = json.loads(urllib.request.urlopen(SUP + "/api/ports", timeout=10).read().decode())
    if not ports.get("ports"):
        print("[video] плата не подключена (нет /dev/ttyACM0)")
        return 1

    OUT.mkdir(parents=True, exist_ok=True)
    raw = "/tmp/demo_%d.h264" % int(time.time())
    local_raw = TMP / "demo_raw.h264"
    ms = int(args.duration * 1000)

    print(f"[video] запись {args.duration:.0f} с на Pi ({args.width}x{args.height}) → {raw}")
    rec = subprocess.Popen(
        [*SSH, PI, f"rpicam-vid -n -t {ms} --width {args.width} --height {args.height} "
                   f"--framerate {args.fps} --codec h264 -o {raw} 2>&1"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    # помощники демо в фоне
    stop = threading.Event()
    events: list[str] = []

    def watcher() -> None:
        mark = post(SUP + "/api/uart/pull", {"port": PORT, "baud": BAUD, "from": 10 ** 9})["to"]
        tail = ""
        idx = 0
        pics = sorted(PICS.glob("*.jpg")) + sorted(PICS.glob("*.png")) if PICS.is_dir() else []
        while not stop.is_set():
            try:
                r = post(SUP + "/api/uart/pull", {"port": PORT, "baud": BAUD, "from": mark}, timeout=30)
                mark = r.get("to", mark)
                blob = tail + (r.get("text") or "")
                before = len(events)
                if "[DEMO] tts" in blob:
                    play_async([TMP / f for f in TTS])
                    events.append("фразы запущены")
                if "[DEMO] audio" in blob:
                    ladder = TMP / "stim_levels.wav"
                    if ladder.is_file():
                        play_async([ladder])
                        events.append("лестница запущена")
                if "[DEMO] img" in blob and pics:
                    p = pics[idx % len(pics)]
                    idx += 1
                    s = post(SUP + "/api/img/send", {"path": str(p.resolve())}, timeout=60)
                    events.append(f"картинка {p.name}: {'ок' if s.get('ok') else s.get('detail')}")
                # хвост нужен только для склейки разрезанной метки: если что-то
                # обработали — очищаем, иначе метка сработает повторно
                tail = "" if len(events) > before else blob[-64:]
            except Exception as e:  # noqa: BLE001
                events.append(f"watch: {e}")
                tail = ""
            time.sleep(0.08)

    th = threading.Thread(target=watcher, daemon=True)
    th.start()
    time.sleep(0.5)
    print("[video] запускаю демо на плате")
    board("CMD:demo\n")

    time.sleep(args.duration + 3)
    stop.set()
    rec.wait(timeout=30)
    print("[video] события помощников:", "; ".join(events[:8]) or "нет")

    print("[video] скачиваю с Pi")
    scp = subprocess.run(
        ["scp", "-F", "/dev/null", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
         "-i", str(Path.home() / ".ssh" / "id_ed25519"), f"{PI}:{raw}", str(local_raw)],
        capture_output=True, text=True, timeout=120)
    if scp.returncode != 0 or not local_raw.is_file():
        print("[video] не скачалось:", scp.stderr.strip()[:200])
        return 1

    name = time.strftime("demo_%Y%m%d_%H%M%S")
    full = OUT / f"{name}.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-fflags", "+genpts",
                    "-r", str(args.fps), "-i", str(local_raw),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                    "-pix_fmt", "yuv420p", str(full)], check=True)
    print(f"[video] ролик: {full} ({full.stat().st_size // 1024} КБ)")

    if args.start > 0 or args.keep > 0:
        cut = OUT / f"{name}_cut.mp4"
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", str(args.start), "-i", str(full)]
        if args.keep > 0:
            cmd += ["-t", str(args.keep)]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", str(cut)]
        subprocess.run(cmd, check=True)
        print(f"[video] обрезано: {cut} ({cut.stat().st_size // 1024} КБ)")
        full = cut

    pi(f"rm -f {raw}")
    print("[video] готово:", full)
    return 0


if __name__ == "__main__":
    sys.exit(main())
