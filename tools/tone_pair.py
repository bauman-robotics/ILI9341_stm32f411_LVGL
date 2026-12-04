#!/usr/bin/env python3
"""Один замер: тон с заданной громкостью -> камера и плата одновременно.

Проверяет, что уровень на 650 Гц растёт при увеличении громкости и что
источник действительно звучит (paplay жив на момент обеих записей).

    .venv/bin/python tools/tone_pair.py 25 50 100
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

SUP = "http://127.0.0.1:8095"
PORT = "/dev/ttyACM0"
BAUD = 512000
CAM = ("alsa_input.usb-Sonix_Technology_Co.__Ltd._USB_2.0_Camera-02.mono-fallback")
TONE = "data/tmp/t650_600s.wav"
F0 = 650.0


def post(path: str, body: dict) -> dict:
    req = urllib.request.Request(
        SUP + path, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def amp_at(x: np.ndarray, fs: float, f0: float) -> float:
    x = x - x.mean()
    n = len(x)
    X = np.abs(np.fft.rfft(x * np.hanning(n))) * 2 / np.hanning(n).sum()
    f = np.fft.rfftfreq(n, 1 / fs)
    j = int(np.argmin(np.abs(f - f0)))
    return float(X[j])


def board_record(sec: float) -> Path:
    """Запись потока с платы через tools/mic_stream.py."""
    out = Path("data/mic/pairstep.wav")
    subprocess.run([sys.executable, "tools/mic_stream.py", "--sec", str(sec),
                    "--gain", "0", "--out", str(out)],
                   cwd=".", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out


def camera_record(sec: float) -> Path:
    out = Path("data/tmp/campair.pcm")
    with out.open("wb") as f:
        subprocess.run(["timeout", str(sec + 1), "parec", "--device=" + CAM,
                        "--format=s16le", "--rate=48000", "--channels=1", "--raw"],
                       stdout=f, stderr=subprocess.DEVNULL)
    return out


def main() -> None:
    vols = [int(v) for v in sys.argv[1:]] or [25, 50, 100]
    print("%5s | %-28s | %-28s" % ("громк", "камера (48 кГц)", "плата (16.74 кГц)"))
    print("%5s | %8s %8s %8s | %8s %8s %8s" % ("%", "rms", "650Гц", "dBFS", "rms", "650Гц", "dBFS"))
    for pct in vols:
        vol = int(65536 * pct / 100)
        proc = subprocess.Popen(["paplay", f"--volume={vol}", TONE],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        time.sleep(1.3)
        alive1 = proc.poll() is None
        cam = camera_record(2.0)
        xc = np.frombuffer(cam.read_bytes(), dtype="<i2").astype(float)
        alive2 = proc.poll() is None
        bpath = board_record(2.0)
        alive3 = proc.poll() is None
        proc.terminate()

        with wave.open(str(bpath)) as w:
            fs = w.getframerate()
            xb = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(float)

        ac, ab = amp_at(xc, 48000.0, F0), amp_at(xb, float(fs), F0)
        print("%4d%% | %8.0f %8.1f %8.1f | %8.0f %8.1f %8.1f   тон жив: %s%s%s"
              % (pct, xc.std(), ac, 20 * np.log10(max(ac, 1) / 32768),
                 xb.std(), ab, 20 * np.log10(max(ab, 1) / 32768),
                 "да" if alive1 else "НЕТ", "" if alive2 else "/умер",
                 "" if alive3 else "/умер"))


if __name__ == "__main__":
    main()
