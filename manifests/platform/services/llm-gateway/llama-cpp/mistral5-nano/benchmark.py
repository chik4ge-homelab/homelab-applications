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
STEADY = queue.Queue()
STEADY_METRIC = re.compile(r"steady decode=([\d.]+)tok/s tokens=(\d+)")
METRIC = re.compile(r"generation prefill=([\d.]+)tok/s decode=([\d.]+)tok/s tokens=(\d+) accepted=(\d+)/(\d+)")


def report(name, **values):
    print("BENCH " + json.dumps({"test": name, **values}, ensure_ascii=False), flush=True)


def pump(pipe):
    for line in pipe:
        print(line, end="", flush=True)
        if match := STEADY_METRIC.search(line):
            STEADY.put(tuple(float(x) for x in match.groups()))
        if match := METRIC.search(line):
            METRICS.put(tuple(float(x) for x in match.groups()))


def request(payload, timeout=600):
    req = urllib.request.Request(URL + "/v1/chat/completions", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def run(name, messages, limit=1, timeout=600, **options):
    for metrics in (METRICS, STEADY):
        while not metrics.empty():
            metrics.get_nowait()
    start = time.monotonic()
    result = request({"model": os.environ.get("M5_MODEL_ID", "mistral-5-nano-lamq-32gb"), "messages": messages,
                      "max_tokens": limit, "temperature": 0, "reasoning_effort": "low", **options}, timeout)
    elapsed = time.monotonic() - start
    try:
        prefill, decode, tokens, accepted, proposed = METRICS.get(timeout=10)
    except queue.Empty:
        prefill = decode = tokens = accepted = proposed = None
    steady = None
    if limit > 32:
        try:
            steady, _ = STEADY.get(timeout=2)
        except queue.Empty:
            pass
    report(name, seconds=round(elapsed, 2), usage=result.get("usage"), prefill=prefill, steady_decode=steady,
           decode=decode if limit > 1 else None, tokens=tokens, accepted=accepted, proposed=proposed)
    return result, prefill, steady if steady is not None else decode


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
                urllib.request.urlopen(health, timeout=2).close()
                break
            except OSError:
                time.sleep(2)
        else:
            raise TimeoutError("server startup")

        run("decode_1024", [{"role": "user", "content": "List the integers from 1 to 1000, separated by commas."}], 1024)
        try:
            image, _, _ = run("vision", [{"role": "user", "content": [
                {"type": "text", "text": "What color is this image? Answer briefly."},
                {"type": "image_url", "image_url": {"url": red_image()}}]}], 128)
            report("vision_result", red="red" in (image["choices"][0]["message"].get("content") or "").lower())
        except (OSError, ValueError, KeyError) as error:
            report("vision_result", error=str(error))
        tools = [{"type": "function", "function": {"name": "get_weather", "description": "Get the weather for a city.",
                  "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]
        try:
            result, _, _ = run("tools", [{"role": "user", "content": "Use get_weather to get the weather in Tokyo."}],
                               256, tools=tools)
            report("tool_result", tool_calls=bool(result["choices"][0]["message"].get("tool_calls")))
        except (OSError, ValueError, KeyError) as error:
            report("tool_result", error=str(error))
        try:
            run("capacity_256k", [{"role": "user", "content": "Reply with OK."}], 262100, timeout=180)
        except (OSError, ValueError, KeyError) as error:
            report("capacity_256k", error=str(error))
        if os.environ.get("M5_BENCH_SHORT") == "1":
            for n in (4096, 16384):
                run(f"prefill_{n}", [{"role": "user", "content": "sample " * n + "Reply OK."}])
            return
        speed = 0
        for n in (4096, 16384, 65536):
            _, speed, _ = run(f"prefill_{n}", [{"role": "user", "content": "sample " * n + "Reply OK."}])
        # Keep the test within the Job's service interruption window.
        remaining = min(1700, 1800 - (time.monotonic() - started))
        if speed and 261918 / speed * 1.3 < remaining:
            try:
                run("context_256k", [{"role": "user", "content": "sample " * 261918 +
                                      "List the integers from 1 to 1000, separated by commas."}],
                    limit=128, timeout=remaining)
            except (OSError, ValueError, KeyError) as error:
                report("context_256k", error=str(error))
        else:
            report("context_256k", skipped="estimated duration exceeds benchmark window")
    finally:
        server.terminate()
        try:
            server.wait(timeout=20)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


if __name__ == "__main__":
    main()
