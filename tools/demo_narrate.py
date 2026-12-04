#!/usr/bin/env python3
"""Накладывает голосовые комментарии на записанное видео демо.

Комментарии ставятся по **фактическим сменам кадров** (детектор сцен ffmpeg),
поэтому синхронность не зависит от таймингов демо и от того, что было слышно
в комнате при записи.

Порядок сцен совпадает с порядком комментариев:
    menu → clock → cube → audio → asr → text → img → calib → uart → final

Запуск:
    python tools/demo_narrate.py data/video/demo_XXX.mp4
    python tools/demo_narrate.py data/video/demo_XXX.mp4 --shift 1 --gain 0.5
    python tools/demo_narrate.py data/video/demo_XXX.mp4 --times 2,9,18,26

Опции:
    --shift N   сдвинуть соответствие «сцена → комментарий» на N позиций
    --gain G    громкость комментариев (1.0 = как есть)
    --times ... явные моменты в секундах, через запятую (вместо автодетекта)
    --offset S  сдвинуть все комментарии на S секунд
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

PROJ = Path(__file__).resolve().parent.parent
TMP = PROJ / "data" / "tmp"
OUT = PROJ / "data" / "video"
ORDER = ["menu", "clock", "cube", "audio", "asr", "text", "img", "calib", "uart", "final"]


def scene_times(video: Path, threshold: float = 0.30) -> list[float]:
    """Моменты заметных изменений картинки — это и есть смены режимов."""
    cmd = ["ffmpeg", "-hide_banner", "-i", str(video), "-filter_complex",
           f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    times = [float(m.group(1)) for m in re.finditer(r"pts_time:([0-9.]+)", r.stderr)]
    # убираем близкие срабатывания (мерцание, перерисовка)
    out: list[float] = []
    for t in times:
        if not out or t - out[-1] > 1.2:
            out.append(t)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("--shift", type=int, default=0, help="сдвиг сопоставления сцен")
    ap.add_argument("--gain", type=float, default=0.8, help="громкость комментариев")
    ap.add_argument("--times", default="", help="явные моменты, через запятую")
    ap.add_argument("--offset", type=float, default=0.0, help="сдвиг всех моментов")
    ap.add_argument("--threshold", type=float, default=0.30)
    ap.add_argument("--times-json", default="",
                    help="точные моменты из demo_times.json (надёжнее автодетекта)")
    ap.add_argument("--audio-at", default="", help="вставить этот звук в момент сцены")
    ap.add_argument("--audio-key", default="audio", help="к какой сцене привязать звук")
    args = ap.parse_args()

    video = Path(args.video)
    if not video.is_file():
        print(f"[narrate] нет файла {video}")
        return 1

    keys: list[str] = []
    if args.times_json:
        data = json.loads(Path(args.times_json).read_text(encoding="utf-8"))
        times = [float(d["t"]) for d in data]
        keys = [d["key"] for d in data]
        print(f"[narrate] времена из {args.times_json}: {len(times)} сцен")
    elif args.times:
        times = [float(x) for x in args.times.split(",") if x.strip()]
    else:
        print("[narrate] ищу смены сцен…")
        times = scene_times(video, args.threshold)
    times = [t + args.offset for t in times]
    print(f"[narrate] сцен найдено: {len(times)}")
    for i, t in enumerate(times[:12]):
        key = keys[i] if keys else ORDER[(i + args.shift) % len(ORDER)]
        print(f"  {i:2d}  {t:6.1f} с  →  {key}")

    # собираем дорожку комментариев
    inputs: list[str] = ["-i", str(video)]
    filters: list[str] = []
    mix: list[str] = []
    n = 0
    # если у ролика уже есть звук (например, фразы в сцене) — оставляем его
    has_audio = "audio" in subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
         "-of", "csv=p=0", str(video)],
        capture_output=True, text=True).stdout
    if has_audio:
        filters.append("[0:a]volume=1.0[aorig]")
        mix.append("[aorig]")
        n = 1
    # вход 0 — видео; каждый комментарий идёт своим входом с 1
    cin = 1
    for i, t in enumerate(times):
        key = keys[i] if i < len(keys) else ORDER[(i + args.shift) % len(ORDER)]
        wav = TMP / f"voice_{key}.wav"
        if not wav.is_file():
            continue
        inputs += ["-i", str(wav)]
        filters.append(f"[{cin}:a]adelay={int(t * 1000)}|{int(t * 1000)},"
                       f"volume={args.gain}[a{n}]")
        mix.append(f"[a{n}]")
        cin += 1
        n += 1

    if args.audio_at:
        wav = Path(args.audio_at)
        if wav.is_file():
            at = 0.0
            for i, k in enumerate(keys):
                if k == args.audio_key:
                    at = times[i]
                    break
            inputs += ["-i", str(wav)]
            idx = n + 1
            filters.append(f"[{idx}:a]adelay={int(at * 1000)}|{int(at * 1000)},"
                           f"volume={args.gain}[a{n}]")
            mix.append(f"[a{n}]")
            n += 1
        else:
            print(f"[narrate] нет звука {wav}")

    if n == 0:
        print("[narrate] нет ни одного voice_*.wav — сначала "
              "python tools/voice_comments.py --voice filipp")
        return 1

    out = OUT / (video.stem + "_voice.mp4")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs,
           "-filter_complex", ";".join(filters + ["".join(mix) + f"amix=inputs={n}:normalize=0[aout]"]),
           "-map", "0:v", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
           str(out)]   # без -shortest: иначе видео обрезается по последнему комментарию
    subprocess.run(cmd, check=True)
    print(f"[narrate] готово: {out} ({out.stat().st_size // 1024} КБ)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
