#!/usr/bin/env python3
"""Отправить CMD:... на плату через супервизор и забрать ТОЛЬКО новый вывод.

Использование:
  .venv/bin/python tools/pcmd.py "CMD:mic" [сек]
"""
import json
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8095"
PORT = "/dev/ttyACM0"
BAUD = 512000


def post(path, body):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def main():
    cmd = sys.argv[1]
    sec = float(sys.argv[2]) if len(sys.argv) > 2 else 2.5

    # метка: заведомо большой from даёт пустой ответ, но актуальное смещение "to"
    mark = post("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": 10**9})
    base = mark["to"]

    post("/api/uart/write", {"port": PORT, "baud": BAUD, "text": cmd + "\n"})
    time.sleep(sec)

    res = post("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": base})
    print(res.get("text", ""))


if __name__ == "__main__":
    main()
