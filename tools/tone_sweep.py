#!/usr/bin/env python3
"""Парный прогон по частотам: один тон -> камера и плата.

Показывает, совпадает ли частотная картина у платы и эталонного микрофона
(веб-камера) и насколько плата тише. Плюс опорный замер без тона.

    .venv/bin/python tools/tone_sweep.py 25 400 800 1600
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
PORT, BAUD = "/dev/ttyACM0", 512000
CAM = "alsa_input.usb-Sonix_Technology_Co.__Ltd._USB_2.0_Camera-02.mono-fallback"


def amp(x: np.ndarray, fs: float, f0: float) -> float:
    x = x - x.mean()
    n = len(x)
    X = np.abs(np.fft.rfft(x * np.hanning(n))) * 2 / np.hanning(n).sum()
    f = np.fft.rfftfreq(n, 1 / fs)
    return float(X[int(np.argmin(np.abs(f - f0)))])


def background(x: np.ndarray, fs: float, f0: float, frac: float = 0.08) -> float:
    x = x - x.mean()
    n = len(x)
    X = np.abs(np.fft.rfft(x * np.hanning(n))) * 2 / np.hanning(n).sum()
    f = np.fft.rfftfreq(n, 1 / fs)
    m = (f > f0 * (1 - frac)) & (f < f0 * (1 + frac)) & ~(
        (f > f0 * 0.99) & (f < f0 * 1.01))
    return float(np.median(X[m])) if m.any() else 1.0


def tone_file(f0: float, sec: float = 12.0) -> Path:
    p = Path(f"data/tmp/sw_{int(f0)}.wav")
    fs = 48000
    t = np.arange(int(fs * sec)) / fs
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes((0.9 * 32767 * np.sin(2 * np.pi * f0 * t)).astype("<i2").tobytes())
    return p


def camera(sec: float = 2.0) -> np.ndarray:
    p = Path("data/tmp/cam_sw.pcm")
    with p.open("wb") as f:
        subprocess.run(["timeout", str(sec + 1.0), "parec", "--device=" + CAM,
                        "--format=s16le", "--rate=48000", "--channels=1", "--raw"],
                       stdout=f, stderr=subprocess.DEVNULL)
    return np.frombuffer(p.read_bytes(), dtype="<i2").astype(float)


def board(sec: float = 2.0) -> tuple[np.ndarray, float]:
    out = Path("data/mic/sw.wav")
    subprocess.run([sys.executable, "tools/mic_stream.py", "--sec", str(sec),
                    "--gain", "0", "--out", str(out)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with wave.open(str(out)) as w:
        return (np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(float),
                float(w.getframerate()))


def main() -> None:
    pct = int(sys.argv[1]) if len(sys.argv) > 1 else 25
    freqs = [float(a) for a in sys.argv[2:]] or [400.0, 800.0, 1600.0]
    vol = int(65536 * pct / 100)

    print(f"громкость {pct}%\n")
    print("%8s | %-24s | %-24s | %s" % ("тон", "камера: ампл /фон",
                                        "плата: ампл /фон", "плата к камере"))
    print("-" * 84)
    rows = [("тишина", 0.0)] + [(f"{int(f)} Гц", f) for f in freqs]
    for name, f0 in rows:
        proc = None
        if f0:
            proc = subprocess.Popen(["paplay", f"--volume={vol}", str(tone_file(f0))],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
            time.sleep(1.2)
        xc = camera(2.0)
        xb, fsb = board(2.0)
        if proc:
            proc.terminate()

        probe = f0 if f0 else 650.0
        ac, ab = amp(xc, 48000.0, probe), amp(xb, fsb, probe)
        bc, bb = background(xc, 48000.0, probe), background(xb, fsb, probe)
        print("%8s | %9.1f %6.1fx | %9.1f %6.1fx | %+.1f дБ"
              % (name, ac, ac / bc, ab, ab / bb,
                 20 * np.log10(max(ab, 1) / max(ac, 1))))


if __name__ == "__main__":
    main()
