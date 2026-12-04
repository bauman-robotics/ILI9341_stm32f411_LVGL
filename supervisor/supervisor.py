#!/usr/bin/env python3
"""Супервизор проекта 31_Dsh_ili9341_stm32f411 (STM32F411 + ILI9341 + LVGL).

Делает привилегированные операции, недоступные агенту в песочнице:
ST-Link (probe/read/write/reset), чтение UART-переходника, сборка прошивки.
Всё остальное (файлы, бинарники) живёт внутри самого проекта, поэтому
для прошивки больше не нужно копировать .bin в чужие каталоги.

Устроен по образцу Py_motor_controller/supervisor/supervisor.py (те же имена
эндпоинтов /api/stlink/*, data/debug, журнал audit.log), но без FastAPI —
только стандартная библиотека + pyserial.

Запуск:
    python3 supervisor/supervisor.py                 # http://127.0.0.1:8095
    python3 supervisor/supervisor.py --port 8096
    ./supervisor_start.sh                            # то же + pidfile и лог
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import socket
import signal
import subprocess
import sys
import threading
import time
import traceback
import zlib
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent          # <проект>/supervisor
PROJ = HERE.parent                              # корень проекта
DATA = HERE / "data"
DEBUG = DATA / "debug"                          # дампы и бинарники для прошивки
LOGS = HERE / "logs"
AUDIT = LOGS / "audit.log"
SUP_LOG = LOGS / "supervisor.log"
PIDFILE = HERE / "run" / "supervisor.pid"

# проект прошивки и всё, что нужно для сборки
FW_DIR = PROJ / "ILI9341_stm32f411_LVGL"
FW_BIN = FW_DIR / "build" / "LGVL_STM32F411.bin"
FW_ELF = FW_DIR / "build" / "LGVL_STM32F411.elf"
ARM_PREFIX = Path("/home/ypc/projects/07_Manipulator_no_BLDC_motors/.armgcc")

FLASH_BASE = "0x08000000"
FLASH_SIZE = "0x80000"                          # 512 KiB у STM32F411CE
DEF_BAUD = 512000

NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,60}")
ADDR_RE = re.compile(r"0x[0-9A-Fa-f]+")
SERIAL_RE = re.compile(r"[0-9A-Fa-f]{6,32}")
DEV_RE = re.compile(r"/dev/(?:ttyUSB|ttyACM)\d+")

STLINK_LOCK = threading.Lock()                   # один st-flash за раз
UART_LOCK = threading.Lock()
PROBE_TTL = 5.0
_probe_cache: tuple[float, dict] = (0.0, {})
START_TS = time.time()
ARGS: argparse.Namespace | None = None


# --------------------------------------------------------------------------- #
# журнал
# --------------------------------------------------------------------------- #
def log_event(action: str, ok: bool, detail: str = "", remote: str = "") -> None:
    """Строка JSONL в logs/audit.log — журнал привилегированных операций."""
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "action": action,
            "ok": bool(ok),
            "remote": remote,
            "detail": (detail or "")[-2000:],
        }
        with AUDIT.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# ST-Link
# --------------------------------------------------------------------------- #
def _st(args: list[str], timeout: int = 300) -> dict:
    cmd = ["st-flash", *args]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return {"ok": False, "cmd": " ".join(cmd),
                "detail": "st-flash не найден (apt install stlink-tools)", "sec": 0.0}
    except subprocess.TimeoutExpired:
        return {"ok": False, "cmd": " ".join(cmd), "detail": "таймаут", "sec": timeout}
    return {"ok": r.returncode == 0, "cmd": " ".join(cmd),
            "detail": ((r.stdout or "") + (r.stderr or ""))[-3000:],
            "sec": round(time.time() - t0, 2)}


def _probe_raw() -> dict:
    try:
        r = subprocess.run(["st-info", "--probe"], capture_output=True, text=True, timeout=20)
        txt = ((r.stdout or "") + (r.stderr or "")).strip()
        found = "Found 0 stlink" not in txt
        info = {}
        for line in txt.splitlines():
            m = re.match(r"\s*(version|serial|flash|sram|chipid|dev-type|pagesize)\s*:\s*(\S+)", line)
            if m:
                info[m.group(1)] = m.group(2)
        return {"ok": bool(found), "found": found, "info": info, "detail": txt[-1500:]}
    except FileNotFoundError:
        return {"ok": False, "found": False, "info": {},
                "detail": "st-info не найден (apt install stlink-tools)"}
    except Exception as e:
        return {"ok": False, "found": False, "info": {}, "detail": f"{e}"}


def probe(force: bool = False) -> dict:
    """С кэшем на PROBE_TTL секунд: status зовётся часто, а probe не бесплатный."""
    global _probe_cache
    ts, val = _probe_cache
    if not force and val and (time.time() - ts) < PROBE_TTL:
        return val
    val = _probe_raw()
    _probe_cache = (time.time(), val)
    return val


def _serial_args(body: dict) -> list[str]:
    s = str(body.get("serial") or "")
    return ["--serial", s] if s else []


def _safe_name(name: str, default: str) -> str:
    name = str(name or default)
    if not NAME_RE.fullmatch(name):
        raise ValueError(f"недопустимое имя файла: {name!r}")
    return name


def _crc(data: bytes) -> str:
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08X}"


def stlink_probe(body: dict) -> dict:
    return probe(force=True)


def stlink_read(body: dict) -> dict:
    address = str(body.get("address") or FLASH_BASE)
    size = str(body.get("size") or FLASH_SIZE)
    if not ADDR_RE.fullmatch(address) or not ADDR_RE.fullmatch(size):
        return {"ok": False, "detail": "bad address/size (нужны строки вида 0x80000)"}
    name = _safe_name(body.get("name") or "dump.bin", "dump.bin")
    DEBUG.mkdir(parents=True, exist_ok=True)
    out = DEBUG / name
    with STLINK_LOCK:
        r = _st([*_serial_args(body), "read", str(out), address, size])
    log_event("stlink/read", r["ok"], r.get("cmd", ""))
    if r["ok"] and out.exists():
        data = out.read_bytes()
        r.update({"path": str(out), "size": len(data), "crc32": _crc(data),
                  "used": _used_len(data)})
    return r


def stlink_write(body: dict) -> dict:
    address = str(body.get("address") or FLASH_BASE)
    if not ADDR_RE.fullmatch(address):
        return {"ok": False, "detail": "bad address"}
    name = _safe_name(body.get("name") or "", "fw.bin")
    f = DEBUG / name
    if not f.exists():
        return {"ok": False, "detail": f"нет файла {f}"}
    # Опции для «застрявших» целей: connect under reset (нужен провод NRST)
    # и медленный SWD (--freq) помогают, когда probe видит чип, а запись —
    # нет («Failed to enter SWD mode»).
    opts: list[str] = []
    if body.get("connect_under_reset"):
        opts.append("--connect-under-reset")
    if body.get("hot_plug"):
        opts.append("--hot-plug")
    if body.get("freq"):
        opts.append(f"--freq={int(body['freq'])}")
    with STLINK_LOCK:
        r = _st([*_serial_args(body), *opts, "write", str(f), address])
    log_event("stlink/write", r["ok"], f"{name} -> {address}")
    r.update({"path": str(f), "size": f.stat().st_size})
    return r


def stlink_reset(body: dict) -> dict:
    with STLINK_LOCK:
        r = _st([*_serial_args(body), "reset"], timeout=60)
    log_event("stlink/reset", r["ok"], r.get("detail", "")[-200:])
    return r


def _used_len(data: bytes) -> int:
    end = len(data)
    while end > 0 and data[end - 1] in (0xFF, 0x00):
        end -= 1
    return end


# --------------------------------------------------------------------------- #
# порты и UART
# --------------------------------------------------------------------------- #
def _ports() -> list[dict]:
    import glob
    by_id: dict[str, list[str]] = {}
    for p in glob.glob("/dev/serial/by-id/*"):
        try:
            by_id.setdefault(os.path.realpath(p), []).append(p)
        except OSError:
            pass
    out = []
    for dev in sorted(glob.glob("/dev/ttyUSB*")) + sorted(glob.glob("/dev/ttyACM*")):
        real = os.path.realpath(dev)
        out.append({"device": dev, "by_id": by_id.get(real, []),
                    "exists": os.path.exists(dev)})
    return out


_writer_lock = threading.Lock()
_writer: dict = {"key": None, "ser": None}


def _get_writer(dev: str, baud: int):
    """Постоянный дескриптор на запись.

    Открывать/закрывать порт на каждый write нельзя: при переоткрытии
    PL2303 теряет часть байт (проверено — из 10 отдельных запросов доходило 5,
    при одном пакете — все 10).
    """
    import serial
    key = (dev, baud)
    with _writer_lock:
        ser = _writer["ser"]
        if ser is not None and _writer["key"] == key and getattr(ser, "is_open", False):
            return ser
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        ser = serial.Serial(dev, baud, bytesize=8, parity="N", stopbits=1, timeout=0.5)
        _writer["key"] = key
        _writer["ser"] = ser
        return ser


def uart_write(body: dict) -> dict:
    """Записать байты в последовательный порт (ответ устройства в UART)."""
    dev = str(body.get("port") or "")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}
    baud = int(body.get("baud") or DEF_BAUD)
    # payload: либо "text" (utf-8 строка), либо "hex" (сырые байты, для бинарного
    # протокола COBS: JSON не переносит нулевые байты)
    if body.get("hex") is not None:
        try:
            data = bytes.fromhex(str(body["hex"]))
        except ValueError:
            return {"ok": False, "detail": "hex должен быть чётной длины"}
    else:
        text = body.get("text")
        if text is None:
            return {"ok": False, "detail": "нужно поле text или hex"}
        data = str(text).encode("utf-8")

    try:
        import serial
    except ImportError:
        return {"ok": False, "detail": "нет pyserial"}

    try:
        ser = _get_writer(dev, baud)
        with _writer_lock:
            n = ser.write(data)
            ser.flush()
    except (serial.SerialException, OSError) as e:
        _writer["ser"] = None
        return {"ok": False, "detail": f"не записать в {dev}: {e}"}

    log_event("uart/write", True, f"{dev} {n} байт")
    return {"ok": True, "port": dev, "baud": baud, "bytes": n,
            "text": data.decode("utf-8", errors="replace")}



# --------------------------------------------------------------------------- #
# фоновый читатель UART: копит всё, что пришло, чтобы ничего не терялось
# --------------------------------------------------------------------------- #
class UartTap(threading.Thread):
    """Постоянно читает порт и держит последние UART_TAP_MAX байт.

    Смещения абсолютные: pull(from) отдаёт всё, что пришло начиная с from,
    поэтому сообщение не теряется, даже если никто не слушал.
    """

    def __init__(self, dev: str, baud: int):
        super().__init__(daemon=True)
        self.dev = dev
        self.baud = baud
        self.buf = bytearray()
        self.base = 0          # абсолютное смещение первого байта в buf
        self.total = 0         # сколько всего прочитано
        self.error = ""
        self.lock = threading.Lock()
        self._stop = False

    def run(self) -> None:
        import serial
        while not self._stop:
            try:
                ser = serial.Serial(self.dev, self.baud, bytesize=8, parity="N",
                                    stopbits=1, timeout=0.2)
            except (serial.SerialException, OSError) as e:
                self.error = str(e)
                time.sleep(1.0)
                continue
            self.error = ""
            try:
                while not self._stop:
                    chunk = ser.read(4096)
                    if not chunk:
                        continue
                    with self.lock:
                        self.buf += chunk
                        self.total += len(chunk)
                        if len(self.buf) > UART_TAP_MAX:
                            drop = len(self.buf) - UART_TAP_MAX
                            del self.buf[:drop]
                            self.base += drop
            except Exception as e:
                self.error = str(e)
            finally:
                try:
                    ser.close()
                except Exception:
                    pass
            time.sleep(0.5)

    def stop(self) -> None:
        self._stop = True

    def mark(self) -> int:
        with self.lock:
            return self.total

    def since(self, start: int) -> dict:
        with self.lock:
            if start < self.base:
                dropped = self.base - start
                start = self.base
            else:
                dropped = 0
            data = bytes(self.buf[start - self.base:])
            end = self.total
        return {"from": start, "to": end, "dropped": dropped, "data": data}


# Кольцо UART-лога. Аудиопоток идёт ~84 КБ/с, поэтому 64 КБ хватало лишь на
# 0.76 с: при любой задержке опроса данные выпадали целыми кусками (в тесте
# счёта между числами приходило 0.2 с вместо 1.5). 1 МБ ≈ 12 с запаса.
UART_TAP_MAX = 1024 * 1024
_taps: dict[tuple[str, int], UartTap] = {}
_taps_lock = threading.Lock()


def uart_tap(dev: str, baud: int) -> UartTap:
    key = (dev, baud)
    with _taps_lock:
        t = _taps.get(key)
        if t is None or not t.is_alive():
            t = UartTap(dev, baud)
            t.start()
            _taps[key] = t
        return t


def uart_pull(body: dict) -> dict:
    """Забрать всё, что пришло в порт с указанного смещения."""
    dev = str(body.get("port") or "")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}
    baud = int(body.get("baud") or DEF_BAUD)
    tap = uart_tap(dev, baud)
    frm = body.get("from")
    # без from отдаём весь накопленный буфер (сколько помещается, 64 КБ)
    start = tap.base if frm is None else int(frm)
    r = tap.since(start)
    text = r["data"].decode("utf-8", errors="replace")
    return {"ok": True, "port": dev, "baud": baud, "from": r["from"],
            "to": r["to"], "dropped": r["dropped"],
            "bytes": len(r["data"]), "text": text}


def uart_capture(body: dict) -> dict:
    """Снимок порта за интервал: тот же фоновый читатель, без потери данных."""
    dev = str(body.get("port") or "")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт (нужен /dev/ttyUSB0 или /dev/ttyACM0)"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}
    sec = max(0.5, min(float(body.get("sec") or 5), 120.0))
    baud = int(body.get("baud") or DEF_BAUD)
    do_reset = bool(body.get("reset"))
    delay = float(body.get("delay") or 0.0)

    tap = uart_tap(dev, baud)
    start = tap.mark()
    reset_info = None
    if do_reset:
        reset_info = stlink_reset(body)
    if delay > 0:
        time.sleep(min(delay, 10.0))
    time.sleep(sec)

    r = tap.since(start)
    text = r["data"].decode("utf-8", errors="replace")
    res = {"ok": True, "port": dev, "baud": baud, "sec": sec,
           "bytes": len(r["data"]), "text": text,
           "from": r["from"], "to": r["to"], "dropped": r["dropped"],
           "reset": reset_info}
    if not r["data"]:
        res["hint"] = ("тишина: проверьте PA9->RX переходника, общий GND, "
                       "скорость 115200/512000 и что порт не занят")
    log_event("uart/capture", True, f"{dev} {len(r['data'])} байт")
    return res


def uart_write(body: dict) -> dict:
    """Записать байты в последовательный порт (ответ устройства в UART)."""
    dev = str(body.get("port") or "")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}
    baud = int(body.get("baud") or DEF_BAUD)
    # payload: либо "text" (utf-8 строка), либо "hex" (сырые байты, для бинарного
    # протокола COBS: JSON не переносит нулевые байты)
    if body.get("hex") is not None:
        try:
            data = bytes.fromhex(str(body["hex"]))
        except ValueError:
            return {"ok": False, "detail": "hex должен быть чётной длины"}
    else:
        text = body.get("text")
        if text is None:
            return {"ok": False, "detail": "нужно поле text или hex"}
        data = str(text).encode("utf-8")

    try:
        import serial
    except ImportError:
        return {"ok": False, "detail": "нет pyserial"}

    try:
        ser = serial.Serial(dev, baud, bytesize=8, parity="N", stopbits=1, timeout=0.5)
    except (serial.SerialException, OSError) as e:
        return {"ok": False, "detail": f"не открыть {dev}: {e}"}
    try:
        n = ser.write(data)
        ser.flush()
    finally:
        ser.close()

    log_event("uart/write", True, f"{dev} {n} байт")
    return {"ok": True, "port": dev, "baud": baud, "bytes": n,
            "text": data.decode("utf-8", errors="replace")}


def uart_capture(body: dict) -> dict:
    dev = str(body.get("port") or "")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт (нужен /dev/ttyUSB0 или /dev/ttyACM0)"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}
    sec = float(body.get("sec") or 5)
    sec = max(0.5, min(sec, 60.0))
    baud = int(body.get("baud") or DEF_BAUD)
    do_reset = bool(body.get("reset"))
    delay = float(body.get("delay") or 0.0)

    try:
        import serial
    except ImportError:
        return {"ok": False, "detail": "нет pyserial (pip install pyserial)"}

    if not UART_LOCK.acquire(blocking=False):
        return {"ok": False, "detail": "UART уже читается другим запросом"}
    try:
        try:
            ser = serial.Serial(dev, baud, bytesize=8, parity="N", stopbits=1,
                                timeout=0.2)
        except (serial.SerialException, OSError) as e:
            return {"ok": False, "detail": f"не открыть {dev}: {e}"}
        reset_info = None
        try:
            ser.reset_input_buffer()
            if do_reset:
                reset_info = stlink_reset(body)
            if delay > 0:
                time.sleep(min(delay, 10.0))
            buf = bytearray()
            t0 = time.time()
            while time.time() - t0 < sec:
                chunk = ser.read(4096)
                if chunk:
                    buf += chunk
        finally:
            ser.close()

        text = buf.decode("utf-8", errors="replace")
        res = {"ok": True, "port": dev, "baud": baud, "sec": sec,
               "bytes": len(buf), "text": text,
               "hex": buf.hex(" "), "reset": reset_info}
        if not buf:
            res["hint"] = ("тишина: проверьте PA9->RX переходника, общий GND, "
                           "скорость 115200 и что порт не занят другой программой")
        log_event("uart/capture", True, f"{dev} {len(buf)} байт")
        return res
    finally:
        UART_LOCK.release()


# --------------------------------------------------------------------------- #
# сборка и прошивка
# --------------------------------------------------------------------------- #
def build(body: dict) -> dict:
    if not (FW_DIR / "Makefile").exists():
        return {"ok": False, "detail": f"нет Makefile в {FW_DIR}"}
    env = os.environ.copy()
    env["PATH"] = f"{ARM_PREFIX / 'wrap'}:{env.get('PATH', '')}"
    env["ARM"] = str(ARM_PREFIX)
    jobs = str(body.get("jobs") or 8)
    t0 = time.time()
    try:
        r = subprocess.run(["make", f"-j{jobs}"], cwd=FW_DIR, capture_output=True,
                           text=True, timeout=900, env=env)
    except FileNotFoundError:
        return {"ok": False, "detail": "make не найден"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": "сборка не уложилась в 900 с"}
    out = ((r.stdout or "") + (r.stderr or ""))
    res = {"ok": r.returncode == 0, "rc": r.returncode, "sec": round(time.time() - t0, 1),
           "log_tail": out[-4000:]}
    if FW_BIN.exists():
        data = FW_BIN.read_bytes()
        res.update({"bin": str(FW_BIN), "size": len(data), "crc32": _crc(data),
                    "mtime": datetime.fromtimestamp(FW_BIN.stat().st_mtime).isoformat(timespec="seconds")})
    log_event("build", res["ok"], f"rc={r.returncode} {res.get('size', 0)} байт")
    return res


def flash(body: dict) -> dict:
    """Прошить: при build=true сначала собрать, затем записать и (по умолчанию) сверить."""
    steps: list[dict] = []
    if body.get("build"):
        b = build(body)
        steps.append({"build": {k: b.get(k) for k in ("ok", "rc", "size", "crc32")}})
        if not b["ok"]:
            return {"ok": False, "detail": "сборка не удалась", "steps": steps}

    name = body.get("name")
    if name:
        src = DEBUG / _safe_name(name, "fw.bin")
        if not src.exists():
            return {"ok": False, "detail": f"нет файла {src}", "steps": steps}
    else:
        if not FW_BIN.exists():
            return {"ok": False, "detail": "нет build/LGVL_STM32F411.bin — сначала build", "steps": steps}
        DEBUG.mkdir(parents=True, exist_ok=True)
        name = f"{FW_BIN.stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.bin"
        src = DEBUG / name
        shutil.copy2(FW_BIN, src)

    image = src.read_bytes()
    address = str(body.get("address") or FLASH_BASE)
    if not ADDR_RE.fullmatch(address):
        return {"ok": False, "detail": "bad address", "steps": steps}

    w = stlink_write({"name": src.name, "address": address,
                      "serial": body.get("serial"),
                      "connect_under_reset": body.get("connect_under_reset"),
                      "hot_plug": body.get("hot_plug"),
                      "freq": body.get("freq")})
    steps.append({"write": {k: w.get(k) for k in ("ok", "size")},
                  "detail": (w.get("detail") or "")[-600:]})
    if not w["ok"]:
        return {"ok": False, "detail": "запись не удалась", "steps": steps, "name": src.name}

    verify = body.get("verify", True)
    if verify:
        vname = f"verify_{src.stem}.bin"
        v = stlink_read({"address": address, "size": hex(len(image)), "name": vname})
        ok = False
        detail = "чтение не удалось"
        if v.get("ok"):
            back = (DEBUG / vname).read_bytes()
            if back == image:
                ok = True
                detail = f"совпало побайтово, {len(image)} байт, crc32 {_crc(back)}"
            else:
                diff = [i for i in range(min(len(back), len(image))) if back[i] != image[i]]
                detail = (f"расхождение: {len(diff)} байт, первое по смещению "
                          f"0x{diff[0]:X}" if diff else "разная длина")
        steps.append({"verify": {"ok": ok}, "detail": detail})
        # мусорный дамп сверки убираем, чтобы не копить 512-килобайтные файлы
        try:
            (DEBUG / vname).unlink(missing_ok=True)
        except OSError:
            pass

    if body.get("reset", True):
        rz = stlink_reset({"serial": body.get("serial")})
        steps.append({"reset": {"ok": rz.get("ok")}})

    ok = all(s.get(list(s)[0], {}).get("ok") for s in steps if isinstance(s, dict))
    log_event("flash", ok, f"{src.name} {len(image)} байт")
    return {"ok": ok, "name": src.name, "size": len(image), "crc32": _crc(image),
            "steps": steps}


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def status() -> dict:
    b = None
    if FW_BIN.exists():
        data = FW_BIN.read_bytes()
        b = {"path": str(FW_BIN), "size": len(data), "crc32": _crc(data),
             "mtime": datetime.fromtimestamp(FW_BIN.stat().st_mtime).isoformat(timespec="seconds")}
    return {
        "supervisor": {"pid": os.getpid(), "port": ARGS.port if ARGS else None,
                       "uptime_s": round(time.time() - START_TS, 1),
                       "pidfile": str(PIDFILE)},
        "project": str(PROJ),
        "firmware_project": str(FW_DIR),
        "data": str(DATA),
        "audit": str(AUDIT),
        "stlink": probe(),
        "ports": _ports(),
        "build": b,
        "toolchain": {"arm_prefix": str(ARM_PREFIX),
                      "wrapper": str(ARM_PREFIX / "wrap" / "arm-none-eabi-gcc"),
                      "present": (ARM_PREFIX / "wrap" / "arm-none-eabi-gcc").exists()},
    }




# --------------------------------------------------------------------------- #
# Отладка по SWD: свой клиент GDB-протокола поверх st-util
#
# gdb-multiarch в системе нет, но st-util (из stlink-tools) поднимает
# GDB-сервер на 4242. Протокол текстовый, поэтому клиент пишется на stdlib:
#   \x03        остановить ядро
#   c           продолжить
#   g           прочитать все регистры
#   m<addr>,<n> прочитать память
#   M<addr>,<n>:<hex> записать память
# --------------------------------------------------------------------------- #
GDB_PORT = 4242
STUTIL_LOG = LOGS / "st-util.log"

_gdb_lock = threading.Lock()
_gdb_sock = None
_stutil_proc = None


def _rsp_checksum(payload: str) -> str:
    return "%02x" % (sum(payload.encode()) & 0xFF)


class GdbRsp:
    """Минимальный клиент GDB RSP."""

    def __init__(self, host: str = "127.0.0.1", port: int = GDB_PORT, timeout: float = 5.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b""

    def _recv_packet(self) -> str:
        # ищем $...<#><csum>
        while True:
            while b"#" not in self.buf or b"$" not in self.buf:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise IOError("соединение закрыто")
                self.buf += chunk
            start = self.buf.find(b"$")
            end = self.buf.find(b"#", start)
            if start < 0 or end < 0 or len(self.buf) < end + 3:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise IOError("соединение закрыто")
                self.buf += chunk
                continue
            payload = self.buf[start + 1:end].decode("latin-1")
            self.buf = self.buf[end + 3:]
            self.sock.sendall(b"+")
            return payload

    def cmd(self, payload: str, ack: bool = True) -> str:
        msg = "$" + payload + "#" + _rsp_checksum(payload)
        self.sock.sendall(msg.encode())
        if not ack:
            return ""
        return self._recv_packet()

    def interrupt(self) -> str:
        self.sock.sendall(b"\x03")
        time.sleep(0.2)
        return self._recv_packet()

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def _stutil_running() -> bool:
    global _stutil_proc
    return _stutil_proc is not None and _stutil_proc.poll() is None


def debug_attach() -> dict:
    """Поднять st-util (если нужно) и подключиться к нему."""
    global _gdb_sock, _stutil_proc

    if _stutil_proc is None or _stutil_proc.poll() is not None:
        LOGS.mkdir(parents=True, exist_ok=True)
        logf = open(STUTIL_LOG, "ab")
        _stutil_proc = subprocess.Popen(
            ["st-util", "-p", str(GDB_PORT), "--no-reset"],
            stdout=logf, stderr=subprocess.STDOUT,
        )
        time.sleep(1.5)      # дать время открыть USB и занять порт

    if _gdb_sock is None:
        _gdb_sock = GdbRsp()

    # st-util останавливает ядро при подключении — фиксируем это
    return {"ok": True, "port": GDB_PORT,
            "stutil_pid": _stutil_proc.pid if _stutil_proc else None}


def debug_close() -> dict:
    global _gdb_sock, _stutil_proc
    if _gdb_sock:
        try:
            _gdb_sock.cmd("c")       # продолжить, чтобы плата не осталась стоять
        except Exception:
            pass
        _gdb_sock.close()
        _gdb_sock = None
    if _stutil_proc and _stutil_proc.poll() is None:
        _stutil_proc.terminate()
        try:
            _stutil_proc.wait(timeout=3)
        except Exception:
            _stutil_proc.kill()
    _stutil_proc = None
    return {"ok": True}


def _need_session() -> GdbRsp:
    if _gdb_sock is None:
        raise RuntimeError("нет сессии отладки: POST /api/debug/attach")
    return _gdb_sock


def debug_halt() -> dict:
    """Остановить ядро и прочитать PC — видно, где именно стоит."""
    with _gdb_lock:
        g = _need_session()
        try:
            g.interrupt()
        except Exception:
            pass
        regs = _read_regs(g)
    return {"ok": True, **regs}


def debug_resume() -> dict:
    with _gdb_lock:
        g = _need_session()
        g.cmd("c", ack=False)
    return {"ok": True, "state": "running"}


def _read_regs(g: GdbRsp) -> dict:
    """g: r0..r12, sp, lr, pc, xPSR — по 8 hex-символов."""
    raw = g.cmd("g")
    if raw.startswith("E"):
        return {"detail": f"gdb error {raw}"}
    words = [raw[i:i + 8] for i in range(0, min(len(raw), 8 * 16), 8)]
    # ARM хранит младшим байтом вперёд
    regs = [int(w[6:8] + w[4:6] + w[2:4] + w[0:2], 16) for w in words]
    names = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc", "xpsr"]
    out = {n: f"0x{v:08X}" for n, v in zip(names, regs)}
    if len(regs) > 15:
        pc = regs[15]
        out["pc_symbol_hint"] = f"адрес 0x{pc:08X} (0x08000000 + {pc - 0x08000000})"
    return out


def debug_regs() -> dict:
    with _gdb_lock:
        return {"ok": True, **_read_regs(_need_session())}


def _parse_addr(v) -> int:
    if isinstance(v, int):
        return v
    s = str(v).strip()
    return int(s, 16) if s.lower().startswith("0x") else int(s, 0) if s.isdigit() else int(s, 16)


def debug_read(body: dict) -> dict:
    addr = _parse_addr(body.get("address", 0))
    size = int(body.get("size", 4))
    if size <= 0 or size > 4096:
        return {"ok": False, "detail": "size 1..4096"}
    with _gdb_lock:
        raw = _need_session().cmd(f"m{addr:x},{size:x}")
    if raw.startswith("E"):
        return {"ok": False, "detail": f"gdb error {raw}"}
    data = bytes.fromhex(raw)
    return {"ok": True, "address": f"0x{addr:08X}", "size": len(data),
            "hex": data.hex(), "words": [f"0x{int.from_bytes(data[i:i+4], 'little'):08X}"
                                         for i in range(0, len(data) - 3, 4)]}


def debug_write(body: dict) -> dict:
    addr = _parse_addr(body.get("address", 0))
    data = bytes.fromhex(str(body.get("hex", "")))
    if not data:
        return {"ok": False, "detail": "нужно поле hex"}
    with _gdb_lock:
        raw = _need_session().cmd(f"M{addr:x},{len(data):x}:{data.hex()}")
    return {"ok": raw.startswith("OK"), "written": len(data), "detail": raw[:40]}


def debug_faults() -> dict:
    """Регистры исключений SCB: CFSR, HFSR, MMFAR, BFAR, а также SHCSR."""
    addrs = {"cfsr": 0xE000ED28, "hfsr": 0xE000ED2C, "mmfar": 0xE000ED34,
             "bfar": 0xE000ED38, "shcsr": 0xE000ED24, "icsr": 0xE000ED04}
    out = {}
    with _gdb_lock:
        g = _need_session()
        for name, a in addrs.items():
            raw = g.cmd(f"m{a:x},4")
            if raw.startswith("E"):
                out[name] = None
            else:
                d = bytes.fromhex(raw)
                out[name] = f"0x{int.from_bytes(d, 'little'):08X}"
    return {"ok": True, **out}





# --------------------------------------------------------------------------- #
# Веб-камера: снимок кадра дисплея для визуальной проверки
#
# Нужна, чтобы видеть, что реально на экране (шрифты, цвета, картинка).
# Захват через ffmpeg/v4l2; первый кадр камеры часто тёмный, поэтому берём
# несколько кадров с -update 1 — в файле останется последний.
# --------------------------------------------------------------------------- #
CAM_DIR = PROJ / "data" / "camera"
VID_RE = re.compile(r"^/dev/video\d+$")


def _cam_devices() -> list:
    return sorted(glob.glob("/dev/video*"))


def camera_list() -> dict:
    devs = _cam_devices()
    return {
        "ok": True,
        "devices": devs,
        "ffmpeg": shutil.which("ffmpeg"),
        "dir": str(CAM_DIR),
        "hint": "POST /api/camera/grab {device?, size?, quality?, frames?}",
    }



# --------------------------------------------------------------------------- #
# логический анализатор (sigrok)
# --------------------------------------------------------------------------- #
LOGIC_DIR = PROJ / "data" / "logic"
# Портативный sigrok-cli из соседнего проекта (собран без установки):
#   tools/sigrok/run.sh -d fx2lafw ...
PORTABLE_SIGROK = Path("/home/ypc/projects/07_Manipulator_no_BLDC_motors/tools/sigrok/run.sh")


def _sigrok_cmd() -> list[str]:
    """Команда запуска sigrok: портативный, если есть, иначе системный."""
    if PORTABLE_SIGROK.is_file():
        return [str(PORTABLE_SIGROK)]
    system = shutil.which("sigrok-cli") or "/usr/bin/sigrok-cli"
    return [system]


SIGROK_CLI = str(PORTABLE_SIGROK) if PORTABLE_SIGROK.is_file() else (
    shutil.which("sigrok-cli") or "/usr/bin/sigrok-cli")


def logic_status() -> dict:
    """Что видно: наличие sigrok-cli, прошивки и самого анализатора."""
    fw = Path("/usr/share/sigrok-firmware")
    fw_ok = any(fw.glob("fx2lafw-*.fw")) if fw.is_dir() else False
    devs = []
    try:
        out = subprocess.run(["lsusb"], capture_output=True, text=True, timeout=10).stdout
        for line in out.splitlines():
            if "0925:3881" in line or "Saleae" in line:
                devs.append({"device": "Saleae Logic", "line": line.strip()})
            if "2a0e:" in line:
                devs.append({"device": "DSLogic", "line": line.strip()})
    except Exception:  # noqa: BLE001
        pass
    scanner = None
    if Path(SIGROK_CLI).is_file():
        try:
            r = subprocess.run(_sigrok_cmd() + ["--scan"], capture_output=True,
                               text=True, timeout=30)
            scanner = (r.stdout or r.stderr or "").strip()[:600]
        except Exception as e:  # noqa: BLE001
            scanner = f"ошибка сканирования: {e}"
    return {"ok": True,
            "sigrok_cli": Path(SIGROK_CLI).is_file(),
            "sigrok_cli_path": SIGROK_CLI,
            "portable": PORTABLE_SIGROK.is_file(),
            "firmware": fw_ok,
            "devices": devs,
            "scan": scanner,
            "hint": ("" if Path(SIGROK_CLI).is_file()
                     else "нужен sigrok-cli или портативный tools/sigrok/run.sh")}


def logic_capture(body: dict) -> dict:
    """Снять цифровые каналы через sigrok-cli и сохранить CSV."""
    if not Path(SIGROK_CLI).is_file():
        return {"ok": False,
                "detail": "sigrok-cli не установлен (sudo apt install sigrok-cli)"}
    samplerate = str(body.get("samplerate") or "12m")
    samples = int(body.get("samples") or 200000)
    channels = str(body.get("channels") or "D0,D1,D2")
    timeout = float(body.get("timeout") or 60)

    LOGIC_DIR.mkdir(parents=True, exist_ok=True)
    name = time.strftime("logic_%Y%m%d_%H%M%S.csv")
    path = LOGIC_DIR / name
    cmd = _sigrok_cmd() + ["-d", "fx2lafw",
           "--config", f"samplerate={samplerate}",
           "--channels", channels,
           "-o", str(path), "-O", "csv", "--samples", str(samples)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": f"захват не уложился в {timeout:.0f} с"}
    if r.returncode != 0:
        return {"ok": False, "detail": (r.stderr or r.stdout or "sigrok-cli error")[-400:],
                "cmd": " ".join(cmd)}
    lines = 0
    if path.is_file():
        with path.open(errors="replace") as f:
            for _ in f:
                lines += 1
    return {"ok": True, "file": name, "path": str(path), "lines": lines,
            "samplerate": samplerate, "samples": samples, "channels": channels,
            "cmd": " ".join(cmd)}


def camera_grab(body: dict) -> dict:
    """Снять один кадр и сохранить в data/camera/*.jpg."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "detail": "нет ffmpeg"}

    dev = str(body.get("device") or "")
    if not dev:
        devs = _cam_devices()
        if not devs:
            return {"ok": False, "detail": "нет камер (/dev/video*)"}
        dev = devs[0]
    if not VID_RE.match(dev):
        return {"ok": False, "detail": "недопустимый device"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}

    size = str(body.get("size") or "")
    quality = int(body.get("quality") or 3)
    frames = int(body.get("frames") or 5)

    CAM_DIR.mkdir(parents=True, exist_ok=True)
    name = f"shot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"
    path = CAM_DIR / name

    def run(with_size: bool):
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
               "-f", "v4l2"]
        if with_size and size:
            cmd += ["-video_size", size]
        cmd += ["-i", dev,
                "-frames:v", str(frames),
                "-update", "1",          # все кадры в один файл, останется последний
                "-q:v", str(quality),
                str(path)]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30)

    p = run(with_size=bool(size))
    if p.returncode != 0 or not path.exists():
        # камера могла не поддержать размер — пробуем нативный
        p = run(with_size=False)
    if p.returncode != 0 or not path.exists():
        return {"ok": False, "detail": (p.stderr or "ffmpeg не смог снять").strip()[:400]}

    return {
        "ok": True,
        "path": str(path),
        "file": name,
        "bytes": path.stat().st_size,
        "device": dev,
        "size": size or "native",
    }




# --------------------------------------------------------------------------- #
# Отправка картинки на плату: COBS-кадры прямо в порт
#
# Через /api/uart/write hex пришлось бы гнать 150 HTTP-запросов с удвоением
# объёма (hex), и это упирается в накладные JSON. Здесь супервизор сам читает
# файл, конвертирует в RGB565 и пишет кадры в порт — так измеряется реальная
# скорость канала.
# --------------------------------------------------------------------------- #
IMG_OP_PING = 0x01
IMG_OP_BEGIN = 0x02
IMG_OP_DATA = 0x03
IMG_OP_END = 0x04
IMG_DIRS = [FW_DIR / "photos", PROJ / "photos"]
IMG_DIR = IMG_DIRS[0]


def _cobs_encode(data: bytes) -> bytes:
    out = bytearray([0])
    code_pos, code = 0, 1
    for b in data:
        if b == 0:
            out[code_pos] = code
            code_pos = len(out)
            out.append(0)
            code = 1
        else:
            out.append(b)
            code += 1
            if code == 0xFF:
                out[code_pos] = code
                code_pos = len(out)
                out.append(0)
                code = 1
    out[code_pos] = code
    return bytes(out)


def _img_frame(payload: bytes) -> bytes:
    return b"\x00" + _cobs_encode(payload) + b"\x00"


def _rgb565(img, w: int, h: int) -> bytes:
    """Вписать картинку в w x h (с полями) и вернуть RGB565 little-endian."""
    from PIL import Image

    img = img.convert("RGB")
    scale = min(w / img.width, h / img.height)
    nw, nh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
    img = img.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGB", (w, h), (0, 0, 0))
    canvas.paste(img, ((w - nw) // 2, (h - nh) // 2))
    out = bytearray()
    for r, g, b in canvas.getdata():
        v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        out.append(v & 0xFF)
        out.append(v >> 8)
    return bytes(out)


def _test_pattern(w: int, h: int) -> bytes:
    out = bytearray()
    for y in range(h):
        for x in range(w):
            r = int(255 * x / max(1, w - 1))
            g = int(255 * y / max(1, h - 1))
            b = 255 if (x // 16 + y // 16) % 2 else 0
            if x < 2 or y < 2 or x >= w - 2 or y >= h - 2:
                r = g = b = 255
            v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
            out.append(v & 0xFF)
            out.append(v >> 8)
    return bytes(out)


def img_list() -> dict:
    files = []
    for d in (*IMG_DIRS, PROJ / "data" / "camera"):
        if d.is_dir():
            for f in sorted(d.iterdir()):
                if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"):
                    files.append({"path": str(f), "bytes": f.stat().st_size})
    return {"ok": True, "dir": str(IMG_DIR), "files": files[:100]}


def img_send(body: dict) -> dict:
    """Прочитать картинку, сконвертировать и отправить COBS-кадрами."""
    dev = str(body.get("port") or "/dev/ttyACM0")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}

    maxw, maxh = 320, 240
    size = str(body.get("size") or "")
    if "x" in size:
        try:
            maxw, maxh = (int(v) for v in size.lower().split("x"))
        except ValueError:
            return {"ok": False, "detail": "size должен быть WxH"}
    maxw, maxh = min(maxw, 320), min(maxh, 240)
    chunk = max(64, min(int(body.get("chunk") or 1080), 1080))

    pattern = body.get("test")
    if pattern:
        if "x" in str(pattern):
            w, h = (int(v) for v in str(pattern).lower().split("x"))
        else:
            w, h = maxw, maxh
        w, h = min(w, 320), min(h, 240)
        data = _test_pattern(w, h)
        src = f"узор {w}x{h}"
    else:
        path = Path(str(body.get("path") or ""))
        if not path.is_absolute():
            # сначала ищем в каталогах с картинками, потом как есть
            for d in IMG_DIRS:
                cand = d / path
                if cand.exists():
                    path = cand
                    break
            else:
                path = IMG_DIR / path
        if not path.exists():
            return {"ok": False, "detail": f"нет файла {path}"}
        try:
            from PIL import Image
        except ImportError:
            return {"ok": False, "detail": "нет Pillow"}
        with Image.open(path) as im:
            # размер кадра: по картинке, но не больше экрана
            ratio = min(maxw / im.width, maxh / im.height)
            w, h = max(1, int(im.width * ratio)), max(1, int(im.height * ratio))
            data = _rgb565(im, w, h)
        src = f"{path.name} -> {w}x{h}"

    try:
        import serial
    except ImportError:
        return {"ok": False, "detail": "нет pyserial"}

    try:
        ser = serial.Serial(dev, 115200, timeout=1, write_timeout=10)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"не открыть {dev}: {e}"}

    try:
        ser.dtr = True
        time.sleep(0.2)
        ser.reset_input_buffer()

        t0 = time.time()
        ser.write(_img_frame(bytes([IMG_OP_BEGIN, w & 0xFF, w >> 8, h & 0xFF, h >> 8])))
        sent = 0
        for i in range(0, len(data), chunk):
            piece = data[i:i + chunk]
            ser.write(_img_frame(bytes([IMG_OP_DATA]) + piece))
            sent += len(piece)
        ser.write(_img_frame(bytes([IMG_OP_END])))
        ser.flush()
        dt = time.time() - t0
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"ошибка записи: {e}"}
    finally:
        try:
            ser.close()
        except Exception:
            pass

    return {
        "ok": True,
        "source": src,
        "size": f"{w}x{h}",
        "bytes": sent,
        "chunks": (sent + chunk - 1) // chunk,
        "sec": round(dt, 3),
        "kbps": round(sent / dt / 1024, 1) if dt > 0 else None,
    }




def img_play(body: dict) -> dict:
    """Показать серию картинок, держа порт открытым.

    Обычный /api/img/send на каждый кадр открывает порт, конвертирует картинку
    и закрывает — это ~0.26 с накладных на кадр. Здесь всё готовится заранее,
    порт открывается один раз, поэтому видно настоящую скорость чередования.
    """
    dev = str(body.get("port") or "/dev/ttyACM0")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}

    maxw, maxh = 320, 240
    size = str(body.get("size") or "")
    if "x" in size:
        try:
            maxw, maxh = (int(v) for v in size.lower().split("x"))
        except ValueError:
            return {"ok": False, "detail": "size должен быть WxH"}
    maxw, maxh = min(maxw, 320), min(maxh, 240)
    chunk = max(64, min(int(body.get("chunk") or 1080), 1080))
    gap = max(0, int(body.get("gap_ms") or 0)) / 1000.0
    rounds = max(1, min(int(body.get("rounds") or 1), 50))

    items = body.get("images") or []
    if isinstance(items, str):
        items = [items]
    if not items:
        return {"ok": False, "detail": "нужен список images"}
    if len(items) > 20:
        return {"ok": False, "detail": "не больше 20 картинок"}

    # готовим все кадры заранее
    prepared = []
    for it in items:
        spec = it if isinstance(it, dict) else {"path": str(it)}
        if spec.get("test"):
            t = str(spec["test"])
            w, h = (int(v) for v in t.lower().split("x")) if "x" in t else (maxw, maxh)
            w, h = min(w, maxw), min(h, maxh)
            data, label = _test_pattern(w, h), f"узор {w}x{h}"
        else:
            path = Path(str(spec.get("path") or ""))
            if not path.is_absolute():
                for d in IMG_DIRS:
                    if (d / path).exists():
                        path = d / path
                        break
            if not path.exists():
                return {"ok": False, "detail": f"нет файла {path}"}
            try:
                from PIL import Image
            except ImportError:
                return {"ok": False, "detail": "нет Pillow"}
            with Image.open(path) as im:
                ratio = min(maxw / im.width, maxh / im.height)
                w, h = max(1, int(im.width * ratio)), max(1, int(im.height * ratio))
                data = _rgb565(im, w, h)
            label = f"{path.name} {w}x{h}"
        prepared.append((label, w, h, data))

    frames_total = rounds * len(prepared)
    payload_total = sum(len(d) for _, _, _, d in prepared) * rounds

    try:
        import serial
    except ImportError:
        return {"ok": False, "detail": "нет pyserial"}
    try:
        ser = serial.Serial(dev, 115200, timeout=1, write_timeout=30)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"не открыть {dev}: {e}"}

    sent = 0
    try:
        ser.dtr = True
        time.sleep(0.2)
        ser.reset_input_buffer()
        t0 = time.time()
        for _ in range(rounds):
            for label, w, h, data in prepared:
                ser.write(_img_frame(bytes([IMG_OP_BEGIN, w & 0xFF, w >> 8,
                                            h & 0xFF, h >> 8])))
                for i in range(0, len(data), chunk):
                    ser.write(_img_frame(bytes([IMG_OP_DATA]) + data[i:i + chunk]))
                    sent += min(chunk, len(data) - i)
                ser.write(_img_frame(bytes([IMG_OP_END])))
                ser.flush()
                if gap:
                    time.sleep(gap)
        dt = time.time() - t0
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"ошибка записи: {e}"}
    finally:
        try:
            ser.close()
        except Exception:
            pass

    return {
        "ok": True,
        "frames": frames_total,
        "bytes": payload_total,
        "sec": round(dt, 3),
        "fps": round(frames_total / dt, 2) if dt > 0 else None,
        "ms_per_frame": round(dt / frames_total * 1000, 1) if frames_total else None,
        "kbps": round(payload_total / dt / 1024, 1) if dt > 0 else None,
    }


ROUTES = [
    ("GET", "/api/ping", "жив ли супервизор"),
    ("GET", "/api/status", "pid, ST-Link, порты, последняя сборка"),
    ("GET", "/api/stlink/probe", "найти программатор (st-info --probe)"),
    ("POST", "/api/stlink/read", "{address,size,name} -> data/debug/<name>"),
    ("POST", "/api/stlink/write", "{name,address} — файл из data/debug"),
    ("POST", "/api/stlink/reset", "{serial?} — сброс МК"),
    ("GET", "/api/camera/list", "камеры и наличие ffmpeg"),
    ("POST", "/api/camera/grab", "{device?,size?,quality?} -> кадр в data/camera"),
    ("GET", "/api/img/list", "картинки в photos/ и data/camera"),
    ("POST", "/api/img/send", "{path|test,size?,chunk?} -> COBS в порт"),
    ("POST", "/api/img/play", "{images[],rounds?,gap_ms?,chunk?} -> серия кадров"),
    ("POST", "/api/debug/attach", "поднять st-util и подключиться (SWD)"),
    ("POST", "/api/debug/halt", "остановить ядро и прочитать PC/SP/LR"),
    ("POST", "/api/debug/resume", "продолжить выполнение"),
    ("POST", "/api/debug/regs", "прочитать все регистры ядра"),
    ("POST", "/api/debug/faults", "CFSR/HFSR/MMFAR/BFAR — причины исключений"),
    ("POST", "/api/debug/read", "{address,size} — прочитать память"),
    ("POST", "/api/debug/write", "{address,hex} — записать память"),
    ("POST", "/api/debug/close", "закрыть сессию и погасить st-util"),
    ("GET", "/api/ports", "список /dev/ttyUSB* и /dev/ttyACM*"),
    ("POST", "/api/uart/capture", "{port,sec,baud,reset,delay} — лог UART"),
    ("GET", "/api/logic/status", "логический анализатор: sigrok-cli, прошивка, устройства"),
    ("POST", "/api/logic/capture", "{samplerate,samples,channels} — снять цифровые каналы в CSV"),
    ("POST", "/api/uart/write", "{port,text,baud} — записать байты в порт"),
    ("POST", "/api/uart/pull", "{port,baud,from} — забрать накопленное с смещения"),
    ("POST", "/api/build", "{jobs?} — make -j8 в ILI9341_stm32f411_LVGL"),
    ("POST", "/api/flash", "{build,verify,reset,name} — прошить и сверить"),
    ("POST", "/api/shutdown", "остановить супервизор"),
]


class Handler(BaseHTTPRequestHandler):
    server_version = "STM32Supervisor/1.0"
    protocol_version = "HTTP/1.1"

    # ---------------------------------------------------------------- helpers
    def _send(self, obj: dict, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            raw = self.rfile.read(n)
            val = json.loads(raw.decode("utf-8") or "{}")
            return val if isinstance(val, dict) else {}
        except Exception:
            return {}

    def log_message(self, fmt: str, *args) -> None:   # тише в логе
        try:
            SUP_LOG.parent.mkdir(parents=True, exist_ok=True)
            with SUP_LOG.open("a", encoding="utf-8") as f:
                f.write(f"{datetime.now().isoformat(timespec='seconds')} "
                        f"{self.address_string()} {fmt % args}\n")
        except Exception:
            pass

    def _dispatch(self, method: str) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            if method == "GET" and path == "/":
                self._send({"name": "супервизор 31_Dsh_ili9341_stm32f411",
                            "project": str(PROJ), "pid": os.getpid(),
                            "routes": [f"{m} {p} — {d}" for m, p, d in ROUTES]})
            elif method == "GET" and path == "/api/ping":
                self._send({"ok": True, "pid": os.getpid()})
            elif method == "GET" and path == "/api/status":
                self._send(status())
            elif method == "GET" and path == "/api/ports":
                self._send({"ok": True, "ports": _ports()})
            elif method == "GET" and path == "/api/stlink/probe":
                self._send(stlink_probe({}))
            elif method == "POST" and path == "/api/stlink/read":
                self._send(stlink_read(self._body()))
            elif method == "POST" and path == "/api/stlink/write":
                self._send(stlink_write(self._body()))
            elif method == "GET" and path == "/api/camera/list":
                self._send(camera_list())
            elif method == "GET" and path == "/api/img/list":
                self._send(img_list())
            elif method == "POST" and path == "/api/img/play":
                self._send(img_play(self._body()))
            elif method == "POST" and path == "/api/img/send":
                self._send(img_send(self._body()))
            elif method == "POST" and path == "/api/camera/grab":
                self._send(camera_grab(self._body()))
            elif method == "POST" and path == "/api/debug/attach":
                self._send(debug_attach())
            elif method == "POST" and path == "/api/debug/halt":
                self._send(debug_halt())
            elif method == "POST" and path == "/api/debug/resume":
                self._send(debug_resume())
            elif method == "POST" and path == "/api/debug/regs":
                self._send(debug_regs())
            elif method == "POST" and path == "/api/debug/faults":
                self._send(debug_faults())
            elif method == "POST" and path == "/api/debug/read":
                self._send(debug_read(self._body()))
            elif method == "POST" and path == "/api/debug/write":
                self._send(debug_write(self._body()))
            elif method == "POST" and path == "/api/debug/close":
                self._send(debug_close())
            elif method == "POST" and path == "/api/stlink/reset":
                self._send(stlink_reset(self._body()))
            elif method == "POST" and path == "/api/uart/pull":
                self._send(uart_pull(self._body()))
            elif method == "POST" and path == "/api/uart/write":
                self._send(uart_write(self._body()))
            elif method == "POST" and path == "/api/uart/capture":
                self._send(uart_capture(self._body()))
            elif method == "GET" and path == "/api/logic/status":
                self._send(logic_status())
            elif method == "POST" and path == "/api/logic/capture":
                self._send(logic_capture(self._body()))
            elif method == "POST" and path == "/api/build":
                self._send(build(self._body()))
            elif method == "POST" and path == "/api/flash":
                self._send(flash(self._body()))
            elif method == "POST" and path == "/api/shutdown":
                log_event("shutdown", True, "по HTTP")
                self._send({"ok": True, "detail": "остановлен"})
                def _bye() -> None:
                    _cleanup()
                    os._exit(0)
                threading.Timer(0.3, _bye).start()
            else:
                self._send({"ok": False, "detail": f"нет маршрута {method} {path}"}, 404)
        except ValueError as e:
            self._send({"ok": False, "detail": str(e)}, 400)
        except Exception as e:
            log_event("error", False, f"{method} {path}: {e}")
            self._send({"ok": False, "detail": f"{e}", "trace": traceback.format_exc()[-1500:]}, 500)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")


def _cleanup() -> None:
    """Убрать pidfile: иначе скрипт остановки ругается на «живой» pid."""
    try:
        if PIDFILE.exists() and PIDFILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PIDFILE.unlink()
    except Exception:
        pass


def _on_term(signum, frame):
    log_event("stop", True, f"signal {signum}")
    _cleanup()
    sys.exit(0)


def main() -> None:
    global ARGS
    ap = argparse.ArgumentParser(description="Супервизор 31_Dsh_ili9341_stm32f411")
    ap.add_argument("--port", type=int, default=int(os.environ.get("SUP_PORT", 8095)))
    ap.add_argument("--host", default="127.0.0.1")
    ARGS = ap.parse_args()

    for d in (DATA, DEBUG, LOGS, PIDFILE.parent):
        d.mkdir(parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, _on_term)
    try:
        PIDFILE.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass

    srv = ThreadingHTTPServer((ARGS.host, ARGS.port), Handler)
    pr = probe(force=True)
    log_event("start", True, f"port={ARGS.port} stlink={pr.get('found')}")
    print(f"супервизор: http://{ARGS.host}:{ARGS.port}  pid={os.getpid()}", flush=True)
    print(f"ST-Link: {'найден' if pr.get('found') else 'НЕ найден: ' + pr.get('detail','')[:200]}",
          flush=True)
    print(f"UART-порты: {[p['device'] for p in _ports()] or 'нет'}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
