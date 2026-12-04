#!/usr/bin/env python3
"""Измерить скорость прерываний HT/TC и уровень: две CMD:micseq с паузой."""
import json
import re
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


def cmd(cmd, pat, timeout=6.0):
    base = post("/api/uart/pull", {"port": P, "baud": BA, "from": 10**9})["to"]
    post("/api/uart/write", {"port": P, "baud": BA, "text": cmd + "\n"})
    out = ""
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(0.1)
        r = post("/api/uart/pull", {"port": P, "baud": BA, "from": base})
        base = r["to"]
        out += r["text"]
        m = re.search(pat, out)
        if m:
            return m, time.time()
    return None, time.time()


def seq():
    m, t = cmd("CMD:micseq", r"HT=(\d+) TC=(\d+)")
    if not m:
        sys.exit("нет ответа micseq")
    return int(m.group(1)), int(m.group(2)), t


h1, t1, ts1 = seq()
time.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 5.0)
h2, t2, ts2 = seq()
dt = ts2 - ts1
print(f"HT +{h2-h1} за {dt:.2f} с = {(h2-h1)/dt:.1f}/с   (ожидание 130.4/с)")
print(f"TC +{t2-t1} за {dt:.2f} с = {(t2-t1)/dt:.1f}/с   (ожидание 130.4/с)")
print(f"отсчётов/с из этого: {2*(h2-h1)/dt*64:.0f} (ожидание ~16740)")
