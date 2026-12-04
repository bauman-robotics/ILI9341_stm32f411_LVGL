#!/usr/bin/env python3
"""Сравнить ЖИВОЕ распознавание (в ассистенте) с офлайн по той же записи.

Проигрывает каждую фразу дважды, одновременно пишет звук платы в WAV, затем:
  - печатает, что распознал ассистент по ходу (потоково),
  - прогоняет запись офлайн: блоками 4096 (как в ассистенте) и целиком.

Запуск:
    python tools/asr_cmp.py                       # маленькая модель, 6 фраз ×2
    python tools/asr_cmp.py --model vosk-model-ru-0.22 --repeat 3
"""

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

SUP = "http://127.0.0.1:8095"
GUI = "http://127.0.0.1:8077"
PORT = "/dev/ttyACM0"
BAUD = 512000
PROJ = Path(__file__).resolve().parent.parent
TMP = PROJ / "data" / "tmp"
OUT = PROJ / "data" / "video"

GROUPS = [
    ("раз два три", "php1_lead.wav"),
    ("покажи часы", "php2_lead.wav"),
    ("включи звук", "v_zvuk_lead.wav"),
    ("открыть окно", "v_open_lead.wav"),
    ("закрыть окно", "v_close_lead.wav"),
    ("звук тише", "v_quieter_lead.wav"),
]


def post(url: str, body: dict | None = None, timeout: float = 30.0) -> dict:
    r = urllib.request.Request(url, data=json.dumps(body or {}).encode(),
                               headers={"Content-Type": "application/json"},
                               method="POST")
    return json.loads(urllib.request.urlopen(r, timeout=timeout).read().decode())


def get(url: str) -> dict:
    return json.loads(urllib.request.urlopen(url, timeout=20).read().decode())


def offline(path: Path, model_name: str) -> tuple[list[str], str]:
    import vosk
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le",
                          "-ac", "1", "-ar", "16000", "-"], capture_output=True).stdout
    a = np.frombuffer(raw, dtype=np.int16)
    m = vosk.Model(str(PROJ / "data" / "models" / model_name))
    rec = vosk.KaldiRecognizer(m, 16000)
    stream: list[str] = []
    for i in range(0, len(a) - 4096, 4096):
        if rec.AcceptWaveform(a[i:i + 4096].tobytes()):
            t = json.loads(rec.Result()).get("text", "")
            if t:
                stream.append(t)
    t = json.loads(rec.FinalResult()).get("text", "")
    if t:
        stream.append(t)
    rec = vosk.KaldiRecognizer(m, 16000)
    rec.AcceptWaveform(a.tobytes())
    batch = json.loads(rec.FinalResult()).get("text", "")
    return stream, batch


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="vosk-model-small-ru-0.22")
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--gain", type=int, default=-1,
                    help="усиление платы 0..6; -1 = как выставлено в GUI")
    ap.add_argument("--intra", type=float, default=1.0, help="пауза между повторами")
    ap.add_argument("--gap", type=float, default=2.5, help="пауза между фразами")
    ap.add_argument("--out", default=str(OUT / "asr_cmp.wav"))
    args = ap.parse_args()

    post(GUI + "/api/assistant/stop")
    time.sleep(1.0)
    post(GUI + "/api/assistant/settings",
         {"cmds": False, "screen": 2, "clipboard": False, "model": args.model,
          **({"gain": args.gain} if args.gain >= 0 else {})})
    if args.gain >= 0:
        post(SUP + "/api/uart/write", {"port": PORT, "baud": BAUD,
                                       "text": f"CMD:micgain {args.gain}\n"})
    post(SUP + "/api/uart/write", {"port": PORT, "baud": BAUD, "text": "CMD:asr\n"})

    t0 = time.time()
    st: dict = {}
    while time.time() - t0 < 120:
        time.sleep(1.0)
        st = get(GUI + "/api/assistant/state")
        if st.get("running") and not st.get("loading") and st.get("seconds", 0) >= 8:
            break
    print(f"[cmp] модель {st.get('model')}, прогрето за {time.time() - t0:.0f} с")

    n = len(GROUPS) * args.repeat
    est = n * 1.5 + n * args.intra + len(GROUPS) * args.gap + 14
    rec = subprocess.Popen([sys.executable, str(PROJ / "tools" / "mic_record.py"),
                            "--seconds", str(est), "--out", args.out, "--gain", "6"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(1.0)
    # разогрев вывода (см. asr_test.py)
    subprocess.run(["paplay", "--volume=65536", str(TMP / "silence.wav")],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
    time.sleep(0.5)
    played: list[str] = []
    for name, f in GROUPS:
        for k in range(args.repeat):
            subprocess.run(["paplay", "--volume=65536", str(TMP / f)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            played.append(name)
            print(f"  ▶ {name} ({k + 1}/{args.repeat})")
            time.sleep(args.intra if k + 1 < args.repeat else args.gap)
    out, _ = rec.communicate(timeout=120)
    print((out or "").strip()[-120:])
    time.sleep(4)

    live = [p["text"] for p in get(GUI + "/api/assistant/state").get("phrases", [])]
    print(f"\n== живое распознавание ({len(live)} из {n}) ==")
    for t in live:
        print("  ", t)

    print(f"\n== офлайн по записи «{args.out}» ==")
    stream, batch = offline(Path(args.out), args.model)
    print(f"  потоково 4096 ({len(stream)}): " + " | ".join(stream))
    print(f"  пакетно целиком: {batch}")
    print("\n== ожидалось ==")
    print("  " + " | ".join(played))
    return 0


if __name__ == "__main__":
    sys.exit(main())
