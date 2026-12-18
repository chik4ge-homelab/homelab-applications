"""Run isolated Nano capacity, speed, vision and tool checks on the GPU node."""

import base64
import json
import os
import queue
import re
import secrets
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib

URL = "http://127.0.0.1:8000"
METRICS = queue.Queue()
METRIC = re.compile(r"generation prefill=([\d.]+)tok/s decode=([\d.]+)tok/s tokens=(\d+) accepted=(\d+)/(\d+)")


def report(name, **values):
    print("BENCH " + json.dumps({"test": name, **values}, ensure_ascii=False), flush=True)


def pump(pipe):
    for line in pipe:
        print(line, end="", flush=True)
        if match := METRIC.search(line):
            METRICS.put(tuple(float(x) for x in match.groups()))


def request(payload, timeout=600):
    req = urllib.request.Request(URL + "/v1/chat/completions", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def run(name, messages, limit=1, timeout=600, **options):
    while not METRICS.empty():
        METRICS.get_nowait()
    start = time.monotonic()
    result = request({"model": "mistral-5-nano-lamq-32gb", "messages": messages,
                      "max_tokens": limit, "temperature": 0, "reasoning_effort": "low", **options}, timeout)
    elapsed = time.monotonic() - start
    try:
        prefill, decode, tokens, accepted, proposed = METRICS.get(timeout=10)
    except queue.Empty:
        prefill = decode = tokens = accepted = proposed = None
    report(name, seconds=round(elapsed, 2), usage=result.get("usage"), prefill=prefill,
           decode=decode if limit > 1 else None, tokens=tokens, accepted=accepted, proposed=proposed)
    return result, prefill, decode


def red_image():
    def chunk(kind, data):
        return struct.pack("!I", len(data)) + kind + data + struct.pack("!I", zlib.crc32(kind + data) & 0xffffffff)

    size = 56
    raw = (b"\0" + bytes((255, 0, 0)) * size) * size
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack("!2I5B", size, size, 8, 2, 0, 0, 0)) +
           chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode()


def main():
    global KEY
    started = time.monotonic()
    KEY = secrets.token_urlsafe(32)
    env = {**os.environ, "LAMQ_API_KEY": KEY, "PYTHONUNBUFFERED": "1"}
    subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version,pcie.link.gen.max,pcie.link.width.max",
                    "--format=csv,noheader"], check=False)
    server = subprocess.Popen([sys.executable, "/config/serve.py"], env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, bufsize=1)
    threading.Thread(target=pump, args=(server.stdout,), daemon=True).start()
    try:
        for _ in range(600):
            if server.poll() is not None:
                raise RuntimeError(f"server exited {server.returncode}")
            try:
                health = urllib.request.Request(URL + "/health", headers={"Authorization": "Bearer " + KEY})
                urllib.request.urlopen(health, timeout=60).close()
                break
            except OSError:
                time.sleep(2)
        else:
            raise TimeoutError("server startup")

        for limit in (512, 1024):
            run(f"decode_{limit}", [{"role": "user", "content": "List the integers from 1 to 1000, separated by commas."}], limit)
        run("prefill_16384", [{"role": "user", "content": "sample " * 16384 + "Reply OK."}])
        try:
            run("capacity_256k", [{"role": "user", "content": "Reply with only OK."}], 300000, timeout=180)
        except (OSError, ValueError, KeyError) as error:
            report("capacity_256k", error=str(error))
    finally:
        server.terminate()
        try:
            server.wait(timeout=20)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


if __name__ == "__main__":
    main()
