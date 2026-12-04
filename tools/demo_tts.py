#!/usr/bin/env python3
"""Произносит фразы по просьбе демо — чтобы микрофон платы их услышал.

Как это работает:
  1. В демо на плате открывается экран «Ассистент» → плата шлёт ``[ASR] on``,
     сервер GUI поднимает распознавание (поток с микрофона + Vosk).
  2. Плата шлёт ``[DEMO] tts`` — запрос «произнеси фразы».
  3. Этот скрипт слышит запрос в логе и проигрывает 2–3 фразы через
     динамики (paplay). Их подхватывает микрофон платы, Vosk распознаёт,
     а текст возвращается на экран платы.

Запуск:
    python tools/demo_tts.py                 # готовые WAV из data/tmp
    python tools/demo_tts.py --once          # ответить на один запрос и выйти
    python tools/demo_tts.py --text "..."    # озвучить свою фразу (Yandex TTS)

Требуется: GUI запущен (он держит распознавание) и звук выведен на динамики,
которые слышит микрофон платы.
"""

import argparse
import json
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

SUP = "http://127.0.0.1:8095"
PORT = "/dev/ttyACM0"
BAUD = 512000
MARKER = "[DEMO] tts"
MARKER_AUDIO = "[DEMO] audio"      # запрос звука для осциллографа
MARKER_MODE = "[DEMO] mode="       # смена режима: играем voice_<режим>.wav

PROJ = Path(__file__).resolve().parent.parent
TMP = PROJ / "data" / "tmp"

# По умолчанию — уже сгенерированные фразы (tools/tts.py).
DEFAULT_FILES = ["tts_count.wav", "tts_clock.wav", "tts_audio.wav"]


def sup(path: str, body: dict, timeout: float = 60.0) -> dict:
    req = urllib.request.Request(SUP + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode())


def play_async(path: Path) -> None:
    """Играет в отдельном потоке: опрос лога не должен останавливаться."""
    threading.Thread(target=play, args=(path,), daemon=True).start()


def play(path: Path) -> None:
    print(f"  ▶ {path.name}")
    subprocess.run(["paplay", "--volume=65536", str(path)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true", help="ответить и выйти")
    ap.add_argument("--gap", type=float, default=1.2, help="пауза между фразами, с")
    args = ap.parse_args()

    files = [TMP / f for f in DEFAULT_FILES]
    missing = [f.name for f in files if not f.is_file()]
    if missing:
        print(f"[demo_tts] нет файлов: {', '.join(missing)}")
        print("  сгенерировать: .venv/bin/python tools/tts.py --text \"...\" --out data/tmp/...")
        return 1

    print(f"[demo_tts] фраз: {len(files)} — {', '.join(f.name for f in files)}")
    print(f"[demo_tts] жду в логе {MARKER!r}…")

    mark = sup("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": 10 ** 9})["to"]
    tail = ""   # метка может разрезаться между двумя опросами лога
    try:
        while True:
            r = sup("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": mark}, timeout=30)
            mark = r.get("to", mark)
            blob = tail + (r.get("text") or "")
            tail = blob[-64:]
            got = False
            if MARKER_MODE in blob:
                # голосовой комментарий к режиму — синхронно со сменой экрана
                for m in re.finditer(r"\[DEMO\] mode=([a-z]+)", blob):
                    vf = TMP / ("voice_%s.wav" % m.group(1))
                    if vf.is_file():
                        print(f"  ▶ комментарий: {m.group(1)}")
                        play_async(vf)
                        got = True
            if "[DEMO] img" in blob:
                vf = TMP / "voice_img.wav"      # комментарий к сцене картинок
                if vf.is_file():
                    play_async(vf)
                    got = True
            if MARKER_AUDIO in blob:
                ladder = TMP / "stim_levels.wav"
                if ladder.is_file():
                    print("[demo_tts] запрос звука — играю лестницу для осциллографа")
                    play(ladder)
                    got = True
                else:
                    print(f"[demo_tts] нет {ladder}")
            if MARKER in blob:
                print("[demo_tts] запрос — произношу")
                for i, f in enumerate(files):
                    play(f)
                    if i + 1 < len(files):
                        time.sleep(args.gap)
                print("[demo_tts] фразы произнесены")
                got = True
            tail = "" if got else blob[-64:]
            if got and args.once:
                return 0
            time.sleep(0.15)
    except KeyboardInterrupt:
        print("\n[demo_tts] остановлен")
    return 0


if __name__ == "__main__":
    sys.exit(main())
