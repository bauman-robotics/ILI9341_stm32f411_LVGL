#!/usr/bin/env python3
"""Записать ТОЛЬКО сцену ассистента на камеру Pi — чтобы вклеить в ролик.

Зачем: в общем прогоне демо сцена ассистента накладывается на хвост звука от
визуализации и получается каша. Здесь сцена пишется отдельно и чисто.

Запуск:
    python tools/asr_scene.py                 # 5 фраз, пауза 2 с после готовности
    python tools/asr_scene.py --hold 22       # длительность записи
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
OUT = PROJ / "data" / "video"
SSH = ["ssh", "-F", "/dev/null", "-o", "BatchMode=yes",
       "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=6",
       "-i", str(Path.home() / ".ssh" / "id_ed25519")]
PI_HOSTS = ["192.168.31.56", "192.168.31.57"]
PHRASES = ["php2_lead.wav", "v_zvuk_lead.wav", "v_open_lead.wav",
           "v_close_lead.wav", "v_quieter_lead.wav"]


def post(url: str, body: dict | None = None, timeout: float = 30.0) -> dict:
    r = urllib.request.Request(url, data=json.dumps(body or {}).encode(),
                               headers={"Content-Type": "application/json"},
                               method="POST")
    return json.loads(urllib.request.urlopen(r, timeout=timeout).read().decode())


def get(url: str) -> dict:
    return json.loads(urllib.request.urlopen(url, timeout=20).read().decode())


def pi_host() -> str:
    for h in PI_HOSTS:
        try:
            r = subprocess.run([*SSH, "pi@" + h, "echo ok"],
                               capture_output=True, text=True, timeout=12)
            if r.returncode == 0 and "ok" in r.stdout:
                return h
        except Exception:                                   # noqa: BLE001
            continue
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hold", type=float, default=22.0, help="длительность записи, с")
    ap.add_argument("--wait", type=float, default=2.0,
                    help="пауза после готовности перед первой фразой")
    ap.add_argument("--gap", type=float, default=3.0, help="пауза между фразами")
    ap.add_argument("--lead", type=float, default=9.0,
                    help="пауза перед первой фразой: голосовой комментарий к сцене "
                         "длится 8.2 с и не должен накладываться на фразы")
    ap.add_argument("--out", default=str(OUT / "asr_scene.mp4"))
    args = ap.parse_args()

    host = pi_host()
    if not host:
        print("[scene] Pi недоступна")
        return 1

    raw = "/tmp/asr_scene.h264"
    print(f"[scene] запись {args.hold:.0f} с на Pi ({host})")
    cam = subprocess.Popen(
        [*SSH, "pi@" + host,
         f"rpicam-vid -n -t {int(args.hold * 1000)} --width 1280 --height 720 "
         f"--framerate 30 --autofocus-mode auto --autofocus-range macro "
         f"--codec h264 -o {raw} 2>&1"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(3)
    cam_t0 = time.time()          # отсчёт для звуковой дорожки

    post(GUI + "/api/assistant/stop")
    time.sleep(1.0)
    post(GUI + "/api/assistant/settings",
         {"gain": 5, "cmds": False, "screen": 2, "clipboard": False,
          "model": "vosk-model-small-ru-0.22", "record": True})
    post(SUP + "/api/uart/write", {"port": PORT, "baud": BAUD, "text": "CMD:asr\n"})

    t0 = time.time()
    st = {}
    while time.time() - t0 < 40:
        time.sleep(0.3)
        st = get(GUI + "/api/assistant/state")
        if st.get("ready") and st.get("level", 0) >= 50:
            break
    print(f"[scene] готов за {time.time() - t0:.1f} с (level={st.get('level')})")
    time.sleep(args.wait)
    # ждём, пока в ролике отзвучит комментарий к этой сцене
    extra = args.lead - (time.time() - cam_t0)
    if extra > 0:
        time.sleep(extra)

    marks: list[dict] = []
    wall = time.strftime("%H:%M:%S")     # для перевода отметок ассистента
    for f in PHRASES:
        marks.append({"file": f, "t": round(time.time() - cam_t0, 3)})
        subprocess.run(["paplay", "--volume=65536", str(TMP / f)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        print(f"  ▶ {f} @ {marks[-1]['t']:.2f} с")
        time.sleep(args.gap)
    Path(TMP / "asr_scene_times.json").write_text(
        json.dumps(marks, ensure_ascii=False, indent=1), encoding="utf-8")

    # момент появления текста на экране: берём время из состояния ассистента
    time.sleep(3)
    st = get(GUI + "/api/assistant/state")
    base = None
    for p in st.get("phrases", []):
        hh, mm, ss = (int(v) for v in p["t"].split(":"))
        sec = hh * 3600 + mm * 60 + ss
        if base is None:
            base = sec
        p["_sec"] = sec
    # переводим абсолютные секунды в смещение от старта камеры
    now = time.time()
    cam_wall = now - (time.time() - cam_t0)
    for i, p in enumerate(st.get("phrases", [])[:len(marks)]):
        # сдвиг между временем ассистента и нашей шкалой
        off = (p["_sec"] - (int(wall.split(":")[0]) * 3600
                            + int(wall.split(":")[1]) * 60 + int(wall.split(":")[2])))
        marks[i]["t_text"] = round(marks[i]["t"] + max(0.0, off), 3)
    Path(TMP / "asr_scene_times.json").write_text(
        json.dumps(marks, ensure_ascii=False, indent=1), encoding="utf-8")
    print("[scene] распознано:", " | ".join(p["text"] for p in st.get("phrases", [])))
    print("[scene] отметки:", [(m["file"], m["t"], m.get("t_text")) for m in marks])
    post(GUI + "/api/assistant/stop")

    cam.wait(timeout=60)
    local = TMP / "asr_scene.h264"
    subprocess.run(["scp", "-F", "/dev/null", "-o", "BatchMode=yes",
                    "-o", "StrictHostKeyChecking=no",
                    "-i", str(Path.home() / ".ssh" / "id_ed25519"),
                    f"pi@{host}:{raw}", str(local)], check=True, timeout=120)
    out = Path(args.out)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-fflags", "+genpts",
                    "-r", "30", "-i", str(local), "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
                    str(out)], check=True)
    print(f"[scene] ролик сцены: {out} ({out.stat().st_size // 1024} КБ)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
