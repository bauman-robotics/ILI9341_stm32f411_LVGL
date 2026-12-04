#!/usr/bin/env python3
"""Шлём команды пачкой, копим ВЕСЬ новый вывод платы 8 секунд."""
import json
import sys
import time
import urllib.request

B = "http://127.0.0.1:8095"
P = "/dev/ttyACM0"
BA = 512000


def post(p, b):
    r = urllib.request.Request(B + p, data=json.dumps(b).encode(),
                               headers={"Content-Type": "application/json"},
                               method="POST")
    return json.loads(urllib.request.urlopen(r, timeout=60).read().decode("utf-8", "replace"))


def run(text, wait=8.0):
    base = post("/api/uart/pull", {"port": P, "baud": BA, "from": 10**9})["to"]
    post("/api/uart/write", {"port": P, "baud": BA, "text": text})
    t0 = time.time()
    out = ""
    while time.time() - t0 < wait:
        time.sleep(0.3)
        r = post("/api/uart/pull", {"port": P, "baud": BA, "from": base})
        base = r["to"]
        out += r["text"]
    lines = [l for l in out.replace("\r", "").split("\n")
             if l.strip() and "PERF" not in l and "порт готов" not in l]
    print(f">>> {text.strip()}\n" + "\n".join(lines[:12]))


for c in sys.argv[1:]:
    run(c)
