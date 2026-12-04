#!/usr/bin/env python3
"""Проверка: шлём команды по одной и печатаем только новый вывод платы."""
import json
import sys
import time
import urllib.request

B = "http://127.0.0.1:8095"
P = "/dev/ttyACM0"
BA = 512000
QUIET = ("PERF", "[CDC]", "начинается", "порт готов")


def post(p, b):
    r = urllib.request.Request(B + p, data=json.dumps(b).encode(),
                               headers={"Content-Type": "application/json"},
                               method="POST")
    return json.loads(urllib.request.urlopen(r, timeout=60).read().decode("utf-8", "replace"))


def run(cmd, wait=3.0):
    base = post("/api/uart/pull", {"port": P, "baud": BA, "from": 10**9})["to"]
    post("/api/uart/write", {"port": P, "baud": BA, "text": cmd + "\n"})
    time.sleep(wait)
    r = post("/api/uart/pull", {"port": P, "baud": BA, "from": base})
    lines = [l for l in r["text"].replace("\r", "").split("\n")
             if l.strip() and not any(q in l for q in QUIET)]
    print(f">>> {cmd}\n" + "\n".join(lines[:8]))


if __name__ == "__main__":
    for c in sys.argv[1:]:
        run(c)
